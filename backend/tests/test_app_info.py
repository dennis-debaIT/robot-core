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
    cals = ai.view("calendars", "Tobias")
    assert [c["entity_id"] for c in cals["calendars"]] == ["calendar.familie"] and cals["default"] == "calendar.familie"
    assert ai.action("calendar_create", "Tobias", {"summary": " Zahnarzt ", "start": "2026-12-22T10:00"})["ok"]
    assert created[0]["entity_id"] == "calendar.familie" and created[0]["summary"] == "Zahnarzt"
    for bad in ({"summary": "x", "start": "morgen"}, {"summary": "", "start": "2026-12-22T10:00"},
                {"summary": "x", "start": "2026-12-22T10:00", "entity_id": "calendar.abfallkalender"}):
        with pytest.raises(ai.AppInfoError):
            ai.action("calendar_create", "Tobias", bad)


def test_cameras_strip_tokens(monkeypatch):
    import importlib
    camr = importlib.import_module("app.modules.cameras.router")
    monkeypatch.setattr(camr, "get_ha_cameras", lambda: {"cameras": [
        {"entity_id": "camera.haustur_snapshot", "name": "Haustür", "entity_picture": "/api/x?token=geheim",
         "has_live_stream": True}]})
    monkeypatch.setattr(ai, "_camera_ids", lambda: {"camera.haustur_snapshot"})
    assert ai.view("cameras") == {"cameras": [{"entity_id": "camera.haustur_snapshot",
                                               "image_entity": "camera.haustur_snapshot", "name": "Haustür",
                                               "has_live_stream": True}]}
    monkeypatch.setattr(camr, "get_ha_cameras", lambda: {"cameras": [
        {"entity_id": "camera.haustur_live_ansicht", "name": "Haustür Live-Ansicht"}]})
    cam = ai.view("cameras")["cameras"][0]
    assert (cam["image_entity"], cam["name"]) == ("camera.haustur_snapshot", "Haustür")


def test_relay_app_info(temp_db, monkeypatch):
    from app.modules.sync import erika_relay
    res = erika_relay.execute_command({"type": "app_info", "user_id": "u", "payload": {"view": "timers"}}, {}, {"chat"})
    assert res == {"ok": True, "timers": []}
    res = erika_relay.execute_command({"type": "app_info", "payload": {"view": "cameras"}}, {}, {"chat"})
    assert res["ok"] is False
    assert erika_relay.execute_command({"type": "app_info", "payload": {"view": "timers"}}, {}, set())["ok"] is False


def test_vehicle_details_string_config(temp_db, monkeypatch):
    import importlib
    vr = importlib.import_module("app.modules.vehicles.router")
    from app.search.providers import homeassistant as hap
    monkeypatch.setattr(ai, "_cfg", lambda: {"vehicles": {"items": [{"id": "d", "battery_entity": "sensor.batterie",
                                                                    "battery_capacity_kwh": 26.8}]}})
    monkeypatch.setattr(vr, "get_vehicle_charging_history", lambda vid, period: {"charged_pct": [50, 0]})
    monkeypatch.setattr(hap.HomeAssistantProvider, "_post", lambda self, path, body: '["sensor.batterie", "sensor.km", "button.x", "sensor.tot"]')
    states = {"sensor.km": {"state": "18986", "attributes": {"friendly_name": "Kilometerstand", "unit_of_measurement": "km"}},
              "sensor.tot": {"state": "unavailable"}}
    monkeypatch.setattr(hap.HomeAssistantProvider, "get_state", lambda self, e: states.get(e))
    d = ai.view("vehicle_details", args={"vehicle_id": "d"})
    assert d["charging_history"]["charged_kwh"] == [13.4, 0.0]
    assert [(v["name"], v["state"]) for v in d["values"]] == [("Kilometerstand", "18986")]


def test_fuel_history(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.modules.fuel import service as fs
    from app.search.providers import homeassistant as hap
    monkeypatch.setattr(fs.FuelService, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(fs.FuelService, "get_display_data", lambda self, cfg: {"cards": [
        {"primary": {"entity_id": "sensor.diesel"}, "alternatives": [{"entity_id": "sensor.diesel2"}]}]})
    monkeypatch.setattr(ai, "_cfg", lambda: {})
    now = datetime(2026, 12, 20, 22, 0, tzinfo=timezone.utc)
    hist = []
    for d in range(7, 0, -1):          # jeden Tag: morgens teuer, abends billig
        day = now - timedelta(days=d)
        hist += [{"state": "1.959", "last_changed": day.replace(hour=5).isoformat()},
                 {"state": "1.899", "last_changed": day.replace(hour=17).isoformat()},
                 {"state": "unavailable", "last_changed": day.replace(hour=18).isoformat()}]
    monkeypatch.setattr(hap.HomeAssistantProvider, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(hap.HomeAssistantProvider, "get_history", lambda self, e, s, en, chunk_hours=2: hist)
    out = ai._fuel_history("sensor.diesel", 7, now)
    assert out["min"]["price"] == 1.899 and out["max"]["price"] == 1.959 and out["current"] == 1.899
    assert len(out["points"]) == 14
    assert 18 <= out["cheapest_hour"] <= 23 or out["cheapest_hour"] <= 5
    assert 6 <= out["priciest_hour"] <= 18
    import pytest
    with pytest.raises(ai.AppInfoError):
        ai._fuel_history("sensor.fremd", 7, now)
