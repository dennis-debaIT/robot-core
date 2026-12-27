"""Einstellungen aus der Companion-App: wer darf, was gibt es, was wird abgelehnt."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.database.db import get_connection, read_state, write_state
from app.services import app_info, app_keys, app_settings as st
from app.services.integration_config_service import IntegrationConfigService


@pytest.fixture()
def home(temp_db, monkeypatch):
    monkeypatch.setattr("app.services.premium.has", lambda f: True)
    with get_connection() as conn:
        for name in ("Alex", "Kim"):
            conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES (?, 'x', 'x')", (name,))
        ids = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM persons")}
    IntegrationConfigService().update_config({"sync": {"settings_persons": [ids["Alex"]]}})
    return ids


def _items(v):
    return {i["id"]: i for s in v["sections"] for i in s["items"]}


def test_nobody_is_allowed_at_first(temp_db):
    with get_connection() as conn:
        conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES ('Alex', 'x', 'x')")
    v = st.view("Alex")
    assert v["allowed"] is False and [s["title"] for s in v["sections"]] == ["Für dich"]      # nur, was allein Alex betrifft
    with pytest.raises(st.SettingsError):
        st.change("Alex", "threads.enabled", False)


def test_only_released_persons(home):
    assert st.view("Alex")["allowed"] and not st.view("Kim")["allowed"] and not st.view(None)["allowed"]
    with pytest.raises(app_info.AppInfoError):
        app_info.action("setting_set", "Kim", {"id": "threads.enabled", "value": False})
    assert IntegrationConfigService().get_config()["threads"]["enabled"] is True


def test_change_is_saved_logged_and_shows_dependents(home):
    assert "attention.evening_recap_time" not in _items(st.view("Alex"))
    v = app_info.action("setting_set", "Alex", {"id": "attention.evening_recap_enabled", "value": True})
    assert _items(v)["attention.evening_recap_time"]["value"] == "20:00"
    st.change("Alex", "attention.evening_recap_time", "21:15")
    cfg = IntegrationConfigService().get_config()["attention"]
    assert cfg["evening_recap_enabled"] is True and cfg["evening_recap_time"] == "21:15"
    with get_connection() as conn:
        logs = [r["summary"] for r in conn.execute("SELECT summary FROM audit_log")]
    assert any("Uhrzeit für die Frage: 20:00 → 21:15" in x and "Alex" in x for x in logs)


@pytest.mark.parametrize("item,value", [
    ("threads.enabled", "ja"), ("attention.proactive_weekday_start", "25:00"), ("attention.proactive_weekday_start", 6),
    ("plus.character", "böse"), ("insights.vehicle_battery_low_threshold_pct", 20), ("sync.settings_persons", [1, 2]),
    ("system.home_assistant", "x"), ("attention.wake_word", "x"), ("rule.999", True), ("", None),
])
def test_bad_values_and_foreign_keys_are_refused(home, item, value):
    before = IntegrationConfigService().get_config()
    with pytest.raises(st.SettingsError):
        st.change("Alex", item, value)
    assert IntegrationConfigService().get_config() == before


def test_number_limits(home):
    IntegrationConfigService().update_config({"attention": {"appointment_reminder_enabled": True}})
    key = "attention.appointment_reminder_minutes_before"
    for bad in (0, 500, float("nan"), True):
        with pytest.raises(st.SettingsError):
            st.change("Alex", key, bad)
    assert _items(st.change("Alex", key, 45.0))[key]["value"] == 45


def test_without_licence_plus_is_locked(home, monkeypatch):
    monkeypatch.setattr("app.services.premium.has", lambda f: False)
    items = _items(st.view("Alex"))
    assert items["plus.character"]["locked"] and items["night.enabled"]["locked"]
    assert "plus.week_review_time" not in items and not items["threads.enabled"]["locked"]
    with pytest.raises(st.SettingsError, match="Erika Plus"):
        st.change("Alex", "plus.character", "frech")


def test_only_what_the_house_has(home):
    items = _items(st.view("Alex"))
    assert "insights.pv_surplus_enabled" not in items and "insights.vehicle_status_enabled" not in items
    IntegrationConfigService().update_config({"pv": {"enabled": True}})
    assert "insights.pv_surplus_enabled" in _items(st.view("Alex"))


def test_rules_voice_and_display(home):
    from app.services.notification_service import NotificationService
    from app.services.theme_service import ThemeService
    svc = NotificationService()
    svc.create_rule({"label": "Waschkeller", "entity_id": "sensor.x", "condition_type": "lt", "condition_value": "5", "message": "Text", "enabled": True})
    rid = svc.list_rules()[0]["id"]
    assert _items(st.change("Alex", f"rule.{rid}", False))[f"rule.{rid}"]["value"] is False
    rule = svc.list_rules()[0]
    assert rule["enabled"] == 0 and rule["message"] == "Text" and rule["condition_value"] == "5"
    assert "voice.rate" not in _items(st.view("Alex"))
    with get_connection() as conn:
        write_state(conn, "tts_runtime_config", {"provider": "edge_tts", "edge_voice": "de-DE-TanjaNeural", "edge_rate": "+25%"})
    items = _items(st.view("Alex"))
    assert items["voice.name"]["value"] == "de-DE-TanjaNeural" and items["voice.name"]["options"][0]["label"] == "Tanja"
    st.change("Alex", "voice.rate", "+0%")
    with get_connection() as conn:
        assert read_state(conn, "tts_runtime_config", {}) == {"provider": "edge_tts", "edge_voice": "de-DE-TanjaNeural", "edge_rate": "+0%"}
    colors = ThemeService().get_schedule()["night_theme"]
    st.change("Alex", "night.enabled", True)
    st.change("Alex", "night.night_start", "22:30")
    st.change("Alex", "display.style", "clean")
    sched = ThemeService().get_schedule()
    assert sched["enabled"] and sched["night_start"] == "22:30" and sched["night_theme"] == colors and ThemeService().get_style() == "clean"


def test_lan_never_trusts_a_name(home):
    """Im Heimnetz zählt nur der Geräteschlüssel; ein mitgeschickter Name öffnet nichts."""
    import secrets
    from app.modules.sync.router import router
    app = FastAPI()
    app.add_middleware(app_keys.AppKeyMiddleware)
    app.include_router(router)
    c = TestClient(app)
    keys = {}
    for who in ("Alex", "Kim", None):
        keys[who] = secrets.token_urlsafe(32)
        app_keys.register(app_keys.hash_key(keys[who]), who, f"Handy {who}")
    body = {"action": "setting_set", "person_name": "Alex", "args": {"id": "threads.enabled", "value": False}}
    assert c.get("/app/info/settings?person_name=Alex").json()["allowed"] is False
    assert c.post("/app/action", json=body).status_code == 400
    for who in ("Kim", None):
        h = {"X-Erika-Key": keys[who]}
        assert c.get("/app/info/settings?person_name=Alex", headers=h).json()["allowed"] is False
        assert c.post("/app/action", json=body, headers=h).status_code == 400
    h = {"X-Erika-Key": keys["Alex"]}
    assert c.get("/app/info/settings", headers=h).json()["allowed"] is True
    assert c.post("/app/action", json=body, headers=h).status_code == 200
    assert IntegrationConfigService().get_config()["threads"]["enabled"] is False


def test_switching_a_rule_on_reports_nothing_old(home, monkeypatch):
    from app.services import notification_service as ns
    monkeypatch.setattr(ns.NotificationService, "_send_push", lambda *a, **k: None)
    ha = type("HA", (), {"value": "mowing", "get_state": lambda self, e: {"state": self.value}, "get_states": lambda self: []})()
    svc = ns.NotificationService(ha=ha)
    svc.create_rule({"label": "Mäher", "entity_id": "lawn_mower.x", "condition_type": "changed_to", "condition_value": "docked", "message": "Zu Hause", "enabled": True})
    rid = svc.list_rules()[0]["id"]
    svc.check_rules()
    svc.set_rule_enabled(rid, False)
    ha.value = "docked"
    svc.set_rule_enabled(rid, True)
    assert svc.check_rules() == []
