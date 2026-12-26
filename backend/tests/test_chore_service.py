from datetime import datetime, timedelta, timezone

import pytest

from app.database.db import get_connection
from app.modules.chores.service import ChoreService


@pytest.fixture(autouse=True)
def _count_every_tap(monkeypatch):
    from datetime import timedelta
    from app.modules.chores import service
    monkeypatch.setattr(service, "DOUBLE_TAP", timedelta(0))


def _insert_person(name: str) -> int:
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO persons(name, created_at, updated_at) VALUES (?, ?, ?)",
            (name, now, now),
        )
        return cur.lastrowid


def _insert_completion(task_id: int, person_id: int, completed_at_iso: str) -> None:
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO chore_completions(task_id, person_id, completed_at) VALUES (?, ?, ?)",
            (task_id, person_id, completed_at_iso),
        )


def test_create_list_soft_delete(temp_db):
    svc = ChoreService()
    task = svc.create_task("Treppe saugen", "🧹")
    assert task["active"] is True
    assert task["sort_order"] == 0

    task2 = svc.create_task("Müll rausbringen")
    assert task2["sort_order"] == 1

    assert [t["id"] for t in svc.list_tasks()] == [task["id"], task2["id"]]

    assert svc.delete_task(task["id"]) is True
    active_ids = [t["id"] for t in svc.list_tasks()]
    assert task["id"] not in active_ids
    assert task2["id"] in active_ids

    all_tasks = {t["id"]: t for t in svc.list_tasks(include_inactive=True)}
    assert all_tasks[task["id"]]["active"] is False


def test_log_completion_and_task_stats_week(temp_db):
    svc = ChoreService()
    task = svc.create_task("Geschirr einräumen")
    tobias = _insert_person("Tobias")
    anna = _insert_person("Anna")

    svc.log_completion(task["id"], tobias)
    svc.log_completion(task["id"], tobias)
    svc.log_completion(task["id"], anna)

    stats = svc.task_stats(task["id"], "week")
    assert stats["task_name"] == "Geschirr einräumen"
    by_person = {p["person_id"]: p["count"] for p in stats["persons"]}
    assert by_person == {tobias: 2, anna: 1}
    assert stats["leader"]["person_id"] == tobias
    assert stats["leader"]["count"] == 2


def test_task_stats_week_boundary(temp_db):
    svc = ChoreService()
    tz = svc._local_tz()
    now_local = datetime.now(tz)
    person_id = _insert_person("Tobias")
    task = svc.create_task("Aufgabe Woche")

    start = svc._period_start_utc("week", now_local)
    _insert_completion(task["id"], person_id, (start - timedelta(seconds=1)).isoformat())
    _insert_completion(task["id"], person_id, (start + timedelta(seconds=1)).isoformat())

    stats = svc.task_stats(task["id"], "week")
    assert len(stats["persons"]) == 1
    assert stats["persons"][0]["person_id"] == person_id
    assert stats["persons"][0]["count"] == 1


def test_task_stats_month_boundary(temp_db):
    svc = ChoreService()
    tz = svc._local_tz()
    now_local = datetime.now(tz)
    person_id = _insert_person("Tobias")
    task = svc.create_task("Aufgabe Monat")

    start = svc._period_start_utc("month", now_local)
    _insert_completion(task["id"], person_id, (start - timedelta(seconds=1)).isoformat())
    _insert_completion(task["id"], person_id, (start + timedelta(seconds=1)).isoformat())

    stats = svc.task_stats(task["id"], "month")
    assert len(stats["persons"]) == 1
    assert stats["persons"][0]["person_id"] == person_id
    assert stats["persons"][0]["count"] == 1


def test_task_stats_year_boundary(temp_db):
    svc = ChoreService()
    tz = svc._local_tz()
    now_local = datetime.now(tz)
    person_id = _insert_person("Tobias")
    task = svc.create_task("Aufgabe Jahr")

    start = svc._period_start_utc("year", now_local)
    _insert_completion(task["id"], person_id, (start - timedelta(seconds=1)).isoformat())
    _insert_completion(task["id"], person_id, (start + timedelta(seconds=1)).isoformat())

    stats = svc.task_stats(task["id"], "year")
    assert len(stats["persons"]) == 1
    assert stats["persons"][0]["person_id"] == person_id
    assert stats["persons"][0]["count"] == 1


def test_task_stats_unknown_task_returns_none(temp_db):
    svc = ChoreService()
    assert svc.task_stats(999, "week") is None


def test_overall_weekly_stats_keeps_points_of_deleted_tasks(temp_db):
    svc = ChoreService()
    task1 = svc.create_task("Treppe saugen")
    task2 = svc.create_task("Müll rausbringen")
    inactive_task = svc.create_task("Alte Aufgabe")
    svc.delete_task(inactive_task["id"])

    tobias = _insert_person("Tobias")
    anna = _insert_person("Anna")

    svc.log_completion(task1["id"], tobias)
    svc.log_completion(task1["id"], tobias)
    svc.log_completion(task2["id"], tobias)
    svc.log_completion(task1["id"], anna)
    svc.log_completion(inactive_task["id"], anna)

    stats = svc.overall_weekly_stats()
    by_person = {p["person_id"]: p["total_completions"] for p in stats["persons"]}
    assert by_person == {tobias: 3, anna: 2}          # gelöscht heißt nicht: nie gemacht
    assert stats["leader"]["person_id"] == tobias
    assert stats["leader"]["total_completions"] == 3


def test_delete_completion(temp_db):
    svc = ChoreService()
    task = svc.create_task("Treppe saugen")
    tobias = _insert_person("Tobias")

    entry = svc.log_completion(task["id"], tobias)
    assert svc.task_stats(task["id"], "week")["persons"][0]["count"] == 1

    ok, _sync_id = svc.delete_completion(entry["id"])
    assert ok is True
    stats = svc.task_stats(task["id"], "week")
    assert stats["persons"] == []
    assert stats["leader"] is None

    ok, _sync_id = svc.delete_completion(entry["id"])
    assert ok is False


def test_list_completions_filters_and_delete(temp_db):
    svc = ChoreService()
    task = svc.create_task("Treppe saugen")
    tobias = _insert_person("Tobias")
    anna = _insert_person("Anna")

    first = svc.log_completion(task["id"], tobias)
    second = svc.log_completion(task["id"], anna)

    recent = svc.list_completions(task["id"], "week")
    assert [r["id"] for r in recent] == [second["id"], first["id"]]
    assert recent[0]["name"] == "Anna"
    assert recent[1]["name"] == "Tobias"

    tobias_only = svc.list_completions(task["id"], "week", person_id=tobias)
    assert [r["id"] for r in tobias_only] == [first["id"]]

    svc.delete_completion(second["id"])
    recent = svc.list_completions(task["id"], "week")
    assert [r["id"] for r in recent] == [first["id"]]


def test_rename_to_deleted_name_restores_old_task(temp_db):
    import pytest
    from app.modules.chores.service import TaskNameTaken
    svc = ChoreService()
    p = _insert_person("Anna")
    old = svc.create_task("Treppe saugen", "🧹", points=2)
    _insert_completion(old["id"], p, datetime.now(timezone.utc).isoformat())
    svc.delete_task(old["id"])
    new = svc.create_task("Neue Aufgabe")
    restored = svc.update_task(new["id"], name="Treppe saugen")
    assert restored["id"] == old["id"] and restored["active"] is True
    ids = [t["id"] for t in svc.list_tasks()]
    assert old["id"] in ids and new["id"] not in ids
    # Anlegen mit dem Namen einer gelöschten Aufgabe holt sie ebenfalls zurück
    svc.delete_task(old["id"])
    again = svc.create_task("Treppe saugen", points=3)
    assert again["id"] == old["id"] and again["points"] == 3
    # Name einer aktiven Aufgabe → Fehler statt stillem Scheitern
    other = svc.create_task("Bad putzen")
    with pytest.raises(TaskNameTaken):
        svc.update_task(other["id"], name="Treppe saugen")
