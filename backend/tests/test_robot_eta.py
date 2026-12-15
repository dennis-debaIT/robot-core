"""Restlaufzeit der Saugroboter (app/modules/robots/eta.py)."""
import importlib
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.modules.robots import eta as E

T0 = datetime(2026, 12, 14, 17, 0, tzinfo=timezone.utc)


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def _kitchen_job(offset: float, sweep: float = 19, mop: float = 37):
    """Wie Krümel am 14.12.: Küche saugen → Station (~40 s) → Küche wischen → Station."""
    status = [
        (at(offset), "room_cleaning"),
        (at(offset + sweep), "returning"),
        (at(offset + sweep + 0.7), "charging"),
        (at(offset + sweep + 1), "room_cleaning"),
        (at(offset + sweep + 1 + mop), "returning"),
        (at(offset + sweep + 2 + mop), "charging"),
        (at(offset + sweep + 60 + mop), "idle"),
    ]
    rooms = [
        (at(offset), "Flur"),                    # Station steht im Flur → Durchfahrt
        (at(offset + 1.5), "Küche"),
        (at(offset + sweep), "Flur"),
        (at(offset + sweep + 1.5), "Küche"),
        (at(offset + sweep + 1 + mop), "Flur"),
    ]
    return status, rooms


def _many(n: int, mode: str = "mopping_after_sweeping"):
    status, rooms = [], []
    for k in range(n):
        s, r = _kitchen_job(k * 300)
        status += s
        rooms += r
    modes = [(at(-10), mode)]
    return status, rooms, modes


def test_mid_stop_is_part_of_one_job_and_transit_room_ignored():
    status, rooms = _kitchen_job(0)
    jobs = E.split_jobs(status, rooms, at(200))
    assert len(jobs) == 1
    job = jobs[0]
    assert not job["running"]
    assert round((job["end"] - job["start"]).total_seconds() / 60) == 58   # bis Ankunft an der Station
    assert set(E.cleaned_rooms(job)) == {"Küche"}                          # Flur = Durchfahrt
    assert job["kind"] == "room"


def test_job_is_running_during_mid_stop():
    status, rooms = _kitchen_job(0)
    now = at(19.8)                                # steht gerade an der Station
    jobs = E.split_jobs([s for s in status if s[0] <= now], [r for r in rooms if r[0] <= now], now)
    assert jobs[-1]["running"]


def test_same_job_estimate_uses_typical_duration():
    status, rooms, modes = _many(5)
    prof = E.learn_profile(E.split_jobs(status, rooms, at(5 * 300), modes))
    assert prof["jobs"] == 5
    # neue Küchenreinigung, 20 Min gelaufen
    s, r = _kitchen_job(2000)
    now = at(2020)
    job = E.split_jobs([x for x in s if x[0] <= now], [x for x in r if x[0] <= now], now, modes)[-1]
    res = E.estimate(prof, job, ["Küche"], "Küche", now)
    assert res["available"] and res["basis"] == "same_job"
    assert res["remaining_min"] == 38           # 58 Min üblich − 20 gelaufen
    assert not res["overdue"]
    assert not res.get("rough")


def test_overdue_is_flagged():
    status, rooms, modes = _many(3)
    prof = E.learn_profile(E.split_jobs(status, rooms, at(3 * 300), modes))
    s, r = _kitchen_job(2000, mop=60)
    now = at(2075)
    job = E.split_jobs([x for x in s if x[0] <= now], [x for x in r if x[0] <= now], now, modes)[-1]
    res = E.estimate(prof, job, ["Küche"], "Küche", now)
    assert res["overdue"] and res["remaining_min"] == 1 and res["usual_min"] == 58


def test_modes_are_not_mixed():
    """Gelernt nur "erst saugen, dann wischen" → für "nur saugen" kein
    wiedererkannter Auftrag (sonst 58 statt ~10 Min)."""
    status, rooms, modes = _many(3)
    prof = E.learn_profile(E.split_jobs(status, rooms, at(3 * 300), modes))
    s, r = _kitchen_job(2000, sweep=9, mop=0)
    now = at(2003)
    job = E.split_jobs([x for x in s if x[0] <= now], [x for x in r if x[0] <= now], now,
                       [(at(1990), "sweeping")])[-1]
    res = E.estimate(prof, job, ["Küche"], "Küche", now)
    assert not res["available"]                 # keine Erfahrung mit "nur saugen"


def test_room_sum_is_marked_rough():
    prof = {"rooms": {"Küche|room|": {"median_s": 1200, "samples": 3},
                      "Flur|room|": {"median_s": 600, "samples": 3}},
            "jobs_by_rooms": {}, "overhead_s": 60, "full_s": {}}
    job = {"start": at(0), "kind": "room", "mode": "", "rooms": {"Küche": 300.0}}
    res = E.estimate(prof, job, ["Küche", "Flur"], "Küche", at(5))
    assert res["available"] and res["rough"] and res["basis"] == "rooms"
    assert res["remaining_min"] == 26           # 15 Küche + 10 Flur + 1 Nebenzeit
    assert [x["status"] for x in res["rooms"]] == ["current", "open"]


def test_unknown_rooms_give_no_estimate():
    prof = {"rooms": {}, "jobs_by_rooms": {}, "overhead_s": 0, "full_s": {}}
    job = {"start": at(0), "kind": "room", "mode": "", "rooms": {}}
    res = E.estimate(prof, job, ["Bad"], "Bad", at(5))
    assert not res["available"] and res["unknown_rooms"] == ["Bad"]


def test_planned_rooms_from_dreame_attributes():
    class HA:
        def get_state(self, entity_id):
            return {"attributes": {"active_segments": [7, 3], "rooms": {"Karte 1": [
                {"id": 3, "name": "Hauswirtschaftsraum"}, {"id": 7, "name": "Küche"}]}}}

    svc = E.EtaService(provider=object(), ha=HA())
    assert svc._planned_rooms("vacuum.krumel_knecht") == ["Küche", "Hauswirtschaftsraum"]


def test_eta_endpoint_rejects_non_vacuum():
    router = importlib.import_module("app.modules.robots.router").router
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    assert client.get("/ha/robots/lawn_mower.robert/eta").status_code == 400


@pytest.fixture()
def fake_robots(monkeypatch):
    from app.services import robot_service

    monkeypatch.setattr(robot_service.RobotService, "list_robots_with_config", lambda self, cfg=None: [
        {"entity_id": "vacuum.krumel_knecht", "domain": "vacuum", "name": "Krümel Knecht"},
        {"entity_id": "lawn_mower.robert", "domain": "lawn_mower", "name": "Robert"},
    ])
    results = {}
    monkeypatch.setattr(E.EtaService, "__init__", lambda self, *a, **kw: None)
    monkeypatch.setattr(E.EtaService, "eta", lambda self, entity_id: results[entity_id])
    return results


def _skill():
    return importlib.import_module("app.skills.140_robot")


def test_skill_answers_remaining_time(temp_db, fake_robots):
    fake_robots["vacuum.krumel_knecht"] = {
        "available": True, "remaining_min": 25,
        "finish_at": datetime(2026, 12, 14, 14, 40).astimezone().isoformat(),
    }
    reply = _skill()._eta_reply("Wie lange braucht Krümel noch?")
    assert reply == "Krümel Knecht braucht noch etwa 25 Minuten, fertig gegen 14:40 Uhr."


def test_skill_not_running_and_unrelated_questions(temp_db, fake_robots):
    fake_robots["vacuum.krumel_knecht"] = {"available": False, "reason": "not_running"}
    skill = _skill()
    assert skill._eta_reply("Wann ist Krümel fertig?") == "Krümel Knecht putzt gerade nicht."
    assert skill._eta_reply("Wie lange braucht der Saugroboter noch?") == "Gerade putzt keiner der Saugroboter."
    assert skill._eta_reply("Wie lange dauert der Film noch?") is None
    assert skill._eta_reply("Wie lange braucht Robert noch?") is None      # Mäher: normale Roboter-Antwort


def test_situation_line_for_cleaning_robot(temp_db, fake_robots, monkeypatch):
    from app.services import robot_service
    from app.modules.robots.context import situation_line

    monkeypatch.setattr(robot_service.RobotService, "list_robots_with_config", lambda self, cfg=None: [
        {"entity_id": "vacuum.krumel_knecht", "domain": "vacuum", "name": "Krümel Knecht",
         "state": "cleaning", "attributes": {}},
        {"entity_id": "vacuum.carsten_carsten", "domain": "vacuum", "name": "Carsten",
         "state": "docked", "attributes": {"started": False}},
    ])
    fake_robots["vacuum.krumel_knecht"] = {
        "available": True, "remaining_min": 25, "rough": True,
        "finish_at": datetime(2026, 12, 14, 14, 40).astimezone().isoformat(),
    }
    assert situation_line({}) == ("Saugroboter: Krümel Knecht putzt gerade, noch ca. 25 Min "
                                  "(fertig gegen 14:40 Uhr, grob geschätzt).")
    fake_robots["vacuum.krumel_knecht"] = {"available": False, "reason": "not_running"}
    assert situation_line({}) is None


def test_planned_rooms_are_merged_with_rooms_already_cleaned():
    """active_segments enthält nur die offenen Räume — trotzdem den ganzen
    Auftrag (Raum 3 + 1 + 2) wiedererkennen."""
    prof = {"rooms": {}, "overhead_s": 0, "full_s": {},
            "jobs_by_rooms": {"Raum 1+Raum 2+Raum 3#": {"median_s": 1800, "samples": 4}}}
    job = {"start": at(0), "kind": "room", "mode": "", "rooms": {"Raum 3": 240.0}}
    res = E.estimate(prof, job, ["Raum 1", "Raum 2"], "Raum 1", at(6))
    assert res["basis"] == "same_job" and res["remaining_min"] == 24


def test_mode_skips_unavailable_after_integration_reload():
    """Neuladen der Integration mitten in der Reinigung: Modus und Status
    melden kurz "unavailable" — der letzte gültige Modus zählt."""
    status = [(at(0), "idle"), (at(50), "unavailable"), (at(50.1), "room_cleaning")]
    rooms = [(at(0), "Flur")]
    modes = [(at(0), "mopping_after_sweeping"), (at(50), "unavailable")]
    job = E.split_jobs(status, rooms, at(60), modes)[-1]
    assert job["mode"] == "mopping_after_sweeping"
