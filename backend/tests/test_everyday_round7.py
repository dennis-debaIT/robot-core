"""Folgesätze und Verwechslungen aus der dritten Runde vom 24.12.2026."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from importlib import import_module
from types import SimpleNamespace

import pytest

light = import_module("app.skills.034_light_followup")
never = import_module("app.skills.004_never_mind")
presence = import_module("app.skills.016_presence")
tell = import_module("app.skills.017_tell_person")

LAMPS = [{"entity_id": f"light.{n.lower()}", "name": n, "state": "on", "is_group": True, "members": [], "supports_brightness": True, "supports_color": True, "brightness": 128,
          "brightness_pct": 50} for n in ("Flur", "Esszimmer", "Wohnzimmer")]


@pytest.fixture
def core(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.search.providers.homeassistant import HomeAssistantProvider as H
    c = RobotCore()
    c.done = []
    monkeypatch.setattr(H, "get_lights", lambda self: [dict(x) for x in LAMPS])
    monkeypatch.setattr(H, "call_service", lambda self, d, s, data: c.done.append((s, data)) or True)
    return c


def _ctx(core, text):
    return SimpleNamespace(message=text, captured=text, person_name="Tobias", core=core, client_id=None)


@pytest.mark.parametrize("said,text,service,entity", [
    ("Licht Flur an.", "etwas dunkler", "turn_on", "light.flur"), ("Licht Flur auf 25%.", "wieder aus", "turn_off", "light.flur"),
    ("Licht Wohnzimmer auf 30%.", "und im Esszimmer auch", "turn_on", "light.esszimmer"), ("Licht Flur aus.", "und das Wohnzimmer bitte auch", "turn_off", "light.wohnzimmer"),
    ("Licht Flur an.", "auf 40 Prozent", "turn_on", "light.flur"), ("Licht Flur an.", "und jetzt blau", "turn_on", "light.flur"),
])
def test_light_followups(core, monkeypatch, said, text, service, entity):
    monkeypatch.setattr(never, "last_reply", lambda p: said)
    assert light._handle(_ctx(core, text))[0]
    assert [(s, d["entity_id"]) for s, d in core.done] == [(service, entity)]
    if "30%" in said:
        assert core.done[0][1]["brightness_pct"] == 30


def test_light_followup_needs_context(core, monkeypatch):
    monkeypatch.setattr(never, "last_reply", lambda p: "Gern geschehen.")
    for t in ("etwas dunkler", "wieder aus", "und im Esszimmer auch"):
        assert light._handle(_ctx(core, t))[0] is None
    monkeypatch.setattr(never, "last_reply", lambda p: "Licht Flur an.")
    for t in ("danke", "und im Garten auch", "wie wird das Wetter?", "das Licht am Auto ist rot"):
        assert light._handle(_ctx(core, t))[0] is None
    assert core.done == []


def test_light_color(core):
    assert light._handle(_ctx(core, "Licht im Flur rot"))[0] and core.done[0][1]["entity_id"] == "light.flur"


def _remember(text, at):
    from app.database.db import get_connection
    with get_connection() as conn:
        conn.execute("INSERT INTO reminders(text, fire_at, person_name, notified, dismissed, created_at) VALUES (?,?,?,0,0,?)",
                     (text, at.isoformat(), "Tobias", datetime.now(timezone.utc).isoformat()))


def test_reminder_is_moved_not_doubled(core):
    from app.database.db import get_connection
    _remember("die Wäsche", datetime.now(timezone.utc) + timedelta(hours=1))
    assert "die Wäsche" in never.change_time("nein, in zwei Stunden", "Ich erinnere dich in 1 Stunde an: die Wäsche.", "Tobias", core)
    with get_connection() as conn:
        rows = conn.execute("SELECT fire_at FROM reminders").fetchall()
    left = datetime.fromisoformat(rows[0]["fire_at"]) - datetime.now(timezone.utc)
    assert len(rows) == 1 and timedelta(minutes=119) < left <= timedelta(hours=2)


def test_reminder_keeps_its_day(core):
    from app.database.db import get_connection
    from app.services.time_parse_de import now_local
    day = now_local() + timedelta(days=3)
    _remember("Oma", day.replace(hour=9, minute=0))
    assert never.change_time("doch lieber um 11 Uhr", "Erinnerung „Oma“ für Tobias angelegt.", "Tobias", core)
    with get_connection() as conn:
        at = datetime.fromisoformat(conn.execute("SELECT fire_at FROM reminders").fetchone()["fire_at"]).astimezone(day.tzinfo)
    assert (at.date(), at.hour) == (day.date(), 11)


def test_alarm_is_moved(core, monkeypatch):
    seen = []
    monkeypatch.setattr(core, "_move_timer", lambda t: seen.append(t) or "Wecker morgen um 08:00 Uhr gestellt.")
    assert never.change_time("doch lieber um 8", "Wecker morgen um 07:00 Uhr gestellt.", "Tobias", core) and seen == ["verschieb den Wecker um 8"]


def test_reminder_without_time_asks():
    from app.brain.tools import _says_when
    for t in ("Erinnere mich daran, Oma anzurufen", "Erinner mich an die Koffer"):
        assert not _says_when(t)
    for t in ("Erinnere mich um 7 an die Koffer", "erinnere mich in 20 Minuten an die Pizza", "erinnere mich heute Abend an den Müll", "Erinnere mich morgen um halb acht"):
        assert _says_when(t)


def test_answer_to_when_sets_the_reminder():
    from app.brain import tool_select
    history = [{"role": "user", "content": "Erinnere mich daran, Oma anzurufen"}, {"role": "assistant", "content": "Wann soll ich dich daran erinnern?"}]
    assert tool_select.strong("morgen um 10", history) == "erinnerung_setzen"


@pytest.fixture
def robots(core, monkeypatch):
    from app.services.robot_service import RobotService as R
    fleet = [{"entity_id": "vacuum.c", "name": "Carsten", "domain": "vacuum", "state": "docked"}, {"entity_id": "vacuum.k", "name": "Krümel", "domain": "vacuum", "state": "docked"},
             {"entity_id": "lawn_mower.r", "name": "Robert", "domain": "lawn_mower", "state": "error"}]
    sent = []
    monkeypatch.setattr(R, "list_robots_with_config", lambda self, cfg=None: [dict(r) for r in fleet])
    monkeypatch.setattr(R, "command", lambda self, e, c: sent.append((e, c)) or {"ok": True})
    return SimpleNamespace(core=core, fleet=fleet, sent=sent)


def test_bare_stop_never_hits_the_parked_mower(robots):
    assert robots.core._try_robot_command("stopp", "Tobias") is None and not robots.sent
    robots.fleet[1]["state"] = "cleaning"
    assert robots.core._try_robot_command("stopp", "Tobias") and [e for e, _ in robots.sent] == ["vacuum.k"]
    robots.sent.clear()
    robots.fleet[0]["state"] = "cleaning"
    assert "Carsten oder Krümel" in robots.core._try_robot_command("stopp", "Tobias") and not robots.sent


def test_stop_after_another_sentence(robots, monkeypatch):
    import time
    robots.core._just_started["tobias"] = [(time.monotonic(), "Krümel")]
    monkeypatch.setattr(robots.core, "_try_robot_command", lambda t, p=None: robots.sent.append(t))
    assert robots.core.undo_robot_start("und danach die Küche", "Tobias") is None
    assert "Krümel" in robots.core.undo_robot_start("stopp", "Tobias") and robots.sent == ["Krümel nach Hause"]
    assert robots.core.undo_robot_start("stopp", "Tobias") is None


def test_who_cleans(robots):
    robot = import_module("app.skills.140_robot")
    assert robot._WHO_CLEANS.match("Wer saugt gerade?") and not robot._WHO_CLEANS.match("Wer saugt die Treppe?")
    assert robot._who_cleans() == "Gerade ist kein Roboter unterwegs."


def test_presence(monkeypatch):
    core = SimpleNamespace(_person_names=lambda: ["Tobias", "Mia", "Lena"])
    say = lambda t: presence._handle(SimpleNamespace(message=t, core=core))[0]
    monkeypatch.setattr(presence, "people", lambda: {"tobias": True, "mia": False})
    assert say("Wer ist zu Hause?") == "Zu Hause ist Tobias. Unterwegs ist Mia. Von Lena weiß ich es nicht."
    assert say("Ist Mia schon da?") == "Nein, Mia ist gerade unterwegs." and "keinen Standort" in say("ist Lena zu Hause")
    assert say("Ist die Pizza da?") is None and say("wer ist da dran") is None
    monkeypatch.setattr(presence, "people", lambda: {})
    assert say("ist noch jemand zu Hause?").startswith("Das weiß ich nicht")


@pytest.mark.parametrize("text,out", [
    ("Sag allen, dass das Essen fertig ist", "Das Essen ist fertig."), ("Mach eine Durchsage: Essen ist fertig", "Essen ist fertig."),
    ("sag alle Termine", None), ("Sag mir, dass alles gut ist", None), ("was ist eine Durchsage: erklär mal", None),
])
def test_everyone(text, out):
    assert tell.everyone(text) == out


def test_range_and_fuel():
    from app.integrations.robot_core import RobotCore as R
    v = {"battery": {"state": "64"}, "range": {"state": "87"}}
    assert "109 Kilometer" in R._range_at(v, "Wie viel Reichweite hat das Auto bei 80 Prozent?") and R._range_at(v, "Lade das Auto bis 80 Prozent") is None
    assert R._VEHICLE_TROUBLE.search("Wie ist der Diesel-Preis, soll ich tanken?")


def test_note_reads_well(core):
    assert core._try_note_command("Merk dir, dass ich keine Oliven mag", "Tobias") == "Notiert: Ich mag keine Oliven."


def test_past_periods_are_not_today(core):
    assert core._try_pv_query("Wie viel hat die Solaranlage diese Woche gebracht?") is None
    from app.brain import tool_select
    assert tool_select._POWER.search("Wie viel hat die Solaranlage diese Woche gebracht?")


def test_new_start_after_an_old_one(robots, monkeypatch):
    import time
    now = time.monotonic()
    robots.core._just_started["tobias"] = [(now, "Krümel", True), (now, "Carsten")]
    monkeypatch.setattr(robots.core, "_try_robot_command", lambda t, p=None: robots.sent.append(t))
    assert robots.core.undo_robot_start("nein, doch nicht", "Tobias") and robots.sent == ["Carsten nach Hause"]


def test_power_periods(monkeypatch):
    from app.brain import compact_prompt as C
    quick = import_module("app.skills.165_quick_action")
    line = "Strom vom 1.12. bis 24.12.: Summe: Verbrauch 402,6 kWh, PV 35,5 kWh, Netzbezug 380 kWh, Einspeisung 1 kWh. Daten gibt es nur für 11 von 24 Tagen, sag das dazu."
    monkeypatch.setattr(C, "_power_history", lambda t: [line])
    assert quick._power("Wie viel Strom haben wir diesen Monat verbraucht?").startswith("Diesen Monat habt ihr 402,6") 
    assert quick._power("Wie viel hat die Solaranlage diesen Monat gebracht?") == "Diesen Monat hat die Solaranlage 35,5 Kilowattstunden geliefert. Daten habe ich nur für 11 von 24 Tagen."


@pytest.mark.parametrize("text,service,pct", [("und Wohnzimmer auf 33%. Danke", "turn_on", 33), ("Wohnzimmer auf 33 Prozent", "turn_on", 33), ("stell das Wohnzimmer bitte auf 5 %", "turn_on", 5),
                                              ("und dann Wohnzimmer auf 0%", "turn_off", None)])
def test_lamp_by_name_with_percent(core, monkeypatch, text, service, pct):
    monkeypatch.setattr(never, "last_reply", lambda p: "Lichter gesetzt: Esszimmer aus, Flur aus.")
    assert "Wohnzimmer" in light._handle(_ctx(core, text))[0]
    assert [(s, d["entity_id"], d.get("brightness_pct")) for s, d in core.done] == [(service, "light.wohnzimmer", pct)]


@pytest.mark.parametrize("last,text", [("Rollladen Küche auf 50 Prozent.", "und Wohnzimmer auf 33%"), ("Hallo.", "Garten auf 33%"), ("Hallo.", "Wohnzimmer auf 21 Grad"), ("Hallo.", "Lade das Auto auf 80%")])
def test_percent_that_is_no_lamp(core, monkeypatch, last, text):
    monkeypatch.setattr(never, "last_reply", lambda p: last)
    assert light._handle(_ctx(core, text))[0] is None and core.done == []


@pytest.mark.parametrize("args,text,service,pct,word", [
    ({"aktion": "umschalten", "helligkeit_prozent": 33}, "und Wohnzimmer auf 33%", "turn_on", 33, "auf 33 Prozent"),
    ({"aktion": "an", "helligkeit_prozent": 0}, "Wohnzimmer auf null", "turn_off", None, "ausgeschaltet"),
    ({"aktion": "umschalten"}, "Wohnzimmer Licht umschalten", "toggle", None, "umgeschaltet"),
    ({"aktion": "umschalten"}, "und Wohnzimmer", None, None, "FEHLER"),
])
def test_model_never_toggles_a_lamp_it_should_dim(core, monkeypatch, args, text, service, pct, word):
    from app.modules.lights import tools
    from app.modules.lights.service import LightService
    sent = []
    monkeypatch.setattr(LightService, "list_lights", lambda self, cfg: [dict(x) for x in LAMPS])
    monkeypatch.setattr(LightService, "control_light", lambda self, p: sent.append((p["service"], p.get("brightness_pct"))) or {"success": True})
    said = tools._switch({"lichter": ["Wohnzimmer"], **args}, SimpleNamespace(user_message=text, core=None))
    assert word in said and sent == ([(service, pct)] if service else [])


def test_two_lamps_with_percent_in_one_sentence(core, monkeypatch):
    monkeypatch.setattr(never, "last_reply", lambda p: "Hallo.")
    assert light._handle(_ctx(core, "und das Wohnzimmer auf 40% und den Flur aus"))[0]
    assert sorted((d["entity_id"], s, d.get("brightness_pct")) for s, d in core.done) == [("light.flur", "turn_off", None), ("light.wohnzimmer", "turn_on", 40)]
    core.done.clear()
    assert light._handle(_ctx(core, "Wohnzimmer auf 40% und die Heizung aus"))[0] is None and core.done == []
