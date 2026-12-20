"""App-Konto „Dennis Baum“ → Erika-Person „Dennis“."""
from __future__ import annotations

from datetime import datetime, timezone

from app.database.db import get_connection
from app.services.person_resolve import resolve_person_name


def _persons(*names):
    with get_connection() as conn:
        for n in names:
            conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES (?, ?, ?)", (n, "x", "x"))


def test_resolve_full_first_and_unknown(temp_db):
    _persons("Dennis", "Nela", "Max Müller", "Max Meier")
    assert resolve_person_name("Dennis Baum") == "Dennis"
    assert resolve_person_name("dennis") == "Dennis"
    assert resolve_person_name("Nela") == "Nela"
    assert resolve_person_name("Max Müller") == "Max Müller"
    assert resolve_person_name("Max Schmidt") == "Max Schmidt"   # zwei Max → nicht raten
    assert resolve_person_name("Oma Gerda") == "Oma Gerda"
    assert resolve_person_name(None) is None and resolve_person_name("") == ""


def test_linked_app_account_wins(temp_db):
    from app.services.person_resolve import person_for_sync_user
    _persons("Dennis", "Christin")
    with get_connection() as conn:
        conn.execute("UPDATE persons SET sync_user_id='u-42' WHERE name='Christin'")
    assert person_for_sync_user("u-42") == "Christin"
    assert person_for_sync_user("u-7") is None and person_for_sync_user(None) is None


def test_chat_uses_erika_person_and_history_shows_both(temp_db, monkeypatch):
    _persons("Dennis")
    from app.integrations.robot_core import RobotCore
    from app.services import chat_feed_service
    core = RobotCore()
    seen = []
    monkeypatch.setattr(core, "_dispatch_skills", lambda ctx: (seen.append(ctx.person_name) or "ok", "template", None))
    monkeypatch.setattr(core, "get_status", lambda: {})
    core.chat("ich habe gesaugt", "Dennis Baum")
    assert seen == ["Dennis"]
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute("INSERT INTO conversation_messages(role, person_name, message, created_at) VALUES ('user','Dennis Baum','alt',?)", (now,))
        conn.execute("INSERT INTO conversation_messages(role, person_name, message, created_at) VALUES ('assistant','Dennis','Erika fragt nach',?)", (now,))
        conn.execute("INSERT INTO conversation_messages(role, person_name, message, created_at) VALUES ('user','Nela','fremd',?)", (now,))
    texts = [i["text"] for i in chat_feed_service.history("Dennis Baum")["items"]]
    assert "alt" in texts and "Erika fragt nach" in texts and "fremd" not in texts
