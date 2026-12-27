"""Auswertung der Fahrten: Räume, Zeiträume, freie und Plus-Fragen."""
from datetime import datetime, timedelta
from importlib import import_module

import pytest

from app.modules.robots import eta as E
from app.modules.robots import history as H
from app.modules.robots import pace
from app.skills.base import SkillContext

skill = import_module("app.skills.135_robot_history")
R1 = {"entity_id": "vacuum.a", "name": "Max", "domain": "vacuum", "base_state": "docked"}
CFG = {"robots": {"vacuum_configs": {"vacuum.a": {"rooms": [{"id": 1, "name": "Küche"}, {"id": 2, "name": "Flur"}, {"id": 3, "name": "Bad"}]}}}}


def _run(start, minutes, rooms, planned=None, mode="sweeping", area=10.0, pause=0.0):
    return {"start": start, "end": start + timedelta(minutes=minutes), "running": False, "kind": "room", "mode": mode, "cycles": 1,
            "rooms": rooms, "planned": planned or [], "pause_s": pause,
            "detail": {"passes": [], "area": area, "complete": True, "route": "", "custom": False}}


@pytest.fixture
def ask(temp_db, monkeypatch):
    from app.brain.tools import local_tz
    from app.integrations.robot_core import RobotCore
    from app.modules.robots import history
    from app.services import equipment, premium
    monkeypatch.setattr(equipment, "config", lambda: CFG)
    monkeypatch.setattr(equipment, "robots", lambda cfg, domain="vacuum": [R1] if domain == "vacuum" else [])
    monkeypatch.setattr(history, "catch_up", lambda eid: 0)
    E.remember_rooms("vacuum.a", {1: "Küche", 2: "Flur", 3: "Badezimmer"})      # in Erika heißt Raum 3 „Bad“
    monkeypatch.setattr(premium, "has", lambda f: True)
    noon = datetime.now(local_tz()).replace(hour=12, minute=0, second=0, microsecond=0)
    base = noon - timedelta(days=1)
    E.store_runs("vacuum.a", [
        _run(base - timedelta(days=9), 20, {"Raum 3": 900.0}, mode="mopping", area=3.0),             # vor dem Umbenennen
        _run(base, 30, {"Flur": 180.0, "Küche": 1500.0}, ["Küche"], "sweeping_and_mopping"),
        _run(base + timedelta(hours=2), 15, {"Küche": 800.0}, ["Küche"]),
        _run(base + timedelta(hours=4), 2, {"Flur": 100.0}, ["Flur"]),                               # gleich abgebrochen
    ])

    def _ask(text):
        ctx = SkillContext.__new__(SkillContext)
        ctx.message, ctx.captured, ctx.core, ctx.person_name = text, text, RobotCore.__new__(RobotCore), None
        return skill._handle(ctx)[0]
    return _ask


def test_transit_and_aborted_runs_do_not_count_as_cleaned():
    assert H.rooms_done({"rooms": {"Flur": 180.0, "Küche": 1500.0}, "planned": ["Küche"]}) == ["Küche"]
    assert H.rooms_done({"rooms": {"Flur": 180.0, "Küche": 1500.0}, "planned": []}) == ["Küche"]
    assert H.rooms_done({"rooms": {"Flur": 100.0}, "planned": ["Bad"]}) == []


def test_last_time_per_room_and_mode(ask):
    assert "Die Küche hat Max zuletzt gestern um 14:00 Uhr gesaugt." == ask("Wann wurde die Küche zuletzt gesaugt?")
    assert "gestern um 12:00 Uhr gesaugt und gewischt" in ask("Wann hat Max zuletzt die Küche gewischt?")
    assert "Das Bad hat Max zuletzt" in ask("Wann wurde das Bad zuletzt gewischt?")       # „Raum 3“ heißt heute Bad
    assert "von keinem Roboter" in ask("Wann wurde der Flur zuletzt gewischt?")


def test_periods(ask):
    said = ask("Wie oft hat Max gestern geputzt?")
    assert said == "Gestern hat Max zweimal geputzt."
    said = ask("Was hat Max gestern gemacht?")
    assert "zweimal" in said and "45 Minuten" in said and "20 m²" in said and "Küche (zweimal)" in said and "Flur" not in said
    assert ask("Was hat Max heute gemacht?") == "Max hat heute nicht geputzt."


def test_longest_not_cleaned(ask):
    said = ask("Welcher Raum wurde am längsten nicht geputzt?")
    assert ".." not in said
    assert said.startswith("Am längsten nicht geputzt wurde das Bad") and "Für Flur habe ich gar keinen Eintrag" in said


def test_free_tier_gets_today_and_last_but_no_review(ask, monkeypatch):
    from app.services import premium
    monkeypatch.setattr(premium, "has", lambda f: False)
    assert "gestern" in ask("Wann wurde die Küche zuletzt gesaugt?")
    assert "heute" in ask("Was hat Max heute gemacht?")
    assert ask("Wie oft hat Max diese Woche geputzt?") == premium.TEXT["robot_history"][0]


@pytest.mark.parametrize("text", [
    "Wann habe ich zuletzt die Küche geputzt?", "Wann hat Lina zuletzt die Küche geputzt?", "Wie lange braucht Max noch?",
    "Wie oft hat Lina diese Woche gesaugt?", "Was hat Lina heute gemacht?", "Wie lange dauert der Film?", "Saug die Küche",
    "Wann war Max zuletzt unterwegs?", "Wie lange dauert es, ein Ei zu kochen?"])
def test_other_questions_stay_with_their_skills(ask, text):
    assert ask(text) is None


def test_usual_duration_uses_the_learned_estimate(ask, monkeypatch):
    monkeypatch.setattr(E.EtaService, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(E.EtaService, "preview", lambda self, eid, seg, mode, cycles: {"available": seg == [1], "remaining_min": 25})
    cfg = CFG["robots"]["vacuum_configs"]["vacuum.a"]
    monkeypatch.setitem(cfg, "modes", [{"key": "sweeping"}, {"key": "sweeping_and_mopping"}])
    assert ask("Wie lange braucht Max für die Küche?") == "Max braucht für die Küche meistens etwa 30 Minuten bei „saugen und wischen“; 15 Minuten bei „saugen“."
    assert ask("Wie lange dauert das Bad normalerweise?") == "Max braucht für das Bad etwa 20 Minuten, bei „wischen“."
    assert "noch keine Erfahrungswerte" in ask("Wie lange braucht Max für den Flur?")


def test_renamed_rooms_keep_their_history(temp_db):
    base = datetime.now().astimezone() - timedelta(days=1)
    E.remember_rooms("vacuum.a", {4: "Büro"})
    E.store_runs("vacuum.a", [_run(base, 20, {"Büro": 900.0, "Raum 4": 60.0}, ["Büro"])])
    E.remember_rooms("vacuum.a", {4: "Arbeitszimmer"})
    run = E.load_runs("vacuum.a")[0]
    assert run["planned"] == ["Arbeitszimmer"] and run["rooms"] == {"Arbeitszimmer": 960.0}


def test_runs_without_area_do_not_distort_the_usual_duration():
    run = {"rooms": ["Küche"], "mode": "mopping_after_sweeping", "wet": True, "dry": True, "deep": False}
    unclear, once = {**run, "passes": None, "minutes": 60}, {**run, "passes": 1, "minutes": 28}
    assert H.usual([unclear, unclear, once], ["Küche"]) == [("erst saugen, dann wischen", 28, 1)]
    assert H.usual([unclear], ["Küche"]) == [("erst saugen, dann wischen", 60, 1)]


def test_room_sizes_are_derived_from_combined_runs():
    runs = [{"planned": p, "cycles": 1, "detail": {"area": a, "complete": True}} for p, a in
            ((["Bad"], 3), (["Bad", "Flur"], 10), (["Bad", "Flur", "Büro"], 16))]
    areas = pace.plan_areas(runs, pace.room_areas(runs))
    assert areas["Flur"] == 7 and areas["Büro"] == 6
    assert pace.plan_area(areas, ["Flur", "Büro"]) == 13


def test_overlapping_old_fragments_are_ignored_in_both_directions(temp_db):
    base = datetime.now().astimezone() - timedelta(hours=5)
    old = {k: v for k, v in _run(base, 19, {"Küche": 900.0}).items() if k != "detail"}
    E.store_runs("vacuum.a", [old, _run(base + timedelta(seconds=30), 18, {"Küche": 900.0})])
    assert len(E.load_runs("vacuum.a")) == 1


def test_running_robot_is_not_called_idle(ask, monkeypatch):
    from app.services import equipment
    monkeypatch.setattr(equipment, "robots", lambda cfg, domain="vacuum": [{**R1, "base_state": "cleaning"}] if domain == "vacuum" else [])
    said = ask("Welche Räume hat Max heute gesaugt?")
    assert said.startswith("Max ist gerade noch unterwegs") and "nicht gesaugt" not in said
    monkeypatch.setattr(H, "load", lambda r: [])                 # frisch eingerichtet, noch keine Fahrt aufgezeichnet
    assert ask("Welche Räume hat Max heute gesaugt?") == "Max ist gerade noch unterwegs, die Räume trage ich erst am Ende ein."
