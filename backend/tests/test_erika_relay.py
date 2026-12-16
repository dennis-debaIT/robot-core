"""Erika-Relay (modules/sync/erika_relay.py): App-Befehle, Gespräch und
Snapshots über den Sync-Server. Der Sync-Server wird hier durch eine
Attrappe von ``_sync_request`` ersetzt — es geht nichts ins Netz."""
from __future__ import annotations

import time
from typing import Any

import pytest


def _cfg(**mods: bool) -> dict[str, Any]:
    return {
        "sync": {"enabled": True, "modules": mods},
        "vehicles": {"items": [{"id": "dacia", "climate_button_entity": "button.dacia_klima"}]},
    }


@pytest.fixture()
def relay(temp_db, monkeypatch):
    from app.modules.sync import erika_relay
    from app.services import sync_service

    calls: list[tuple[str, str, Any]] = []
    responses: dict[str, Any] = {}

    def fake_request(method: str, path: str, body: Any = None) -> Any:
        calls.append((method, path, body))
        return responses.get(f"{method} {path}", {"ok": True})

    monkeypatch.setattr(sync_service, "_sync_request", fake_request)
    sync_service.reset_push_cache()
    erika_relay._notifications_dirty.clear()
    erika_relay._last_enabled.clear()
    return erika_relay, calls, responses


def _add_notification(message: str) -> int:
    from app.database.db import get_connection
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO notifications(rule_id, message, entity_id, read, created_at, silent) "
            "VALUES (NULL, ?, NULL, 0, '2026-12-16T08:00:00+00:00', 0)",
            (message,),
        )
        return int(cur.lastrowid)


def test_all_areas_default_off():
    from app.modules.sync import SYNC_AREAS, erika_relay, normalize_config
    for area in erika_relay.RELAY_AREAS:
        assert SYNC_AREAS[area] is False
    cfg = {"sync": normalize_config({"enabled": True})}
    assert erika_relay.active_areas(cfg) == set()
    # Sync insgesamt aus → Relay aus, auch wenn Bereiche an sind
    assert erika_relay.active_areas({"sync": {"enabled": False, "modules": {"chat": True}}}) == set()


def test_poll_does_nothing_when_off(relay):
    erika_relay, calls, _ = relay
    assert erika_relay.poll(_cfg()) == 0
    assert calls == []


def test_notification_commands(relay):
    erika_relay, calls, responses = relay
    nid = _add_notification("Waschmaschine fertig")
    _add_notification("Müll rausbringen")
    responses["GET /erika/pending"] = {"commands": [
        {"id": "c1", "type": "notification_read", "payload": {"id": nid}},
        {"id": "c2", "type": "notification_delete", "payload": {"id": 9999}},
    ], "chats": []}
    erika_relay.poll(_cfg(notifications=True))

    from app.services.notification_service import NotificationService
    assert NotificationService().unread_count() == 1
    done = [b for m, p, b in calls if p == "/erika/done"][0]
    assert done["ids"] == ["c1", "c2"] and done["results"]["c1"] == {"ok": True}
    # Änderung → Snapshot wird im selben Abruf neu hochgeladen
    snap = [b for m, p, b in calls if p == "/erika/snapshot/notifications"][-1]
    assert snap["data"]["unread"] == 1 and len(snap["data"]["notifications"]) == 2


def test_commands_rejected_for_inactive_area_or_unknown_button(relay, monkeypatch):
    erika_relay, calls, responses = relay
    pressed: list[str] = []
    from app.modules.lights import service as light_service
    monkeypatch.setattr(light_service.LightService, "press_button",
                        lambda self, e: pressed.append(e) or {"ok": True})
    responses["GET /erika/pending"] = {"commands": [
        {"id": "a", "type": "button_press", "payload": {"entity_id": "button.dacia_klima"}},
        {"id": "b", "type": "button_press", "payload": {"entity_id": "button.garagentor_auf"}},
        {"id": "c", "type": "notification_read_all", "payload": {}},
    ], "chats": []}
    erika_relay.poll(_cfg(vehicles=True))
    done = [b for m, p, b in calls if p == "/erika/done"][0]
    assert pressed == ["button.dacia_klima"]
    assert done["results"]["a"] == {"ok": True}
    assert done["results"]["b"]["ok"] is False   # nicht in der Fahrzeug-Konfiguration
    assert done["results"]["c"]["ok"] is False   # Benachrichtigungen sind aus


def test_lights_fetched_with_relay(relay, monkeypatch):
    erika_relay, calls, responses = relay
    from app.services import sync_service
    seen: list[list] = []
    monkeypatch.setattr(sync_service, "execute_light_commands", lambda cmds: seen.append(cmds) or [c["id"] for c in cmds])
    responses["GET /erika/pending?include_lights=true"] = {
        "commands": [], "chats": [],
        "light_commands": [{"id": "l1", "type": "control", "payload": {"entity_id": "light.flur", "service": "turn_on"}}],
    }
    assert erika_relay.poll(_cfg(robots=True, lights=True)) == 1
    assert seen and seen[0][0]["id"] == "l1"
    done = [b for m, p, b in calls if p == "/erika/done"][0]
    assert done["light_ids"] == ["l1"]


def test_light_loop_yields_to_relay():
    """Läuft das Relay, darf light_command_poll_loop nicht parallel abholen."""
    import inspect
    from app.modules.lights import loop
    src = inspect.getsource(loop.light_command_poll_loop)
    assert "active_areas" in src


def test_chat_runs_through_core(relay, monkeypatch):
    erika_relay, calls, responses = relay

    class FakeCore:
        def stream_chat(self, message, person_name=None):
            assert message == "Wie spät ist es?" and person_name == "Dennis"
            yield 'event: meta\ndata: {"llm_provider": "groq"}\n\n'
            yield 'event: delta\ndata: {"text": "Es ist "}\n\n'
            yield 'event: delta\ndata: {"text": "9 Uhr."}\n\n'
            yield 'event: done\ndata: {"reply": "Es ist 9 Uhr."}\n\n'

    from app.api import deps
    monkeypatch.setattr(deps, "get_core", lambda: FakeCore())
    erika_relay.run_chat({"id": "x1", "message": "Wie spät ist es?", "person_name": "Dennis"})
    events = [e for m, p, b in calls if p == "/erika/chat/x1/events" for e in b["events"]]
    assert [e["type"] for e in events] == ["delta", "delta", "done"]
    assert "".join(e.get("text", "") for e in events) == "Es ist 9 Uhr."
    assert events[-1]["reply"] == "Es ist 9 Uhr."


def test_chat_off_answers_with_error(relay):
    erika_relay, calls, responses = relay
    responses["GET /erika/pending"] = {"commands": [], "chats": [{"id": "x2", "message": "Hallo"}]}
    erika_relay.poll(_cfg(notifications=True))  # chat selbst ist aus
    events = [b for m, p, b in calls if p == "/erika/chat/x2/events"][0]["events"]
    assert events[0]["type"] == "error"


def test_chat_error_is_reported(relay, monkeypatch):
    erika_relay, calls, _ = relay

    class BrokenCore:
        def stream_chat(self, message, person_name=None):
            raise RuntimeError("Groq weg")
            yield ""  # pragma: no cover

    from app.api import deps
    monkeypatch.setattr(deps, "get_core", lambda: BrokenCore())
    erika_relay.run_chat({"id": "x3", "message": "Hallo"})
    events = [e for m, p, b in calls if p == "/erika/chat/x3/events" for e in b["events"]]
    assert events[-1]["type"] == "error"


def test_snapshot_removed_when_area_switched_off(relay, monkeypatch):
    erika_relay, calls, _ = relay
    from app.services import integration_config_service as ics
    state = {"cfg": _cfg(notifications=True)}
    monkeypatch.setattr(ics.IntegrationConfigService, "get_config", lambda self: state["cfg"])
    _add_notification("Test")
    erika_relay.push_snapshots()
    assert any(p == "/erika/snapshot/notifications" and m == "POST" for m, p, b in calls)
    state["cfg"] = _cfg()
    erika_relay.push_snapshots()
    assert ("DELETE", "/erika/snapshot/notifications", None) in calls


def test_new_notification_marks_dirty(relay):
    erika_relay, _, _ = relay
    from app.database.db import get_connection
    from app.services.notification_service import NotificationService
    with get_connection() as conn:
        NotificationService()._create_notification(conn, None, "Hallo", None)
    assert erika_relay._notifications_dirty.is_set()
