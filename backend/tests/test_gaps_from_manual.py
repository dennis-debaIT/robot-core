"""Lücken aus der Anleitung und Fehler aus dem Protokoll vom 27.12.2026."""
from __future__ import annotations

import io
import json
from datetime import datetime, timedelta, timezone
from importlib import import_module
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

NOW = datetime(2027, 5, 19, 14, 20, tzinfo=timezone(timedelta(hours=2)))
SUN = {"attributes": {"next_setting": "2027-05-19T19:28:00+00:00", "next_rising": "2027-05-20T03:10:00+00:00"}}


def skill(name):
    return import_module(f"app.skills.{name}")


def ask(name, text, core=None, person="Tobias"):
    return skill(name)._handle(SimpleNamespace(message=text, captured=text, person_name=person, core=core))[0]


@pytest.mark.parametrize("text,want", [
    ("Schalte bei Sonnenuntergang das Licht auf der Terrasse an", "heute um 21:28 Uhr Schalte das Licht auf der Terrasse an"),
    ("Mach eine halbe Stunde vor Sonnenuntergang das Licht im Flur an", None),
    ("Mach 30 Minuten nach Sonnenuntergang das Licht im Flur an", "heute um 21:58 Uhr Mach das Licht im Flur an"),
    ("Mach das Licht im Flur aus, wenn es hell wird", "morgen um 05:10 Uhr Mach das Licht im Flur aus")])
def test_light_follows_the_sun(text, want):
    said = skill("030_light_schedule").at_sun(text, SUN, NOW)
    assert said == want if want else "20:58" in said


def test_sun_never_switches_at_once():
    at = skill("030_light_schedule").at_sun
    assert at("Schalte jeden Abend bei Sonnenuntergang das Licht an", SUN, NOW).startswith("?Jeden Tag")
    assert at("Schalte bei Sonnenuntergang das Licht an", None, NOW).startswith("?Wann die Sonne")
    assert at("Wann ist Sonnenuntergang?", SUN, NOW) is None


@pytest.fixture()
def printer(monkeypatch):
    from app.services import equipment
    from app.services.printer_service import PrinterService as P
    box = SimpleNamespace(state={"printing": True, "state": "printing"}, pressed=[])
    monkeypatch.setattr(equipment, "config", lambda: {"printer": {"enabled": True}})
    monkeypatch.setattr(equipment, "printer", lambda cfg: bool(cfg))
    monkeypatch.setattr(P, "__init__", lambda self, *a: None)
    monkeypatch.setattr(P, "get_state", lambda self, *a: box.state)
    monkeypatch.setattr(P, "press_button", lambda self, p, action, o=None: box.pressed.append(action) or True)
    return box


def test_printer_pause_is_not_the_mower(printer):
    assert ask("132_printer", "Pausiere den Druck") == "Okay, der Druck macht Pause."
    printer.state = {"printing": False, "state": "paused"}
    assert ask("132_printer", "Druck fortsetzen") == "Okay, der Druck geht weiter."
    assert "nur am Display" in ask("132_printer", "Brich den Druck ab")
    printer.state = {"printing": False, "state": "free"}
    assert ask("132_printer", "Halt den Druck an") == "Gerade läuft kein Druck."
    assert printer.pressed == ["pause", "resume"]
    for other in ("Wie hoch ist der Druck im Reifen?", "Sag Bescheid, wenn der Druck fertig ist", "Pausiere den Mäher"):
        assert ask("132_printer", other) is None


@pytest.mark.parametrize("text", ["stopp", "Halt!", "Erika, stopp", "Erika halt", "Hör auf"])
def test_bare_stop_needs_no_model(text):
    assert ask("142_stop", text) == "Okay."


def test_her_name_and_stop_does_not_move_a_robot():
    from app.integrations.robot_core import RobotCore as R
    assert not R._BARE_ROBOT_STOP.match("Erika, stopp")          # heißt „sei still“ und schickte den Mäher nach Hause
    assert R._BARE_ROBOT_STOP.match("stopp bitte") and not R._BARE_ROBOT_STOP.match("stopp den Timer")
    assert R._TIMER_DISMISS_PATTERN.match("erika, stopp") and R._TIMER_REMAINING_PATTERN.search("wie lange läuft der timer noch?")
    assert R._VEHICLE_STOP_PATTERN.search("hör bei 80 prozent auf zu laden")


def test_go_on_only_after_a_pause(monkeypatch):
    from app.services import equipment, robot_service
    from app.integrations.robot_core import RobotCore as R
    sent, state = [], {"v": "paused"}
    bots = {"vacuum": [{"entity_id": "vacuum.berta", "name": "Berta", "domain": "vacuum"}], "lawn_mower": [{"entity_id": "lawn_mower.willi", "name": "Willi", "domain": "lawn_mower"}]}
    monkeypatch.setattr(equipment, "config", lambda: {})
    monkeypatch.setattr(equipment, "robots", lambda cfg, d="vacuum": [{**b, "base_state": state["v"]} for b in bots[d]])
    monkeypatch.setattr(robot_service, "RobotService", lambda *a: SimpleNamespace(command=lambda e, c: sent.append((e, c))))
    core = SimpleNamespace(_robots_named=lambda q, r: R._robots_named(q, r))
    assert ask("140_robot", "Willi soll weitermachen", core) == "Okay, Willi macht weiter."
    assert ask("140_robot", "Lass Berta weiter saugen", core) == "Okay, Berta macht weiter."
    state["v"] = "docked"
    assert ask("140_robot", "Willi soll weitermachen", core) == "Willi macht gerade keine Pause."
    assert sent == [("lawn_mower.willi", "start_mowing"), ("vacuum.berta", "start")]


@pytest.mark.parametrize("said,limit", [("Diesel unter 1,60 Euro kostet", 1.6), ("Diesel unter 1 Euro 65 kostet", 1.65), ("Diesel höchstens 1.599 kostet", 1.599)])
def test_fuel_watch_without_model(monkeypatch, said, limit):
    from app.modules.watches import service as ws
    made = []
    monkeypatch.setattr(ws, "fuel_prices", lambda cfg: [{"key": "diesel", "label": "Diesel", "price": 1.709}])
    monkeypatch.setattr(ws, "match_fuel", lambda name, prices: prices[0])
    monkeypatch.setattr(ws, "create", lambda kind, p, *a, **k: made.append((kind, p["max"])))
    out = skill("107_tell_me_when").fuel_watch(said, {}, "Tobias")
    assert made == [("fuel_below", limit)] and out.startswith("Okay, ich melde mich, sobald Diesel höchstens")


def test_calendar_questions_with_a_name(monkeypatch):
    from app.modules.calendar import extras
    monkeypatch.setattr(extras, "people_names", lambda: ["Jonas", "Lina"])
    c = skill("061_calendar_ask")
    assert c._WHEN.match(c._without_names("Wann hat Jonas Musikschule?"))["x"] == "Musikschule"
    assert c._without_names("Wann hat Bayern Heimspiel?") == "Wann hat Bayern Heimspiel?"
    assert c._PLAYS.match("Wann spielt der SV Musterdorf?")["x"] == "SV Musterdorf"


def test_share_from_the_roof():
    from app.modules.pv import past
    assert past.kind("Wie viel Prozent vom Strom kam letzte Woche vom Dach?") == "autark"


def test_battery_of_a_robot_is_not_hers(monkeypatch):
    from app.integrations.robot_core import RobotCore as R
    from app.services import equipment
    monkeypatch.setattr(equipment, "config", lambda: {})
    monkeypatch.setattr(equipment, "car_names", lambda cfg: ["Zoe"])
    monkeypatch.setattr(equipment, "robots", lambda cfg, d="vacuum": [{"name": "Willi"}] if d == "lawn_mower" else [])
    assert R._names_a_device("Wie viel Akku hat der Zoe?") and R._names_a_device("Wie viel Akku hat Willi?") and not R._names_a_device("Wie viel Akku hast du?")


@pytest.mark.parametrize("text, want", [("Dimm das Wohnzimmer", "Licht Wohnzimmer dunkler an"), ("Mach das Wohnzimmer etwas wärmer", "Licht Wohnzimmer etwas wärmer an"),
                                        ("Mach das Wasser wärmer", None), ("Dimm die Musik", None)])
def test_room_without_the_word_light(monkeypatch, text, want):
    from app.integrations.robot_core import RobotCore
    from app.search.providers import homeassistant as H
    monkeypatch.setattr(H.HomeAssistantProvider, "get_lights", lambda self: [{"name": "Wohnzimmer"}])
    assert RobotCore._bare_light_command(RobotCore.__new__(RobotCore), text) == want


def test_chores_leader():
    p = skill("155_chores")._POINTS_WEEK
    assert p.search("wer führt diese woche?") and not p.search("wer führt in der liga?") and not p.search("wer führt die tabelle an diese woche?")


@pytest.mark.parametrize("text,about", [("Lösche die Notiz über den Monteur", "Monteur"), ("Lösch bitte die Notiz zum Monteur", "Monteur"),
                                        ("Kannst du die Notiz vom Monteur löschen?", "Monteur")])
def test_delete_note_by_topic(text, about):
    m = skill("120_note")._DELETE.match(text)
    assert m and m["x"].strip() == about


def test_forget_an_own_preference():
    gone = []
    facts = [{"id": 7, "trait_type": "preference", "value": "Lasagne"}, {"id": 8, "trait_type": "birthday", "value": "16.06."}]
    core = SimpleNamespace(profile=SimpleNamespace(get_person=lambda n: {"id": 1, "facts": facts}, delete_fact=lambda p, f: gone.append((p, f))))
    assert ask("120_note", "Vergiss, dass ich Lasagne mag", core) == "Okay, das mit „Lasagne“ habe ich vergessen." and gone == [(1, 7)]
    assert skill("120_note")._facts(SimpleNamespace(person_name="Tobias", core=core), "Lina mag Lasagne") is None


def test_display_look(temp_db):
    from app.services.theme_service import ThemeService
    assert ask("037_display_look", "Mach das Display hell") == "Okay, das Display wechselt auf das helle Design."
    assert ThemeService().get_style() == "clean"
    assert ask("037_display_look", "Schalte auf das dunkle Design um").endswith("dunkle Design.") and ThemeService().get_style() == "standard"
    for other in ("Mach das Licht im Bildschirmzimmer hell", "Warum ist das Display hell?", "Mach das Display heller", "Das Display ist zu hell"):
        assert ask("037_display_look", other) is None


LAMP = {"entity_id": "light.flur", "name": "Flur", "state": "on", "is_group": True, "supports_brightness": True, "supports_color": False, "supports_color_temp": True, "brightness_pct": 60}


@pytest.mark.parametrize("text,data", [
    ("Dimm das Licht im Flur", {"brightness_step_pct": -25}), ("Mach das Licht im Flur etwas heller", {"brightness_step_pct": 15} ),
    ("Mach das Licht im Flur wärmer", {"color_temp_kelvin": 2700}), ("Mach das Licht im Flur kälter", {"color_temp_kelvin": 6000}),
    ("Dimm das Licht im Flur auf 20 Prozent", {"brightness_pct": 20})])
def test_light_words(monkeypatch, temp_db, text, data):
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    calls = []
    monkeypatch.setattr(P, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(P, "get_lights", lambda self: [dict(LAMP)])
    monkeypatch.setattr(P, "call_service", lambda self, d, s, x: calls.append({k: v for k, v in x.items() if k != "entity_id"}) or True)
    P().execute_light_command(text)
    assert [set(c) for c in calls] == [set(data)] and (calls[0] == data or "etwas" in text)


# ── Protokoll ───────────────────────────────────────────────────────────────

def test_hanging_connect_is_tried_again(monkeypatch):
    from app.services import http_pool as pool
    tries = []

    class Conn:
        sock = SimpleNamespace(settimeout=lambda t: None)

        def __init__(self, *a, timeout=None, **k):
            self.timeout = timeout

        def connect(self):
            tries.append(self.timeout)
            if len(tries) == 1:
                raise TimeoutError("timed out")

        def request(self, *a, **k):
            pass

        def getresponse(self):
            return SimpleNamespace(read=lambda: b"{}", will_close=True, status=200, headers={}, reason="")

        def close(self):
            pass
    monkeypatch.setattr(pool.http.client, "HTTPConnection", Conn)
    pool.close_pool()
    assert pool.request("POST", "http://example.test/x", b"{}", timeout=8)[0] == 200 and tries == [3.0, 8]


def test_sync_outage_is_one_message(monkeypatch):
    from app.audit.service import AuditService
    from app.services import sync_service as s
    warn, info, clock = [], [], [1000.0]
    monkeypatch.setattr(AuditService, "log_warn", lambda self, **k: warn.append(k["message"]))
    monkeypatch.setattr(AuditService, "log_info", lambda self, **k: info.append(k["message"]))
    monkeypatch.setattr(s.time, "monotonic", lambda: clock[0])
    s._outage.update(since=0.0, logged=False)
    for step in (0, 60, 200, 100, 60):
        clock[0] += step
        s._net_failed("GET", "/items?since=1", TimeoutError("timed out"))
    assert len(warn) == 1 and "seit 5 Minuten" in warn[0]
    s._net_ok()
    s._net_ok()
    assert len(info) == 1 and "wieder erreichbar" in info[0]


def test_football_pause_counts_for_all(monkeypatch, temp_db):
    from app.services import openligadb_liga as o, openligadb_service as t
    monkeypatch.setitem(o._pause, "until", 0.0)
    monkeypatch.setitem(o._pause, "wait", 60)
    asked = []

    def no(url, timeout):
        asked.append(url)
        raise HTTPError(str(url), 429, "Too Many Requests", {}, None)
    monkeypatch.setattr(t, "urlopen", no)
    monkeypatch.setattr(o, "urlopen", no)
    assert t._fetch_json("https://example.org/a") is None and o._fetch("https://example.org/b") is None
    assert len(asked) == 1


def test_refusal_names_the_real_reason_once(monkeypatch, temp_db):
    from app.audit.service import AuditService
    from app.services import fdorg_http as f
    f._reset_for_tests()
    said = []
    monkeypatch.setattr(AuditService, "log_warn", lambda self, **k: said.append(k["message"]))

    def no(req, timeout):
        raise HTTPError(req.full_url, 403, "Forbidden", {}, io.BytesIO(json.dumps({"message": "Your account has been disabled."}).encode()))
    monkeypatch.setattr(f, "urlopen", no)
    assert f.fetch("/teams/1", "k", "liga") is None and f.fetch("/teams/2", "k", "liga") is None
    assert len(said) == 1 and "account has been disabled" in said[0] and "Tarif" not in said[0]
    f._reset_for_tests()


def test_commands_are_no_interest():
    from app.conversation.house_words import is_house_word
    assert all(is_house_word(w) for w in ("Ausschalten", "Einschalten", "Spiele", "Geburtstag", "Saugen")) and not is_house_word("Wandern")
