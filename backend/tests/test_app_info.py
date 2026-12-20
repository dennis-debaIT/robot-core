import pytest

from app.services import app_info as ai


def test_timer_set_list_cancel(temp_db):
    r = ai.action("timer_set", None, {"duration_seconds": 300, "label": "Nudeln"})
    timers = ai.view("timers")["timers"]
    assert [(t["label"], t["duration_seconds"]) for t in timers] == [("Nudeln", 300)]
    with pytest.raises(ai.AppInfoError):
        ai.action("timer_set", None, {"duration_seconds": "abc"})
    ai.action("timer_cancel", None, {"id": r["id"]})
    assert ai.view("timers")["timers"] == []


def test_cloud_hides_cameras_and_unknown():
    with pytest.raises(ai.AppInfoError):
        ai.view("cameras", cloud=True)
    with pytest.raises(ai.AppInfoError):
        ai.view("drop", cloud=False)
    with pytest.raises(ai.AppInfoError):
        ai.action("rm", None, {})


def test_calendars_filter_and_create_only_allowed(temp_db, monkeypatch):
    from app.modules.calendar import service as cs
    import importlib
    cr = importlib.import_module("app.modules.calendar.router")
    monkeypatch.setattr(cs.CalendarWriteService, "list_calendar_entities", staticmethod(lambda: [
        {"entity_id": "calendar.familie", "name": "Familie"},
        {"entity_id": "calendar.feiertage_in_deutschland", "name": "Feiertage"},
        {"entity_id": "calendar.abfallkalender", "name": "Abfallkalender"}]))
    monkeypatch.setattr(cs.CalendarWriteService, "resolve_entity", lambda self, p: "calendar.familie")
    created = []
    monkeypatch.setattr(cr, "create_calendar_event", lambda payload: created.append(payload) or {"ok": True})
    cals = ai.view("calendars", "Dennis")
    assert [c["entity_id"] for c in cals["calendars"]] == ["calendar.familie"] and cals["default"] == "calendar.familie"
    assert ai.action("calendar_create", "Dennis", {"summary": " Zahnarzt ", "start": "2026-12-22T10:00"})["ok"]
    assert created[0]["entity_id"] == "calendar.familie" and created[0]["summary"] == "Zahnarzt"
    for bad in ({"summary": "x", "start": "morgen"}, {"summary": "", "start": "2026-12-22T10:00"},
                {"summary": "x", "start": "2026-12-22T10:00", "entity_id": "calendar.abfallkalender"}):
        with pytest.raises(ai.AppInfoError):
            ai.action("calendar_create", "Dennis", bad)


def test_cameras_strip_tokens(monkeypatch):
    import importlib
    camr = importlib.import_module("app.modules.cameras.router")
    monkeypatch.setattr(camr, "get_ha_cameras", lambda: {"cameras": [
        {"entity_id": "camera.haustur_snapshot", "name": "Haustür", "entity_picture": "/api/x?token=geheim",
         "has_live_stream": True}]})
    assert ai.view("cameras") == {"cameras": [{"entity_id": "camera.haustur_snapshot", "name": "Haustür",
                                               "has_live_stream": True}]}


def test_relay_app_info(temp_db, monkeypatch):
    from app.modules.sync import erika_relay
    res = erika_relay.execute_command({"type": "app_info", "user_id": "u", "payload": {"view": "timers"}}, {}, {"chat"})
    assert res == {"ok": True, "timers": []}
    res = erika_relay.execute_command({"type": "app_info", "payload": {"view": "cameras"}}, {}, {"chat"})
    assert res["ok"] is False
    assert erika_relay.execute_command({"type": "app_info", "payload": {"view": "timers"}}, {}, set())["ok"] is False
