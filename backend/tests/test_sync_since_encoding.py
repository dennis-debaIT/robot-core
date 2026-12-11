"""ISO-Zeitstempel in ?since= müssen URL-kodiert sein ("+00:00" → "%2B00%3A00").

Unkodiert kam das "+" beim Sync-Server als Leerzeichen an; der Nachrichten-
Stream bekam dadurch jede Sekunde die letzte Nachricht erneut geliefert.
"""
from __future__ import annotations

TS = "2026-08-26T10:15:23.387782+00:00"
ENC = "2026-08-26T10%3A15%3A23.387782%2B00%3A00"


def _capture(monkeypatch, module):
    calls: list[str] = []

    def fake(method, path, *args, **kwargs):
        calls.append(path)
        return {"messages": [], "items": [], "notes": [], "reminders": [], "completions": []}

    monkeypatch.setattr(module, "_sync_request", fake)
    return calls


def test_messages_inbox_encodes_since(temp_db, monkeypatch):
    import importlib
    messages = importlib.import_module("app.modules.messages.router")
    from app.services import sync_service
    calls = _capture(monkeypatch, sync_service)
    messages.get_inbox(since=TS, limit=20)
    assert calls == [f"/messages/inbox?limit=20&since={ENC}"]


def test_sync_pulls_encode_since(temp_db, monkeypatch):
    from app.services import sync_service as s
    calls = _capture(monkeypatch, s)
    s.pull_and_merge(since=TS)
    assert calls[-1] == f"/items?since={ENC}"
    assert "+" not in s._q(TS) and ":" not in s._q(TS)
