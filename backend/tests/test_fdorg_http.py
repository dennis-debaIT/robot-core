"""football-data.org: gesperrte Pfade und Anfragelimit nicht ständig neu fragen."""
from __future__ import annotations

import io
from urllib.error import HTTPError

import pytest

from app.services import fdorg_http, openligadb_liga


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    fdorg_http._reset_for_tests()
    warns: list[str] = []

    class _Audit:
        def log_warn(self, source, message, **kw):
            warns.append(message)

    import app.audit.service as audit
    monkeypatch.setattr(audit, "AuditService", _Audit)
    yield warns
    fdorg_http._reset_for_tests()


def _http_error(code, headers=None):
    return HTTPError("u", code, "x", headers or {}, None)


def test_forbidden_path_is_not_asked_again(monkeypatch, _clean):
    calls = []

    def fake(req, timeout):
        calls.append(req.full_url)
        raise _http_error(403)

    monkeypatch.setattr(fdorg_http, "urlopen", fake)
    for _ in range(5):
        assert fdorg_http.fetch("/competitions/BL2/matches", "k", "liga") is None
    assert len(calls) == 1
    assert len(_clean) == 1
    # anderer Pfad wird weiter gefragt
    fdorg_http.fetch("/competitions/BL1/matches", "k", "liga")
    assert len(calls) == 2
    # anderer Schlüssel ebenfalls
    fdorg_http.fetch("/competitions/BL2/matches", "k2", "liga")
    assert len(calls) == 3


def test_rate_limit_pauses_all_requests(monkeypatch, _clean):
    calls = []

    def fake(req, timeout):
        calls.append(req.full_url)
        raise _http_error(429, {"Retry-After": "30"})

    monkeypatch.setattr(fdorg_http, "urlopen", fake)
    fdorg_http.fetch("/a", "k", "liga")
    fdorg_http.fetch("/b", "k", "liga")
    assert len(calls) == 1
    now = fdorg_http.time.time()
    monkeypatch.setattr(fdorg_http.time, "time", lambda: now + 31)
    fdorg_http.fetch("/b", "k", "liga")
    assert len(calls) == 2


def test_success_returns_json(monkeypatch):
    monkeypatch.setattr(fdorg_http, "urlopen", lambda req, timeout: _Resp(b'{"x": 1}'))
    assert fdorg_http.fetch("/a", "k", "liga") == {"x": 1}


def test_openligadb_failure_is_remembered(monkeypatch):
    calls = []
    monkeypatch.setattr(openligadb_liga, "_get_current_matches", lambda c: calls.append(c) or [])
    openligadb_liga._state_cache.pop("BL2", None)
    assert openligadb_liga.get_state("BL2") is None
    assert openligadb_liga.get_state("BL2") is None
    assert len(calls) == 1
    openligadb_liga._state_cache.pop("BL2", None)


def test_background_requests_are_throttled(monkeypatch):
    from app.services import fdorg_http
    fdorg_http._reset_for_tests()
    clock = [1000.0]
    slept = []
    monkeypatch.setattr(fdorg_http.time, "time", lambda: clock[0])

    def fake_sleep(s):
        slept.append(s)
        clock[0] += s
    monkeypatch.setattr(fdorg_http.time, "sleep", fake_sleep)

    class _Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b"{}"
    monkeypatch.setattr(fdorg_http, "urlopen", lambda req, timeout=0: _Resp())

    for i in range(fdorg_http.BACKGROUND_PER_MIN):
        assert fdorg_http.fetch(f"/x{i}", "k", "liga", background=True) == {}
    assert slept == []
    assert fdorg_http.fetch("/y", "k", "liga", background=True) == {}
    assert slept and clock[0] >= 1060
    # Vordergrund wartet nie
    slept.clear()
    for i in range(8):
        fdorg_http.fetch(f"/z{i}", "k", "liga")
    assert slept == []
    fdorg_http._reset_for_tests()


def test_forbidden_paths_survive_restart(monkeypatch, _clean, temp_db):
    calls = []

    def fake(req, timeout):
        calls.append(req.full_url)
        raise _http_error(403)

    monkeypatch.setattr(fdorg_http, "urlopen", fake)
    fdorg_http._reset_for_tests(load_from_db=True)
    assert fdorg_http.fetch("/competitions/BL2/teams", "geheim", "liga") is None
    # "Neustart": Speicher leer, Sperre kommt aus der Datenbank zurück
    fdorg_http._reset_for_tests(load_from_db=True)
    assert fdorg_http.fetch("/competitions/BL2/teams", "geheim", "liga") is None
    assert len(calls) == 1
    # Schlüssel steht nicht im Klartext in der Datenbank
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        saved = read_state(conn, "fdorg_forbidden", {})
    assert saved and not any("geheim" in k for k in saved)
