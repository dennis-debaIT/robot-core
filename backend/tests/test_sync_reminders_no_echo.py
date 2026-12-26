"""Erinnerungen aus der App dürfen nicht doppelt werden.

Fehlerbild (16.12.2026): Eine in der App angelegte Erinnerung wurde von Erika
gezogen, beim nächsten push_reminders unter Erikas lokaler ID erneut zum
Sync-Server geschickt und kam von dort als zweite Erinnerung zurück.
"""
from __future__ import annotations

from typing import Any


def test_pulled_reminder_is_not_pushed_again(temp_db, monkeypatch):
    from app.services import sync_service

    server: dict[str, dict[str, Any]] = {
        "6ea87474-app": {"id": "6ea87474-app", "text": "Kontingent prüfen", "fire_at": "2026-12-16T11:20:00Z",
                         "person_name": "Tobias", "created_at": "2026-12-16T09:40:25+00:00"},
    }
    posts: list[dict] = []

    def fake_request(method: str, path: str, body: Any = None) -> Any:
        if method == "GET" and path.startswith("/reminders"):
            return {"reminders": list(server.values())}
        if method == "POST" and path == "/reminders":
            posts.append(body)
            server[body["id"]] = dict(body)
            return {"ok": True}
        return {"ok": True}

    monkeypatch.setattr(sync_service, "_sync_request", fake_request)
    monkeypatch.setattr(sync_service, "_sync_call", lambda m, p, b=None: (200, fake_request(m, p, b)))

    # Erst ziehen, dann (wie im sync_loop) mehrfach push + pull
    sync_service.pull_reminders()
    for _ in range(2):
        sync_service.push_reminders()
        sync_service.pull_reminders()

    from app.database.db import get_connection
    with get_connection() as conn:
        rows = conn.execute("SELECT text, sync_server_id FROM reminders").fetchall()
    assert [r["sync_server_id"] for r in rows] == ["6ea87474-app"]
    assert posts == []


def test_local_reminder_is_still_pushed(temp_db, monkeypatch):
    from app.services import sync_service
    posts: list[dict] = []
    monkeypatch.setattr(sync_service, "_sync_request",
                        lambda m, p, b=None: posts.append(b) or {"ok": True} if m == "POST" else {"reminders": []})
    monkeypatch.setattr(sync_service, "_sync_call",
                        lambda m, p, b=None: (200, sync_service._sync_request(m, p, b)))

    from app.database.db import get_connection
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO reminders(text, fire_at, person_name, notified, dismissed, created_at) "
            "VALUES ('Müll raus', '2026-12-17T06:00:00Z', 'Tobias', 0, 0, '2026-12-16T10:00:00+00:00')"
        )
    assert sync_service.push_reminders() == 1
    assert posts[0]["text"] == "Müll raus"
    with get_connection() as conn:
        row = conn.execute("SELECT id, sync_server_id FROM reminders").fetchone()
    assert row["sync_server_id"] == str(row["id"])
    # zweiter Lauf: lokal angelegte Erinnerung (sync_server_id == id) bleibt erlaubt, keine Kopie
    sync_service.push_reminders()
    assert len({p["id"] for p in posts}) == 1
