"""Achte Runde Alltagssätze (24.12.2026), gefunden mit neuen Dialogen gegen beide Modelle."""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from importlib import import_module
from types import SimpleNamespace

import pytest

facts = import_module("app.skills.137_robot_facts")
light = import_module("app.skills.039_which_light")
remind = import_module("app.skills.110_reminder")
power = import_module("app.skills.063_power_advice")
shop = import_module("app.skills.145_shopping_list")
countdown = import_module("app.skills.056_countdown")
privacy = import_module("app.skills.013_privacy")


def _states():
    s = lambda e, v, **a: {"entity_id": e, "state": v, "attributes": a, "last_changed": ""}  # noqa: E731
    run = lambda h, area: {"timestamp": (datetime.now() - timedelta(hours=h)).timestamp(), "cleaning_time": "31 min", "cleaned_area": f"{area} m²"}  # noqa: E731
    return [s("vacuum.putz_blitz", "docked", friendly_name="Putz Blitz", battery_level=62), s("sensor.putz_blitz_state", "charging"),
            s("sensor.putz_blitz_cleaning_history", "x", a=run(50, 16), b=run(60, 9), c=run(1, 0)),
            s("sensor.putz_blitz_filter_left", "4", unit_of_measurement="%"), s("sensor.putz_blitz_main_brush_left", "52", unit_of_measurement="%"), s("sensor.putz_blitz_sensor_dirty_left", "0", unit_of_measurement="%"),
            s("vacuum.berta", "cleaning", friendly_name="Berta", battery_level=80), s("sensor.berta_state", "sweeping"),
            s("sensor.berta_total_cleaned_area", "34993"), s("sensor.berta_cleaned_area", "12")]


@pytest.fixture
def core(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.services.homeassistant_service import HomeAssistantService as H
    from app.services.integration_config_service import IntegrationConfigService as I
    monkeypatch.setattr(H, "get_states", lambda self, *a, **k: _states())
    real = I.get_config
    monkeypatch.setattr(I, "get_config", lambda self, *a, **k: {**real(self), "robots": {"vacuum_configs": {
        "vacuum.putz_blitz": {"rooms": [{"id": 1, "name": "Küche"}, {"id": 2, "name": "Flur"}]}, "vacuum.berta": {"rooms": [{"id": 3, "name": "Bad"}]}}}})
    return RobotCore()


def _ctx(text, core=None):
    return SimpleNamespace(message=text, captured=text, person_name="Alex", core=core, client_id=None)


def test_robot_facts(core):
    ask = lambda t: facts._handle(_ctx(t, core))[0]  # noqa: E731
    out = ask("Wann war Putz Blitz zuletzt unterwegs?")
    assert out.startswith("Putz Blitz ist zuletzt ") and "16 m² in 31 Minuten" in out         # 0-m²-Lauf zählt nicht
    assert "Putz Blitz" in ask("Wann wurde zuletzt gesaugt?")
    assert ask("Welcher Roboter ist für die Küche zuständig?") == "Für die Küche ist Putz Blitz zuständig."
    assert ask("Sind alle Saugroboter in der Station?").startswith("Nein. Berta") and ask("Ist Putz Blitz in der Station?").startswith("Ja")
    assert ask("Muss bei den Robotern was gewartet werden?") == "Zu warten ist bei Putz Blitz: Filter (noch 4 %), Sensoren (fällig). Sag mir einfach, wenn du etwas davon erledigt hast."
    for other in ("Wann muss ich den Filter wechseln?", "Wer macht heute die Küche?", "Wann ist Oma zuletzt gefahren?", "Sind alle zu Hause?", "Wer saugt gerade?"):
        assert ask(other) is None, other


def test_area_is_this_run_not_lifetime(core):
    from app.services import robot_status
    from app.services.robot_service import RobotService
    svc = RobotService()
    berta = next(r for r in svc.list_robots_with_config({}) if r["name"] == "Berta")
    assert robot_status.line(svc, berta).endswith("bisher 12 m² gereinigt")


@pytest.mark.parametrize("text,yes", [
    ("Es ist so dunkel hier", True), ("Bei uns im Flur ist es dunkel", True), ("Hier ist es dunkel", True), ("puh, es ist ganz schön dunkel", False), ("Ich sehe nichts", True),
    ("Im Flur ist es zu dunkel", True), ("Draußen ist es dunkel", False), ("Wann wird es dunkel?", False), ("Es ist dunkel im Wald", True),
])
def test_dark(text, yes):
    assert bool(light._DARK.match(text)) is yes


def test_dark_asks_for_the_room(temp_db, monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    done = []
    monkeypatch.setattr(P, "get_lights", lambda self: [{"entity_id": "light.flur", "name": "Flur", "state": "off", "is_group": False}])
    monkeypatch.setattr(P, "execute_light_command", lambda self, q: done.append(q) or "ok")
    assert light._handle(_ctx("Es ist so dunkel hier"))[0] == "In welchem Raum soll ich das Licht einschalten?" and not done
    light._handle(_ctx("im Flur"))
    light._handle(_ctx("Im Flur ist es so dunkel"))
    assert done == ["Licht im Flur an", "Licht Flur an"]


def test_model_may_not_choose_all_lights(temp_db, monkeypatch):
    from app.brain.tools import ToolContext
    from app.modules.lights import service, tools
    monkeypatch.setattr(service.LightService, "list_lights", lambda self, c: [{"entity_id": "light.a", "name": "A"}])
    monkeypatch.setattr(service.LightService, "control_light", lambda self, p: {"success": True})
    call = lambda text, act="an": tools._switch({"aktion": act, "lichter": ["alle"]}, ToolContext(user_message=text))  # noqa: E731
    assert call("Ich kann kaum etwas erkennen").startswith("FEHLER") and call("Mach alle Lichter an").startswith("OK") and call("Gute Nacht", "aus").startswith("OK")


@pytest.mark.parametrize("text,out", [
    ("In einer halben Stunde muss ich los, sag mir Bescheid", "Erinnere mich in einer halben Stunde an Losgehen"),
    ("Um 17 Uhr muss ich die Kinder abholen, gib mir bitte Bescheid", "Erinnere mich um 17 Uhr an Die Kinder abholen"),
    ("Sag mir um acht Bescheid, dann muss ich los", "Erinnere mich um acht an Losgehen"),
    ("Sag mir Bescheid, wenn der Trockner fertig ist", None), ("Ich muss los", None), ("Sag mir Bescheid", None),
])
def test_tell_me(text, out):
    assert remind.tell_me(text) == out


def test_tell_me_really_saves(core):
    from app.database.db import get_connection
    assert remind._handle(_ctx("In einer halben Stunde muss ich los, sag mir Bescheid", core))[0] == "Ich erinnere dich in 30 Minuten an: Losgehen."
    with get_connection() as conn:
        assert conn.execute("SELECT text FROM reminders").fetchone()["text"] == "Losgehen"


def test_house_battery_and_washing_machine():
    assert power._BATTERY.search("Reicht der Speicher über die Nacht?") and not power._BATTERY.search("Reicht der Speicher vom Handy?")
    v = lambda b: {"battery": {"value": str(b)}, "house_consumption": {"value": "504"}}  # noqa: E731
    assert power.overnight(v(5)).startswith("Nicht mehr lange, der Hausakku ist nur noch zu 5 Prozent voll, das Haus braucht im Moment 500 Watt")
    assert "80 Prozent" in power.overnight(v(80)) and power.overnight({}) is None
    assert power.wants("Kann ich jetzt die Waschmaschine anmachen?") == "geraet" and power.wants("Kannst du die Waschmaschine anmachen?") is None


def test_have_it_already(monkeypatch):
    from app.services import sync_service
    items = [{"id": 1, "text": "Eier", "checked": 0}, {"id": 2, "text": "Milch", "checked": 1}]
    monkeypatch.setattr(sync_service, "list_items", lambda: items)
    assert shop._have("Eier hab ich schon") == ["Eier"] and shop._have("Die Eier haben wir noch") == ["Eier"]
    assert not shop._have("Milch hab ich schon") and not shop._have("Hunger hab ich schon") and not shop._have("Eier hab ich keine")


def test_recipe_time_is_no_countdown(temp_db):
    from app.database.db import get_connection
    with get_connection() as conn:
        conn.execute("INSERT INTO conversation_messages(role, person_name, message, created_at) VALUES ('assistant','Alex','Zu Weihnachten passt Pilzbraten.','2026-12-24')")
    assert countdown._handle(_ctx("wie lange dauert das?"))[0] is None
    assert countdown._handle(_ctx("wie lange ist das noch hin?"))[0]


def test_day_after_tomorrow(temp_db, monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    day = date.today() + timedelta(days=2)
    days = [{"label": "heute", "weekday": "x", "events": [{"title": "Falsch", "time": ""}]},
            {"label": "y", "weekday": P._WEEKDAYS[day.weekday()].capitalize(), "events": [{"title": "Kino", "time": "20:00"}]}]
    monkeypatch.setattr(P, "get_display_data", lambda self, **k: {"days": days, "date": ""})
    assert P().search("Was steht übermorgen an?")["snippet"] == "Übermorgen: 20:00 Kino."
    days.pop()
    assert P().search("Was steht übermorgen an?")["snippet"] == "Übermorgen sind keine Termine eingetragen."


def test_trip_to_a_football_town(temp_db, monkeypatch):
    from app.search.providers.football import FootballProvider as F
    monkeypatch.setattr(F, "detect_team_in_query", lambda self, q: {"teamName": "Union Berlin"})
    f = F()
    assert not f.can_handle("Wie lange fährt man nach Berlin?") and not f.can_handle("Wie weit ist es bis Berlin?") and f.can_handle("Wie steht Berlin?")


def test_spill_offers_a_robot():
    from app.services.robot_speech import intent
    assert intent("Es hat jemand gekleckert im Esszimmer", ["Esszimmer"]) == "offer"


def test_timer_by_name(core):
    from app.api.routers import timer
    from app.integrations.robot_core import RobotCore
    assert RobotCore._TIMER_REMAINING_PATTERN.search("wie lange dauern die nudeln noch?")
    core._try_timer_command("Timer Nudeln 9 Minuten")
    assert "Nudeln" in core._try_timer_command("wie lange dauern die Nudeln noch?")
    assert core._try_timer_command("wie lange brauchen Kartoffeln?") is None
    core._try_timer_command("Stopp den Timer")


def test_invented_weather_is_dropped():
    from app.brain.reply_guard import NO_WEATHER, Gate, invented_degrees
    data = "Wetter: jetzt 7 °C (gefühlt 5), morgen 7 bis 10 °C"
    assert invented_degrees("In Oslo ist es kalt bei minus 6 Grad.", data) and not invented_degrees("Morgen wird es bis 10 Grad warm.", data)
    assert not invented_degrees("Morgen wird es zwischen 7 und 10 Grad warm.", data) and not invented_degrees("Back sie bei 180 Grad.", data)
    g = Gate(facts=lambda: data)
    assert g.push("Gern. In Oslo ist es kalt bei minus 6 Grad. ") + g.finish() == "Gern. "
    g = Gate(facts=lambda: data)
    assert (g.push("Dort ist es kalt bei minus 6 Grad.") + g.finish()) == NO_WEATHER


def test_privacy_says_what_is_configured(temp_db):
    from app.brain import home_llm, shared_llm
    ask = lambda t: privacy._handle(_ctx(t))[0]  # noqa: E731
    assert "Anbieter im Internet" in ask("Wo gehen meine Daten hin?")
    shared_llm.save("zuerst")
    assert "Sync-Server" in ask("Wo gehen meine Daten hin?")
    home_llm.save(True, "http://127.0.0.1:1", "m")
    assert "eigenen Rechner" in ask("Was passiert mit meinen Daten?")
    assert "Erika" in ask("Hörst du immer mit?") and ask("Hörst du mich?") is None and ask("Wo sind meine Schlüssel?") is None


def test_dry_hours(temp_db, monkeypatch):
    dry = import_module("app.skills.062_dry_hours")
    h = lambda *mm: [(datetime(2027, 1, 1, 8 + i), 5.0 + i, 80 if m else 10, m) for i, m in enumerate(mm)]  # noqa: E731
    assert dry.answer(h(1, 0, 0, 0, 1), "morgen") == "Am besten morgen zwischen 9 und 12 Uhr, da soll es trocken bleiben, bei bis zu 8 Grad."
    assert dry.answer(h(0, 0, 0), "heute").startswith("Es bleibt heute trocken") and dry.answer(h(2, 0.5, 1), "heute").endswith("gegen 9 Uhr, bei etwa 6 Grad.")
    assert dry.answer([], "heute") is None
    monkeypatch.setattr(dry, "fetch", lambda *a: h(1, 0, 0))
    monkeypatch.setattr(dry, "_previous", lambda p: "Kann man morgen spazieren gehen?")
    assert "morgen zwischen 9 und 11 Uhr" in dry._handle(_ctx("und wann am besten?"))[0]
    monkeypatch.setattr(dry, "_previous", lambda p: "Ich will Brot backen")
    assert dry._handle(_ctx("und wann am besten?"))[0] is None
    assert dry._handle(_ctx("Wann hört der Regen auf?"))[0] and dry._handle(_ctx("Wann hört der Kurs auf?"))[0] is None


def test_ideas_hint():
    from app.brain.compact_prompt import _IDEAS
    assert _IDEAS.search("Was koche ich an Weihnachten?") and _IDEAS.search("Was kann ich morgen mit den Kindern machen?") and not _IDEAS.search("Was macht ihr?")


def test_night_frost_and_end_of_rain(monkeypatch):
    dry = import_module("app.skills.062_dry_hours")
    h = lambda temps, mm: [(datetime(2027, 1, 1, 22) + timedelta(hours=i), t, 0, m) for i, (t, m) in enumerate(zip(temps, mm))]  # noqa: E731
    assert dry.rain_end(h([5] * 5, [1, 1, 1, 0, 0])) == "Der Regen lässt voraussichtlich morgen gegen 1 Uhr nach."
    assert dry.rain_end(h([5] * 3, [0, 0, 1])).startswith("Laut Vorhersage regnet es gerade nicht") and "wohl nicht" in dry.rain_end(h([5] * 3, [1, 1, 1]))
    assert dry.night(h([3, -2, 1], [0] * 3), True) == "Ja, damit musst du rechnen. In der Nacht geht es bis auf minus 2 Grad herunter, am kältesten gegen 23 Uhr."
    assert dry.night(h([7, 6], [0] * 2), True).startswith("Nein") and dry.night(h([7, 6], [0] * 2), False).startswith("In der Nacht")
    seen = []
    monkeypatch.setattr(dry, "fetch", lambda *a: seen.append(a) or [])
    for t in ("Wie kalt wird es heute Nacht?", "Muss ich morgen kratzen?", "Wann hört der Regen auf?"):
        dry._handle(_ctx(t))
    assert len(seen) == 3
    dry._handle(_ctx("Muss ich mir Sorgen machen?"))
    assert len(seen) == 3


def test_smoke_alarm_and_pharmacy():
    e = import_module("app.skills.001_emergency")
    assert e.answer("Der Rauchmelder piept") == e.SMOKE == e.answer("Warum piept der Rauchmelder?") and e.answer("Wir müssen einen Rauchmelder kaufen, der piept") is None
    assert e.answer("Welche Apotheke hat heute Notdienst?") == e.PHARMACY and e.answer("Wo ist die Apotheke?") is None


def test_small_ones(core, monkeypatch):
    from app.database.db import get_connection
    core._try_reminder_command("Erinnere uns morgen um 7 Uhr an die Gelbe Tonne", "Alex")
    with get_connection() as conn:
        assert "Gelbe Tonne" in conn.execute("SELECT text FROM reminders").fetchone()["text"]
    assert facts._handle(_ctx("Wie groß ist die Fläche, die Putz Blitz gereinigt hat?", core))[0].endswith("16 m² in 31 Minuten geschafft.")
    voice = import_module("app.skills.036_voice_volume")
    assert voice._handle(_ctx("Kannst du flüstern?"))[0] and voice._handle(_ctx("Wer flüstert da?"))[0] is None
    assert power._PRICE.search("Was kostet gerade der Strom?") and not power._PRICE.search("Was kostet der Strom für das Auto, wenn ich lade?")
    assert import_module("app.skills.062_dry_hours")._DRY.search("Kann ich morgen Wäsche draußen aufhängen?")


def test_who_can_mop(core, monkeypatch):
    from app.services.integration_config_service import IntegrationConfigService as I
    monkeypatch.setattr(I, "get_config", lambda self, *a, **k: {"robots": {"vacuum_configs": {
        "vacuum.putz_blitz": {"rooms": [{"id": 1, "name": "Küche"}], "modes": [{"key": "sweeping"}, {"key": "mopping"}]}, "vacuum.berta": {"modes": [{"key": "sweeping"}]}}}})
    assert facts._handle(_ctx("Welcher Roboter kann wischen?", core))[0] == "Putz Blitz kann wischen."


def _said(text):
    from app.database.db import get_connection
    from datetime import timezone
    with get_connection() as conn:
        conn.execute("INSERT INTO conversation_messages(role, person_name, message, created_at) VALUES ('assistant','Alex',?,?)", (text, datetime.now(timezone.utc).isoformat()))


def test_question_never_switches_lights(temp_db, monkeypatch):
    from app.brain.tools import ToolContext
    from app.modules.lights import service, tools
    done = []
    monkeypatch.setattr(service.LightService, "list_lights", lambda self, c: [{"entity_id": "light.a", "name": "A"}])
    monkeypatch.setattr(service.LightService, "control_light", lambda self, p: done.append(p) or {"success": True})
    call = lambda text: tools._switch({"aktion": "aus", "lichter": ["A"]}, ToolContext(user_message=text))  # noqa: E731
    assert call("Ist irgendwo noch Licht an?").startswith("FEHLER") and call("Welche Lampen brennen noch?").startswith("FEHLER") and not done
    assert call("Kannst du A ausmachen?").startswith("OK") and call("Machst du A aus?").startswith("OK")
    home = import_module("app.skills.160_home_status")
    assert home._LIGHTS_ON_ASK.search("Ist irgendwo noch Licht an?") and home._LIGHTS_ON_ASK.search("Brennt noch irgendwo Licht?")
    assert not home._LIGHTS_ON_ASK.search("Ist das Licht im Flur an?")


def test_those_lights_off(temp_db, monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    off = []
    monkeypatch.setattr(P, "get_lights", lambda self: [{"entity_id": "light.f", "name": "Flur", "state": "on", "is_group": True}, {"entity_id": "light.k", "name": "Bad", "state": "off", "is_group": True}])
    monkeypatch.setattr(P, "call_service", lambda self, d, s, data: off.append(data["entity_id"]))
    assert light._handle(_ctx("dann mach das aus"))[0] is None and not off
    _said("Eingeschaltet ist Flur.")
    assert light._handle(_ctx("dann mach das aus"))[0] == "Licht Flur aus." and off == ["light.f"]


def test_bare_time_left_and_arrival(core, monkeypatch):
    t = import_module("app.skills.130_timer")
    core._try_timer_command("Timer Nudeln 9 Minuten")
    assert t._handle(_ctx("wie lange läuft der noch?", core))[0] is None
    _said("Timer für Nudeln auf 9 Minuten gestellt.")
    assert "noch" in t._handle(_ctx("wie lange läuft der noch?", core))[0]
    core._try_timer_command("Stopp den Timer")
    from app.search.providers.football import FootballProvider as F
    monkeypatch.setattr(F, "detect_team_in_query", lambda self, q: {"teamName": "Holstein Kiel"})
    assert not F().can_handle("ich bin gerade in Kiel angekommen")
    assert "Putz Blitz" in facts._handle(_ctx("Hat heute schon jemand gesaugt?", core))[0]
    follow = import_module("app.skills.034_light_followup")
    assert follow._SAID.match("Licht Flur etwas dunkler.")["n"] == "Flur"
