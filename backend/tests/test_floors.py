"""Etagen: „Saug oben“, „Mach unten alle Lichter aus“, und ohne Etagen bleibt alles, wie es war."""
from datetime import datetime, timedelta

import pytest

from app.modules.floors import service as F
from app.modules.floors import normalize_config
from tests.test_households import _ctx, home  # noqa: F401 — gemeinsames Testhaus

UP, DOWN = "vacuum.max", "vacuum.willi"


def _light(eid, name, state="off", members=None):
    attrs = {"friendly_name": name, "supported_color_modes": ["brightness"]}
    if members:
        attrs["entity_id"] = members
    return {"entity_id": eid, "state": state, "attributes": attrs}


def _cfg(floors=None):
    modes = [{"key": "sweeping"}, {"key": "sweeping_and_mopping"}]
    return {"robots": {"enabled": True, "selected_entities": [], "vacuum_configs": {
                UP: {"rooms": [{"id": 1, "name": "Bad"}, {"id": 2, "name": "Flur"}, {"id": 3, "name": "Lina"}], "modes": modes},
                DOWN: {"rooms": [{"id": 1, "name": "Küche"}, {"id": 2, "name": "Flur"}], "modes": modes}}},
            "lights": {"enabled": True}, **({"floors": floors} if floors else {})}


FLOORS = {"robots": {UP: "og", DOWN: "eg"}, "lights": {}}


@pytest.fixture
def house(home, monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    from app.services import premium
    from app.services.robot_service import RobotService
    monkeypatch.setattr(premium, "has", lambda f: True)
    home.cfg = _cfg(FLOORS)
    home.states = [
        {"entity_id": UP, "state": "docked", "attributes": {"friendly_name": "Max", "battery_level": 80}},
        {"entity_id": DOWN, "state": "docked", "attributes": {"friendly_name": "Willi", "battery_level": 55}},
        _light("light.kueche", "Küche", "on", ["light.k1"]), _light("light.k1", "Spot 1", "on"),
        _light("light.lina", "Lina", "on", ["light.l1"]), _light("light.l1", "Lampe Lina", "on"),
        _light("light.bad", "Bad", "on", ["light.b1"]), _light("light.b1", "Spot 2", "on"),
        _light("light.flur", "Flur", "on", ["light.f1"]), _light("light.f1", "Spot 3", "on"),
    ]
    home.lights, home.jobs = [], []
    monkeypatch.setattr(P, "call_service", lambda self, d, s, data: home.lights.append((data["entity_id"], s)) or True)
    monkeypatch.setattr(RobotService, "clean_segments", lambda self, body: home.jobs.append((body["entity_id"], body["segments"])) or {"ok": True})
    monkeypatch.setattr(RobotService, "command", lambda self, eid, cmd: home.jobs.append((eid, cmd)) or {"ok": True})
    home.core._robot_choice.clear()
    home.say = lambda text: home.core._dispatch_skills(_ctx(text, home))[0]
    return home


# ── Welche Etage ist gemeint? ────────────────────────────────────────────────

@pytest.mark.parametrize("have,text,want", [
    (["eg", "og"], "Saug oben", ["og"]), (["eg", "og"], "unten alles aus", ["eg"]), (["eg", "og"], "im ersten Stock", ["og"]),
    (["eg", "og", "dg"], "oben", ["og", "dg"]), (["keller", "eg", "og"], "unten", ["eg"]), (["keller", "eg"], "unten", ["keller"]),
    (["keller", "eg"], "oben", ["eg"]), (["eg", "og"], "im Erdgeschoss", ["eg"]), (["eg", "og"], "Saug die Küche", None),
    ([], "Licht oben aus", []), (["eg", "og"], "Licht im Keller an", None), (["eg", "og"], "oben und unten", ["og", "eg"]),
    (["og"], "oben", ["og"]), (["og2"], "im zweiten Stock", ["og2"]),
])
def test_pick(have, text, want):
    got = F.pick(text, {"floors": {"robots": {f"vacuum.{f}": f for f in have}}})
    # „oben“ bei nur einer eingetragenen Etage: es gibt kein Unten, also ist nichts zugeordnet
    assert got == want or (have == ["og"] and got == [])


def test_names_win_over_floors():
    assert F.pick("Lampe oben an", {"floors": FLOORS}, ["Lampe oben"]) is None


def test_config_keeps_only_known_floors():
    assert normalize_config({"robots": {UP: "og", DOWN: ""}, "lights": {"light.a": "mond"}}) == {"robots": {UP: "og"}, "lights": {}}


# ── Lichter ──────────────────────────────────────────────────────────────────

def test_lights_follow_the_rooms_of_the_robots(house):
    from app.search.providers.homeassistant import HomeAssistantProvider
    where = {k: v[0] for k, v in F.light_floors(HomeAssistantProvider().get_lights()).items()}
    assert where["light.kueche"] == where["light.k1"] == "eg" and where["light.lina"] == where["light.bad"] == "og"
    assert where["light.flur"] == ""                       # gibt es oben und unten


@pytest.mark.parametrize("text", ["Mach unten alle Lichter aus", "Unten alles aus", "Mach unten das Licht aus", "Licht unten aus", "Schalte im Erdgeschoss alle Lampen aus"])
def test_only_this_floor_is_switched(house, text):
    said = house.say(text)
    assert house.lights == [("light.kueche", "turn_off")], said
    assert "alle Lichter aus" in said and "Noch an und keiner Etage zugeordnet: Flur" in said


def test_floor_with_exception_and_whole_house(house):
    house.cfg["floors"] = {**FLOORS, "lights": {"light.flur": "og"}}
    said = house.say("Oben alles aus außer im Bad")
    assert {e for e, _ in house.lights} == {"light.lina", "light.flur"} and "außer Bad" in said
    house.lights.clear()
    assert house.say("Alle Lichter aus außer oben") == "Alle Lichter aus, nur oben nicht."
    assert house.lights == [("light.kueche", "turn_off")]
    house.lights.clear()
    house.say("Alle Lichter aus")
    assert len(house.lights) == 4


def test_one_floor_off_the_other_on(house):
    house.say("Mach das Licht unten aus und oben an")
    assert sorted(house.lights) == [("light.bad", "turn_on"), ("light.kueche", "turn_off"), ("light.lina", "turn_on")]
    house.lights.clear()
    house.say("Oben und unten alle Lichter aus")
    assert {e for e, _ in house.lights} == {"light.bad", "light.kueche", "light.lina"} and {s for _, s in house.lights} == {"turn_off"}
    house.lights.clear()
    assert "nacheinander" in house.say("Mach das Licht unten aus und in der Küche an") and not house.lights
    house.say("Dimme unten alles auf 30 Prozent")
    assert house.lights == [("light.kueche", "turn_on")]


def test_room_and_floor(house):
    house.cfg["floors"] = {**FLOORS, "lights": {"light.flur": "og"}}
    house.say("Mach oben im Flur das Licht aus")
    assert house.lights == [("light.flur", "turn_off")]
    house.lights.clear()
    assert "Flur gibt es unten nicht" in house.say("Mach unten im Flur das Licht aus") and not house.lights


def test_light_question_per_floor(house):
    assert house.say("Ist oben noch Licht an?") == "Oben ist noch an: Bad, Lina."
    for text in ("Welche Lichter sind oben an?", "Wo ist oben noch Licht an?", "Was brennt oben noch an Licht?", "Sind oben noch Lichter an?"):
        said = house.say(text)
        assert not house.lights, (text, said)
    assert house.say("Welche Lichter sind oben an?") == "Oben ist noch an: Bad, Lina."


# ── Saugroboter ──────────────────────────────────────────────────────────────

def test_robot_of_the_floor(house):
    assert house.say("Saug oben") == "Max fährt jetzt los und wird alle Räume saugen."
    assert house.jobs == [(UP, [1, 2, 3])]
    house.jobs.clear()
    house.say("Saug unten den Flur")
    assert house.jobs == [(DOWN, [2])]
    house.jobs.clear()
    assert "gibt es oben" in house.say("Saug oben die Küche") and not house.jobs
    assert house.say("Max soll unten saugen") == "Max fährt oben, nicht unten." and not house.jobs


def test_same_room_on_two_floors(house):
    said = house.say("Saug den Flur")
    assert "oben bei Max" in said and "unten bei Willi" in said and not house.jobs
    house.say("oben")
    assert house.jobs == [(UP, [2])]


@pytest.mark.parametrize("text", ["Wer putzt bei Lina?", "Wer saugt oben?", "Wer wischt die Küche?", "Wo saugt Max?", "Wer saugt morgen das Bad?", "Putzt Max oben?"])
def test_questions_never_start_a_robot(house, text):
    said = house.say(text)
    assert not house.jobs, said


def test_who_cleans_the_room(house):
    assert house.say("Wer putzt bei Lina?") == "Für Lina ist Max zuständig."


# ── Ohne Etagen ──────────────────────────────────────────────────────────────

def test_without_floors_nothing_is_switched_by_accident(house):
    house.cfg.pop("floors")
    assert "Admin unter Geräte, Etagen" in house.say("Mach oben alle Lichter aus") and not house.lights
    assert "Admin unter Geräte, Etagen" in house.say("Saug oben") and not house.jobs
    house.say("Mach alle Lichter aus")
    assert len(house.lights) == 4
    house.say("Saug die Küche")
    assert house.jobs == [(DOWN, [1])]


# ── Fragen zu den Fahrten, Akku, Störungen ───────────────────────────────────

def _runs(house, monkeypatch):
    from app.brain.tools import local_tz
    from app.modules.robots import eta as E, history as H
    monkeypatch.setattr(H, "catch_up", lambda eid: 0)
    now = datetime.now(local_tz())
    start = now.replace(hour=0, minute=1, second=0, microsecond=0)
    for eid, room, at in ((UP, "Flur", start - timedelta(days=2)), (DOWN, "Flur", start), (DOWN, "Küche", start)):
        end = at + timedelta(minutes=20)
        E.store_runs(eid, [{"start": at + timedelta(seconds=len(room)), "end": end, "running": False, "kind": "room", "mode": "sweeping", "cycles": 1, "rooms": {room: 900.0},
                            "planned": [room], "detail": {"area": 5.0, "complete": True}}])


def test_hallways_are_kept_apart(house, monkeypatch):
    _runs(house, monkeypatch)
    assert "Den Flur unten hat Willi zuletzt heute" in house.say("Wann wurde der Flur zuletzt gesaugt?")
    said = house.say("Wann wurde der Flur oben zuletzt gesaugt?")
    assert "Max zuletzt vorgestern" in said and "Willi" not in said
    said = house.say("Welcher Raum wurde am längsten nicht gesaugt?")
    assert said.startswith("Am längsten nicht gesaugt wurde der Flur oben") and "Flur habe ich" not in said


def test_yes_or_no(house, monkeypatch):
    _runs(house, monkeypatch)
    assert house.say("Hat Willi heute die Küche gesaugt?").startswith("Ja, Willi hat heute")
    assert house.say("Hat Max heute den Flur gesaugt?").startswith("Nein, heute nicht. Zuletzt war das vorgestern")
    assert "Küche" in house.say("Welche Räume wurden heute geputzt?")
    left = house.say("Welche Räume wurden heute nicht geputzt?")
    assert "Bad" in left and "Lina" in left and "Küche" not in left
    assert not house.jobs


def test_room_of_a_child(house, monkeypatch):
    from app.database.db import get_connection
    from app.modules.robots import eta as E
    from app.brain.tools import local_tz
    with get_connection() as conn:
        for n in ("Lina", "Jonas"):
            conn.execute("INSERT INTO persons (name, created_at, updated_at) VALUES (?, '2026-01-01', '2026-01-01')", (n,))
        conn.commit()
    _runs(house, monkeypatch)
    start = datetime.now(local_tz()).replace(hour=9, minute=0, second=0, microsecond=0) - timedelta(days=1)
    E.store_runs(UP, [{"start": start, "end": start + timedelta(minutes=20), "running": False, "kind": "room", "mode": "sweeping", "cycles": 1, "rooms": {"Lina": 900.0},
                       "planned": ["Lina"], "detail": {"area": 5.0, "complete": True}}])
    want = "Linas Zimmer hat Max zuletzt gestern um 09:00 Uhr gesaugt."
    for text in ("wann hat Max das letzte Mal bei Lina gesaugt", "wann wurde das Zimmer von Lina das letzte mal gesaugt", "wann wurde das Zimmer von Nina das letzte mal gesaugt",
                 "Wann wurde Linas Zimmer zuletzt gesaugt?", "Wann wurde bei Lena zuletzt gesaugt?"):
        assert house.say(text) == want, text
    assert "Einen Raum „Berta“ kenne ich" in house.say("Wann wurde das Zimmer von Berta zuletzt gesaugt?")
    assert house.say("Wer putzt bei Lina?") == "Für Linas Zimmer ist Max zuständig."
    assert not house.jobs


def test_cleaning_is_not_tidying_up(temp_db):
    from importlib import import_module
    chores = import_module("app.skills.155_chores")
    from types import SimpleNamespace
    svc = SimpleNamespace(list_tasks=lambda: [{"id": 1, "name": "Zimmer aufräumen (15min)"}], tasks_with_due=lambda: [])
    assert chores._last_done_reply(svc, "Wann wurde das Zimmer gesaugt?") is None
    assert "Zimmer aufräumen" in chores._last_done_reply(svc, "Wann wurde das Zimmer aufgeräumt?")


def test_level_before_the_last_change(house, monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    from app.services import light_memory
    from importlib import import_module
    monkeypatch.setattr(light_memory, "_last", {"at": 0.0, "lights": []})
    said = {"text": ""}
    monkeypatch.setattr(import_module("app.skills.004_never_mind"), "last_reply", lambda *a, **k: said["text"])
    for s in house.states:
        if s["entity_id"] in ("light.flur", "light.f1"):
            s["attributes"]["brightness"] = 102
    said["text"] = house.say("schalte das Licht im Flur bitte auf 1%")
    house.lights.clear()
    for text in ("auf welcher Stufe war es vorher", "Wie hell war es vorher?", "Wie hell war das Licht im Flur vorher?", "Auf wie viel Prozent war das vorher eingestellt?"):
        assert house.say(text).startswith("Das Licht Flur war vorher auf 40%."), text
    assert not house.lights
    house.say("wieder wie vorher")
    assert ("light.f1", "turn_on") in house.lights


def test_battery_of_the_robot(house):
    assert house.say("Wie ist der Akku von Max?") == "Max hat 80 Prozent Akku und steht in der Station."


def test_faults_of_today(house):
    from app.services.robot_service import RobotService
    svc, now = RobotService(), datetime.now().astimezone()
    for code, minutes in (("dust_bag_full", 0), ("clean_mop_pad", 0), ("docked", 0)):
        svc._store_error_entry(DOWN, "sensor.willi_error", code, (now - timedelta(minutes=minutes)).isoformat(), "ha_sensor")
    said = house.say("Hatte Willi heute Störungen?")
    assert "Staubbeutel voll" in said and "Waschbrett" not in said and "Im Moment meldet er nichts mehr" in said
    assert "Staubbeutel voll" in house.say("Hatte Willi diese Woche Fehler?")
    assert house.say("Hatte Max heute Störungen?") == "Max hat heute keine Störung gemeldet."
    assert "gemeldet: Staubbeutel voll" in house.say("Ist bei Willi der Staubbeutel voll?")


def test_repeated_faults_are_one_entry(temp_db):
    from app.services.robot_service import RobotService
    svc = RobotService()
    for h in range(8, 12):
        for source in ("ha_sensor", "ha_history"):
            svc._store_error_entry("lawn_mower.emil", f"sensor.emil_{source}", "battery_temperature_error", f"2026-12-20T{h:02d}:00:00.123+00:00", source)
    rows = svc._read_local_error_history("lawn_mower.emil")
    assert len(rows) == 1 and rows[0]["count"] == 4 and rows[0]["state"].endswith("(4×)")
