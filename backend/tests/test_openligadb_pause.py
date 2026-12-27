from urllib.error import HTTPError

from app.services import openligadb_liga as o


def test_too_many_requests_pauses_everything(monkeypatch, temp_db):
    asked = []

    def no(req, timeout):
        asked.append(req.full_url)
        raise HTTPError(req.full_url, 429, "Too Many Requests", {}, None)
    monkeypatch.setattr(o, "urlopen", no)
    monkeypatch.setitem(o._pause, "until", 0.0)
    assert o._fetch("https://example.org/a") is None and o._fetch("https://example.org/b") is None
    assert len(asked) == 1
