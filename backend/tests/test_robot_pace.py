"""Restzeit aus dem, was der Roboter wirklich tut (app/modules/robots/pace.py)."""
from datetime import datetime, timedelta, timezone

import pytest

from app.modules.robots import eta as E
from app.modules.robots import pace

T0 = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def ramp(start: float, minutes: float, top: float, steps: int = 20, first: float = 0) -> list:
    """Gleichmäßig steigender Sensorwert."""
    return [(at(start + minutes * k / steps), str(round(first + (top - first) * k / steps, 1))) for k in range(steps + 1)]


def run(start: float, minutes: float, doing: str, area: float, room: str = "Küche", cycles=None, mode=None, **detail) -> dict:
    """Abgeschlossener Lauf mit geprüften Angaben."""
    curve = {str(p): p / 100 for p in range(10, 100, 10)}
    return {"start": at(start), "end": at(start + minutes), "running": False, "kind": "room", "mode": mode or doing,
            "rooms": {room: minutes * 60.0}, "planned": [room], "cycles": cycles,
            "detail": {"passes": [{"at": 0, "dur": minutes * 60, "doing": doing, "area": area, "curve": curve}],
                       "area": area, "first_progress": 0.0, "complete": True, "route": "standard", "custom": False, **detail}}


def test_two_orders_shortly_after_each_other_are_not_one_sweeping_run():
    """Küche saugen, 3 Min später saugen und wischen → zählte als "44 Min nur saugen"."""
    status = [(at(0), "room_cleaning"), (at(11), "returning"), (at(12), "charging"), (at(14), "room_cleaning"),
              (at(44), "returning"), (at(45), "charging"), (at(60), "sleeping")]
    sig = {"state": [(at(0), "sweeping"), (at(11), "returning"), (at(14), "sweeping_and_mopping"), (at(44), "returning")],
           "task": [(at(0), "room_cleaning"), (at(12), "completed"), (at(14), "room_cleaning"), (at(45), "completed")],
           "area": ramp(0, 11, 9) + ramp(14, 30, 18)}
    modes = [(at(-5), "sweeping"), (at(13), "sweeping_and_mopping")]
    jobs = [E.refine(j) for j in E.split_jobs(status, [(at(0), "Küche")], at(90), modes, sig, [])]
    assert [j["mode"] for j in jobs] == ["sweeping", "sweeping_and_mopping"]
    assert [round((j["end"] - j["start"]).total_seconds() / 60) for j in jobs] == [12, 31]   # bis zur Station


def test_sweep_then_mop_stays_one_order():
    status = [(at(0), "room_cleaning"), (at(12), "charging"), (at(13), "room_cleaning"), (at(31), "charging"), (at(60), "sleeping")]
    sig = {"state": [(at(0), "sweeping"), (at(12), "charging"), (at(13), "sweeping"), (at(13.2), "washing"), (at(15), "mopping"), (at(31), "charging")],
           "task": [(at(0), "room_cleaning"), (at(12), "completed"), (at(13), "room_cleaning"), (at(31), "completed")],
           "area": ramp(0, 11, 9) + ramp(15, 16, 9)}
    jobs = E.split_jobs(status, [(at(0), "Küche")], at(90), [(at(-5), "mopping_after_sweeping"), (at(0), "unavailable")], sig, [])
    assert len(jobs) == 1
    assert E.refine(jobs[0])["mode"] == pace.TWO_PASS
    assert len(jobs[0]["detail"]["passes"]) == 2


@pytest.mark.parametrize("reported,seen,real", [
    ("sweeping", ["sweeping_and_mopping"], "sweeping_and_mopping"),       # eingestellt war nur saugen
    ("mopping_after_sweeping", ["sweeping"], "mopping_after_sweeping"),   # noch im ersten Durchgang
    ("sweeping_and_mopping", ["sweeping", "mopping"], "mopping_after_sweeping"),
    ("sweeping_and_mopping", ["", ""], "mopping_after_sweeping"),         # Zustand fehlt, Fläche begann neu
    ("mopping", [""], "mopping"),
])
def test_real_mode_beats_reported_mode(reported, seen, real):
    assert pace.real_mode(reported, [{"doing": s} for s in seen]) == real


def _charging_break():
    status = [(at(0), "room_cleaning"), (at(60), "returning"), (at(61), "charging"), (at(160), "room_cleaning"),
              (at(200), "returning"), (at(201), "charging"), (at(230), "sleeping")]
    sig = {"state": [(at(0), "mopping"), (at(60), "returning"), (at(61), "washing"), (at(63), "paused"), (at(160), "mopping"), (at(200), "returning")],
           "task": [(at(0), "room_cleaning"), (at(201), "completed")],
           "progress": ramp(0, 60, 60) + ramp(160, 40, 100, first=60), "area": ramp(0, 60, 30) + ramp(160, 40, 50, first=30),
           "battery": ramp(0, 60, 10, first=100) + ramp(61, 99, 77, first=11) + ramp(161, 40, 40, first=76)}
    return status, sig


def test_recharging_break_belongs_to_the_same_order():
    status, sig = _charging_break()
    jobs = E.split_jobs(status, [(at(0), "Küche")], at(300), [(at(-5), "mopping")], sig, [])
    assert len(jobs) == 1 and round(jobs[0]["pause_s"] / 60) == 100
    # ohne die Meldung "paused" (Auftrag fertig) sind es weiterhin zwei
    assert len(E.split_jobs(status, [(at(0), "Küche")], at(300), [(at(-5), "mopping")], {**sig, "state": []}, [])) == 2


def test_while_recharging_the_remaining_charge_counts():
    status, sig = _charging_break()
    now = at(100)
    seen = {k: [x for x in v if x[0] <= now] for k, v in sig.items()}
    job = E.refine(E.split_jobs([x for x in status if x[0] <= now], [(at(0), "Küche")], now, [(at(-5), "mopping")], seen, [])[-1])
    assert job["running"] and job["charging"]
    prof = E.learn_profile([run(-900 + k * 200, 100, "mopping", 50) for k in range(3)])
    res = E.estimate_live(prof, job, ["Küche"], "", now, seen)
    assert res["charging"] and 85 <= res["remaining_min"] <= 115      # rund 60 Min laden + 40 Min wischen
    assert "lädt" in E.remark(res)


def test_battery_that_will_not_last_adds_a_charging_break():
    battery = ramp(0, 60, 40, first=100)                               # 1 % je Minute
    assert pace.recharge_ahead(20 * 60, battery, at(0), at(60)) == 0
    assert pace.recharge_ahead(60 * 60, battery, at(0), at(60)) / 60 == pytest.approx(101.5, abs=1)


def _live(sig_area: list, sig_progress: list, now: datetime, cycles=None):
    status = [(at(0), "room_cleaning")]
    sig = {"state": [(at(0), "sweeping_and_mopping")], "task": [(at(0), "room_cleaning")],
           "area": [x for x in sig_area if x[0] <= now], "progress": [x for x in sig_progress if x[0] <= now]}
    job = E.split_jobs(status, [(at(0), "Küche")], now, [(at(-5), "sweeping_and_mopping")], sig, [])[-1]
    job["cycles"] = cycles
    prof = E.learn_profile([run(-900 + k * 100, 20, "sweeping_and_mopping", 10, cycles=1) for k in range(3)])
    return E.estimate_live(prof, E.refine(job), ["Küche"], "Küche", now, sig)


def test_intensive_mopping_is_recognised_from_the_area():
    """Aus der App "intensiv" gestartet: gemeldet wird "Standard", geputzt wird doppelt."""
    res = _live(ramp(0, 40, 20), ramp(0, 40, 100), at(14))
    assert res["intensive"] == 2 and 22 <= res["remaining_min"] <= 30
    assert "gründlich" in E.remark(res)
    normal = _live(ramp(0, 20, 10), ramp(0, 20, 100), at(10))
    assert not normal.get("intensive") and 8 <= normal["remaining_min"] <= 12


def test_stuck_progress_is_replaced_by_the_cleaned_area():
    """Die Prozentanzeige blieb bei 42 % stehen, geputzt war fast alles."""
    res = _live(ramp(0, 20, 10), ramp(0, 20, 42), at(18), cycles=1)
    assert res["remaining_min"] <= 4


def test_slow_run_never_claims_to_be_nearly_done():
    """Länger als üblich: die alte Schätzung stand dann bei "1 Min"."""
    res = _live(ramp(0, 60, 30), ramp(0, 60, 100), at(25))
    assert res["remaining_min"] >= 25 and not res["overdue"]


def test_deep_route_and_cycles_are_learned_separately():
    prof = E.learn_profile([run(0, 20, "sweeping_and_mopping", 10, cycles=1), run(100, 40, "sweeping_and_mopping", 20),
                            run(200, 70, "sweeping_and_mopping", 10, cycles=1, route="deep")])
    jobs = prof["jobs_by_rooms"]
    assert jobs["Küche#sweeping_and_mopping"]["median_s"] == 20 * 60
    assert jobs["Küche#sweeping_and_mopping#x2"]["median_s"] == 40 * 60      # aus der Fläche erkannt
    assert jobs["Küche#sweeping_and_mopping@deep"]["median_s"] == 70 * 60


def test_unknown_order_is_estimated_from_area_and_pace():
    prof = E.learn_profile([run(0, 20, "sweeping_and_mopping", 10, cycles=1), run(100, 30, "sweeping", 20, room="Flur", cycles=1)])
    secs = pace.by_area(prof["pace"], ["Flur"], "sweeping_and_mopping", "", 1)
    assert secs == pytest.approx(40 * 60)


def test_robot_without_progress_or_settings_per_room():
    """Ältere Modelle: kein Fortschritt; Durchgänge stehen je Raum im Roboter."""
    status = [(at(0), "room_cleaning"), (at(30), "charging"), (at(60), "sleeping")]
    sig = {"state": [(at(0), "sweeping_and_mopping"), (at(30), "charging")], "area": ramp(0, 28, 12), "custom": [(at(-5), "on")]}
    job = E.split_jobs(status, [(at(0), "Bad")], at(90), [], sig, [])[-1]
    job["cycles"] = 2
    E.refine(job)
    assert job["cycles"] is None and job["detail"]["complete"] and job["detail"]["area"] == 12
    assert pace.describe(job, {}, [(at(0), at(30))])["complete"]


def test_old_rows_are_rewritten_once_and_fragments_ignored(temp_db):
    eid = "vacuum.x"
    base = datetime.now(timezone.utc) - timedelta(hours=8)
    old = {"start": base, "end": base + timedelta(minutes=44), "running": False, "kind": "room", "mode": "sweeping", "rooms": {}}
    piece = {**old, "start": base + timedelta(minutes=20), "end": base + timedelta(minutes=44)}
    E.store_runs(eid, [old, piece])
    assert len(E.load_runs(eid)) == 2
    exact = {**old, "mode": "mopping", "pause_s": 600.0, "detail": run(0, 44, "mopping", 9)["detail"]}
    E.store_runs(eid, [exact])
    E.store_runs(eid, [{**exact, "mode": "sweeping"}])          # danach nichts mehr überschreiben
    runs = E.load_runs(eid)
    assert [(r["mode"], r["pause_s"]) for r in runs] == [("mopping", 600.0)]


def test_signals_are_fetched_in_one_request():
    asked = []

    class Provider:
        def get_history_many(self, ids, start, end, chunk_hours=24):
            asked.append(ids)
            return {"sensor.x_state": [{"state": "sweeping", "last_changed": at(0).isoformat()}],
                    "select.x_cleaning_route": [{"state": "unavailable", "last_changed": at(0).isoformat()}]}

    svc = E.EtaService(provider=Provider(), ha=object())
    assert svc._signals("x", at(0), at(60)) == {"state": [(at(0), "sweeping")]}
    assert len(asked) == 1 and "switch.x_customized_cleaning" in asked[0]


def test_progress_jumping_back_does_not_raise_the_remaining_time():
    """3 Min vor Schluss fiel die Anzeige von 95 auf 53 % → aus 10 Min wurden 61."""
    progress = ramp(0, 36, 95) + [(at(37), "53")]
    before = _live(ramp(0, 40, 20), progress, at(36.5))
    after = _live(ramp(0, 40, 20), progress, at(37.5))
    assert after["remaining_min"] <= before["remaining_min"] + 1 and after["intensive"] == 2
    assert pace.reached([(at(0), 100.0), (at(1), 0.0), (at(2), 7.0)]) == 7.0


def test_long_refill_stop_is_not_called_charging():
    """Wasser nachfüllen mit gut gefülltem Akku ist keine Ladepause."""
    status, sig = _charging_break()
    now = at(75)
    seen = {k: [x for x in v if x[0] <= now] for k, v in sig.items()}
    seen["battery"] = ramp(0, 60, 80, first=95)
    job = E.refine(E.split_jobs([x for x in status if x[0] <= now], [(at(0), "Küche")], now, [(at(-5), "mopping")], seen, [])[-1])
    prof = E.learn_profile([run(-900 + k * 200, 100, "mopping", 50) for k in range(3)])
    res = E.estimate_live(prof, job, ["Küche"], "", now, seen)
    assert res["available"] and not res.get("charging") and not res.get("recharge_min")
    assert E.remark(res) == "" and 30 <= res["remaining_min"] <= 50
