"""Andere Haushalte: ohne Solaranlage, ohne Speicher, ohne Stromzähler, andere Saugroboter, gar kein Smart Home."""
from __future__ import annotations

from datetime import date, datetime, timezone
from importlib import import_module
from types import SimpleNamespace

import pytest

from app.services import equipment, robot_care

missing = import_module("app.skills.008_not_set_up")
care = import_module("app.skills.136_robot_care")
facts = import_module("app.skills.137_robot_facts")
power = import_module("app.skills.063_power_advice")

FULL = {"pv": {"enabled": True, "sensors": {"power": "sensor.p", "daily": "sensor.d", "battery": "sensor.b", "grid": "sensor.g"}},
        "vehicles": {"items": [{"label": "Flitzer"}]}, "waste": {"enabled": True, "bins": [{"name": "Bio"}]},
        "fuel_prices": {"selected_station_id": "1"}, "printer": {"enabled": True}, "cameras": {"selected_entities": ["camera.x"]},
        "news": {"enabled": True}, "radio": {"enabled": True}, "chores": {"enabled": True}}
S = lambda e, v, **a: {"entity_id": e, "state": v, "attributes": a, "last_changed": ""}  # noqa: E731


@pytest.fixture
def home(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    from app.services.homeassistant_runtime_config_service import HomeAssistantRuntimeConfigService as R
    from app.services.homeassistant_service import HomeAssistantService as H
    from app.services.integration_config_service import IntegrationConfigService as I
    h = SimpleNamespace(cfg={}, states=[], pressed=[], started=[], ok=True)
    monkeypatch.setattr(I, "get_config", lambda self, *a, **k: h.cfg)
    monkeypatch.setattr(P, "_get", lambda self, path, *a, **k: h.states if path == "/states" else next((s for s in h.states if path.endswith(s["entity_id"])), None))
    monkeypatch.setattr(R, "get_config", classmethod(lambda cls: {"token": "x", "base_url": "http://ha", "password": ""}))

    def call(self, domain, service, data):
        (h.pressed if domain == "button" else h.started).append(data["entity_id"])
        return h.ok
    monkeypatch.setattr(H, "call_service", call)
    h.core = RobotCore()
    return h


def _ctx(text, home):
    return SimpleNamespace(message=text, captured=text, person_name="Alex", core=home.core, client_id=None)


def _said(text):
    from app.database.db import get_connection
    with get_connection() as conn:
        conn.execute("INSERT INTO conversation_messages(role, person_name, message, created_at) VALUES ('assistant','Alex',?,?)", (text, datetime.now(timezone.utc).isoformat()))


ASK = {
    "Reicht der Speicher über die Nacht?": "Stromspeicher", "Wie voll ist der Akku vom Haus?": "Stromspeicher", "Wie viel haben wir heute eingespeist?": "Solaranlage",
    "Wie viel hat die Solaranlage diese Woche gebracht?": "Solaranlage", "Haben wir heute Geld mit der Sonne verdient?": "Solaranlage", "Spiel N-JOY": "Radio",
    "Wie viel Strom verbrauchen wir gerade?": "Stromzähler", "Kann ich jetzt die Waschmaschine anmachen?": "festen Stromtarif", "Ist morgen Müllabfuhr?": "Abfuhrkalender",
    "Welcher Müll wird als nächstes abgeholt?": "Abfuhrkalender", "Wie ist der Diesel-Preis, soll ich tanken?": "Tankstelle", "Wie weit ist der 3D-Druck?": "3D-Drucker",
    "Wo steht das Auto?": "Auto", "Heiz mal das Auto vor": "Auto", "Zeig mir die Kamera": "Kamera", "Saug das Wohnzimmer": "Home Assistant", "Mach das Licht im Flur an": "Home Assistant",
    "Mach alles aus, wir gehen ins Bett": "Home Assistant"}


@pytest.mark.parametrize("text", ASK)
def test_nothing_set_up_is_said_honestly(home, text):
    home.cfg = {k: {"enabled": False} for k in ("pv", "energy", "waste", "printer", "fuel_prices", "vehicles", "cameras", "chores", "news", "radio")}
    assert ASK[text] in (missing.answer(text) or ""), missing.answer(text)


@pytest.mark.parametrize("text", ASK)
def test_full_house_is_left_alone(home, text):
    home.cfg, home.states = FULL, [S("light.flur", "off"), S("vacuum.berta", "docked", friendly_name="Berta")]
    assert missing.answer(text) is None


@pytest.mark.parametrize("text", [
    "Lohnt sich eine Solaranlage?", "Was kostet eine Waschmaschine?", "Wie funktioniert ein Stromspeicher?", "Erinnere mich an den Müll", "Ich will ein Auto kaufen",
    "Setz Müllbeutel auf die Liste", "Was ist eine Kamera?", "Ich fahre jetzt mit dem Auto", "Die Sonne scheint so schön", "Wie viele Punkte hat Bayern?", "Mach einen Witz", "Was verbraucht am meisten Strom?"])
def test_other_topics_pass(home, text):
    home.cfg = {k: {"enabled": False} for k in ("pv", "energy", "waste", "printer", "vehicles", "cameras", "chores")}
    assert missing.answer(text) is None


def test_solar_without_battery_or_meter(home):
    home.cfg = {"pv": {"enabled": True, "sensors": {"power": "sensor.p"}}}
    assert "Stromspeicher" in missing.answer("Reicht der Speicher über die Nacht?")
    assert "kein Stromzähler" in missing.answer("Wie viel haben wir heute eingespeist?") and "kein Stromzähler" in missing.answer("Wie viel Strom haben wir diesen Monat verbraucht?")
    assert missing.answer("Wie viel hat die Solaranlage diese Woche gebracht?") is None
    v = lambda **k: {a: {"value": str(b)} for a, b in k.items()}  # noqa: E731
    assert "Stromzähler" in power.advice(v(power=900), False) and "aus dem Netz" in power.advice(v(power=0), False) and power.advice({}, False) is None
    assert "Hausakku" not in power._handle(_ctx("Lohnt es sich heute Abend, das E-Auto zu laden?", home))[0]


def test_meter_without_solar(home, monkeypatch):
    from app.modules.pv import today
    home.cfg = {"pv": {"enabled": False}, "energy": {"enabled": True, "sensors": [{"role": "grid", "entity_id": "sensor.g"}]}}
    home.states = [S("sensor.g", "-647", unit_of_measurement="W")]
    assert missing.answer("Wie viel Strom verbrauchen wir gerade?") is None
    assert power._handle(_ctx("Wie viel Strom verbrauchen wir gerade?", home))[0] == "Gerade braucht das Haus 650 Watt."
    monkeypatch.setattr(today, "_integrate_signed", lambda *a: (0.0, 7.5))              # zählt Bezug positiv
    now = datetime(2026, 12, 24, 20, tzinfo=timezone.utc)
    text = today.energy_summary(home.cfg, date(2026, 12, 23), date(2026, 12, 24), ha=SimpleNamespace(_get=lambda p: []), now=now)
    assert "Summe: Verbrauch 15,0 kWh" in text and "PV" not in text and "Einspeisung" not in text
    assert "Akku" not in today.consumption_reply({"house_kwh": 5.0, "import_kwh": 4.0, "pv_kwh": 1.0}) and "PV" not in today.consumption_reply({"house_kwh": 5.0, "import_kwh": 5.0, "pv_kwh": None})


def test_missing_records_are_not_zero(home, monkeypatch):
    from app.brain import compact_prompt as C
    from app.modules.pv import today
    home.cfg = {"pv": {"enabled": True, "sensors": {"power": "sensor.p"}}}
    ha, now = SimpleNamespace(_get=lambda p: []), datetime(2026, 12, 24, 20, tzinfo=timezone.utc)
    monkeypatch.setattr(today, "_integrate_signed", lambda *a: (0.0, 0.0))
    assert today.energy_summary(home.cfg, date(2026, 12, 21), date(2026, 12, 24), ha=ha, now=now) == "Für diesen Zeitraum gibt es keine Aufzeichnungen."
    monkeypatch.setattr(today, "_integrate_signed", lambda *a: (0.0, 2.0))
    text = today.energy_summary(home.cfg, date(2026, 12, 23), date(2026, 12, 24), ha=ha, now=now)
    assert "Summe: PV 4,0 kWh. Verbrauch unbekannt" in text
    quick = import_module("app.skills.165_quick_action")
    monkeypatch.setattr(C, "_power_history", lambda t: text.splitlines())
    assert quick._power("Wie viel Strom haben wir diese Woche verbraucht?") == "Euren Verbrauch kenne ich nicht, dafür ist kein Stromzähler eingerichtet. Diese Woche hat die Solaranlage 4 Kilowattstunden geliefert."
    monkeypatch.setattr(C, "_power_history", lambda t: ["Für diesen Zeitraum gibt es keine Aufzeichnungen."])
    assert quick._power("Wie viel Strom haben wir diese Woche verbraucht?") == "Für diesen Zeitraum habe ich keine Stromdaten."


def test_lights_are_never_claimed(home):
    from app.search.providers.homeassistant import HomeAssistantProvider
    assert HomeAssistantProvider().execute_light_command("alle Lichter aus") is None
    assert "nicht eingerichtet" in import_module("app.skills.160_home_status").lights_answer("Ist irgendwo noch Licht an?")


def test_vacuum_without_rooms(home):
    home.states = [S("vacuum.s5", "docked", friendly_name="Flitzi", battery_level=88)]
    do = lambda t: home.core._try_robot_command(t, "Alex")  # noqa: E731
    assert do("Saug das Wohnzimmer") == "Einzelne Räume sind für Flitzi noch nicht eingerichtet. Soll er alles reinigen?" and not home.started
    assert do("ja") == "Flitzi fährt jetzt los und reinigt alles." and home.started == ["vacuum.s5"]
    assert do("Schick Flitzi los").startswith("Flitzi fährt") and do("Schick Flitzi nach Hause") == "Flitzi fährt zurück zur Station."
    ask = lambda t: facts._handle(_ctx(t, home))[0]  # noqa: E731
    assert "meldet Flitzi mir nicht" in ask("Wann wurde zuletzt gesaugt?") and "Wartungsstand" in ask("Muss bei den Robotern was gewartet werden?")
    assert "keine Räume" in ask("Welcher Roboter ist für die Küche zuständig?") and "keine Reinigungsarten" in ask("Welcher Roboter kann wischen?")


# ------------------------------------------------------------- Wartung zurücksetzen

def _two(home):
    home.states = [S("vacuum.putz_blitz", "docked", friendly_name="Putz Blitz"), S("sensor.putz_blitz_state", "drying"), S("sensor.putz_blitz_error", "clean_mop_pad", description="Bitte das Waschbrett reinigen."),
                   S("sensor.putz_blitz_filter_left", "4", unit_of_measurement="%"), S("sensor.putz_blitz_main_brush_left", "52", unit_of_measurement="%"),
                   S("sensor.putz_blitz_sensor_dirty_left", "0", unit_of_measurement="%"), S("button.putz_blitz_reset_filter", "unknown"), S("button.putz_blitz_reset_main_brush", "unknown"),
                   S("button.putz_blitz_reset_sensor", "unknown"), S("button.putz_blitz_clear_warning", "unknown"), S("button.putz_blitz_reset_detergent", "unavailable"),
                   S("vacuum.berta", "docked", friendly_name="Berta", filter_time_left=63), S("button.berta_reset_air_filter_consumable", "unknown"), S("sensor.berta_error", "no_error")]


def test_reset_one_part_or_everything(home):
    _two(home)
    say = lambda t: care._handle(_ctx(t, home))[0]  # noqa: E731
    out = say("Ich habe den Filter beim Saugroboter gereinigt")                        # fällig ist er nur bei einem
    assert home.pressed == ["button.putz_blitz_reset_filter"] and out.startswith("Alles klar, bei Putz Blitz zurückgesetzt: Filter. Offen sind noch: Sensoren und")
    home.pressed.clear()
    assert "Berta" in say("Bei Berta habe ich den Filter gewechselt") and home.pressed == ["button.berta_reset_air_filter_consumable"]
    home.pressed.clear()
    out = say("Ich habe den Saugroboter komplett gewartet")
    assert home.pressed == [f"button.putz_blitz_{x}" for x in ("reset_filter", "reset_main_brush", "reset_sensor", "clear_warning")] and "Hauptbürste" in out
    home.pressed.clear()
    assert "keine Taste" in say("Bei Berta sind die Räder gereinigt") and not home.pressed
    home.ok = False
    assert say("Ich habe Putz Blitz komplett gewartet").startswith("Nicht geklappt")


def test_reset_asks_when_unclear(home):
    _two(home)
    say = lambda t: care._handle(_ctx(t, home))[0]  # noqa: E731
    assert say("Ich habe den Filter gereinigt") == "Meinst du bei Putz Blitz? Dann setze ich das zurück." and not home.pressed
    assert "Filter" in say("ja") and home.pressed == ["button.putz_blitz_reset_filter"]
    home.pressed.clear()
    home.states[3]["state"] = "60"                                                     # bei keinem fällig
    assert say("Ich habe den Filter beim Saugroboter gereinigt") == "Bei welchem: Berta oder Putz Blitz?"
    assert "Berta" in say("bei Berta") and home.pressed == ["button.berta_reset_air_filter_consumable"]
    home.pressed.clear()
    assert say("Ich habe den Filter gereinigt") is None                                # Dunstabzug, Trockner …
    _said("Zu warten ist bei Putz Blitz: Filter (noch 4 %).")
    assert "Putz Blitz" in say("Filter ist gewechselt") and home.pressed


@pytest.mark.parametrize("text", ["Muss ich den Filter beim Saugroboter wechseln?", "Der Saugroboter hat die Küche gereinigt", "Ich muss den Filter beim Saugroboter noch reinigen", "Wann wurde der Filter gewechselt?",
                                  "Ich habe das Bad geputzt", "Schick Putz Blitz zurück", "Ich habe den Filter nicht gereinigt", "Erinnere mich, den Filter zu wechseln", "Ich habe die Treppe gesaugt", "ja"])
def test_reset_only_when_really_done(home, text):
    _two(home)
    assert care._handle(_ctx(text, home))[0] is None and not home.pressed


def test_app_gets_plain_german_and_care(home):
    from app.modules.sync import erika_relay
    _two(home)
    home.states += [S("lawn_mower.rudi", "unavailable", friendly_name="Rudi"), S("sensor.rudi_fehler", "battery_temperature_error")]
    rows = {r["name"]: r for r in erika_relay.robots_snapshot({})["robots"]}
    a, b, c = rows["Putz Blitz"], rows["Berta"], rows["Rudi"]
    assert (a["status_text"], a["status_kind"]) == ("Trocknet das Wischpad", "note") and a["status_detail"] == "Waschbrett reinigen"
    assert "error" not in a and "Akku" in c["error"] and "error" not in b            # ältere Apps zeigen das unverändert
    assert (b["status_text"], b["status_kind"]) == ("In der Station", "ok") and c["status_kind"] == "offline" and "Akku" in c["status_detail"]
    assert a["care"][0] == {"key": "filter", "label": "Filter", "left": 4, "due": True, "note": "noch 4 %", "can_reset": True} and b["care"][0]["note"] == "noch 63 Stunden"
    res = robot_care.reset_by_id({}, "vacuum.putz_blitz", ["filter"])
    assert res == {"ok": True, "done": ["Filter"], "failed": []} and home.pressed == ["button.putz_blitz_reset_filter"]
    assert not robot_care.reset_by_id({}, "vacuum.fremd", "all")["ok"] and not robot_care.reset_by_id({}, "vacuum.berta", [])["ok"] and not robot_care.reset_by_id({}, "vacuum.berta", ["wheel"])["ok"]


def test_equipment_with_empty_config():
    for fn in (equipment.solar, equipment.house_battery, equipment.meter, equipment.vehicles, equipment.waste, equipment.fuel, equipment.printer, equipment.cameras, equipment.energy_config):
        assert not fn({})


def test_stop_names_each_robot_once(home, monkeypatch):
    import time
    now = time.monotonic()
    home.core._just_started["alex"] = [(now, "Berta"), (now, "Berta")]
    monkeypatch.setattr(home.core, "_try_robot_command", lambda *a: None)
    assert home.core.undo_robot_start("stopp", "Alex") == "Alles klar, Berta fährt wieder zur Station."
