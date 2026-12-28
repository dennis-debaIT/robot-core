"""„Warum ging das Licht an?“: Anlass aus eigenen Befehlen und dem Protokoll von Home Assistant."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.modules.plus import why
from app.services import switch_log

NOW = datetime(2027, 3, 4, 20, 0, tzinfo=timezone(timedelta(hours=1)))
FLUR, LAMPE, TRESEN = "light.flur", "light.flur1", "switch.tresen"
ROBOT = "vacuum.willi"


def lamp(eid, name, members=(), state="on"):
    return {"entity_id": eid, "name": name, "state": state, "is_group": bool(members), "members": list(members)}


def ev(eid, state, at, **more):
    return {"entity_id": eid, "state": state, "when": at.astimezone(timezone.utc).isoformat(), **more}


@pytest.fixture()
def house(temp_db, monkeypatch):
    from app.modules.lights.service import LightService
    from app.search.providers.homeassistant import HomeAssistantProvider
    from app.services import premium, situation_service
    from app.services.robot_service import RobotService
    box = {"events": [], "plus": True}
    monkeypatch.setattr(LightService, "list_lights", lambda self, cfg: [lamp(FLUR, "Flur", (LAMPE,)), lamp(LAMPE, "Flur1"), lamp(TRESEN, "Tresenlicht ")])
    monkeypatch.setattr(HomeAssistantProvider, "_get", lambda self, path: box["events"])
    monkeypatch.setattr(RobotService, "list_robots_with_config", lambda self, cfg=None: [{"entity_id": ROBOT, "name": "Willi", "state": "cleaning"}, {"entity_id": "lawn_mower.max", "name": "Max", "state": "docked"}])
    monkeypatch.setattr(premium, "has", lambda f: box["plus"])
    monkeypatch.setattr(situation_service, "now_local", lambda: NOW)
    return box


def both(state, at, **more):
    """Wie Home Assistant es schreibt: erst die Lampe, dann ihre Gruppe."""
    return [ev(LAMPE, state, at, **more), ev(FLUR, state, at + timedelta(milliseconds=2), context_entity_id=LAMPE)]


def order(entity, at, kind, service="turn_on", who="", detail=""):
    from app.database.db import get_connection
    with get_connection() as conn:
        switch_log._table(conn)
        conn.execute("INSERT INTO switch_log(at, entity, service, kind, who, detail) VALUES (?,?,?,?,?,?)", (at.astimezone(timezone.utc).isoformat(), entity, service, kind, who, detail))


AT = NOW.replace(hour=18, minute=5)


@pytest.mark.parametrize("kind,who,detail,want", [
    ("habit", "", "Licht im Flur jeden Tag um 18:05 Uhr an.", "Das war ich, weil ihr mir diese Gewohnheit überlassen habt: Licht im Flur jeden Tag um 18:05 Uhr an."),
    ("holiday", "", "", "Urlaubsmodus"), ("watch", "", "Wenn Willi fertig ist, Licht an", "einen Auftrag: Wenn Willi fertig ist, Licht an."), ("plan", "", "", "für diese Uhrzeit geplant"),
    ("display", "", "", "am Display angetippt"), ("app", "Martina", "", "Das hat Martina in der App geschaltet."), ("app", "", "", "jemand in der App"),
    ("chat", "Tobias", "", "Darum hat Tobias mich gebeten."), ("chat", "", "", "Darum hat mich jemand gebeten.")])
def test_own_orders_name_their_reason(house, kind, who, detail, want):
    house["events"] = both("off", AT - timedelta(hours=3)) + both("on", AT)
    order(FLUR, AT - timedelta(seconds=1), kind, who=who, detail=detail)
    said = why.handle("Warum ging das Licht im Flur an?")
    assert said.startswith("Das Licht Flur ging um 18:05 Uhr an. ") and want in said


def test_an_order_for_something_else_does_not_count(house):
    house["events"] = both("off", AT - timedelta(hours=3)) + both("on", AT)
    order(TRESEN, AT, "habit"), order(FLUR, AT, "chat", "turn_off"), order(FLUR, AT - timedelta(minutes=5), "chat")
    assert "Schalter an der Wand" in why.handle("Wieso ist das Flurlicht an?")


@pytest.mark.parametrize("more,want", [({"context_event_type": "automation_triggered", "context_name": "Abendlicht"}, "die Automation „Abendlicht“"), ({"context_user_id": "u1"}, "über Home Assistant, aber nicht von mir"),
                                       ({}, "Schalter an der Wand")])
def test_reasons_outside_erika(house, more, want):
    house["events"] = both("off", AT - timedelta(hours=3)) + both("on", AT, **more)
    assert want in why.handle("Wer hat das Licht im Flur angemacht?")


def test_lamp_that_only_came_back(house):
    house["events"] = both("on", AT - timedelta(hours=3)) + both("unavailable", AT - timedelta(minutes=2)) + both("on", AT)
    assert "ohne Strom" in why.handle("Warum ist das Licht im Flur angegangen?")


def test_always_off_after_the_same_time(house):
    rows = []
    for h, s in ((10, 307), (12, 305), (15, 308), (17, 307)):
        rows += [ev(TRESEN, "on", NOW.replace(hour=h)), ev(TRESEN, "off", NOW.replace(hour=h) + timedelta(seconds=s))]
    house["events"] = rows
    assert "immer wieder nach etwa 5 Minuten" in why.handle("Warum geht das Tresenlicht immer wieder aus?")
    house["events"] = rows[:4]
    assert "immer wieder" not in why.handle("Warum ging das Tresenlicht aus?")


def test_time_and_missing_events(house):
    house["events"] = both("off", AT - timedelta(hours=9)) + both("on", AT - timedelta(hours=8)) + both("off", AT - timedelta(hours=2)) + both("on", AT)
    assert "um 10:05 Uhr an" in why.handle("Warum ging um 10 Uhr das Licht im Flur an?")
    assert "kein Licht angegangen (Flur)" in why.handle("Warum ging um 14 Uhr das Licht im Flur an?")
    assert "kenne ich kein Licht" in why.handle("Warum ging das Licht im Keller an?")
    house["events"] = []
    assert "über zwei Tagen an" in why.handle("Warum brennt das Licht im Flur?")
    house["events"] = None
    assert "antwortet nicht" in why.handle("Warum brennt das Licht im Flur?")


def test_robot_with_a_break_for_water_is_one_job(house):
    house["events"] = [ev(ROBOT, "cleaning", AT), ev(ROBOT, "docked", AT + timedelta(minutes=20)), ev(ROBOT, "cleaning", AT + timedelta(minutes=24))]
    assert "Willi ist um 18:05 Uhr losgefahren. Von mir kam kein Auftrag." in why.handle("Warum saugt Willi gerade?")
    order(ROBOT, AT - timedelta(seconds=40), "app", "vacuum_clean_segment", "Martina")
    assert why.handle("Wer hat Willi gestartet?").endswith("Das hat Martina in der App gestartet.")
    assert "Willi" in why.handle("Warum fährt er denn jetzt los?")
    house["events"] = []
    assert why.handle("Warum mäht Max?") == "In dieser Zeit ist Max nicht losgefahren."


@pytest.mark.parametrize("text", ["Warum geht das Licht nicht an?", "Warum kannst du das Licht nicht ausschalten?", "Wer hat das Licht erfunden?", "Warum ist der Himmel blau?", "Wer ist an der Tür?", "Mach das Licht aus",
                                  "Warum ist der Fernseher an?", "Warum geht die Sonne aus?", "Wer saugt schneller?", "Warum geht das Licht an, wenn ich komme?", "Warum steht der Roboter?", "Wer fährt heute die Kinder?", "Warum läuft die Nase?"])
def test_other_questions_go_elsewhere(house, text):
    assert why.handle(text) is None


def test_free_edition_gets_no_answer_from_the_log(house):
    house["plus"] = False
    house["events"] = both("on", AT)
    assert "Erika Plus" in why.handle("Warum ging das Licht im Flur an?") and why.handle("Warum hast du das Licht ausgemacht?") is None


def test_orders_are_written_down_with_their_origin(temp_db, monkeypatch):
    from app.search.providers import homeassistant as H
    monkeypatch.setattr(H.http_pool, "request", lambda *a, **k: (200, {}, b"[]"))
    ha = H.HomeAssistantProvider("http://ha.local:8123", "t")
    with switch_log.because("habit", "Flur abends an"):
        assert ha.call_service("light", "turn_on", {"entity_id": [FLUR, LAMPE]})
    ha.call_service("light", "turn_off", {"entity_id": FLUR}), ha.call_service("button", "press", {"entity_id": "button.x"}), ha.call_service("light", "turn_off", {})
    from app.modules.lights.router import control_ha_light
    from app.modules.lights.service import LightService
    monkeypatch.setattr(LightService, "__init__", lambda self: setattr(self, "ha", ha))
    control_ha_light({"entity_id": FLUR, "service": "turn_on"})
    now = datetime.now(timezone.utc)
    got = [(r["entity"], r["service"], r["kind"], r["detail"]) for r in switch_log.rows({FLUR, LAMPE, "button.x"}, now - timedelta(minutes=1), now)]
    assert got == [(FLUR, "turn_on", "habit", "Flur abends an"), (LAMPE, "turn_on", "habit", "Flur abends an"), (FLUR, "turn_off", "erika", ""), (FLUR, "turn_on", "display", "")]


def test_a_broken_log_never_stops_the_light(temp_db, monkeypatch):
    from app.search.providers import homeassistant as H
    monkeypatch.setattr(H.http_pool, "request", lambda *a, **k: (200, {}, b"[]"))
    monkeypatch.setattr(switch_log, "_table", lambda conn: 1 / 0)
    assert H.HomeAssistantProvider("http://ha.local:8123", "t").call_service("light", "turn_on", {"entity_id": FLUR}) is True


def test_skill_answers(house):
    from importlib import import_module
    house["events"] = both("off", AT - timedelta(hours=3)) + both("on", AT)
    skill = import_module("app.skills.010_why_switched").SKILL
    ctx = SimpleNamespace(message="Erika, warum ging das Licht im Flur an?")
    assert skill.can_handle(ctx) and "18:05" in skill.handle(ctx)[0]


@pytest.mark.parametrize("seconds,want", [
    ([1120, 308, 4950, 994, 308, 308, 471, 308, 441, 447, 308, 360, 308, 308, 581], 5),       # Melder mit fünf Minuten, Bewegung verlängert
    ([308, 309, 307], 5), ([60, 61, 60], 1), ([300, 1200, 640, 90, 2000], None), ([308, 308], None), ([10, 11, 10, 9], None)])
def test_motion_light_is_recognised_by_its_shortest_time(seconds, want):
    from datetime import datetime, timedelta, timezone
    from app.modules.plus import why
    at, events = datetime(2027, 1, 4, 8, tzinfo=timezone.utc), []
    for s in seconds:
        events += [{"entity_id": "light.a", "state": "on", "at": at}, {"entity_id": "light.a", "state": "off", "at": at + timedelta(seconds=s)}]
        at += timedelta(seconds=s + 100)
    assert why._pattern(events, "light.a") == want
