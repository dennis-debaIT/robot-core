"""Falsche Schaltungen und fehlende Befehle aus der Runde vom 23.12.2026."""
from __future__ import annotations

import pytest

from app.brain.reply_guard import claim

LIGHTS = [
    {"entity_id": "light.flur", "name": "Flur", "state": "off", "is_group": True, "members": [], "supports_brightness": True, "supports_color": False},
    {"entity_id": "light.bad", "name": "Bad", "state": "on", "is_group": True, "members": [], "supports_brightness": True, "supports_color": False},
    {"entity_id": "switch.k", "name": "Küche Tresen ", "state": "on", "is_group": False, "members": [], "supports_brightness": False, "supports_color": False},
]


@pytest.fixture
def core(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.search.providers.homeassistant import HomeAssistantProvider as H
    done = []
    monkeypatch.setattr(H, "get_lights", lambda self: [dict(x) for x in LIGHTS])
    monkeypatch.setattr(H, "call_service", lambda self, d, s, data: done.append((s, data["entity_id"])) or True)
    c = RobotCore()
    c.done = done
    return c


@pytest.mark.parametrize("text,reply", [
    ("ist das Licht in der Küche an?", "Küche Tresen ist an."), ("Ist das Licht im Flur aus?", "Flur ist aus."),
    ("brennt im Bad noch Licht", "Bad ist an."), ("ist das Licht im Keller an?", "Im Keller kenne ich kein Licht. Schalten kann ich: Flur, Bad."),
])
def test_question_never_switches(core, text, reply):
    assert core._try_light_command(text, "Tobias") == reply and core.done == []


@pytest.mark.parametrize("text", ["mach überall das Licht aus außer im Flur", "alle Lichter aus bis auf den Flur", "Licht aus außer im Flur"])
def test_except_keeps_the_room(core, text):
    reply = core._try_light_command(text, "Tobias")
    assert "außer Flur" in reply and ("turn_off", "light.bad") in core.done and all(e != "light.flur" for _, e in core.done)


def test_plain_commands_still_work(core):
    assert core._try_light_command("mach das Licht im Flur an", "Tobias") == "Licht Flur an."
    assert core.done == [("turn_on", "light.flur")]


# ------------------------------------------------------------- Roboter

@pytest.fixture
def robots(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.robot_service import RobotService
    sent = []
    rs = [{"entity_id": "lawn_mower.r", "name": "Robert", "domain": "lawn_mower", "state": "docked"},
          {"entity_id": "vacuum.c", "name": "Carsten", "domain": "vacuum", "state": "cleaning"},
          {"entity_id": "vacuum.k", "name": "Krümel Knecht", "domain": "vacuum", "state": "docked"}]
    monkeypatch.setattr(RobotService, "list_robots_with_config", lambda self, cfg=None: [dict(r) for r in rs])
    monkeypatch.setattr(RobotService, "command", lambda self, e, c: sent.append((e, c)) or {"ok": True})
    monkeypatch.setattr(RobotService, "clean_segments", lambda self, body: sent.append((body["entity_id"], tuple(body["segments"]))) or {"ok": True})
    cfg = {"robots": {"vacuum_configs": {"vacuum.c": {"rooms": [{"id": 1, "name": "Bad"}]}, "vacuum.k": {"rooms": [{"id": 7, "name": "Küche"}]}}}}
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: cfg)
    c = RobotCore()
    c.sent = sent
    return c


def test_all_vacuums_home_not_the_mower(robots):
    reply = robots._try_robot_command("schick alle Saugroboter nach Hause", "Tobias")
    assert reply == "Carsten und Krümel Knecht fahren zurück zur Station."
    assert robots.sent == [("vacuum.c", "return_to_base"), ("vacuum.k", "return_to_base")]


def test_mower_still_goes_home(robots):
    assert "Robert" in robots._try_robot_command("schick den Mähroboter nach Hause", "Tobias")
    assert robots.sent == [("lawn_mower.r", "dock")]


def test_whole_house_with_both(robots):
    assert robots._try_robot_command("saug das ganze Haus", "Tobias").endswith("oder beide?") and robots.sent == []
    robots._try_robot_command("beide", "Tobias")
    assert robots.sent == [("vacuum.c", (1,)), ("vacuum.k", (7,))]


# ------------------------------------------------------------- Wecker verschieben

def _labels():
    from app.api.routers.timer import get_timer_status
    return [(t["label"], t["remaining_seconds"]) for t in get_timer_status()["timers"]]


def test_alarm_is_moved_not_doubled(core):
    core._try_timer_command_inner("weck mich morgen um halb sieben")
    if not _labels():
        pytest.skip("mehr als 24 Stunden entfernt")
    reply = core._try_timer_command_inner("verschieb den Wecker auf sieben")
    assert "07:00" in reply and "statt vorher 06:30" in reply
    assert [label for label, _ in _labels()] == ["Wecker 07:00"]


def test_timer_is_extended(core):
    core._try_timer_command_inner("stell einen Timer auf 10 Minuten")
    core._try_timer_command_inner("verlänger den Timer um 5 Minuten")
    [(label, left)] = _labels()
    assert 890 <= left <= 900
    assert core._try_timer_command_inner("verschieb den Wecker auf sieben") is None or len(_labels()) == 1


def test_nothing_to_move(core):
    assert core._try_timer_command_inner("verschieb den Wecker auf sieben") == "Es läuft gerade kein Wecker und kein Timer."


def test_claim_after_no_problem():
    assert claim("Kein Problem, ich habe das Licht im Flur bereits für dich angepasst.") == "licht_schalten"
    assert claim("Ich habe keine Lampe eingeschaltet.") is None


# ============================================================= Runde 5

from datetime import date, datetime, timedelta, timezone  # noqa: E402
from importlib import import_module  # noqa: E402
from types import SimpleNamespace  # noqa: E402

count = import_module("app.skills.056_countdown")
never = import_module("app.skills.004_never_mind")
two = import_module("app.skills.003_two_commands")
wake = import_module("app.skills.108_wake_up")
D = date(2026, 12, 23)


@pytest.mark.parametrize("text,out", [
    ("Silvester", "Bis Silvester sind es noch 8 Tage."), ("zum 5. März", "Bis zum 5. März sind es noch 72 Tage, also gut 10 Wochen."),
    ("Weihnachten", "Das ist schon morgen."), ("Ostern", "Bis Ostern sind es noch 95 Tage, also gut 13 Wochen."),
    ("zu meinem Geburtstag", "Bis zu deinem Geburtstag sind es noch 175 Tage, also gut 25 Wochen."),
    ("zu Linas Geburtstag", "Das ist heute!"), ("Montag", None), ("die Pizza fertig ist", None),
])
def test_countdown(text, out):
    hit = count.find_day(text, D, {"Tobias": (16, 6), "Lina": (23, 12)}, "Tobias")
    assert (count.answer(*hit, D) if hit else None) == out


def test_easter():
    assert [count.easter(y) for y in (2025, 2026, 2027, 2038)] == [date(2025, 4, 20), date(2026, 4, 5), date(2027, 3, 28), date(2038, 4, 25)]


@pytest.mark.parametrize("text,yes", [
    ("wie viele Tage noch bis Silvester?", True), ("wie lange ist das noch hin?", True), ("wie lange muss die in den Ofen?", False),
    ("wie lange sind wir noch unterwegs?", False),
])
def test_countdown_question(text, yes):
    assert bool(count._ASK.search(text)) is yes


@pytest.mark.parametrize("hour,text,out", [
    (13, "wann geht heute die Sonne unter?", "Heute geht die Sonne um 16:05 Uhr unter."),
    (18, "wann geht die Sonne unter?", "Heute ist sie schon untergegangen. Morgen geht sie gegen 16:06 Uhr unter."),
    (13, "wann wird es morgen hell?", "Morgen geht die Sonne gegen 08:40 Uhr auf."),
    (13, "wann kommt der Bus?", None),
])
def test_sun(hour, text, out):
    tz = timezone(timedelta(hours=1))
    now = datetime(2026, 12, 23, hour, 0, tzinfo=tz)
    state = {"attributes": {"next_setting": "2026-12-23T15:05:00+00:00" if hour < 16 else "2026-12-24T15:06:00+00:00", "next_rising": "2026-12-24T07:40:00+00:00"}}
    assert count.sun(text, state, now) == out


# ------------------------------------------------------------- Zurücknehmen

def _say(core, role, text, person="Tobias"):
    from app.database.db import get_connection
    with get_connection() as conn:
        conn.execute("INSERT INTO conversation_messages(role, person_name, message, created_at) VALUES (?,?,?,?)",
                     (role, person, text, datetime.now(timezone.utc).isoformat()))


def _run(skill, core, text):
    return skill._handle(SimpleNamespace(message=text, captured=text, person_name="Tobias", core=core, client_id=None))[0]


def test_never_mind_takes_it_off_the_list(core, monkeypatch):
    from app.services import sync_service
    items = [{"id": "1", "text": "Käse"}, {"id": "2", "text": "Deo"}]
    monkeypatch.setattr(sync_service, "list_items", lambda: list(items))
    monkeypatch.setattr(sync_service, "delete_item", lambda i: items.remove(next(x for x in items if x["id"] == i)))
    assert _run(never, core, "nein doch nicht") is None                      # nichts vorausgegangen
    _say(core, "assistant", "Auf die Einkaufsliste gesetzt: Käse.")
    assert _run(never, core, "nein doch nicht, wir haben noch welchen") == "Okay, Käse steht nicht mehr auf der Liste."
    assert [i["text"] for i in items] == ["Deo"]


def test_change_and_drop_timer(core):
    reply = core._try_timer_command_inner("stell einen Timer auf 5 Minuten für die Eier")
    _say(core, "assistant", reply)
    assert _run(never, core, "7") is None                                    # eine nackte Zahl reicht nicht
    reply = _run(never, core, "mach 7 draus")
    assert reply.startswith("Timer für") and "7 Minuten" in reply
    [(label, left)] = _labels()
    assert 415 <= left <= 420 and "Ei" in label
    _say(core, "assistant", reply)
    assert _run(never, core, "vergiss es") == "Okay, der Timer ist wieder aus." and _labels() == []


def test_talk_is_not_undone(core):
    _say(core, "assistant", "Das klingt nach einem schönen Plan.")
    assert _run(never, core, "nein doch nicht") is None


# ------------------------------------------------------------- Zwei Befehle

@pytest.fixture
def house(core, monkeypatch):
    from app.brain import command_tool
    monkeypatch.setattr(command_tool, "_house", lambda: ([("Krümel Knecht", ["Küche", "Bad"])], [], []))
    return core


@pytest.mark.parametrize("text,out", [
    ("Mach mal das Radio an und das Licht im Flur aus", ("Mach mal das Radio an", "das Licht im Flur aus")),
    ("Licht im Flur an und saug die Küche", ("Licht im Flur an", "saug die Küche")),
    ("stell einen Timer auf 5 Minuten und mach das Licht aus", ("stell einen Timer auf 5 Minuten", "mach das Licht aus")),
    ("mach das Licht im Flur und im Bad aus", None), ("saug und wisch die Küche", None), ("wir brauchen Milch und Eier", None),
    ("mach um 22 Uhr das Licht aus und das Radio an", None), ("erinnere mich an Licht aus und Radio aus", None),
    ("ist das Licht aus und das Radio an?", None), ("Lina und Jonas spielen", None),
])
def test_split(house, text, out):
    assert two.split(text, house) == out


# ------------------------------------------------------------- Wecken

def test_wake_up_dialog(core):
    assert _run(wake, core, "ich muss morgen früh raus") == wake.ASK
    _say(core, "assistant", wake.ASK)
    reply = _run(wake, core, "um 5")
    if reply is None:
        pytest.skip("mehr als 24 Stunden entfernt")
    assert "05:00" in reply and _labels()[0][0] == "Wecker 05:00"


def test_wake_up_with_time(core):
    assert _run(wake, core, "ich muss morgen um 6 aufstehen") == "Soll ich dich morgen um 06:00 Uhr wecken?"
    for t in ("ich muss morgen den Müll rausbringen", "ich muss mal raus", "muss ich morgen früh raus?"):
        assert _run(wake, core, t) is None


# ------------------------------------------------------------- Dazwischenfunken

@pytest.mark.parametrize("text", ["er hat mein Auto kaputt gefahren", "ich habe das Auto gewaschen", "wir fahren mit dem Auto nach Italien", "das Auto ist in der Werkstatt"])
def test_story_about_the_car_is_no_question(core, text):
    assert core._try_vehicle_query(text) is None


@pytest.mark.parametrize("text", ["mir ist kalt", "ist mir warm!", "was denkst du über Fußball?", "und über Fußball?", "wie findest du mein neues T-Shirt?"])
def test_feelings_and_opinions_get_no_table(core, text):
    assert core._try_template_search(text, "Tobias") == (None, None)


def test_common_knowledge_is_not_searched(core):
    assert core._COMMON.search("Papa, was ist ein Vulkan?") and core._COMMON.search("wie funktioniert eine Wärmepumpe?")
    assert not core._COMMON.search("was ist Trade Republic?") and not core._COMMON.search("was ist heute passiert?")


def test_stories_may_be_longer(core):
    assert core._tells_story("Erzähl mir eine Gutenachtgeschichte", []) and core._tells_story("noch eine", ["erzähl mir eine Geschichte"])
    assert not core._tells_story("noch eine", ["wir brauchen Milch"]) and not core._tells_story("die Geschichte war schön", [])


def test_removal_claim():
    assert claim("Alles klar, dann streiche ich den Käse wieder von der Liste.") is not None


# ============================================================= Runde 6

@pytest.mark.parametrize("text,out", [
    ("Sag mal Donaudampfschifffahrtsgesellschaft", "Donaudampfschifffahrtsgesellschaft!"), ("sag bitte hallo", "Hallo!"),
    ("sag mal ehrlich", None), ("sag mal, was machst du", None), ("sag Hallo zu Lina", None),
])
def test_say_it(core, text, out):
    assert _run(import_module("app.skills.175_say_it"), core, text) == out


def test_which_day_is_tomorrow(core):
    status = import_module("app.skills.160_home_status")
    days = [getattr(status, "_WEEKDAYS")[(datetime.now().weekday() + n) % 7] for n in (0, 1)]
    out = [_run(status, core, t) for t in ("Welcher Tag ist heute?", "Welcher Tag ist morgen?")]
    assert out[0].startswith("Heute ist") and out[1].startswith("Morgen ist") and days[1] in out[1]


def test_make_a_note(core):
    assert _run(import_module("app.skills.120_note"), core, "Mach eine Notiz: Reifen wechseln") == "Notiert: Reifen wechseln"


def test_repeating_reminder_is_honest(core):
    from app.brain import tools as T
    at = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%dT08:00")
    for text, once in (("Erinnere mich jeden Montag an den Müll", True), ("Erinnere mich Montag an den Müll", False)):
        r = T._reminder({"text": "Müll", "zeitpunkt": at}, T.ToolContext(person_name="Tobias", core=core, user_message=text))
        assert ("jeden Montag" in r) is once


def test_cosy_light():
    from app.services.light_words import plain
    assert plain("Stell das Licht im Wohnzimmer auf gemütlich") == "Stell das Licht im Wohnzimmer auf 30 Prozent"
    assert plain("es war gemütlich") == "es war gemütlich"


@pytest.mark.parametrize("text,yes", [
    ("Was habe ich heute auf dem Kalender, und muss ich einen Schirm mitnehmen?", True), ("Wie wird das Wetter und was soll ich anziehen?", True),
    ("Wie wird das Wetter heute und morgen?", False), ("Was steht heute und morgen an?", False),
])
def test_two_topics(core, text, yes):
    assert core._two_topics(text) is yes


def test_hollow_ending_is_dropped():
    from app.brain.reply_guard import Gate
    def through(t):
        g = Gate()
        return (g.push(t) + g.finish()).strip()
    assert through("Eins, zwei, drei. Soll ich noch etwas für dich tun?") == "Eins, zwei, drei."
    assert through("Hallo Jonas. Was hast du heute vor?") == "Hallo Jonas. Was hast du heute vor?"
    assert through("Kann ich dir helfen?") == "Kann ich dir helfen?"


@pytest.mark.parametrize("text,yes", [
    ("er hat mein Auto kaputt gefahren", False), ("ich mache heute Lasagne", False), ("mir ist kalt", False), ("der Müll stinkt", False),
    ("brauche ich morgen einen Schirm", True), ("wie voll ist der Akku", True), ("und wie ist das Wetter", True), ("zeig mir die Termine", True),
    ("Lädt das Auto", True), ("ich will wissen, wann der Müll kommt", True),
])
def test_lookup_only_for_questions(text, yes):
    from app.brain import tool_select as ts
    tools = [{"function": {"name": n}} for n in (ts.LOOKUP, "einkaufsliste_hinzufuegen")]
    assert (ts.LOOKUP in [t["function"]["name"] for t in ts.select(tools, text)]) is yes


def test_what_do_i_need_is_a_question():
    from app.brain import tool_select as ts
    assert "einkaufsliste_hinzufuegen" not in ts.wanted("das klingt gut, was brauche ich dafür?")
    assert "einkaufsliste_hinzufuegen" in ts.wanted("wir brauchen noch Milch")
