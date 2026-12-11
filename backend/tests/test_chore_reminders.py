"""Wiederkehrende Hausaufgaben: Fälligkeit, tägliche Erinnerung, Wochensieger (Plus)."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.database.db import get_connection
from app.modules.chore_reminders import normalize_config, service
from app.services.chore_service import ChoreService

TZ = ZoneInfo(os.environ.get("TZ", "Europe/Berlin"))
# Sonntag, 13.12.2026, 18:00 lokal
SUN_18 = datetime(2026, 12, 13, 18, 0, tzinfo=TZ)


def _person(name):
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        return conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES (?, ?, ?)",
                            (name, now, now)).lastrowid


def _done(task_id, pid, when):
    with get_connection() as conn:
        conn.execute("INSERT INTO chore_completions(task_id, person_id, completed_at) VALUES (?, ?, ?)",
                     (task_id, pid, when.astimezone(timezone.utc).isoformat()))


def _cfg(**over):
    return {"chores": {"enabled": True}, "chore_reminders": normalize_config(dict(over))}


@pytest.fixture
def svc(temp_db, monkeypatch):
    monkeypatch.setattr(ChoreService, "_local_tz", staticmethod(lambda: TZ))
    return ChoreService()


def test_interval_saved_and_cleaned(svc):
    t = svc.create_task("Pflanzen gießen", interval_days=3)
    assert t["interval_days"] == 3
    assert svc.update_task(t["id"], interval_days="0")["interval_days"] is None
    assert svc.update_task(t["id"], interval_days=7)["interval_days"] == 7
    assert svc.update_task(t["id"], name="Blumen gießen")["interval_days"] == 7  # bleibt erhalten


def test_due_states(svc):
    p = _person("Anna")
    water = svc.create_task("Pflanzen gießen", interval_days=3)
    bath = svc.create_task("Bad putzen", interval_days=7)
    never = svc.create_task("Fenster putzen", interval_days=30)
    plain = svc.create_task("Müll rausbringen")
    _done(water["id"], p, SUN_18 - timedelta(days=5))   # fällig seit 2 Tagen
    _done(bath["id"], p, SUN_18 - timedelta(days=7))    # heute fällig
    by = {t["name"]: t for t in svc.tasks_with_due(now=SUN_18)}
    assert by["Pflanzen gießen"]["due_state"] == "overdue" and by["Pflanzen gießen"]["days_overdue"] == 2
    assert by["Bad putzen"]["due_state"] == "today"
    assert by["Fenster putzen"]["due_state"] == "today"   # nie erledigt → sofort fällig
    assert by["Müll rausbringen"]["due_state"] is None
    _done(water["id"], p, SUN_18 - timedelta(hours=1))
    by = {t["name"]: t for t in svc.tasks_with_due(now=SUN_18)}
    assert by["Pflanzen gießen"]["due_state"] == "ok"
    assert by["Pflanzen gießen"]["due_date"] == "2026-12-16"
    assert never and plain


def test_daily_reminder_once_in_window(svc):
    p = _person("Anna")
    water = svc.create_task("Pflanzen gießen", interval_days=3)
    _done(water["id"], p, SUN_18 - timedelta(days=4))
    said = []
    ann = lambda title, text: said.append((title, text))  # noqa: E731
    cfg = _cfg(weekly_winner_enabled=False)
    assert service.check(cfg, svc, ann, now=SUN_18 - timedelta(hours=2)) == []   # 16:00, zu früh
    out = service.check(cfg, svc, ann, now=SUN_18)
    assert out == ["Hausaufgaben-Erinnerung: Fällig ist Pflanzen gießen (seit gestern)."]
    assert service.check(cfg, svc, ann, now=SUN_18 + timedelta(minutes=30)) == []  # nur einmal am Tag
    # Nach 22 Uhr wird nichts nachgeholt
    nxt = SUN_18 + timedelta(days=1, hours=4, minutes=30)
    assert service.check(cfg, svc, ann, now=nxt) == []
    assert len(said) == 1


def test_nothing_due_no_announcement(svc):
    svc.create_task("Müll rausbringen")
    said = []
    assert service.check(_cfg(weekly_winner_enabled=False), svc, lambda *a: said.append(a), now=SUN_18) == []
    assert said == []


def test_weekly_winner_sunday_evening(svc):
    anna, max_ = _person("Anna"), _person("Max")
    big = svc.create_task("Bad putzen", points=4)
    small = svc.create_task("Müll rausbringen", points=1)
    _done(big["id"], anna, SUN_18 - timedelta(days=2))
    _done(small["id"], max_, SUN_18 - timedelta(days=1))
    _done(small["id"], anna, SUN_18 - timedelta(days=8))   # Vorwoche zählt nicht
    said = []
    ann = lambda title, text: said.append((title, text))  # noqa: E731
    cfg = _cfg(due_reminder_enabled=False)
    assert service.check(cfg, svc, ann, now=SUN_18) == []                      # vor 19:00
    out = service.check(cfg, svc, ann, now=SUN_18 + timedelta(hours=1))
    assert out == ["Wochensieger bei den Hausaufgaben ist Anna mit 4 Punkten, vor Max mit 1 Punkt. Glückwunsch!"]
    assert said[0][0] == "🏆 Wochensieger"
    assert service.check(cfg, svc, ann, now=SUN_18 + timedelta(hours=2)) == []  # einmal pro Woche
    # Samstag: kein Wochensieger
    assert service.check(cfg, svc, ann, now=SUN_18 - timedelta(days=1, hours=-1)) == []


def test_winner_tie_and_disabled_module(svc):
    a, b = _person("Anna"), _person("Max")
    t = svc.create_task("Bad putzen", points=2)
    _done(t["id"], a, SUN_18 - timedelta(days=1))
    _done(t["id"], b, SUN_18 - timedelta(days=1))
    assert service.winner_text(svc.overall_weekly_stats(now=SUN_18)) == \
        "Diese Woche gibt es einen Gleichstand: Anna und Max haben je 2 Punkte."
    off = {"chores": {"enabled": False}, "chore_reminders": normalize_config({})}
    assert service.check(off, svc, lambda *x: None, now=SUN_18 + timedelta(hours=1)) == []


def test_normalize_times():
    c = normalize_config({"due_reminder_time": "7:05", "weekly_winner_time": "25:00"})
    assert c["due_reminder_time"] == "07:05" and c["weekly_winner_time"] == "19:00"


def test_voice_due_query(svc, monkeypatch):
    import importlib
    skill = importlib.import_module("app.skills.155_chores")
    monkeypatch.setattr(skill, "_service", lambda: svc)
    p = _person("Anna")
    w = svc.create_task("Pflanzen gießen", interval_days=3)
    _done(w["id"], p, datetime.now(timezone.utc) - timedelta(days=5))
    reply = skill.handle_text("Welche Hausaufgaben sind fällig?", None)
    assert reply.startswith("Fällig: Pflanzen gießen (seit 2 Tagen)")
