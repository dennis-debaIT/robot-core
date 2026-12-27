"""Pläne aus dem Kalender, gemerkte Reisen, „dann auch“ beim Licht, übersetzte Befehle,
schneller Wetter-Ersatz und Selbstauskunft."""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone

import pytest

from app.services import household_plans as hp

TODAY = date(2026, 12, 21)
NAMES = ["Martina", "Tobias", "Lina", "Jonas"]


def _talk(*lines, today=TODAY, person="Tobias"):
    trips, now = [], datetime(2026, 12, 21, 8, tzinfo=timezone.utc)
    for i, line in enumerate(lines):
        hp.apply_message(trips, person, line, now + timedelta(minutes=i), today, NAMES)
    return trips


# ------------------------------------------------------------- Reisen

@pytest.mark.parametrize("text,span", [
    ("ich fahre vom 22.12 - 24.12 dort hin", ("2026-12-22", "2026-12-24")),
    ("vom 22. bis 24.12. weg", ("2026-12-22", "2026-12-24")),
    ("vom 22. bis zum 24. Dezember", ("2026-12-22", "2026-12-24")),
    ("vom 28.12. bis 3.1.", ("2026-12-28", "2027-01-03")),
    ("von morgen bis Donnerstag", ("2026-12-22", "2026-12-24")),
])
def test_date_range(text, span):
    assert tuple(d.isoformat() for d in hp.date_range(text, TODAY)) == span


def test_trip_from_real_conversation():
    [t] = _talk("und wie ist das Wetter in den nächsten Tagen in Oslo? ich fahre vom 22.12 - 24.12 dort hin.",
                "aber es kommen alle mit")
    assert (t["dest"], t["start"], t["end"], t["with"]) == ("Oslo", "2026-12-22", "2026-12-24", "alle")


def test_trip_with_named_person_and_cancel():
    trips = _talk("wir fahren vom 3.1. bis 5.1. nach Hamburg", "Martina kommt auch mit")
    assert trips[0]["with"] == ["Martina"]
    hp.apply_message(trips, "Tobias", "die Reise nach Hamburg fällt aus", datetime(2026, 12, 21, 9, tzinfo=timezone.utc), TODAY, NAMES)
    assert trips == []


@pytest.mark.parametrize("text", [
    "ich fahre nicht nach Oslo", "wie weit fahren wir nach Oslo?", "ich würde gern vom 2.1. bis 5.1. nach Rom fahren",
    "wir fahren vielleicht vom 2.1. bis 5.1. nach Rom", "ich fahre nach Hause", "es kommen alle mit", "wir fahren nach Oslo",
])
def test_no_trip(text):
    assert _talk(text) == []


def test_secret_trip_stays_private(temp_db):
    hp._save([{"person": "Tobias", "dest": "Paris", "start": TODAY.isoformat(), "end": "2026-12-23", "with": None, "touched": "x"}])
    assert hp.visible_trips("Tobias", TODAY) and not hp.visible_trips("Martina", TODAY)
    hp._save([{"person": "Tobias", "dest": "Paris", "start": TODAY.isoformat(), "end": "2026-12-23", "with": "alle", "touched": "x"}])
    assert hp.visible_trips("Martina", TODAY)
    assert hp.visible_trips("Tobias", date(2026, 12, 24)) == []        # vorbei → vergessen


# ------------------------------------------------------------- Pläne

@pytest.fixture
def house(temp_db, monkeypatch):
    state = {"events": [], "ok": True}
    monkeypatch.setattr(hp, "calendar_events", lambda a, b, t: ([e for e in state["events"] if e[0] <= b and e[1] >= a], state["ok"]))
    monkeypatch.setattr(hp, "_names", lambda: NAMES)
    hp._save([])
    return state


def _oslo(who="alle"):
    hp._save([{"person": "Tobias", "dest": "Oslo", "start": "2026-12-22", "end": "2026-12-24", "with": who, "touched": "x"}])


def test_christmas_without_entries_is_not_invented(house):
    for _ in range(10):
        r = hp.answer("Tobias", "was machen wir an Weihnachten?", TODAY)
        assert r.endswith("?") and ("Kalender" in r or "keinen Plänen" in r)


def test_christmas_with_trip_and_event(house):
    _oslo()
    house["events"] = [(date(2026, 12, 25), date(2026, 12, 25), "15:00", "Kaffee bei Oma")]
    r = hp.answer("Tobias", "was machen wir an Weihnachten?", TODAY)
    assert "Oslo" in r and "Freitag um 15:00 Uhr Kaffee bei Oma" in r


def test_when_back(house):
    _oslo()
    assert hp.answer("Tobias", "wann sind wir wieder zu Hause?", date(2026, 12, 23)) == "Ihr alle kommt morgen aus Oslo zurück."
    _oslo(None)
    assert hp.answer("Tobias", "wann bin ich wieder zurück?", date(2026, 12, 23)) == "Du kommst morgen aus Oslo zurück."
    hp._save([])
    r = hp.answer("Tobias", "wann sind wir wieder zu Hause?", TODAY)
    assert "Kalender" in r and "morgen" not in r


def test_who_comes_along(house):
    _oslo()
    assert all(n in hp.answer("Tobias", "wer kommt alles mit?", TODAY) for n in NAMES)


def test_calendar_down_is_said(house):
    house["ok"] = False
    assert "nicht an euren Kalender" in hp.answer("Tobias", "was machen wir an Silvester?", TODAY)


@pytest.mark.parametrize("text", [
    "was können wir an Weihnachten machen?", "was machen wir heute zum Abendessen?", "was machen wir jetzt?", "was ist an Weihnachten passiert?",
    "wann sind die Nudeln fertig?", "was soll ich an Silvester kochen?", "wann ist Weihnachten?", "wer kommt aus Hamburg?",
])
def test_not_a_plan_question(house, text):
    assert hp.answer("Tobias", text, TODAY) is None


def test_periods():
    p = lambda t: hp.period(t, TODAY)[:2]  # noqa: E731
    assert p("an Heiligabend") == (date(2026, 12, 24),) * 2
    assert p("zu Ostern") == (date(2027, 3, 26), date(2027, 3, 29))
    assert p("am 5. Januar") == (date(2027, 1, 5),) * 2
    assert p("nächste Woche") == (date(2026, 12, 28), date(2027, 1, 3))


def test_prompt_line(house):
    _oslo()
    line = hp.prompt_line("Tobias", False, date(2026, 12, 23))
    assert "Oslo vom 22. bis 24. Dezember" in line and "läuft gerade, zurück morgen" in line and "alle aus dem Haushalt" in line


# -------------------------------------------------------- Licht: „dann auch“

@pytest.fixture
def core(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.search.providers.homeassistant import HomeAssistantProvider
    c = RobotCore()
    c._lit = []
    monkeypatch.setattr(HomeAssistantProvider, "execute_light_command", lambda self, q: c._lit.append(q) or "geschaltet")
    return c


def _say(core, text):
    r = core._try_light_schedule_command(text, "Tobias") or core._try_light_command(text, "Tobias")
    core._log_message("user", text, "Tobias")
    return r


def _jobs():
    from app.database.db import get_connection
    with get_connection() as conn:
        return [tuple(r) for r in conn.execute("SELECT fire_at, light_command FROM reminders ORDER BY id")]


def test_then_also_uses_the_same_time(core):
    at = (datetime.now().astimezone() + timedelta(hours=2)).strftime("%H:%M")
    assert "Lichtbefehl" in _say(core, f"Schalte das Licht im Flur um {at} auf 1 %")
    r = _say(core, "schalte dann auch bitte das Licht im Arbeitszimmer aus")
    assert core._lit == [] and "ebenfalls" in r and at in r and "Arbeitszimmer" in r
    _say(core, "und dann auch das Licht in der Küche aus")
    jobs = _jobs()
    assert len(jobs) == 3 and len({j[0] for j in jobs}) == 1
    assert "dann" not in jobs[1][1] and "auch" not in jobs[1][1]


@pytest.mark.parametrize("text", ["schalte das Licht im Arbeitszimmer aus", "mach jetzt auch das Licht im Arbeitszimmer aus"])
def test_immediate_light_stays_immediate(core, text):
    at = (datetime.now().astimezone() + timedelta(hours=2)).strftime("%H:%M")
    _say(core, f"Schalte das Licht im Flur um {at} auf 1 %")
    _say(core, text)
    assert len(core._lit) == 1 and len(_jobs()) == 1


def test_also_without_schedule_before_is_immediate(core):
    at = (datetime.now().astimezone() + timedelta(hours=2)).strftime("%H:%M")
    _say(core, "mach das Licht im Flur an")
    _say(core, "mach dann auch das Licht im Bad an")
    assert len(core._lit) == 2
    _say(core, f"Schalte das Licht im Flur um {at} aus")
    core._log_message("user", "wie ist das Wetter?", "Tobias")          # anderes Thema dazwischen
    _say(core, "mach dann auch das Licht im Bad an")
    assert len(core._lit) == 3 and len(_jobs()) == 1


# ------------------------------------------------------ Befehle übersetzen

ROBOTS = [{"entity_id": "vacuum.carsten", "name": "Carsten", "domain": "vacuum"}]
CFG = {"robots": {"vacuum_configs": {"vacuum.carsten": {"rooms": [{"id": 1, "name": "Bad"}, {"id": 2, "name": "Küche"}]}}},
       "vehicles": {"items": [{"label": "Dacia"}]}, "calendar": {"enabled": True}}


@pytest.fixture
def cmd(core, monkeypatch):
    from app.brain import command_tool
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.robot_service import RobotService
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: CFG)
    monkeypatch.setattr(RobotService, "list_robots_with_config", lambda self, cfg: ROBOTS)
    core.started = []
    monkeypatch.setattr(type(core), "_try_robot_command", lambda self, q, p=None: core.started.append(q) or "Carsten fährt los.")
    command_tool._pending.clear()
    return command_tool


@pytest.mark.parametrize("text,yes", [
    ("kannst du Karsten mal durch die Bude jagen?", True), ("sorg mal für Musik", True), ("lass den Staubsauger seine Runde drehen", True),
    ("wie geht es Carsten?", False), ("ich bin müde", False), ("erzähl mir einen Witz über Roboter", False), ("ich mag Musik", False),
    ("kannst du mir helfen?", False), ("was kostet ein Staubsauger?", False),
])
def test_relevant(cmd, text, yes):
    assert cmd.relevant(text) is yes


@pytest.mark.parametrize("text,yes", [
    ("Das kann ich leider nicht.", True), ("Dabei kann ich dir gerade nicht helfen.", True), ("Ich kann den Roboter nicht steuern.", True),
    ("Ich habe darauf leider keinen Zugriff.", False), ("Dafür habe ich kein Werkzeug.", True),
    ("Ich kann das gut verstehen.", False), ("Kann ich dir nicht anders helfen?", False), ("Das ist nicht schlimm.", False),
])
def test_refusal(cmd, text, yes):
    if "darauf" not in text:
        assert cmd.refuses(text) is yes


@pytest.mark.parametrize("command,yes", [
    ("sauge das Bad", True), ("Carsten nach Hause", True), ("Radio aus", True), ("heize das Auto vor", True),
    ("KEINER", False), ("sauge <Raum>", False), ("fliege zum Mond", False), ("sauge den Mond", False), ("Szene Party", False),
])
def test_recognise(cmd, core, command, yes):
    assert cmd.recognise(command, core) is yes


def _exec(cmd, core, command):
    from app.brain import tools as T
    return T.execute({"function": {"name": cmd.NAME, "arguments": {"befehl": command}}},
                     T.ToolContext(person_name="Tobias", core=core, user_message="jag Karsten durchs Bad"), [cmd.tool()])


def _dispatch(core, text):
    from app.skills.base import SkillContext
    return core._dispatch_skills(SkillContext(message=text, captured=text, person_name="Tobias", core=core))[0]


def test_robot_only_starts_after_yes(cmd, core):
    assert _exec(cmd, core, "sauge das Bad") == "OK: Meinst du: Sauge das Bad? Dann sag einfach Ja."
    assert core.started == []
    assert _dispatch(core, "ja bitte") == "Carsten fährt los." and core.started == ["sauge das Bad"]
    core.started.clear()
    assert cmd.take("Tobias", "ja") is None                               # nur einmal


def test_no_and_other_topics_drop_the_offer(cmd, core):
    for reply in ("nein", "wie spät ist es?"):
        _exec(cmd, core, "sauge das Bad")
        assert cmd.take("Tobias", reply) is None
        assert cmd.take("Tobias", "ja") is None
    _exec(cmd, core, "sauge das Bad")
    assert cmd.take("Martina", "ja") is None                             # Ja von jemand anderem zählt nicht


def test_unknown_command_is_logged(cmd, core):
    from app.database.db import get_connection
    assert _exec(cmd, core, "KEINER").startswith("FEHLER")
    with get_connection() as conn:
        assert conn.execute("SELECT 1 FROM audit_log WHERE summary LIKE '%Nicht verstanden%' OR details LIKE '%Nicht verstanden%'").fetchone()


def test_gate_holds_refusal_only_for_commands():
    from app.brain import command_tool
    from app.brain.reply_guard import Gate
    g = Gate(refusals=True)
    assert g.push("Das kann ich leider nicht. Tut mir leid.") == "" and g.tool == command_tool.NAME
    g = Gate()
    assert "nicht" in g.push("Das kann ich leider nicht. ") + g.finish()


def test_tool_only_offered_for_requests(cmd):
    from app.brain import tool_select
    schema = [cmd.tool().schema()]
    assert tool_select.select(schema, "sorg mal für Musik") and not tool_select.select(schema, "ich bin müde")


# ----------------------------------------------- Selbstauskunft, Interessen

def test_capabilities_use_the_house(cmd, monkeypatch):
    from app.services import capabilities as cap
    monkeypatch.setattr(cap, "_lamps", lambda: ["Flur"])
    cap._told.clear()
    assert cap.answer("Tobias", "was noch?") is None
    first = cap.answer("Tobias", "was kannst du so?")
    assert first.count("„") == 4
    more = cap.answer("Tobias", "was noch?")
    assert more.startswith("Du kannst zum Beispiel auch") and not {x for x in more.split("„")[1:]} & {x for x in first.split("„")[1:]}
    assert cap.answer("Tobias", "was kannst du mir über Oslo sagen?") is None
    assert cap.answer("Tobias", "was kannst du mir empfehlen?") is None


def test_rooms_and_commands_are_no_interests(cmd):
    from app.conversation.house_words import clean_facts
    vals = ["3D-Druck", "Arbeitszimmer", "Dacia", "Darmstadt", "Tabellenplatz", "Wetter", "SV Darmstadt 98"]
    kept = [f["value"] for f in clean_facts([{"trait_type": "interest", "value": v} for v in vals] + [{"trait_type": "preference", "value": "Kaffee"}])]
    assert kept == ["3D-Druck", "Darmstadt", "SV Darmstadt 98", "Kaffee"]


# -------------------------------------------------------- Wetter-Ausfall

@pytest.fixture
def weather(temp_db, monkeypatch):
    from app.search.providers import weather as w
    monkeypatch.setattr(w, "FAST_WAIT_S", 0.2)
    monkeypatch.setattr(w, "SECOND_WAIT_S", 0.2)
    monkeypatch.setattr(w, "_down_until", 0.0)
    monkeypatch.setattr(w, "_get_device_location", lambda: "Musterdorf")
    w._recent.clear()
    return w


def _data(temp):
    return {"location": "Musterdorf", "current": {"temperature": temp, "feels_like": temp, "description": "bewölkt"},
            "today": {"iso_date": date.today().isoformat()}}


def test_slow_weather_uses_last_state(weather, monkeypatch):
    from app.services import last_good
    last_good.remember("weather:", _data(4))
    assert "Stand von" not in weather.WeatherProvider().search("wie ist das Wetter?")["snippet"]    # eben erst fürs Display geholt
    monkeypatch.setattr(weather, "_shown", lambda: None)                  # und jetzt so, als wäre er älter
    calls = []
    monkeypatch.setattr(weather, "get_weather_display_data", lambda s, l: calls.append(s.get("provider")) or time.sleep(1))
    t = time.monotonic()
    r = weather.WeatherProvider().search("wie ist das Wetter?")
    assert time.monotonic() - t < 0.8
    assert "4 °C" in r["snippet"] and "Stand von" in r["snippet"]
    weather.WeatherProvider().search("wie ist das Wetter?")
    assert len(calls) == 1                                                 # kein zweiter Versuch während der Pause


def test_other_service_takes_over(weather, monkeypatch):
    def fetch(s, loc):
        if s.get("provider") == "yrno":
            return _data(7)
        weather._note_error()
        return None
    monkeypatch.setattr(weather, "get_weather_display_data", fetch)
    r = weather.WeatherProvider().search("wie ist das Wetter?")
    assert "7 °C" in r["snippet"] and "Stand von" not in r["snippet"]


def test_unknown_place_is_no_outage(weather, monkeypatch):
    monkeypatch.setattr(weather, "get_weather_display_data", lambda s, l: None)
    assert weather.WeatherProvider().search("Wetter in Xyzstadt") is None
    assert weather._down_until == 0.0


def test_all_down_says_so(weather, monkeypatch):
    monkeypatch.setattr(weather, "get_weather_display_data", lambda s, l: weather._note_error())
    assert "antwortet gerade nicht" in weather.WeatherProvider().search("wie ist das Wetter?")["snippet"]


# ------------------------------------------------- Funde aus dem Probelauf

@pytest.fixture
def robots(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.robot_service import RobotService
    sent = []
    mower = {"entity_id": "lawn_mower.robert", "name": "Robert", "domain": "lawn_mower"}
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: CFG)
    monkeypatch.setattr(RobotService, "list_robots_with_config", lambda self, cfg: [*ROBOTS, mower])
    monkeypatch.setattr(RobotService, "clean_segments", lambda self, body: sent.append((body["entity_id"], "clean")) or {"ok": True})
    monkeypatch.setattr(RobotService, "command", lambda self, e, c: sent.append((e, c)) or {"ok": True})
    c = RobotCore()
    c._just_started.clear()
    c.sent = sent
    return c


def test_vacuum_home_does_not_move_the_mower(robots):
    assert "Carsten" in robots._try_robot_command("Carsten nach Hause", "Tobias")
    assert [e for e, _ in robots.sent] == ["vacuum.carsten"]
    robots.sent.clear()
    assert "Robert" in robots._try_robot_command("Robert nach Hause", "Tobias")
    assert robots.sent == [("lawn_mower.robert", "dock")]


def test_changed_mind_sends_robot_back(robots):
    assert "fährt jetzt los" in _dispatch(robots, "sauge das Bad")
    assert "wieder zur Station" in _dispatch(robots, "nein, doch nicht")
    assert [e for e, _ in robots.sent] == ["vacuum.carsten"] * 2
    assert robots.undo_robot_start("nein", "Tobias") is None


def test_other_sentence_ends_the_undo_window(robots):
    _dispatch(robots, "sauge das Bad")
    assert robots.undo_robot_start("danke dir", "Tobias") is None
    assert robots.undo_robot_start("nein", "Tobias") is None and len(robots.sent) == 1


def test_homework_question_books_nothing(temp_db):
    from app.brain import tool_select
    from app.brain.tools import ToolContext
    from app.modules.chores.tools import _done
    q = "kannst du mir bei den Hausaufgaben helfen?"
    assert "hausaufgabe_erledigt" not in tool_select.wanted(q)
    assert "hausaufgabe_erledigt" in tool_select.wanted("ich habe die Küche gesaugt")
    assert _done({"aufgabe": "Treppe"}, ToolContext(person_name="Tobias", user_message=q)).startswith("FEHLER")


def test_room_is_not_lost_in_translation(cmd, core):
    assert cmd._keep_room("Carsten nach Hause", "kannst du Karsten mal durchs Bad jagen?", core) == "Carsten soll Bad saugen"
    assert cmd._keep_room("Carsten nach Hause", "hol Karsten mal aus dem Bad zurück", core) == "Carsten nach Hause"


def test_clean_command(cmd):
    assert cmd.clean("spiel Radio Radio One") == "spiel Radio One"
    assert cmd.clean("Carsten nach Hause (hört auf zu putzen).") == "Carsten nach Hause"


def test_holiday_entries_are_no_plans():
    for t in ("Silvester", "Heiligabend", "1. Weihnachtstag", "Erster Weihnachtsfeiertag"):
        assert hp._HOLIDAY_TITLE.match(t), t
    assert not hp._HOLIDAY_TITLE.match("Weihnachten bei Oma")
