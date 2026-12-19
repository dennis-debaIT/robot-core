"""Gemeinsamer Verlauf für die App: Gespräche + Erikas eigene Meldungen."""
from __future__ import annotations

from app.database.db import get_connection
from app.services import chat_feed_service as feed
from app.services.notification_service import NotificationService


def _say(role, person, text, at):
    with get_connection() as conn:
        conn.execute("INSERT INTO conversation_messages(role, person_name, message, created_at) VALUES (?,?,?,?)",
                     (role, person, text, at))


def _no_push(monkeypatch):
    sent = []
    monkeypatch.setattr("app.services.push_service.send_notification",
                        lambda **kw: sent.append(kw) or 1)
    return sent


def test_notification_lands_in_feed_with_actions_and_push_opens_chat(temp_db, monkeypatch):
    sent = _no_push(monkeypatch)
    NotificationService().create_manual_notification(
        "Guter Moment, den Dacia zu laden.", title="☀️ PV-Überschuss", quiet=True,
        actions=[{"type": "button", "label": "Dacia laden", "entity_id": "button.start"},
                 {"type": "button", "label": "böse", "entity_id": "switch.heizung"},   # kein button.* → raus
                 {"type": "script", "label": "x", "entity_id": "button.x"}])
    items = feed.history("Dennis")["items"]
    assert len(items) == 1
    it = items[0]
    assert it["kind"] == "proactive" and it["title"] == "☀️ PV-Überschuss"
    assert it["actions"] == [{"type": "button", "label": "Dacia laden", "entity_id": "button.start"}]
    assert sent[0]["data"] == {"open": "chat"}


def test_history_merges_own_conversation_and_feed_in_order(temp_db, monkeypatch):
    _no_push(monkeypatch)
    _say("user", "Dennis", "Wie wird das Wetter?", "2026-12-19T08:00:00+00:00")
    _say("assistant", "Dennis", "Sonnig.", "2026-12-19T08:00:05+00:00")
    _say("user", "Anna", "Geheim", "2026-12-19T08:01:00+00:00")
    with get_connection() as conn:
        feed.add(conn, "Morgen Restmüll.", title="🗑️ Müll")
        conn.execute("UPDATE chat_feed SET created_at='2026-12-19T07:00:00+00:00'")
    texts = [i["text"] for i in feed.history("dennis")["items"]]
    assert texts == ["Morgen Restmüll.", "Wie wird das Wetter?", "Sonnig."]   # Annas Gespräch nicht
    older = feed.history("Dennis", before="2026-12-19T08:00:00+00:00")["items"]
    assert [i["text"] for i in older] == ["Morgen Restmüll."]


def test_recent_notice_goes_into_prompt_context(temp_db, monkeypatch):
    from app.conversation.service import ConversationService
    _no_push(monkeypatch)
    _say("user", "Dennis", "Hallo", "2026-01-01T08:00:00+00:00")
    _say("assistant", "Dennis", "Hallo Dennis!", "2026-01-01T08:00:01+00:00")
    NotificationService().create_manual_notification("Guter Moment, den Dacia zu laden.", title="☀️ PV", quiet=True)
    _say("user", "Dennis", "Ja, mach das", "2099-01-01T08:00:00+00:00")
    msgs, _ = ConversationService().select_prompt_messages(person_name="Dennis", current_message="Ja, mach das", limit=6)
    assert msgs[-1] == {"role": "user", "content": "Ja, mach das"}
    assert "Dacia" in msgs[-2]["content"] and msgs[-2]["role"] == "assistant"


def test_old_notice_not_in_prompt_context(temp_db, monkeypatch):
    from app.conversation.service import ConversationService
    _no_push(monkeypatch)
    NotificationService().create_manual_notification("Alte Meldung", quiet=True)
    with get_connection() as conn:
        conn.execute("UPDATE chat_feed SET created_at='2020-01-01T00:00:00+00:00'")
    _say("user", "Dennis", "Hallo", "2099-01-01T08:00:00+00:00")
    msgs, _ = ConversationService().select_prompt_messages(person_name="Dennis", current_message="Hallo", limit=6)
    assert all("Alte Meldung" not in m["content"] for m in msgs)


def test_relay_chat_history_needs_chat_area(temp_db):
    from app.modules.sync.erika_relay import execute_command
    assert execute_command({"type": "chat_history", "payload": {}}, {}, set())["ok"] is False
    res = execute_command({"type": "chat_history", "payload": {"person_name": "Dennis"}}, {}, {"chat"})
    assert res["ok"] is True and res["items"] == []
