"""Balken auf dem Sperrbildschirm: nur bei Änderungen senden, sauber beenden."""
from __future__ import annotations

import time
from datetime import datetime, timezone

from app.database.db import get_connection, write_state
from app.modules.house_events import progress as p

CFG = {"house_events": {"enabled": True, "progress": True},
       "vehicles": {"enabled": True, "items": [{"id": "zoe", "label": "Zoe", "charging_entity": "binary_sensor.laden", "battery_entity": "sensor.akku",
                                               "remaining_charge_time_entity": "sensor.rest"}]}}


def _timers(*rows):
    with get_connection() as conn:
        write_state(conn, "active_timers", list(rows) or None)


def _car(now, charging="on", pct="40", rest="60"):
    at = datetime.fromtimestamp(now, timezone.utc).isoformat()
    return [{"entity_id": e, "state": s, "last_updated": at, "attributes": a} for e, s, a in (
        ("binary_sensor.laden", charging, {}), ("sensor.akku", pct, {}), ("sensor.rest", rest, {"unit_of_measurement": "min"}))]


def _run(now, states=None, cfg=CFG):
    out = []
    p.check(cfg, now=now, send=lambda d, u: out.append((d, u)), states=_car(now, "off") if states is None else states)
    return out


def test_timer_from_start_to_end(temp_db):
    t0 = float(int(time.time()))
    _timers({"id": 1, "started_at": t0, "duration_seconds": 600, "label": "Nudeln"}, {"id": 2, "started_at": t0, "duration_seconds": 30, "label": "Ei"})
    (d, urgent), = _run(t0 + 5)
    assert urgent and d["head"] == "Nudeln" and d["until"] == str(int(t0 + 600)) and d["area"] == "timers" and "title" not in d
    assert all(isinstance(v, str) for v in d.values())
    assert _run(t0 + 20) == []                                  # drei Prozent sind keine Nachricht wert
    (d, urgent), = _run(t0 + 60)
    assert d["pct"] == "10" and not urgent
    (d, urgent), = _run(t0 + 601)
    assert d["done"] == "1" and urgent and "until" not in d
    assert _run(t0 + 640) == []
    _timers()
    (d, _), = _run(t0 + 660)
    assert d["end"] == "1"
    assert _run(t0 + 680) == []


def test_same_timer_number_is_a_new_run(temp_db):
    t0 = float(int(time.time()))
    _timers({"id": 1, "started_at": t0, "duration_seconds": 600, "label": "A"})
    a = _run(t0 + 1)[0][0]
    _timers({"id": 1, "started_at": t0 + 10, "duration_seconds": 600, "label": "A"})
    assert _run(t0 + 11)[0][0]["run"] != a["run"]


def test_car(temp_db):
    now = time.time()
    (d, _), = _run(now, _car(now))
    assert d["head"] == "Zoe" and d["pct"] == "40" and "40 % · fertig gegen" in d["text"] and abs(int(d["until"]) - now - 3600) < 2
    assert _run(now + 20, _car(now, pct="42")) == []
    assert _run(now + 40, [])== []                              # Home Assistant weg: stehen lassen
    (e, _), = _run(now + 60, _car(now + 60, "off"))
    assert e["end"] == "1" and e["run"] == d["run"]
    assert _run(now + 80 + p.STALE_CAR_S, _car(now)) == []      # Ladestand hängt seit Stunden


def test_robot(temp_db, monkeypatch):
    from app.modules.outage_alerts import devices
    from app.modules.robots import eta as eta_mod
    from app.services import robot_service, robot_status
    now = time.time()
    iso = lambda s: datetime.fromtimestamp(now + s, timezone.utc).isoformat()  # noqa: E731
    monkeypatch.setattr(devices, "monitored", lambda c: [{"id": "vacuum.berta", "name": "Berta", "kind": "vacuum"}])
    monkeypatch.setattr(robot_service.RobotService, "list_robots_with_config", lambda self, c: [{"entity_id": "vacuum.berta", "name": "Berta", "state": "cleaning"}])
    monkeypatch.setattr(robot_status, "short", lambda s, r: {"status_text": "Saugt", "status_kind": "active", "status_detail": ""})
    eta = {"available": True, "started_at": iso(-600), "finish_at": iso(600), "rooms": [{"room": "Küche", "status": "current"}]}
    monkeypatch.setattr(eta_mod.EtaService, "__init__", lambda self: None)
    monkeypatch.setattr(eta_mod.EtaService, "eta", lambda self, e: eta)
    states = lambda s: [{"entity_id": "vacuum.berta", "state": s}]  # noqa: E731
    assert _run(now, states("docked")) == []
    (d, _), = _run(now, states("cleaning"))
    assert d["head"] == "Berta" and d["pct"] == "50" and d["text"].startswith("Saugt · Küche · fertig gegen ")
    assert _run(now + 20, states("docked")) == []               # wäscht nur kurz den Mopp
    eta = {"available": False, "reason": "learning"}
    (d, _), = _run(now + 40, states("cleaning"))
    assert d["text"] == "Saugt" and "pct" not in d and "until" not in d
    eta = {"available": False, "reason": "not_running"}
    assert _run(now + 60, states("docked"))[0][0]["end"] == "1"


def test_switched_off_cleans_up(temp_db):
    now = time.time()
    _run(now, _car(now))
    off = {**CFG, "house_events": {"enabled": True, "progress": False}}
    assert _run(now + 20, _car(now), off)[0][0]["end"] == "1"
    assert _run(now + 40, _car(now), off) == []
