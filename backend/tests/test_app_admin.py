"""Verwaltung aus der App: nur freigegebene Personen, Eingriffe nur bestätigt, nichts Geheimes."""
from __future__ import annotations

import pytest

from app.database.db import get_connection
from app.services import app_admin as aa
from app.services import app_info as ai

STATES = [
    {"entity_id": "binary_sensor.kellertuer", "state": "off", "attributes": {"friendly_name": "Kellertür", "device_class": "door"}},
    {"entity_id": "sensor.keller_temp", "state": "12.5", "attributes": {"friendly_name": "Keller Temperatur", "unit_of_measurement": "°C"}},
    {"entity_id": "lawn_mower.robi", "state": "docked", "attributes": {"friendly_name": "Robi"}},
    {"entity_id": "automation.x", "state": "on", "attributes": {"friendly_name": "Keller Automation"}},
]


@pytest.fixture()
def home(temp_db, monkeypatch):
    from app.services.homeassistant_service import HomeAssistantService as H
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.notification_service import NotificationService as N
    with get_connection() as conn:
        for name in ("Alex", "Kim"):
            conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES (?, 'x', 'x')", (name,))
        pid = conn.execute("SELECT id FROM persons WHERE name='Alex'").fetchone()["id"]
    IntegrationConfigService().update_config({"sync": {"settings_persons": [pid]}})
    monkeypatch.setattr(H, "get_states", lambda self, *a, **k: STATES)
    monkeypatch.setattr(H, "get_state", lambda self, e: next((s for s in STATES if s["entity_id"] == e), None))
    pushed = []
    monkeypatch.setattr(N, "_send_push", lambda self, title, message, channel="reminders", person=None, **_k: pushed.append((title, message, person)))
    return pushed


def act(name, **args):
    return ai.action(name, "Alex", args)


def test_everything_closed_for_others(home):
    views = [v for v in ai.VERIFIED if v in ai.VIEWS and v not in ("settings", "camera_log", "receipts", "documents", "search")]        # Kameraprotokoll und Belege: für jede angemeldete Person
    acts = [a for a in ai.VERIFIED if a in ai.ACTIONS and a not in ("camera_push", "receipt_save", "receipt_delete", "car_answer", "car_km", "car_papers") and not a.startswith("document_")]     # Auto-Akte: jede angemeldete Person, neue Autos sperrt store()
    assert len(views) == 6 and len(acts) == 7
    for who in ("Kim", None):
        for v in views:
            got = ai.view(v, who, {}, cloud=True)
            assert got["allowed"] is False and set(got) == {"allowed", "message"}
        for a in acts:
            with pytest.raises(ai.AppInfoError):
                ai.action(a, who, {"confirm": True, "what": "reboot", "id": 1})


def test_receipts_only_for_a_known_person(home):
    assert ai.view("receipts", "Kim", {}, cloud=True)["items"] == []
    for call in (lambda: ai.view("receipts", None, {}), lambda: ai.action("receipt_save", None, {"title": "x"}), lambda: ai.action("receipt_delete", None, {"id": 1})):
        with pytest.raises(ai.AppInfoError):
            call()


def test_lan_needs_the_key_for_every_admin_way():
    """Jede Verwaltungs-Ansicht muss in VERIFIED stehen, sonst öffnet im Heimnetz ein mitgeschickter Name."""
    free = {"today", "timers", "fuel", "fuel_history", "calendars", "cameras", "vehicle_details", "report", "forecast", "power_check", "pv_stats", "timer_set", "timer_cancel", "calendar_create",
            "calendar_save", "calendar_update", "calendar_delete",      # wie am Display: der Familienkalender ist kein Verwaltungsbereich
            "freezer", "freezer_save", "freezer_take", "faults", "fault_hide"}      # steht am Display ebenso offen
    assert {*ai.VIEWS, *ai.ACTIONS} - free == set(ai.VERIFIED)


def test_rule_made_by_name(home):
    found = ai.view("rule_devices", "Alex", {"query": "keller"})["devices"]
    assert [d["entity_id"] for d in found] == ["binary_sensor.kellertuer", "sensor.keller_temp"] and found[0]["state"] == "geschlossen"
    door = ai.view("rule_device", "Alex", {"entity_id": "binary_sensor.kellertuer"})
    assert door["kind"] == "state" and {"value": "on", "label": "offen"} in door["values"]
    assert ai.view("rule_device", "Alex", {"entity_id": "sensor.keller_temp"})["kind"] == "number"
    out = act("rule_save", label="Keller kalt", entity_id="sensor.keller_temp", condition_type="lt", condition_value="5,5", message="Im Keller wird es kalt")
    rule = out["rules"][0]
    assert rule["condition"] == "unter 5,5 °C" and rule["enabled"] and rule["device"] == "Keller Temperatur"
    out = act("rule_save", id=rule["id"], label="Keller sehr kalt", entity_id="sensor.keller_temp", condition_type="lt", condition_value="2", message="")
    assert len(out["rules"]) == 1 and out["rules"][0]["label"] == "Keller sehr kalt"
    act("rule_test", id=rule["id"])
    assert home == [("Keller sehr kalt", "Probe: Keller sehr kalt", "Alex")]
    with pytest.raises(ai.AppInfoError, match="bestätigen"):
        act("rule_delete", id=rule["id"])
    assert act("rule_delete", id=rule["id"], confirm=True)["rules"] == []


def test_new_rule_does_not_fire_for_the_state_of_now(home):
    from app.services.notification_service import NotificationService
    act("rule_save", label="Robi", entity_id="lawn_mower.robi", condition_type="changed_to", condition_value="docked")
    assert NotificationService().check_rules() == []


def test_edit_keeps_a_switched_off_rule_off(home):
    from app.services.notification_service import NotificationService as N
    rid = act("rule_save", label="Tür", entity_id="binary_sensor.kellertuer", condition_type="changed_to", condition_value="on")["rules"][0]["id"]
    N().set_rule_enabled(rid, False)
    assert act("rule_save", id=rid, label="Tür 2", entity_id="binary_sensor.kellertuer", condition_type="changed_to", condition_value="off")["rules"][0]["enabled"] is False


@pytest.mark.parametrize("args", [{"label": "", "entity_id": "sensor.keller_temp", "condition_type": "lt", "condition_value": "5"}, {"label": "x", "entity_id": "sensor.fremd", "condition_type": "lt", "condition_value": "5"},
                                  {"label": "x", "entity_id": "sensor.keller_temp", "condition_type": "lt", "condition_value": "kalt"}, {"label": "x", "entity_id": "sensor.keller_temp", "condition_type": "drop", "condition_value": "5"},
                                  {"label": "x", "entity_id": "binary_sensor.kellertuer", "condition_type": "changed_to", "condition_value": ""}, {"id": 99, "label": "x"}, {"id": "abc", "label": "x"}])
def test_bad_rules_are_refused(home, args):
    with pytest.raises(ai.AppInfoError):
        act("rule_save", **args)
    assert ai.view("rules", "Alex", {})["rules"] == []


def test_status_has_no_secrets_and_no_addresses(home):
    from app.audit.service import AuditService
    AuditService().log_warn(source="x", message="Abruf https://192.168.0.9:8000/a?token=geheim42 mit Bearer abc.def fehlgeschlagen")
    out = ai.view("admin_status", "Alex", {})
    text = str(out)
    assert "fehlgeschlagen" in text and not any(x in text for x in ("geheim42", "abc.def", "192.168"))
    assert {"Home Assistant", "Sprachmodell", "Fassung", "Erika-Version"} <= {r["label"] for r in out["items"]}
    assert all(r["state"] in ("ok", "warn", "bad") for r in out["items"])


def test_interventions_need_confirmation(home, monkeypatch):
    from app.api.routers import system as S
    done = []
    monkeypatch.setattr(S, "trigger_reboot", lambda: done.append("reboot"))
    monkeypatch.setattr(S, "trigger_install", lambda: done.append("install"))
    for bad in ({"what": "reboot"}, {"what": "reboot", "confirm": "true"}, {"what": "format", "confirm": True}, {"what": "update_install", "confirm": True}):
        with pytest.raises(ai.AppInfoError):
            act("admin_do", **bad)
    assert done == []
    act("admin_do", what="reboot", confirm=True)
    assert done == ["reboot"]
    with get_connection() as conn:
        assert any("Erika neu starten aus der App (Alex)" in r["summary"] for r in conn.execute("SELECT summary FROM audit_log"))


def test_older_version_is_never_offered():
    assert not aa._newer({"update_available": True, "latest_version": "0.3.1077", "current_version": "0.3.1079"})
    assert aa._newer({"update_available": True, "latest_version": "0.3.1080", "current_version": "0.3.999"}) and not aa._newer({})


def test_radio_only_from_the_directory(home, monkeypatch):
    hits = [{"id": "a1", "name": "Welle Eins", "url": "https://stream.example/1", "logo": "", "country": "DE"}]
    monkeypatch.setattr("app.modules.radio.service.search", lambda q, limit=8: hits if "welle" in q.lower() else [])
    assert ai.view("radio_search", "Alex", {"query": "Welle"})["stations"] == [{"id": "a1", "name": "Welle Eins", "country": "DE"}]
    with pytest.raises(ai.AppInfoError):
        act("radio_add", query="Welle", id="zz", url="http://192.168.0.1/")
    assert act("radio_add", query="Welle", id="a1")["favorites"] == [{"name": "Welle Eins"}]
    with pytest.raises(ai.AppInfoError, match="schon dabei"):
        act("radio_add", query="Welle", id="a1")
    assert ai.action("radio_remove", "Alex", {"name": "Welle Eins"})["favorites"] == []
