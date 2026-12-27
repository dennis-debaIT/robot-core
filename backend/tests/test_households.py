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


# ------------------------------------------------------------- gemischte Haushalte (25.12.2026)

ZOE = {"id": "z", "label": "Zoe", "battery_entity": "sensor.z_akku", "range_entity": "sensor.z_km", "ev_profile_enabled": True}
GOLF = {"id": "g", "label": "Golf", "fuel_level_entity": "sensor.g_tank", "range_entity": "sensor.g_km", "location_entity": "device_tracker.g"}


def _cars(home, tank="35"):
    home.cfg = {"vehicles": {"enabled": True, "items": [ZOE, GOLF]}}
    home.states = [S("sensor.z_akku", "41"), S("sensor.z_km", "160"), S("sensor.g_tank", tank), S("sensor.g_km", "310"), S("device_tracker.g", "home")]


def test_combustion_car_and_other_names(home):
    _cars(home)
    out = home.core._try_vehicle_query("Wie voll ist der Golf?")
    assert "Tank vom Golf ist zu 35 Prozent" in out and "310 Kilometer" in out and "Akku" not in out
    assert home.core._try_vehicle_query("Wie viel Akku hat die Zoe noch?").startswith("Die Zoe hat gerade 41 Prozent")
    status = import_module("app.skills.160_home_status")
    assert status.vehicle_answer("Wo steht der Golf?", home.core) == "Der Golf steht zu Hause."
    hybrid = {**ZOE, "fuel_level_entity": "sensor.g_tank"}
    home.cfg = {"vehicles": {"enabled": True, "items": [hybrid]}}
    out = home.core._try_vehicle_query("Wie voll ist das Auto?")
    assert "41 Prozent" in out and "35 Prozent" in out and out.count("Kilometer") == 1


def test_range_and_refuel(home, monkeypatch):
    from app.services import drive_time
    car = import_module("app.skills.068_car_range")
    _cars(home)
    ask = lambda t: car._handle(_ctx(t, home))[0]  # noqa: E731
    monkeypatch.setattr(drive_time, "trip", lambda t, h: ("Flensburg", 55, 50))
    assert ask("Reicht die Zoe bis Flensburg?") == "Ja, das reicht. Bis Flensburg sind es geschätzt 55 Kilometer, die Zoe kommt noch rund 160 weit."
    monkeypatch.setattr(drive_time, "trip", lambda t, h: ("Hamburg", 150, 120))
    assert ask("Reicht der Akku der Zoe bis Hamburg?").startswith("Das wird knapp") and ask("Schafft die Zoe es nach Hamburg und zurück?").startswith("Nein, das reicht nicht. Hin und zurück")
    out = ask("Muss ich tanken?")                # nur der Verbrenner zählt, die Zoe nur auf Nachfrage
    assert "Zoe" not in out and "Nein: Der Golf ist noch zu 35 Prozent voll, das reicht für etwa 310" in out
    _cars(home, tank="9")
    assert ask("Muss ich den Golf tanken?") is None and "Ja, bald: Der Golf" in ask("Muss ich tanken?")
    for other in ("Reicht das Geld bis morgen?", "Soll ich Diesel tanken?", "Erinnere mich, wenn ich tanken muss"):
        assert ask(other) is None
    home.cfg = {}
    assert ask("Muss ich tanken?") is None


def test_only_combustion_cars(home):
    home.cfg = {"vehicles": {"items": [GOLF]}}
    assert "E-Auto" in missing.answer("Lade das Auto") and "E-Auto" in missing.answer("Lohnt es sich jetzt das Auto zu laden?")
    assert missing.answer("Wie voll ist das Auto?") is None
    home.cfg = {"vehicles": {"items": [ZOE]}}
    assert missing.answer("Lade das Auto") is None and "Stromtarif" in missing.answer("Lohnt es sich jetzt das Auto zu laden?")


@pytest.mark.parametrize("text,word", [
    ("Wann kommt der Restmüll?", "Abfuhrkalender"), ("Speist die Anlage gerade ein?", "Solaranlage"), ("Wie viel Strom produzieren wir?", "Solaranlage"), ("Was gibt es Neues?", "Nachrichten"),
    ("Wer muss heute was machen?", "Aufgaben"), ("Mäh den Rasen", "Mähroboter"), ("Was macht der Mähroboter?", "Mähroboter"), ("Mach überall sauber", "Saugroboter"),
    ("Ist das Auto angeschlossen?", "Auto"), ("Mach die Klimaanlage im Auto an", "Auto"), ("Kann ich den Trockner anmachen?", "Stromtarif")])
def test_more_missing_modules(home, text, word):
    home.cfg = {k: {"enabled": False} for k in ("pv", "energy", "waste", "vehicles", "chores", "news")}
    home.states = [S("sun.sun", "x")]
    assert word in (missing.answer(text) or ""), missing.answer(text)


def test_doorbell_is_never_invented(home, monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    door = import_module("app.skills.161_door_and_cameras")
    ask = lambda t: door._handle(_ctx(t, home))[0]  # noqa: E731
    now = datetime.now(timezone.utc)
    ago = lambda **k: (now - __import__("datetime").timedelta(**k)).isoformat()  # noqa: E731
    history = {}
    monkeypatch.setattr(P, "get_history", lambda self, e, *a, **k: history.get(e, []))
    home.states = [S("light.a", "on")]
    for t in ("Hat es geklingelt?", "Wer war gerade an der Tür?"):
        assert ask(t) == "Eine Klingel ist bei mir nicht eingerichtet, das bekomme ich nicht mit."
    assert "keinen Bewegungsmelder" in ask("Ist jemand im Garten?") and ask("Ist jemand im Bad?") is None
    home.states = [S("binary_sensor.haustur_ding", "off"), S("binary_sensor.garten_motion", "off"), S("binary_sensor.haustur_motion", "off")]
    history["binary_sensor.haustur_ding"] = [{"state": "off", "last_changed": ago(hours=20)}]
    assert ask("Hat es geklingelt?") == "In den letzten 24 Stunden hat niemand geklingelt."
    history["binary_sensor.haustur_ding"].append({"state": "on", "last_changed": ago(minutes=5)})
    assert ask("Hat es geklingelt?") == "Ja, vor 5 Minuten." and ask("Wer hat geklingelt?").startswith("Wer es war, kann ich nicht erkennen. Zuletzt hat es vor 5 Minuten")
    history["binary_sensor.garten_motion"] = [{"state": "on", "last_changed": ago(minutes=30)}]
    assert ask("War jemand im Garten?").startswith("Im Garten gab es zuletzt vor 30 Minuten eine Bewegung")
    home.states[1]["state"] = "on"
    assert "bewegt sich gerade etwas" in ask("Ist jemand im Garten?")
    for other in ("Sag Bescheid, wenn es klingelt", "Hat das Telefon geklingelt?", "Ist noch was im Kühlschrank?"):
        assert ask(other) is None


def test_show_cameras(home):
    from app.database.db import get_connection, read_state
    door = import_module("app.skills.161_door_and_cameras")
    ask = lambda t: door._handle(_ctx(t, home))[0]  # noqa: E731
    assert "nicht eingerichtet" in ask("Zeig mir die Haustür")
    home.cfg = {"cameras": {"enabled": True, "selected_entities": ["camera.haustur_live"]}}
    assert ask("Zeig mir die Terrasse") == "Dort habe ich keine Kamera." and "auf dem Display" in ask("Zeig mir die Haustür") and ask("Öffne die Haustür") is None
    with get_connection() as conn:
        assert "cameras" in str(read_state(conn, "display_intent"))


def test_tell_me_when(home):
    from app.modules.watches import service as ws
    tell = import_module("app.skills.107_tell_me_when")
    ask = lambda t: tell._handle(_ctx(t, home))[0]  # noqa: E731
    home.states = [S("light.a", "on")]
    assert "Saugroboter ist bei mir nicht" in ask("Sag Bescheid, wenn der Saugroboter fertig ist") and "Klingel" in ask("Sag Bescheid, wenn es klingelt")
    assert "E-Auto" in ask("Sag Bescheid, wenn das Auto voll ist") and ask("Sag Bescheid, wenn die Waschmaschine fertig ist") is None and not ws.active()
    home.states = [S("vacuum.berta", "cleaning", friendly_name="Berta"), S("vacuum.anton", "docked", friendly_name="Anton"), S("binary_sensor.haustur_ding", "off")]
    assert ask("Sag Bescheid, wenn der Saugroboter fertig ist") == "Okay, ich melde mich, sobald Berta fertig ist."
    assert "Anton fährt gerade nicht" in ask("Sag Bescheid, wenn Anton fertig ist") and "Klingeln" in ask("Melde dich, wenn es klingelt")
    assert [w["params"]["entity_id"] for w in ws.active()] == ["vacuum.berta", "vacuum.anton", "binary_sensor.haustur_ding"]


def test_home_check_uses_what_is_there(home):
    check = import_module("app.skills.158_home_check")
    ask = lambda t: check._handle(_ctx(t, home))[0]  # noqa: E731
    home.states = [S("sun.sun", "x")]
    assert "nicht beurteilen" in ask("Ist zu Hause alles in Ordnung?") and "weder Lichter noch" in ask("Was ist im Haus gerade an?")
    home.states = [S("binary_sensor.fenster", "off", device_class="window", friendly_name="Fenster Bad"), S("binary_sensor.rauch", "off", device_class="smoke"), S("vacuum.berta", "docked", friendly_name="Berta")]
    assert ask("Ist zu Hause alles in Ordnung?") == "Soweit ich das sehe, ja: kein Melder schlägt an, alle Türen und Fenster mit Sensor sind zu und Berta meldet keine Störung."
    home.states[0]["state"] = "on"
    assert ask("Ist zu Hause alles in Ordnung?") == "Nicht ganz. Offen: Fenster Bad."
    home.states[1]["state"] = "on"
    assert ask("Ist zu Hause alles in Ordnung?").startswith("Nein, schau bitte sofort nach!")
    assert ask("Ist alles in Ordnung mit dir?") is None


def test_waste_for_one_day():
    from datetime import timedelta
    status = import_module("app.skills.160_home_status")
    d = date(2026, 12, 27)
    bins = [{"label": "Bio", "date": "2026-12-28"}, {"label": "Rest", "date": "2026-12-28"}, {"label": "Papier", "date": "2026-12-31"}]
    assert status._waste_on("heute", bins, d, True) == "Heute Abend raus: Bio, Rest. Abgeholt wird morgen."
    assert status._waste_on("morgen", bins, d, False) == "Morgen werden abgeholt: Bio, Rest."
    assert status._waste_on("heute", bins, d - timedelta(days=2), False).startswith("Heute keine. Als Nächstes ") and "keinen Termin" in status._waste_on("heute", [], d, False)


def test_football_for_everyone(home, monkeypatch):
    from app.search.providers.football import FootballProvider as F
    goals = {"getgoalgetters/bl1/2026": [{"goalGetterName": "P. Schick", "goalCount": 14}, {"goalGetterName": "H. Kane", "goalCount": 9}, {"goalGetterName": "A. Eins", "goalCount": 1}], "getgoalgetters/bl2/2026": []}
    games = [{"matchDateTimeUTC": "2099-01-09T14:30:00Z", "team1": {"shortName": "Bayern"}, "team2": {"shortName": "Köln"}}]
    monkeypatch.setattr(F, "_get_list", lambda self, path, **k: goals.get(path) if "goal" in path else games)
    monkeypatch.setattr(F, "_resolve_season_year", lambda self: 2026)
    monkeypatch.setattr(F, "detect_team_in_query", lambda self, q: {"name": "St. Pauli", "league_id": "bl2"} if "Pauli" in q else None)
    f = F()
    say = lambda q: f._search(q)["snippet"]  # noqa: E731
    assert say("Wie viele Tore hat Harry Kane geschossen?") == "H. Kane hat in dieser Saison 9 Tore in der 1. Bundesliga geschossen, laut OpenLigaDB."
    assert "finde ich in dieser Saison nicht" in say("Wie viele Tore hat Max Kruse geschossen?") and "führt P. Schick mit 14 Toren" in say("Wer führt die Torjägerliste an?")
    assert "spielfrei. Weiter geht es am Freitag, 09.01., mit Bayern gegen Köln" in say("Welche Spiele sind am Wochenende?")
    assert not f._SCHEDULE.search("Welche Spiele kann man mit Kindern spielen?") and f.can_handle("Welche Spiele sind heute?")
    assert f._detect_league("Wer führt die Tabelle an?")[0] == "bl1" and f._detect_league("2. Bundesliga Tabelle")[0] == "bl2"
    home.cfg = {"liga": {"favorite_team_name": "FC St. Pauli"}}
    assert f._detect_league("Wer führt die Tabelle an?")[0] == "bl2"


def test_charging_cost(home):
    from app.database.db import get_connection
    car = import_module("app.skills.068_car_range")
    ask = lambda t: car._handle(_ctx(t, home))[0]  # noqa: E731
    assert "E-Auto ist bei mir nicht" in ask("Wie viel hat das Laden gekostet?")
    home.states = [S("sensor.z_akku", "41"), S("sensor.z_km", "160")]
    home.cfg = {"vehicles": {"items": [ZOE]}}
    assert ask("Wie viel hat das Laden gekostet?") == "Das kann ich nicht ausrechnen, im Admin fehlen die Akkugröße und der Strompreis."
    home.cfg = {"vehicles": {"items": [{**ZOE, "battery_capacity_kwh": 50}]}, "energy": {"tariffs": {"grid_price_ct": 40}}}
    assert "noch keine Ladung" in ask("Wie viel hat das Laden gekostet?")
    with get_connection() as conn:
        conn.execute("INSERT INTO vehicle_charging_daily(vehicle_id, day, min_pct, max_pct, charged_pct, updated_at) VALUES ('z','2026-12-20',40,100,60,'x')")
    assert ask("Was hat das Laden gekostet?") == "Die letzte Ladung am 20.12. waren bei der Zoe etwa 30 Kilowattstunden. Aus dem Netz kostet das zu Hause rund 12,00 Euro, dazu etwa zehn Prozent Ladeverluste."
    assert ask("Was kostet ein Ladekabel?") is None and ask("Wie viel kostet Laden unterwegs?") is None


def test_waste_reminder_is_already_there(home):
    remind = import_module("app.skills.110_reminder")
    home.cfg = {"waste": {"enabled": True, "bins": [{"label": "Bio"}], "push_notifications": {"enabled": True, "notify_time": "18:00"}}}
    assert "Am Abend vor jeder Abholung melde ich mich um 18:00 Uhr" in remind._waste("Erinnere mich an den Müll")
    assert remind._waste("Erinnere mich morgen um 8 an den Müll") is None
    home.cfg = {}
    assert remind._waste("Erinnere mich an den Müll") is None


@pytest.mark.parametrize("text,word", [("Lohnt es sich jetzt das Auto zu laden?", "Ein Auto"), ("Muss ich tanken?", "Ein Auto"), ("Muss ich laden?", "Ein Auto"), ("Dimm die Stehlampe auf 20 Prozent", "keine Lichter")])
def test_no_car_no_lights(home, text, word):
    home.states = [S("sun.sun", "x")]
    assert word in missing.answer(text)


# ------------------------------------------------------------- Runde zwei, umgangssprachlich

def test_crumbs_are_not_the_robot(home):
    home.cfg = {"robots": {"vacuum_configs": {"vacuum.kk": {"rooms": [{"id": 1, "name": "Flur"}], "modes": [{"key": "sweeping"}, {"key": "mopping"}]},
                                              "vacuum.b": {"rooms": [{"id": 2, "name": "Flur"}], "modes": [{"key": "sweeping"}]}}}}
    home.states = [S("vacuum.kk", "docked", friendly_name="Krümel Knecht"), S("vacuum.b", "docked", friendly_name="Berta")]
    do = lambda t: home.core._try_robot_command(t, "Alex")  # noqa: E731
    assert "welcher soll fahren" in do("Schick den Roboter in den Flur")
    assert do("Der Boden ist voller Krümel") == "In welchem Raum? Dann schicke ich einen Saugroboter los." and not home.started
    can = lambda t: facts._handle(_ctx(t, home))[0]  # noqa: E731
    assert can("Kann Krümel Knecht auch wischen?") == "Krümel Knecht kann auch wischen." and can("Kann Berta wischen?") == "Berta kann nicht wischen."
    assert can("Können Kinder wischen?") is None


def test_no_robot_no_claim():
    from app.brain.reply_guard import claim
    assert claim("Ich habe den Roboter bereits angewiesen, diesen Bereich gründlich zu reinigen.") == "saugroboter" and claim("Der Roboter ist ein Geschenk.") is None


@pytest.mark.parametrize("text,word", [
    ("Alles aus bitte", "keine Lichter"), ("Warum kannst du das Licht nicht anmachen?", "keine Lichter"), ("Der Saugroboter piept", "Saugroboter"), ("Kann der Saugroboter auch wischen?", "Saugroboter"),
    ("Wie viel haben wir heute an Strom gespart?", "Solaranlage"), ("Wie viel kostet uns der Strom im Monat?", "Stromzähler"), ("Habe ich alle Aufgaben erledigt?", "Aufgaben")])
def test_colloquial_without_modules(home, text, word):
    home.cfg = {k: {"enabled": False} for k in ("pv", "energy", "chores")}
    home.states = [S("sun.sun", "x")]
    assert word in (missing.answer(text) or ""), missing.answer(text)


def test_templates_do_not_grab_other_topics(home):
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    p = P()
    assert not p.can_handle("Wie viel haben wir heute an Strom gespart?") and p.can_handle("Was steht heute an?") and p.can_handle("Was steht morgen an Terminen an?")
    core = home.core
    assert core._two_topics("Wie wird das Wetter beim Spiel von St. Pauli?") and not core._two_topics("Wie wird das Wetter morgen?")
    assert core._PERSONAL.search("Es wird langsam dunkel draußen") and not core._PERSONAL.search("Wann wird es dunkel?")
    home.cfg = FULL
    assert core._try_pv_query("Lohnt sich eine Solaranlage für uns?") is None


def test_savings_and_bill(home, monkeypatch):
    from app.brain import compact_prompt as C
    from app.modules.pv import today
    home.cfg = {**FULL, "energy": {"enabled": True, "tariffs": {"grid_price_ct": 40}}}
    monkeypatch.setattr(today, "today_energy", lambda c: {"pv_kwh": 10.0, "export_kwh": 4.0})
    say = lambda t: power._handle(_ctx(t, home))[0]  # noqa: E731
    assert say("Wie viel haben wir heute an Strom gespart?") == "Heute habt ihr etwa 6,0 Kilowattstunden eigenen Sonnenstrom genutzt, das sind rund 2,40 Euro."
    monkeypatch.setattr(C, "_power_history", lambda t: ["Strom vom 1.12. bis 24.12.: Summe: Verbrauch 402,6 kWh, PV 35,5 kWh, Netzbezug 380 kWh, Einspeisung 1 kWh. Daten gibt es nur für 11 von 24 Tagen, sag das dazu."])
    assert say("Wie viel kostet uns der Strom im Monat?") == "Diesen Monat bisher 380 Kilowattstunden aus dem Netz, das sind rund 152 Euro ohne Grundgebühr. Daten habe ich nur für 11 von 24 Tagen."
    home.cfg = {"energy": {"enabled": True, "sensors": [{"role": "grid", "entity_id": "sensor.g"}]}}
    monkeypatch.setattr(C, "_power_history", lambda t: ["Strom vom 1.12. bis 24.12.: Summe: Verbrauch 200,0 kWh."])
    assert "200 Kilowattstunden aus dem Netz. Einen Strompreis habe ich nicht" in say("Was kostet uns der Strom im Monat?")


def test_what_is_set_up(home):
    check = import_module("app.skills.158_home_check")
    ask = lambda t: check._handle(_ctx(t, home))[0]  # noqa: E731
    home.states = [S("sun.sun", "x")]
    home.cfg = {"radio": {"enabled": False}}
    assert "noch keine Geräte" in ask("Welche Geräte kennst du?") and "Heizung ist bei mir nicht" in ask("Ist die Heizung an?")
    home.cfg = {"vehicles": {"items": [ZOE]}, "waste": {"enabled": True, "bins": [{"label": "x"}]}, "radio": {"enabled": False}}
    home.states = [S("vacuum.b", "docked", friendly_name="Berta"), S("climate.bad", "heat", friendly_name="Bad", hvac_action="heating")]
    assert ask("Welche Geräte kennst du?") == "Eingerichtet sind bei mir: Berta, das Auto Zoe und der Abfuhrkalender." and ask("Ist die Heizung an?") == "Ja, sie läuft: Bad."


def test_old_ev_section_still_counts():
    old = {"ev": {"enabled": True, "vehicles": [{"id": "e", "label": "Leaf", "battery_entity": "sensor.x"}]}, "vehicles": {"enabled": True, "items": []}}
    assert equipment.vehicles(old) and equipment.electric_cars(old) and equipment.car_names(old) == ["Leaf"]
    assert not equipment.vehicles({**old, "vehicles": {"enabled": False}}) and not equipment.vehicles({"ev": {"vehicles": [{"label": "Fahrzeug 1", "battery_entity": ""}]}})


@pytest.mark.parametrize("text,go", [
    ("Mäh den Rasen", True), ("Rudi soll mähen", True), ("Schick Rudi los", True), ("Starte den Mähroboter", True), ("Der Rasen muss gemäht werden", True), ("Kannst du den Rasen mähen?", True),
    ("Fahr das Auto vor", False), ("Der Boden ist voller Krümel", False), ("Saug die Küche", False), ("Ich muss den Rasen noch mähen", False), ("Der Nachbar mäht den Rasen", False),
    ("Ist der Rasen gemäht?", False), ("Muss der Rasen gemäht werden?", False), ("Der Rasenmäher ist kaputt, starte ihn nicht", False), ("Mäh nicht", False), ("Putz die Zähne", False),
    ("Alles aus bitte", False), ("Lass uns essen", False), ("Schick mir das Rezept", False), ("Starte das Radio", False), ("Wer hat den Rasen gemäht?", False)])
def test_mower_only_starts_on_a_clear_order(home, text, go):
    """25.12.2026: Ohne Saugroboter im Haus startete „Fahr das Auto vor“ den Mähroboter."""
    home.states = [S("lawn_mower.rudi", "docked", friendly_name="Rudi")]
    out = home.core._try_robot_command(text, "Alex")
    assert (home.started == ["lawn_mower.rudi"]) is go, (out, home.started)


def test_mower_time_and_stop(home):
    home.states = [S("lawn_mower.rudi", "mowing", friendly_name="Rudi")]
    assert "nur sofort" in home.core._try_robot_command("Mäh den Rasen morgen um 10", "Alex") and not home.started
    assert "nach Hause" in home.core._try_robot_command("Rudi nach Hause", "Alex") and "pausiert" in home.core._try_robot_command("Mähroboter pausieren", "Alex")


def test_why_no_light(home):
    light = import_module("app.skills.039_which_light")
    home.states = [S("light.flur", "off", friendly_name="Flur")]
    assert light._handle(_ctx("Warum kannst du das Licht nicht anmachen?", home))[0].startswith("Doch, das kann ich")


def test_unreachable_robots_are_not_sent(home):
    home.states = [S("lawn_mower.rudi", "unavailable", friendly_name="Rudi")]
    assert "nicht erreichbar" in home.core._try_robot_command("Mäh den Rasen", "Alex") and not home.started
    home.states = [S("vacuum.berta", "unavailable", friendly_name="Berta")]
    assert "nicht erreichbar" in home.core._try_robot_command("Schick Berta los", "Alex") and not home.started
    home.cfg = {"robots": {"vacuum_configs": {"vacuum.berta": {"rooms": [{"id": 1, "name": "Küche"}]}}}}
    assert "nicht erreichbar" in home.core._try_robot_command("Saug die Küche", "Alex") and not home.started


def test_petrol_station_is_not_a_door(home):
    check, sensors = import_module("app.skills.158_home_check"), import_module("app.skills.162_house_sensors")
    home.states = [S("binary_sensor.tanke_hauptstr_status", "on", device_class="door", friendly_name="Tanke Hauptstr. Status"), S("vacuum.berta", "docked", friendly_name="Berta")]
    assert check._handle(_ctx("Ist zu Hause alles in Ordnung?", home))[0] == "Soweit ich das sehe, ja: Berta meldet keine Störung."
    assert "keinen Sensor" in sensors.doors("Sind die Türen zu?", home.states)
