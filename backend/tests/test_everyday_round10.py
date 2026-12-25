"""Zehnte Runde (25.12.2026): Befehle mit Zeit, Urlaub im Kalender, genaue Autofragen, Müllarten, Mäher, Kameras."""
from __future__ import annotations

import json
from datetime import date
from importlib import import_module
from types import SimpleNamespace

import pytest

from app.services import date_de
from tests.test_households import S, _ctx, home  # noqa: F401 — gemeinsames Testhaus

later = import_module("app.skills.029_later_and_regular")
setup = import_module("app.skills.007_setup_help")
car = import_module("app.skills.069_car_questions")
status = import_module("app.skills.160_home_status")
doors = import_module("app.skills.161_door_and_cameras")
rooms = import_module("app.skills.162_house_sensors")
robot = import_module("app.skills.140_robot")
facts = import_module("app.skills.137_robot_facts")
missing = import_module("app.skills.008_not_set_up")
chores = import_module("app.skills.155_chores")

TODAY = date(2026, 12, 25)


@pytest.mark.parametrize("text,first,last", [
    ("Trag den Urlaub vom 1. bis 14. Juli ein", date(2027, 7, 1), date(2027, 7, 14)),
    ("vom 28. Dezember bis 3. Januar", date(2026, 12, 28), date(2027, 1, 3)),
    ("vom 28.12. bis zum 3.1.", date(2026, 12, 28), date(2027, 1, 3)),
    ("am 3. Mai", date(2027, 5, 3), date(2027, 5, 3)), ("am 25. Dezember", TODAY, TODAY), ("am 3.5.2028", date(2028, 5, 3), date(2028, 5, 3)),
    ("am 29. Februar", date(2028, 2, 29), date(2028, 2, 29)),
])
def test_dates_lie_ahead(text, first, last):
    assert date_de.find(text, TODAY)[:2] == (first, last)


def test_no_date():
    for text in ("morgen um 10", "am 1. Advent", "Platz 3. Liga", "um 14.30 Uhr"):
        assert date_de.find(text, TODAY) is None, text


def test_holiday_becomes_one_all_day_entry(home, monkeypatch):
    from app.modules.calendar.service import CalendarWriteService as C
    made = []
    monkeypatch.setattr(C, "resolve_entity", lambda self, p: "calendar.x")
    monkeypatch.setattr(C, "create_all_day", lambda self, *a: made.append(a) or True)
    monkeypatch.setattr(C, "create_event", lambda self, *a, **k: made.append(a) or True)
    out = home.core._try_calendar_command("Trag den Urlaub vom 1. bis 14. Juli ein", "Alex")
    assert "Urlaub" in out and "1.7. bis 14.7." in out and len(made) == 1 and made[0][1] == "Urlaub" and (made[0][3] - made[0][2]).days == 13
    assert made[0][2] >= date.today()
    out = home.core._try_calendar_command("Trag für den 3. Mai um 15 Uhr Friseur ein", "Alex")
    assert "Friseur" in out and "15:00" in out and made[1][2].month == 5


@pytest.fixture
def plan(home):
    home.cfg = {"radio": {"enabled": True, "favorites": [{"name": "Radio Test", "url": "http://x"}]}, "robots": {}}
    home.states = [S("vacuum.a", "docked", friendly_name="Willi"), S("lawn_mower.b", "docked", friendly_name="Rudi")]

    def jobs():
        from app.database.db import get_connection
        with get_connection() as c:
            return [json.loads(r[0][6:]) for r in c.execute("SELECT light_command FROM reminders WHERE light_command LIKE 'radio:%'")]
    home.jobs = jobs
    return home


def test_radio_later(plan):
    ask = lambda t: later._handle(_ctx(t, plan))[0]  # noqa: E731
    assert ask("Stell das Radio in einer halben Stunde aus").endswith("aus.") and plan.jobs()[0]["do"] == "stop"
    assert "Radio Test" in ask("Mach morgen um 7 Uhr das Radio an") and plan.jobs()[1]["do"] == "play"
    for now in ("Radio aus", "Mach das Radio an", "Spiel Radio Test", "Wann geht das Radio aus?", "Erinnere mich um 8 an das Radio"):
        assert ask(now) is None, now
    assert later.run_radio("radio:" + json.dumps({"do": "play", "station": {"name": "T", "url": "http://x"}, "player": None})) == "Radio an"


def test_repeating_orders_start_nothing(plan):
    ask = lambda t: later._handle(_ctx(t, plan))[0]  # noqa: E731
    for t in ("Saug jeden Montag das Wohnzimmer", "Mäh jeden Samstag den Rasen", "Der Saugroboter soll täglich saugen"):
        assert "App des Roboters" in ask(t), t
    assert "nicht regelmäßig" in ask("Mach jeden Abend um 8 das Licht an")          # keine Lampen im Testhaus: auf keinen Fall sofort schalten
    for t in ("Saug das Wohnzimmer", "Erinnere mich jeden Montag ans Saugen", "Wer saugt jeden Montag?", "Ich sauge jeden Montag"):
        assert ask(t) is None, t
    assert plan.started == []


def test_light_in_ten_minutes(home):
    assert "aus" in home.core._try_light_schedule_command("Schalte das Licht in 10 Minuten aus", "Alex")
    assert home.core._try_light_schedule_command("Schalte das Licht in der Küche aus", "Alex") is None


def test_stop_cleaning_and_mower(plan):
    quit_ = lambda t: robot._handle(_ctx(t, plan))[0]  # noqa: E731
    assert quit_("Hör auf zu saugen") == "Gerade ist kein Saugroboter unterwegs." and not plan.started
    plan.states = [S("vacuum.a", "cleaning", friendly_name="Willi"), S("lawn_mower.b", "mowing", friendly_name="Rudi")]
    assert "Willi" in quit_("Hör auf zu saugen") and plan.started == ["vacuum.a"]
    assert "Rudi" in quit_("Hör auf mit dem Mähen") and plan.started[-1] == "lawn_mower.b"
    assert "nach Hause" in quit_("Mäher zurück in die Station")
    assert facts._handle(_ctx("Warum mäht der Mäher nicht?", plan))[0].startswith("Rudi")
    assert "Rudi" in facts._handle(_ctx("Wann hat der Mäher zuletzt gemäht?", plan))[0]
    assert "Willi" in facts._handle(_ctx("Ist der Staubbehälter voll?", plan))[0]


def test_mower_question_is_no_place(home):
    assert home.core._try_template_search("Kann der Mäher bei Regen raus?") == (None, None)


def _cars(monkeypatch, home, items):
    home.cfg = {"vehicles": {"enabled": True, "items": [{k: v for k, v in i.items() if not k.startswith("_")} for i in items]}, "energy": {"tariffs": {"grid_price_ct": 30}}}


ZOE = {"id": "z", "label": "Zoe", "enabled": True, "battery_entity": "sensor.zb", "range_entity": "sensor.zr", "charging_entity": "binary_sensor.zc", "ev_profile_enabled": True, "battery_capacity_kwh": 40}
GOLF = {"id": "g", "label": "Golf", "enabled": True, "fuel_level_entity": "sensor.gt", "range_entity": "sensor.gr", "location_entity": "device_tracker.g"}
STATES = [S("sensor.zb", "41"), S("sensor.zr", "160", unit_of_measurement="km"), S("binary_sensor.zc", "on"), S("sensor.gt", "35"), S("sensor.gr", "310", unit_of_measurement="km"), S("device_tracker.g", "not_home")]


def test_car_questions(home, monkeypatch):
    _cars(monkeypatch, home, [ZOE, GOLF])
    home.states = STATES
    ask = lambda t: car.answer(t, home.core)  # noqa: E731
    assert ask("Welches Auto hat mehr Reichweite?").startswith("Der Golf kommt am weitesten")
    where = ask("Ist das Auto zu Hause?")
    assert "Golf ist nicht zu Hause" in where and "Die Zoe" in where.replace("Wo die Zoe", "Die Zoe")
    assert ask("Ist das Auto angeschlossen?").startswith("Ja, die Zoe lädt") and "Golf" not in ask("Ist das Auto angeschlossen?")
    assert "meldet das Auto nicht" in ask("Wann ist das Auto voll geladen?")
    assert "40 Kilowattstunden" in ask("Was kostet eine volle Ladung?") and "12,00 Euro" in ask("Was kostet eine volle Ladung?")
    assert ask("Wie voll ist die Batterie?") == "Die Zoe steht bei 41 Prozent."
    for other in ("Wie voll ist das Auto?", "Lade das Auto", "Wann muss das Auto zum TÜV?", "Sag Bescheid, wenn das Auto voll ist", "Was kostet ein Auto?"):
        assert ask(other) is None, other


def test_car_questions_without_car(home):
    home.cfg = {}
    assert "nicht eingerichtet" in car.answer("Was kostet eine volle Ladung?", home.core) and "nicht eingerichtet" in car.answer("Wie voll ist die Batterie?", home.core)
    assert car.answer("Ist das Auto zu Hause?", home.core) is None


def test_waste_kinds(temp_db, monkeypatch):
    from datetime import timedelta
    from app.modules.waste.service import WasteService as W
    from app.services import situation_service as T
    from app.services.integration_config_service import IntegrationConfigService as I
    today = T.now_local().date()
    monkeypatch.setattr(I, "get_config", lambda self, *a, **k: {"waste": {"enabled": True, "bins": [{}]}})
    monkeypatch.setattr(W, "get_display_data", lambda self, c: {"bins": [{"label": "Restmüll", "date": (today + timedelta(days=1)).isoformat()}, {"label": "Biotonne", "date": (today + timedelta(days=20)).isoformat()}]})
    ask = status.waste_answer
    assert ask("Wann ist Altglas dran?") == "Altglas steht nicht im Abfallkalender. Eingetragen sind: Restmüll, Biotonne."
    assert ask("Wann wird der Sperrmüll abgeholt?").startswith("Sperrmüll steht nicht") and ask("Wann wird der Weihnachtsbaum abgeholt?").startswith("Die Abholung")
    assert ask("In welche Tonne kommt der Pizzakarton?") is None
    assert "Biotonne" in ask("Wann ist die Biotonne dran?") and "Rest" not in ask("Wann ist die Biotonne dran?")
    assert "Biotonne" not in ask("Welche Mülltonnen kommen diese Woche raus?") and "Biotonne" not in ask("Was kommt nächste Woche für Müll?")


def test_cameras(home):
    home.cfg = {"cameras": {"selected_entities": ["camera.garten", "camera.haustur"]}}
    home.states = [S("camera.garten", "unavailable", friendly_name="Garten"), S("camera.haustur", "idle", friendly_name="Haustür")]
    ask = lambda t: doors._handle(_ctx(t, home))[0]  # noqa: E731
    assert ask("Wie viele Kameras haben wir?") == "Ich kenne 2 Kameras: Garten, Haustür."
    assert "Garten" in ask("Ist die Kamera im Garten online?") and "Übersicht" in ask("mach die Kamera wieder weg")
    assert "Bewegungsmelder" in ask("Wer ist auf der Terrasse?")


def test_humidity(home):
    home.states = [S("sensor.bad", "68", friendly_name="Bad", device_class="humidity"), S("sensor.flur", "45", friendly_name="Flur", device_class="humidity")]
    ask = lambda t: rooms._handle(_ctx(t, home))[0]  # noqa: E731
    assert ask("Wie hoch ist die Luftfeuchtigkeit?") == "Luftfeuchtigkeit: Bad 68 Prozent, Flur 45 Prozent." and ask("Soll ich lüften?").startswith("Ja")
    home.states = home.states[1:]
    assert ask("Soll ich lüften?").startswith("Wegen der Feuchtigkeit nicht nötig")
    home.states = [S("sun.sun", "x")]
    assert "nicht" in ask("Wie hoch ist die Luftfeuchtigkeit?") and ask("Soll ich lüften?") is None


@pytest.mark.parametrize("text,want", [("Wie richte ich eine Kamera ein?", "Kameras"), ("Wie verbinde ich meinen Saugroboter?", "Roboter"), ("Ich habe jetzt eine Solaranlage", "Energie"),
                                       ("Wie trage ich einen Termin ein?", None), ("Ich habe jetzt Hunger", None), ("Wie schalte ich die Lampe an?", None), ("Ich habe jetzt eine Frage zum Auto", None)])
def test_setup_help(text, want):
    out = setup.answer(text)
    assert want in out if want else out is None


def test_missing_modules(home):
    home.cfg, home.states = {}, [S("sun.sun", "x")]
    for text, word in (("Was kommt nächste Woche für Müll?", "Abfuhrkalender"), ("Wie lange saugt der noch?", "Saugroboter"), ("Hör auf zu saugen", "Saugroboter"), ("Ist das Licht im Keller an?", "Lichter"),
                       ("Warum mäht der Mäher nicht?", "Mähroboter"), ("Wann hat der Mäher zuletzt gemäht?", "Mähroboter"), ("Haben wir gerade genug Strom vom Dach?", "Solaranlage"), ("Wie viel CO2 haben wir gespart?", "Solaranlage")):
        assert word in (missing.answer(text) or ""), text


def test_football_side_questions(monkeypatch):
    from app.search.providers.football import FootballProvider as F
    monkeypatch.setattr(F, "_get_teams", lambda self: {"st. pauli": {"name": "FC St. Pauli"}, "hsv": {"name": "Hamburger SV"}})
    monkeypatch.setattr(F, "_resolve_season_year", lambda self: 2026)
    table = [{"teamName": f"Verein {i}", "shortName": f"V{i}", "points": 50 - 2 * i} for i in range(18)]
    table[10] = {"teamName": "FC St. Pauli", "shortName": "St. Pauli", "points": 30}
    monkeypatch.setattr(F, "_fetch_table", lambda self, league, year: table if league == "bl2" else [])
    f = F()
    assert not f.can_handle("Wer ist Trainer vom HSV?") and not f.can_handle("Wann ist Winterpause in der Schule?")
    assert f.search("Steigt St. Pauli ab?")["snippet"] == "Das steht noch nicht fest. St. Pauli ist mit 30 Punkten auf Platz 11 der 2. Bundesliga, 10 Punkte vor Platz 16." 
    assert "hinter Platz 3" in f.search("Steigt St. Pauli auf?")["snippet"]


def test_hollow_offers_are_dropped():
    from app.brain.reply_guard import _HOLLOW
    for t in ("Möchtest du, dass ich nach etwas anderem suche?", "Möchtest du, dass ich später noch einmal nachschaue?"):
        assert _HOLLOW.search(t), t
    for t in ("Möchtest du, dass ich ihn losschicke?", "Welches Modell habt ihr euch ausgesucht?"):
        assert not _HOLLOW.search(t), t


def test_housework_is_not_claimed():
    assert chores._HOUSEWORK.search("Ich habe den Geschirrspüler ausgeräumt") and not chores._HOUSEWORK.search("Ich habe das Bad gesehen")
    assert chores._TURN.search("Wer ist heute mit Kochen dran?") and chores._TURN.search("Wer ist mit dem Müll dran?")


def test_accident_on_the_floor_starts_no_robot(plan):
    ask = lambda t: facts._handle(_ctx(t, plan))[0]  # noqa: E731
    assert "verteilen" in ask("Der Hund hat in den Flur gemacht") and "verteilen" in ask("Die Katze hat im Bad gekotzt")
    plan.states = [S("vacuum.a", "cleaning", friendly_name="Willi")]
    assert "Achtung, Willi" in ask("Der Hund hat in den Flur gemacht") and not plan.started
    assert ask("Der Hund hat den ganzen Tag geschlafen") is None
    plan.states = [S("sun.sun", "x")]
    assert ask("Der Hund hat in den Flur gemacht") is None


def test_music_by_kind(plan, monkeypatch):
    from app.modules.radio import service
    radio = import_module("app.skills.035_radio")
    monkeypatch.setattr(service, "find_station", lambda n, strict=False: {"name": f"Sender {n}", "url": "http://x"})
    assert radio._handle(_ctx("Spiel Weihnachtsmusik", plan))[0] == "Dafür habe ich einen Sender: Sender weihnachten."
    assert "Lautsprecher" in radio._handle(_ctx("Spiel Jazzmusik im Keller", plan))[0]


def test_charging_stations_and_places(home):
    assert "kenne ich nicht" in car.answer("Wo ist die nächste Ladesäule?", home.core)
    from app.search.providers.weather import WeatherProvider
    assert WeatherProvider()._extract_location("Kann der Mäher bei Regen raus?") is None and WeatherProvider()._extract_location("Regnet es in Hamburg?") == "Hamburg"


def test_leave_the_mower_alone(plan):
    """„Lass den Mäher heute mal stehen“ startete ihn."""
    for t in ("Lass den Mäher heute mal stehen", "Lass Rudi drin", "Lass den Mäher in Ruhe", "Schick den Mäher in die Garage", "Lass den Mäher heute aus", "Der Mäher soll drinnen bleiben", "Starte den Mäher nicht", "Lass Willi heute stehen", "Der Roboter soll aufhören"):
        out = robot._handle(_ctx(t, plan))[0] or ""
        assert "fängt" not in out and "?" not in out, (t, out)
    assert plan.started == [] or all(x == "lawn_mower.b" for x in plan.started)
    plan.started.clear()
    assert robot._handle(_ctx("Lass den Mäher heute mal stehen", plan))[0].startswith("Okay, Rudi bleibt stehen") and plan.started == []
    for t in ("Mäh den Rasen", "Lass den Mäher losfahren", "Schick den Mäher raus", "Starte den Mäher", "Lass den Mäher mähen", "Schick Rudi los"):
        assert "fängt jetzt an zu mähen" in (robot._handle(_ctx(t, plan))[0] or ""), t


def test_morning_appointment_on_a_date(home, monkeypatch):
    from app.modules.calendar.service import CalendarWriteService as C
    monkeypatch.setattr(C, "resolve_entity", lambda self, p: "calendar.x")
    monkeypatch.setattr(C, "create_event", lambda self, *a, **k: True)
    for t, clock in (("Trag am 5. Januar um 8:30 Uhr Zahnarzt ein", "08:30"), ("Trag am 5. Januar um 3 Uhr Kaffee ein", "15:00"), ("Trag am 5. Januar um 20 Uhr Kino ein", "20:00")):
        assert clock in home.core._try_calendar_command(t, "Alex"), t


def test_light_for_a_while_and_radio_wake(plan, monkeypatch):
    monkeypatch.setattr(type(plan.core), "_try_light_command", lambda self, t, p=None: "Licht Flur an.")
    ask = lambda t: later._handle(_ctx(t, plan))[0]  # noqa: E731
    assert "wieder aus" in ask("Schalte das Licht im Flur für 10 Minuten ein")
    from app.database.db import get_connection
    with get_connection() as c:
        assert c.execute("SELECT light_command FROM reminders").fetchone()[0] == "Schalte das Licht im Flur aus"
    assert "Radio Test startet morgen um 07:00 Uhr" in ask("Weck mich morgen um 7 mit Radio") and ask("Weck mich morgen um 7") is None
    assert "App des Roboters" in ask("Kannst du den Staubsauger jeden Tag um 9 losschicken?")


def test_robot_battery_is_not_the_car(home):
    _cars(None, home, [ZOE])
    home.cfg["robots"] = {}
    home.states = STATES + [S("vacuum.a", "docked", friendly_name="Willi", battery_level=70)]
    assert home.core._try_vehicle_query("Ist der Akku vom Saugroboter voll?") is None
    assert "70 % Akku" in home.core._try_robot_query("Ist der Akku vom Saugroboter voll?")
    home.states = STATES + [S("lawn_mower.b", "docked", friendly_name="Rudi")]
    assert "nicht eingerichtet" in home.core._try_robot_query("Wo ist der Saugroboter gerade?")


def test_inside_temperature(home):
    home.states = [S("climate.w", "heat", friendly_name="Wohnzimmer", current_temperature=21.5), S("sensor.cpu", "55", friendly_name="CPU Raum", device_class="temperature")]
    ask = lambda t: rooms._handle(_ctx(t, home))[0]  # noqa: E731
    assert ask("Wie warm ist es drinnen?") == "Drinnen: Wohnzimmer 21,5 Grad."
    home.states = [S("sun.sun", "x")]
    assert "nicht" in ask("Wie warm ist es drinnen?") and ask("Wie warm ist es in Hamburg?") is None


def test_brighter_without_room(home, monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    which = import_module("app.skills.039_which_light")
    done = []
    lamp = lambda n, on: {"entity_id": f"light.{n.lower()}", "name": n, "state": "on" if on else "off", "is_group": False}  # noqa: E731
    lamps = [lamp("Flur", True), lamp("Bad", False), lamp("Büro", False)]
    monkeypatch.setattr(P, "get_lights", lambda self: lamps)
    monkeypatch.setattr(P, "execute_light_command", lambda self, t: done.append(t) or "Licht Flur etwas heller.")
    ask = lambda t: which._handle(_ctx(t, home))[0]  # noqa: E731
    assert ask("Mach das Licht heller") == "Licht Flur etwas heller." and done == ["Licht Flur heller an"]
    lamps[:] = [lamp(n, True) for n in ("Flur", "Bad", "Büro")]
    assert ask("Mach das Licht etwas dunkler").startswith("In welchem Raum? Gerade brennt es hier: Flur, Bad, Büro") and len(done) == 1
    ask("im Bad")
    assert done[-1] == "Licht im Bad dunkler an"
    assert ask("Mach das Licht im Flur heller") is None


def test_other_robot_named_after_room_question(home):
    home.cfg = {"robots": {"vacuum_configs": {"vacuum.a": {"rooms": [{"id": 1, "name": "Küche"}]}, "vacuum.b": {"rooms": [{"id": 2, "name": "Bad"}]}}}}
    home.states = [S("vacuum.a", "docked", friendly_name="Willi"), S("vacuum.b", "docked", friendly_name="Berta")]
    assert home.core._try_robot_command("Schick Willi los", "Alex") == "Welche Räume soll Willi reinigen?"
    assert home.core._try_robot_command("Berta soll das Bad machen", "Alex").startswith("Berta")
