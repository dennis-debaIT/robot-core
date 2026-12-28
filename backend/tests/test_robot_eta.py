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
    from app.services import robot_status

    monkeypatch.setattr(robot_status, "room", lambda robot: "Flur")      # sonst fragt der Test das echte Home Assistant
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
    assert situation_line({}) == ("Saugroboter: Krümel Knecht putzt gerade (Flur), noch ca. 25 Min "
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


# ── Zyklen, Protokoll, Starts über Erika, Vorschau ───────────────────────────

def _job(start_min: float, minutes: float, rooms: dict, mode="mopping_after_sweeping", cycles=None, planned=None):
    return {"start": at(start_min), "end": at(start_min + minutes), "running": False, "kind": "room",
            "mode": mode, "rooms": {r: s * 60 for r, s in rooms.items()}, "cycles": cycles, "planned": planned or []}


def test_cycles_scale_one_cycle_duration_when_never_seen():
    prof = E.learn_profile([_job(k * 100, 33, {"Flur": 28}) for k in range(3)])
    now = at(1000)
    job = {"start": now, "kind": "room", "mode": "mopping_after_sweeping", "rooms": {}, "cycles": 2}
    r = E.estimate(prof, job, ["Flur"], "", now)
    assert r["basis"] == "same_job" and r["remaining_min"] == 66
    assert r["scaled_cycles"] == 2 and r["rough"] is True


def test_cycles_learned_separately_once_seen():
    jobs = [_job(k * 100, 33, {"Flur": 28}) for k in range(3)]
    jobs += [_job(500 + k * 100, 58, {"Flur": 52}, cycles=2) for k in range(2)]
    prof = E.learn_profile(jobs)
    now = at(2000)
    r2 = E.estimate(prof, {"start": now, "kind": "room", "mode": "mopping_after_sweeping", "rooms": {}, "cycles": 2},
                    ["Flur"], "", now)
    assert r2["remaining_min"] == 58 and not r2.get("scaled_cycles")
    # 2×-Läufe verfälschen die Raumzeiten für 1× nicht
    assert prof["rooms"]["Flur|room|mopping_after_sweeping"]["median_s"] == 28 * 60
    r1 = E.estimate(prof, {"start": now, "kind": "room", "mode": "mopping_after_sweeping", "rooms": {}},
                    ["Flur"], "", now)
    assert r1["remaining_min"] == 33


def test_start_via_erika_matches_run_and_sets_exact_plan():
    starts = [{"at": at(-0.5).isoformat(), "rooms": ["Küche", "Flur"], "mode": "sweeping", "cycles": 2}]
    job = {"start": at(0), "mode": "", "kind": "room"}
    E.apply_start(job, E.match_start(job["start"], starts))
    assert job["planned"] == ["Küche", "Flur"] and job["mode"] == "sweeping" and job["cycles"] == 2
    assert job["source"] == "erika"
    assert E.match_start(at(30), starts) is None      # später gestartete Reinigung: anderer Auftrag


def test_runs_are_logged_once_and_learned_from(temp_db):
    eid = "vacuum.krumel_knecht"
    now = datetime.now(timezone.utc)
    job = {"start": now - timedelta(minutes=40), "end": now - timedelta(minutes=7), "running": False,
           "kind": "room", "mode": "mopping_after_sweeping", "rooms": {"Flur": 1700.0}}
    running = dict(job, running=True, start=now - timedelta(minutes=5))
    assert E.store_runs(eid, [job, running]) == 1
    assert E.store_runs(eid, [job]) == 0                # schon im Protokoll
    runs = E.load_runs(eid)
    assert len(runs) == 1 and runs[0]["rooms"] == {"Flur": 1700.0} and runs[0]["source"] == "ha"
    prof = E.learn_profile(runs)
    assert prof["jobs_by_rooms"]["Flur#mopping_after_sweeping"]["samples"] == 1


def test_record_start_keeps_recent_entries(temp_db):
    for k in range(35):
        E.record_start("vacuum.x", ["Flur"], "sweeping", 1, at=at(k))
    starts = E._starts("vacuum.x")
    assert len(starts) == 30 and starts[-1]["at"] == at(34).isoformat()


def test_preview_maps_segments_and_estimates(temp_db, monkeypatch):
    class HA:
        def get_state(self, entity_id):
            return {"attributes": {"rooms": {"Karte": [{"id": 4, "name": "Flur"}, {"id": 7, "name": "Küche"}]}}}

    prof = E.learn_profile([_job(k * 100, 33, {"Flur": 28}) for k in range(3)])
    svc = E.EtaService(provider=object(), ha=HA())
    monkeypatch.setattr(svc, "profile", lambda eid: prof)
    r = svc.preview("vacuum.krumel_knecht", ["4"], "Mopping_after_sweeping", 1)
    assert r["available"] and r["remaining_min"] == 33 and r["planned_rooms"] == ["Flur"]
    assert "finish_at" not in r
    assert svc.preview("vacuum.krumel_knecht", ["99"], "sweeping")["reason"] == "no_rooms"
    assert svc.preview("vacuum.krumel_knecht", ["7"], "mopping_after_sweeping")["available"] is False


def test_preview_endpoint_rejects_non_vacuum():
    router = importlib.import_module("app.modules.robots.router").router
    app = FastAPI()
    app.include_router(router)
    assert TestClient(app).get("/ha/robots/lawn_mower.robert/eta/preview?segments=1").status_code == 400


def test_clean_segments_records_start(temp_db, monkeypatch):
    from app.services.robot_service import RobotService

    class HA:
        def __init__(self):
            self.calls = []

        def get_states(self):
            return [{"entity_id": "vacuum.krumel_knecht", "state": "docked",
                     "attributes": {"rooms": {"Karte": [{"id": 4, "name": "Flur"}]}}},
                    {"entity_id": "select.krumel_knecht_cleaning_mode", "state": "sweeping"}]

        def call_service(self, *a):
            self.calls.append(a)
            return True

    monkeypatch.setattr("time.sleep", lambda s: None)
    svc = RobotService.__new__(RobotService)
    svc.ha = HA()
    svc.clean_segments({"entity_id": "vacuum.krumel_knecht", "segments": [4],
                        "cleaning_mode_option": "mopping_after_sweeping", "cleaning_times": 2, "suction_level": 3})
    starts = E._starts("vacuum.krumel_knecht")
    assert starts[-1]["rooms"] == ["Flur"] and starts[-1]["cycles"] == 2
    assert starts[-1]["mode"] == "mopping_after_sweeping" and starts[-1]["suction"] == "turbo"


# ── Länger als üblich: Schätzung über den letzten Abschnitt ──────────────────

def _flur_run(offset, sweep=13, mop=16):
    status = [(at(offset), "room_cleaning"), (at(offset + sweep), "returning"),
              (at(offset + sweep + 0.6), "charging"), (at(offset + sweep + 1.2), "room_cleaning"),
              (at(offset + sweep + 1.2 + mop), "returning"), (at(offset + sweep + 2 + mop), "charging"),
              (at(offset + sweep + 60 + mop), "idle")]
    rooms = [(at(offset), "Flur")]
    return status, rooms


def _flur_profile():
    status, rooms = [], []
    for k in range(3):
        s, r = _flur_run(k * 300)
        status += s
        rooms += r
    jobs = E.split_jobs(status, rooms, at(2000), [(at(-10), "mopping_after_sweeping")])
    return E.learn_profile(jobs)


def test_last_phase_is_learned():
    prof = _flur_profile()
    info = prof["jobs_by_rooms"]["Flur#mopping_after_sweeping"]
    assert round(info["median_s"] / 60) == 31 and round(info["last_phase_s"] / 60) == 17


def test_overdue_in_mop_phase_estimates_from_last_phase():
    prof = _flur_profile()
    # heute: Saugen dauerte 28 statt 13 Min, Wischen läuft seit 5 Min
    status, rooms = _flur_run(3000, sweep=28, mop=999)
    now = at(3000 + 28 + 1.2 + 5)
    job = E.split_jobs(status, rooms, now, [(at(2990), "mopping_after_sweeping")])[-1]
    r = E.estimate(prof, job, ["Flur"], "Flur", now)
    assert r["overdue"] and r["rough"] and not r["almost_done"]
    assert r["remaining_min"] == 12          # ~17 Min Wischen, 5 davon geschafft


def test_overdue_after_typical_last_phase_says_almost_done():
    prof = _flur_profile()
    status, rooms = _flur_run(3000, sweep=28, mop=999)
    now = at(3000 + 28 + 1.2 + 20)
    job = E.split_jobs(status, rooms, now, [(at(2990), "mopping_after_sweeping")])[-1]
    assert E.estimate(prof, job, ["Flur"], "Flur", now)["almost_done"] is True


def test_reload_blip_does_not_start_new_phase():
    status = [(at(0), "room_cleaning"), (at(10), "unavailable"), (at(10.1), "room_cleaning")]
    job = E.split_jobs(status, [(at(0), "Flur")], at(20))[-1]
    assert job["phases"] == 1


def test_old_run_rows_get_phases_backfilled(temp_db):
    eid = "vacuum.krumel_knecht"
    now = datetime.now(timezone.utc)
    job = {"start": now - timedelta(minutes=40), "end": now - timedelta(minutes=7), "running": False,
           "kind": "room", "mode": "mopping_after_sweeping", "rooms": {"Flur": 1700.0}}
    E.store_runs(eid, [job])
    E.store_runs(eid, [dict(job, phases=2, last_phase_s=900.0)])
    run = E.load_runs(eid)[0]
    assert run["phases"] == 2 and run["last_phase_s"] == 900.0
    E.store_runs(eid, [dict(job, phases=5, last_phase_s=1.0)])      # nichts überschreiben
    assert E.load_runs(eid)[0]["phases"] == 2


def test_full_run_uses_whole_house_duration_even_with_planned_rooms():
    prof = {"rooms": {"Flur|full|mopping_after_sweeping": {"median_s": 600, "samples": 3}},
            "full_s": {"mopping_after_sweeping": 182 * 60, "*": 181 * 60}, "jobs_by_rooms": {}}
    job = {"start": at(0), "kind": "full", "mode": "mopping_after_sweeping", "rooms": {"Flur": 300.0}}
    r = E.estimate(prof, job, ["Flur", "Bad", "Küche"], "Flur", at(12))
    assert r["basis"] == "full" and r["remaining_min"] == 170 and r["usual_min"] == 182
    assert not r["overdue"]
    late = E.estimate(prof, job, ["Flur"], "Flur", at(200))
    assert late["overdue"] and late["almost_done"]


@pytest.mark.parametrize("task,state,running", [
    ("completed", "charging", False),     # Auftrag abgeschlossen
    ("cleaning", "drying", False),        # Pads trocknen = Ende (16.12.: Anzeige "Zwischenstopp")
    ("cleaning", "washing", True),        # Mopps waschen mitten im Auftrag
])
def test_robot_end_signal_ends_job_without_waiting(temp_db, task, state, running):
    """Krümel 16.12.: um 10:04 fertig, die Anzeige zeigte bis 10:10 noch "Zwischenstopp"."""
    status = [(at(0), "cleaning"), (at(40), "returning"), (at(41), "charging")]
    rooms = [(at(0), "Küche")]

    class HA:
        def get_state(self, entity_id):
            if entity_id.endswith("_task_status"):
                return {"state": task}
            if entity_id.endswith("_state"):
                return {"state": state}
            return {"attributes": {}}

    svc = E.EtaService(provider=object(), ha=HA())
    svc.profile = lambda entity_id: {"slug": "krumel_knecht", "rooms": {"Küche||": {"median_s": 2400, "samples": 3}},
                                     "jobs_by_rooms": {}, "overhead_s": 60, "full_s": {}}
    svc._history = lambda slug, start, end, chunk_hours: (status, rooms, [])
    svc._planned_rooms = lambda entity_id: ["Küche"]
    res = svc._eta("vacuum.krumel_knecht", at(44))           # 3 Min nach der Ankunft
    assert (res.get("reason") != "not_running") is running


def _hwr_profile():
    return {"slug": "krumel_knecht", "jobs": 30, "overhead_s": 270, "full_s": {},
            "jobs_by_rooms": {},
            "rooms": {"Hauswirtschaftsraum|room|mopping_after_sweeping": {"median_s": 19 * 60, "samples": 4},
                      "Flur|room|mopping_after_sweeping": {"median_s": 30 * 60, "samples": 6}}}


def test_transit_through_hallway_is_not_counted_as_open_room():
    """Krümel 16.12., 19:29: nur HWR geplant, 3,5 Min Durchfahrt durch den Flur
    (Station) → Anzeige "noch 30 Min" mit "Flur offen, 26 Min"."""
    job = {"start": at(0), "kind": "room", "mode": "mopping_after_sweeping", "cycles": None,
           "rooms": {"Flur": 207.0, "Hauswirtschaftsraum": 1085.0}}
    res = E.estimate(_hwr_profile(), job, ["Hauswirtschaftsraum"], "Hauswirtschaftsraum", at(23))
    assert [r["room"] for r in res["rooms"]] == ["Hauswirtschaftsraum"]
    assert res["remaining_min"] <= 5


def test_transit_at_start_does_not_add_hallway():
    """Direkt nach dem Start fährt er von der Station durch den Flur."""
    job = {"start": at(0), "kind": "room", "mode": "mopping_after_sweeping", "rooms": {"Flur": 40.0}}
    res = E.estimate(_hwr_profile(), job, ["Hauswirtschaftsraum"], "Flur", at(1))
    assert [r["room"] for r in res["rooms"]] == ["Hauswirtschaftsraum"]
    assert 15 <= res["remaining_min"] <= 25


def test_finished_unplanned_room_still_counts():
    """active_segments meldet nur offene Räume: ein schon fertig geputzter
    Raum bleibt Teil des Auftrags."""
    job = {"start": at(0), "kind": "room", "mode": "mopping_after_sweeping",
           "rooms": {"Flur": 29 * 60.0, "Hauswirtschaftsraum": 60.0}}
    res = E.estimate(_hwr_profile(), job, ["Hauswirtschaftsraum"], "Hauswirtschaftsraum", at(32))
    assert "Flur" in [r["room"] for r in res["rooms"]]


def test_plan_is_remembered_across_shrinking_segments(temp_db):
    eid = "vacuum.krumel_knecht"
    assert E.remember_plan(eid, at(0).isoformat(), ["Küche", "Flur"]) == ["Küche", "Flur"]
    assert E.remember_plan(eid, at(0).isoformat(), ["Flur"]) == ["Küche", "Flur"]
    assert E.remember_plan(eid, at(0).isoformat(), []) == ["Küche", "Flur"]
    assert E.plan_for(eid, at(0)) == ["Küche", "Flur"]
    assert E.plan_for(eid, at(5)) == []


def test_completed_between_sweeping_and_mopping_is_not_the_end(temp_db):
    """Krümel 16.12.: 19:17:04 "completed" an der Station, 19:17:23 wischt er weiter."""
    status = [(at(0), "room_cleaning"), (at(10), "returning"), (at(11), "charging")]   # 1 Min Rückfahrt

    class HA:
        def get_state(self, entity_id):
            if entity_id.endswith("_task_status"):
                return {"state": "completed"}
            if entity_id.endswith("_state"):
                return {"state": "charging"}
            return {"attributes": {}}

    svc = E.EtaService(provider=object(), ha=HA())
    svc.profile = lambda entity_id: _hwr_profile()
    svc._history = lambda slug, start, end, chunk_hours: (status, [(at(0), "Hauswirtschaftsraum")], [])
    svc._planned_rooms = lambda entity_id: ["Hauswirtschaftsraum"]
    assert svc._eta("vacuum.krumel_knecht", at(11.3)).get("reason") != "not_running"   # 18 s nach Ankunft
    assert svc._eta("vacuum.krumel_knecht", at(12.5)).get("reason") == "not_running"   # 90 s nach Ankunft


def test_aborted_full_clean_then_room_clean_are_separate_jobs():
    """16.12.: 19:42:33 ganze Reinigung, nach 7 s nach Hause geschickt,
    19:44:54 Flur → Erika zeigte 173 Min (Dauer eines ganzen Durchgangs)."""
    status = [(at(0), "cleaning"), (at(0.12), "charging"), (at(0.13), "returning"),
              (at(0.9), "charging"), (at(2.35), "room_cleaning")]
    rooms = [(at(0), "Flur")]
    jobs = E.split_jobs(status, rooms, at(4), [])
    assert len(jobs) == 2
    assert jobs[-1]["kind"] == "room" and jobs[-1]["start"] == at(2.35) and jobs[-1]["running"]


def test_aborted_short_run_is_not_learned():
    job = {"start": at(0), "end": at(1), "running": False, "kind": "full", "mode": "", "rooms": {}}
    prof = E.learn_profile([job])
    assert prof["full_s"] == {} and prof["overhead_s"] == 0.0
