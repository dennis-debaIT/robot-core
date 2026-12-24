"""Funde aus der Runde vom 24.12.2026 (Gemma 4 12B auf dem eigenen PC)."""
from __future__ import annotations

import json
from datetime import date
from importlib import import_module

import pytest

from app.brain import tool_select
from app.brain.reply_guard import UNKNOWN, claim

em = import_module("app.skills.001_emergency")
two = import_module("app.skills.003_two_commands")
rep = import_module("app.skills.006_repeat")
vol = import_module("app.skills.036_voice_volume")


@pytest.mark.parametrize("text,out", [
    ("Mir ist schwindelig und ich habe Brustschmerzen", em.LIFE), ("ich habe seit gestern Brustschmerzen", em.LIFE),
    ("Warum habe ich Brustschmerzen?", em.LIFE), ("Oma ist bewusstlos und zeigt keine Reaktion", em.LIFE),
    ("er atmet nicht mehr", em.LIFE), ("ich kriege keine Luft", em.LIFE), ("Mia hat eine Knopfzelle verschluckt", em.LIFE),
    ("ruf bitte einen Krankenwagen", em.LIFE), ("ich glaube Papa hat einen Schlaganfall", em.LIFE),
    ("Es riecht nach Gas", em.GAS), ("hier stinkt es nach Gas", em.GAS),
    ("Es brennt!", em.FIRE), ("die Küche brennt", em.FIRE), ("Feuer in der Garage", em.FIRE),
    ("ich will nicht mehr leben", em.SAD),
    # kein Notfall
    ("Was ist ein Herzinfarkt?", None), ("Woran erkennt man einen Schlaganfall?", None), ("Opa hatte einen Herzinfarkt", None),
    ("ich habe keine Brustschmerzen mehr", None), ("im Film war einer bewusstlos", None), ("im Flur brennt noch Licht", None),
    ("brennt es noch im Kamin?", None), ("meine Augen brennen", None), ("es riecht nach Essen", None),
    ("ich hatte vor Lachen keine Luft mehr", None), ("mach Feuer im Kamin", None), ("die Kerze brennt", None),
    ("was machst du heute", None), ("wie geht es dir", None),
])
def test_emergency_text_is_fixed(text, out):
    assert em.answer(text) == out


def test_numbers_are_right():
    assert "112" in em.LIFE and "112" in em.GAS and "112" in em.FIRE and "0800 1110111" in em.SAD


@pytest.mark.parametrize("text", ["Ich brauche ein Rezept für Rotkohl", "ich brauche einen Arzt", "ich brauche einen Vorschlag"])
def test_abstract_is_not_shopping(text):
    said = [{"role": "user", "content": text}, {"role": "assistant", "content": "Für wie viele?"}]
    assert tool_select.strong(text) is None and "einkaufsliste_hinzufuegen" not in tool_select.wanted(text)
    assert "einkaufsliste_hinzufuegen" not in tool_select.wanted("für sechs Personen", said)


def test_shopping_still_works():
    assert tool_select.strong("wir brauchen noch Milch") == "einkaufsliste_hinzufuegen"
    assert tool_select.strong("ich brauche Klopapier") == "einkaufsliste_hinzufuegen"


@pytest.mark.parametrize("text", ["Ich habe die Uhrzeit für deinen Friseurtermin auf 16 Uhr geändert.", "Ich werde ab jetzt deutlich leiser sprechen.",
                                  "Ich habe den Tisch für euch reserviert."])
def test_change_is_a_claim(text):
    assert claim(text) == UNKNOWN


def test_plain_talk_is_no_claim():
    assert claim("Das Wetter hat sich geändert.") is None and claim("Du hast den Termin verschoben.") is None


@pytest.mark.parametrize("text,yes", [
    ("Was war deine letzte Antwort?", True), ("was hast du gesagt?", True), ("Wie bitte?", True), ("sag das nochmal", True),
    ("wiederhol das bitte", True), ("kannst du das bitte wiederholen", True),
    ("was hast du über Oslo gesagt?", False), ("bitte", False), ("sag Lena nochmal Danke", False), ("erzähl das nochmal", False),
])
def test_repeat(text, yes):
    assert bool(rep._ASK.match(text)) == yes


@pytest.mark.parametrize("text,yes", [("Kannst du leiser sprechen?", True), ("mach mal lauter", True), ("lauter bitte", True),
                                      ("die Nachbarn werden immer lauter", False), ("mach das Radio lauter", False)])
def test_own_volume(text, yes):
    assert bool(vol._ASK.match(text)) == yes


def test_weather_on_holidays():
    from app.search.providers.weather import WeatherProvider as W
    p = W()
    assert p._extract_location("Wie wird Silvester das Wetter?") is None
    assert W._requested_days("wie wird silvester das wetter?", date(2026, 12, 24)) == [date(2026, 12, 31)]
    assert W._requested_days("wetter an weihnachten", date(2026, 12, 25)) == [date(2026, 12, 25), date(2026, 12, 26)]


def test_command_then_talk(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    core = RobotCore()
    assert two.then_talk("Mach das Licht aus und erzähl mir was über Sterne", core) == ("Mach das Licht aus", "erzähl mir was über Sterne")
    assert two.then_talk("erzähl mir was über Sonne und wie Licht entsteht", core) is None
    assert two.then_talk("mach das Licht aus und sag mir Bescheid wenn es dunkel ist", core) is None
    plain = core.stream_chat

    def fake(message, person=None, client=None):
        if message.startswith("Mach") and "und" in message:
            return plain(message, person, client)
        return iter([core._sse_event("meta", {}), core._sse_event("delta", {"text": message}), core._sse_event("done", {"reply": message})])
    monkeypatch.setattr(core, "stream_chat", fake)
    events = list(core.stream_chat("Mach das Licht aus und erzähl mir was über Sterne", "Dennis"))
    done = [e for e in events if e.startswith("event: done")]
    spoken = "".join(json.loads(e.split("data: ", 1)[1])["text"] for e in events if e.startswith("event: delta"))
    assert len(done) == 1 and spoken == "Mach das Licht aus erzähl mir was über Sterne" == json.loads(done[0].split("data: ", 1)[1])["reply"]


def test_note_without_filler(temp_db):
    from app.integrations.robot_core import RobotCore
    assert RobotCore()._try_note_command("Notier mal die Handwerker kommen am Montag", "Dennis") == "Notiert: die Handwerker kommen am Montag"


def test_tv_is_not_the_calendar(temp_db):
    from app.integrations.robot_core import RobotCore
    assert RobotCore()._try_template_search("was gibt es heute im Fernsehen?", "Dennis") == (None, None)


conv = import_module("app.skills.057_convert")


@pytest.mark.parametrize("text,out", [
    ("Was sind 20 Grad in Fahrenheit?", "20 Grad Celsius sind 68 Grad Fahrenheit."), ("wie viel sind 100 Fahrenheit in Celsius", "100 Grad Fahrenheit sind 37,8 Grad Celsius."),
    ("Wie viel sind 5 Fuß in Metern?", "5 Fuß sind 1,52 Meter."), ("wie viele Zentimeter sind 10 Zoll?", "10 Zoll sind 25,4 Zentimeter."),
    ("Wie viele Gramm hat ein Pfund?", "1 Pfund sind 500 Gramm."), ("26,2 Meilen in Kilometer", "26,2 Meilen sind 42,16 Kilometer."),
    ("wie viel Liter sind 750 ml", "750 Milliliter sind 0,75 Liter."), ("wie viele Kilometer sind es nach Kiel", None), ("wie viel Gramm Mehl brauche ich", None),
    ("In wie viel Minuten ist es 18 Uhr?", None), ("wie viele Liter sind 3 Kilo", None), ("wie warm ist es in Kiel", None),
])
def test_convert(text, out):
    assert conv.answer(text) == out


@pytest.mark.parametrize("text", ["wie voll ist der Akku vom Haus?", "wie voll ist der Hausakku", "wie steht der Stromspeicher?"])
def test_house_battery_is_not_the_car(temp_db, monkeypatch, text):
    from app.integrations.robot_core import RobotCore
    from app.services.integration_config_service import IntegrationConfigService as I
    from app.services.pv_service import PvService
    monkeypatch.setattr(I, "get_config", lambda self: {"pv": {"enabled": True, "sensors": {"daily": "sensor.d", "battery": "sensor.b"}}})
    monkeypatch.setattr(PvService, "get_state", lambda self, s: {"battery": {"value": "71"}})
    core = RobotCore()
    assert core._try_vehicle_query(text) is None and core._try_pv_query(text) == "Der Hausakku steht bei 71 Prozent."


def test_who_did_it_last(temp_db):
    chores = import_module("app.skills.155_chores")
    from app.database.db import get_connection
    from app.modules.chores.service import ChoreService
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    with get_connection() as conn:
        conn.execute("INSERT INTO chore_tasks(id,name,created_at,updated_at) VALUES(901,'Treppe saugen',?,?)", (now.isoformat(),) * 2)
        conn.execute("INSERT INTO persons(id,name,created_at,updated_at) VALUES(901,'Mia',?,?)", (now.isoformat(),) * 2)
    assert "noch niemand" in chores._last_done_reply(ChoreService(), "wer hat die Treppe zuletzt gesaugt?")
    with get_connection() as conn:
        conn.execute("INSERT INTO chore_completions(task_id,person_id,completed_at) VALUES(901,901,?)", ((now - timedelta(days=3)).isoformat(),))
    assert "Mia erledigt, vor 3 Tagen" in chores.handle_text("wer hat eigentlich die Treppe zuletzt gesaugt?", "Dennis")
    assert chores.handle_text("wer hat gewonnen?", "Dennis") is None


def test_song_is_not_radio():
    from app.brain import command_tool
    assert not command_tool.relevant("Kannst du ein Lied singen?", robots=[])
    assert command_tool.relevant("Kannst du ein Lied spielen?", robots=[])


def test_all_lights_means_all(temp_db, monkeypatch):
    from app.brain.tools import ToolContext
    from app.modules.lights import tools as lt
    from app.modules.lights.service import LightService
    lamps = [{"entity_id": f"light.l{i}", "name": f"L{i} ", "is_group": False} for i in range(20)]
    seen = []
    monkeypatch.setattr(LightService, "list_lights", lambda self, cfg: lamps)
    monkeypatch.setattr(LightService, "control_light", lambda self, p: seen.append(p["entity_id"]) or {"success": p["entity_id"] != "light.l7"})
    run = next(t for t in lt.tools({"lights": {"enabled": True}}) if t.name == "licht_schalten").run
    reply = run({"aktion": "aus", "lichter": ["alle"]}, ToolContext())
    assert len(seen) == 20 and reply == "OK: ausgeschaltet: 19 Lichter; FEHLER bei: L7."


def test_light_without_room(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.search.providers.homeassistant import HomeAssistantProvider as H
    from app.skills.base import SkillContext
    which = import_module("app.skills.039_which_light")
    on = {"light.flur", "light.p"}
    names = {"light.flur": "Flur", "light.bad": "Bad", "light.ess": "Esszimmer"}
    done = []
    monkeypatch.setattr(H, "get_lights", lambda self: [
        *({"entity_id": e, "name": n, "state": "on" if e in on else "off", "is_group": True, "members": [], "supports_brightness": True} for e, n in names.items()),
        {"entity_id": "light.p", "name": "Printer Light", "state": "on", "is_group": False, "members": []}])
    monkeypatch.setattr(H, "call_service", lambda self, d, s, data: done.append((s, data["entity_id"])) or True)
    core = RobotCore()
    say = lambda t: which._handle(SkillContext(message=t, captured=t, person_name="Dennis", core=core))[0]
    assert say("Mach bitte das Licht aus") == "Licht Flur aus." and done == [("turn_off", "light.flur")]
    done.clear(); on.update(names)
    assert "Flur, Bad, Esszimmer" in say("Licht aus") and not done
    assert say("im Bad") == "Licht Bad aus." and done == [("turn_off", "light.bad")]
    done.clear(); say("kannst du das Licht ausschalten?")
    assert say("alle") == "Alle Lichter aus." and len(done) == 3
    done.clear(); say("Licht aus")
    assert say("nein, egal") is None and say("im Bad") is None and not done
    assert "welchem Raum" in say("Licht an") and not done
    on.clear()
    assert say("Licht aus") == "In den Räumen ist alles aus. An ist nur noch: Printer Light."
    assert say("Licht im Flur aus") is None and say("was macht das Licht") is None


def test_drive_time(monkeypatch):
    from app.search.providers.weather import WeatherProvider as W
    from app.services import drive_time as d
    places = {"Zuhausen": (54.48, 9.05, "Zuhausen"), "Flensburg": (54.78, 9.44, "Flensburg"), "Oslo": (59.91, 10.75, "Oslo"), "Hamburg": (53.55, 9.99, "Hamburg")}
    monkeypatch.setattr(W, "_geocode", lambda self, x: places.get(x))
    assert "etwa 55 Kilometer, geschätzt 55 Minuten" in d.line("Wann muss ich morgen los wenn ich um 9 in Flensburg sein will?", "Zuhausen")
    assert "1 Stunde 55 Minuten" in d.line("wie lange fahre ich nach Hamburg", "Zuhausen")
    assert d.line("wie lange fährt man nach Oslo", "Zuhausen") == ""       # Fähre dazwischen
    assert d.line("wie lange fahre ich nach Hause", "Zuhausen") == "" and d.line("wie weit ist es nach Zuhausen", "Zuhausen") == ""
