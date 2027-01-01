"""Reinigung vom Display oder aus der App für einen Roboter, der nicht erreichbar ist."""
from __future__ import annotations

import importlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.database.db import get_connection
from app.modules.sync import erika_relay
from app.modules.watches import robot_wait
from app.modules.watches import service as ws

router = importlib.import_module("app.modules.robots.router")
E = "vacuum.berta"
CFG = {"robots": {"vacuum_configs": {E: {"rooms": [{"id": 4, "name": "Flur"}, {"id": 7, "name": "Küche"}], "default_mode": "sweeping",
                                         "modes": [{"key": "sweeping", "label": "🧹 Nur saugen", "cleaning_mode_option": "sweeping", "suction_level": 1, "water_volume": 0}]}}}}
BODY = {"entity_id": E, "segments": [4, 7], "cleaning_mode_option": "sweeping", "suction_level": 1, "water_volume": 0, "cleaning_times": 2}


@pytest.fixture(autouse=True)
def home(temp_db, monkeypatch):
    from app.services import equipment, homeassistant_service
    from app.services.notification_service import NotificationService
    from app.services.robot_service import RobotService
    box = SimpleNamespace(state="unavailable", cleaned=[], commands=[], said=[], works=True)
    monkeypatch.setattr(equipment, "config", lambda: CFG)
    monkeypatch.setattr(equipment, "robots", lambda cfg, d="vacuum": [{"entity_id": E, "name": "Berta", "domain": "vacuum"}] if d == "vacuum" else [])
    monkeypatch.setattr(homeassistant_service.HomeAssistantService, "get_state", lambda self, e: {"state": box.state} if box.state else None)
    monkeypatch.setattr(RobotService, "clean_segments", lambda self, body: box.cleaned.append(body) or {"ok": box.works})
    monkeypatch.setattr(RobotService, "command", lambda self, e, c: box.commands.append(c) or {"ok": True})
    monkeypatch.setattr(RobotService, "_robot_started", lambda self, e: True)
    monkeypatch.setattr("time.sleep", lambda *_: None)
    monkeypatch.setattr(NotificationService, "create_manual_notification", lambda self, text, **k: box.said.append((text, k.get("person"))) or 1)
    monkeypatch.setattr(erika_relay, "schedule_robots_push", lambda *a: None)
    monkeypatch.setattr(ws, "_local_now", lambda: datetime(2027, 5, 19, 14, 0, tzinfo=timezone.utc))
    return box


def later(minutes=5):
    with get_connection() as conn:
        conn.execute("UPDATE watches SET checked_at=?", ((datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat(),))
    return ws.check_all({})


def test_display_keeps_the_job_and_sends_it_later(home):
    res = router.dreame_clean_segments(dict(BODY))
    assert res["ok"] is False and res["deferred"] and "sobald er wieder da ist" in res["error"] and home.cleaned == []
    assert robot_wait.waiting()[E]["text"] == "Flur, Küche (Nur saugen)"
    assert later() == 0 and home.cleaned == []
    home.state = "docked"
    assert later() == 1 and home.cleaned == [BODY] and robot_wait.waiting() == {} and later() == 0
    assert home.said[-1][0].startswith("Berta: Flur, Küche (Nur saugen) — Berta ist wieder erreichbar. Reinigung: losgefahren")


def test_newest_job_counts_and_can_be_dropped(home):
    router.dreame_clean_segments(dict(BODY))
    router.dreame_clean_segments({**BODY, "segments": [4]})
    assert robot_wait.waiting()[E]["text"] == "Flur (Nur saugen)" and len(ws.active()) == 1
    assert router.robot_waiting_cancel(E) == {"ok": True} and ws.active() == [] and router.robot_waiting_cancel(E) == {"ok": False}


def test_direct_start_replaces_the_waiting_one(home):
    router.dreame_clean_segments(dict(BODY))
    home.state, home.works = "docked", False
    router.dreame_clean_segments(dict(BODY))
    assert len(ws.active()) == 1                       # Start misslungen: der Auftrag bleibt
    home.works = True
    assert router.dreame_clean_segments(dict(BODY)) == {"ok": True} and ws.active() == []


def test_silent_home_assistant_is_not_an_absent_robot(home):
    home.state = ""
    router.dreame_clean_segments(dict(BODY))
    assert len(home.cleaned) == 1 and ws.active() == []


def test_start_pause_and_base_say_so(home):
    res = router.robot_command(E, {"command": "start"})
    assert res["ok"] is False and res["error"] == "Berta ist gerade nicht erreichbar." and home.commands == []
    home.state = "docked"
    assert router.robot_command(E, {"command": "start"})["ok"] and home.commands == ["start"]


@pytest.mark.parametrize("new_app", [True, False])
def test_app_waits_too_and_old_apps_get_a_message(home, new_app):
    res = erika_relay.clean_rooms(CFG, {"entity_id": E, "segments": [4], "mode": "sweeping", **({"shows_error": True} if new_app else {})}, "Tobias")
    assert res["ok"] is False and res["deferred"] and "nicht erreichbar" in res["error"]
    [w] = ws.active()
    assert w["person_name"] == "Tobias" and w["params"]["action"]["segments"] == [4]
    assert home.said == ([] if new_app else [(res["error"], "Tobias")])


def test_not_at_night_unless_asked_at_night(home, monkeypatch):
    now = datetime.now(timezone.utc)
    night = now.replace(hour=23, minute=0) + timedelta(days=1)
    monkeypatch.setattr(ws, "_local_now", lambda: night)
    router.dreame_clean_segments(dict(BODY))
    home.state = "docked"
    assert later() == 0 and home.cleaned == []
    monkeypatch.setattr(ws, "_local_now", lambda: night + timedelta(hours=9))
    assert later() == 1 and len(home.cleaned) == 1
    w = {"created_at": night.isoformat()}
    assert not robot_wait.sleeps(w, night + timedelta(hours=3)) and robot_wait.sleeps(w, night + timedelta(days=1))


def test_forgotten_after_a_day_but_not_silently(home):
    router.dreame_clean_segments(dict(BODY))
    now = datetime.now(timezone.utc)
    assert robot_wait.tell_expired(now) == 0
    assert robot_wait.tell_expired(now + timedelta(days=1, minutes=1)) == 1 and robot_wait.tell_expired(now + timedelta(days=1, minutes=2)) == 0
    assert "nicht ausgeführt, Berta war einen Tag lang nicht erreichbar" in home.said[-1][0] and home.cleaned == []
