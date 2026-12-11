"""Keep-Alive-Pool und Änderungserkennung im sync_service.

Hintergrund: Jeder Sync-Request öffnete früher eine eigene TCP+TLS-Verbindung.
Bei den Sekundentakt-Loops waren das mehrere neue Verbindungen pro Sekunde
(siehe CGNAT-Analyse 2026-12-10). Diese Tests sichern ab, dass Verbindungen
wiederverwendet und unveränderte Payloads nicht erneut gesendet werden.
"""
from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services import sync_service as svc  # noqa: E402


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # Keep-Alive wie uvicorn
    connections: set = set()
    requests: list = []

    def setup(self) -> None:
        super().setup()
        _Handler.connections.add(self.client_address)

    def _reply(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        _Handler.requests.append((self.command, self.path, raw))
        if "/missing" in self.path:
            self._reply(404, {"detail": "not found"})
        else:
            self._reply(200, {"ok": True, "path": self.path})
        if self.path.startswith("/close-after"):
            # Wie uvicorn nach Keep-Alive-Timeout: Antwort ohne "Connection: close",
            # danach schließt der Server die Verbindung trotzdem.
            self.close_connection = True

    do_GET = do_POST = do_PATCH = do_DELETE = _handle

    def log_message(self, *args) -> None:  # still
        pass


def _start_server():
    _Handler.connections = set()
    _Handler.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _use_server(monkeypatch_setattr, base: str) -> None:
    monkeypatch_setattr(svc, "get_credentials", lambda: (base, "tok"))
    svc.reset_push_cache()
    svc.close_pool()


def test_requests_reuse_one_connection(monkeypatch=None):
    server, base = _start_server()
    try:
        setattr_ = monkeypatch.setattr if monkeypatch else setattr
        _use_server(setattr_, base)
        for i in range(20):
            assert svc._sync_request("GET", f"/items?i={i}") == {"ok": True, "path": f"/items?i={i}"}
        assert len(_Handler.requests) == 20
        assert len(_Handler.connections) == 1, _Handler.connections
    finally:
        svc.close_pool()
        server.shutdown()


def test_stale_pooled_connection_is_retried_once(monkeypatch=None):
    server, base = _start_server()
    try:
        setattr_ = monkeypatch.setattr if monkeypatch else setattr
        _use_server(setattr_, base)
        assert svc._sync_request("GET", "/close-after") is not None
        import time
        time.sleep(0.2)  # Server hat die (gepoolte) Verbindung inzwischen geschlossen
        assert svc._sync_request("POST", "/b", {"x": 1}) == {"ok": True, "path": "/b"}
        assert [r[1] for r in _Handler.requests] == ["/close-after", "/b"]
        assert len(_Handler.connections) == 2
    finally:
        svc.close_pool()
        server.shutdown()


def test_http_error_raises_with_code_and_keeps_connection(monkeypatch=None):
    server, base = _start_server()
    try:
        setattr_ = monkeypatch.setattr if monkeypatch else setattr
        _use_server(setattr_, base)
        try:
            svc._http_request("PATCH", f"{base}/missing/1", b"{}", {"Content-Type": "application/json"})
        except svc.SyncHTTPError as exc:
            assert exc.code == 404
        else:
            raise AssertionError("SyncHTTPError erwartet")
        assert svc._sync_request("GET", "/after") is not None
        assert len(_Handler.connections) == 1
    finally:
        svc.close_pool()
        server.shutdown()


def test_unchanged_payload_is_not_pushed_again(monkeypatch=None):
    server, base = _start_server()
    try:
        setattr_ = monkeypatch.setattr if monkeypatch else setattr
        _use_server(setattr_, base)
        body = {"events": [{"date": "2026-12-11", "label": "Bio"}]}
        svc._push_if_changed("waste", "POST", "/waste", body)
        assert svc._push_if_changed("waste", "POST", "/waste", body) == {"skipped": True}
        svc._push_if_changed("waste", "POST", "/waste", {"events": []})
        assert len(_Handler.requests) == 2
        # Nach Ablauf des Refresh-Fensters wird auch Unverändertes erneut gesendet
        svc._push_if_changed("waste", "POST", "/waste", {"events": []}, refresh=0)
        assert len(_Handler.requests) == 3
    finally:
        svc.close_pool()
        server.shutdown()


def test_failed_push_is_not_cached(monkeypatch=None):
    server, base = _start_server()
    try:
        setattr_ = monkeypatch.setattr if monkeypatch else setattr
        _use_server(setattr_, base)
        assert svc._push_if_changed("x", "POST", "/missing/x", {"a": 1}) is None
        svc._push_if_changed("x", "POST", "/missing/x", {"a": 1})
        assert len(_Handler.requests) == 2
    finally:
        svc.close_pool()
        server.shutdown()


def test_homeassistant_provider_reuses_connection(monkeypatch=None):
    """Der HA-Provider nutzt denselben Keep-Alive-Pool (Display-Polling)."""
    import os
    import tempfile
    # Immer eine Wegwerf-DB (im Container zeigt die Variable auf die echte DB)
    prev_db = os.environ.get("ROBOT_CORE_DB_PATH")
    os.environ["ROBOT_CORE_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
    server, base = _start_server()
    try:
        from app.database.db import init_db
        init_db()  # der Provider schreibt seinen Health-Status in die DB
        from app.search.providers.homeassistant import HomeAssistantProvider
        svc.close_pool()
        ha = HomeAssistantProvider(base_url=base, token="tok")
        for i in range(10):
            assert ha._get(f"/states/sensor.x{i}") == {"ok": True, "path": f"/api/states/sensor.x{i}"}
        assert ha.call_service("light", "turn_on", {"entity_id": "light.a"}) is True
        assert len(_Handler.requests) == 11
        assert len(_Handler.connections) == 1, _Handler.connections
        # HTTP-Fehler → None wie bisher, kein Absturz
        assert ha._get("/missing") is None
    finally:
        svc.close_pool()
        server.shutdown()
        if prev_db is None:
            os.environ.pop("ROBOT_CORE_DB_PATH", None)
        else:
            os.environ["ROBOT_CORE_DB_PATH"] = prev_db


if __name__ == "__main__":
    # Ohne pytest ausführbar: python tests/test_sync_http_pool.py
    # Wegwerf-DB erzwingen: Fehlversuche landen im Audit-Log, und im Container
    # zeigt ROBOT_CORE_DB_PATH auf die echte Datenbank.
    import os as _os
    import tempfile as _tf
    _os.environ["ROBOT_CORE_DB_PATH"] = _os.path.join(_tf.mkdtemp(), "t.db")
    from app.database.db import init_db as _init_db
    _init_db()
    import types

    class _MP:
        def __init__(self):
            self._undo = []

        def setattr(self, obj, name, value):
            self._undo.append((obj, name, getattr(obj, name)))
            setattr(obj, name, value)

        def undo(self):
            for obj, name, old in reversed(self._undo):
                setattr(obj, name, old)

    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and isinstance(fn, types.FunctionType):
            mp = _MP()
            try:
                fn(mp)
                print(f"PASS {name}")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"FAIL {name}: {type(exc).__name__}: {exc}")
            finally:
                mp.undo()
    sys.exit(1 if failed else 0)
