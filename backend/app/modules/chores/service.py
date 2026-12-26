"""Hausaufgaben-Service — Erika Plus (kostenpflichtig).

Aufgabenverwaltung + Erledigungs-Log + Wochen-/Monats-/Jahresstatistik pro
Person. Completion-Events fallen selten an (wenige Einträge/Tag), daher
genügt ein einfaches Event-Log (`chore_completions`) ohne Aggregat- oder
Retention-Tabelle — "Langzeit-Statistik" entsteht einfach dadurch, dass
nichts gelöscht wird. Woche/Monat/Jahr werden per SQL-Aggregation über
Kalenderzeiträume (lokale TZ) berechnet.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.database.db import get_connection


_UNSET = object()
MAX_INTERVAL_DAYS = 365


def clean_interval(value: Any) -> int | None:
    """"alle N Tage" — None/0/Unsinn = ohne Fälligkeit."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if 1 <= n <= MAX_INTERVAL_DAYS else None


DOUBLE_TAP = timedelta(seconds=1.5)


class UnknownEntry(ValueError):
    """Aufgabe oder Person gibt es nicht (mehr)."""


def leaders(persons: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Alle mit der höchsten Punktzahl. Bei Gleichstand gewinnt nicht, wer im Alphabet vorn steht."""
    top = max((int(p.get("total_points") or 0) for p in persons), default=0)
    return [p for p in persons if top and int(p.get("total_points") or 0) == top]


class TaskNameTaken(ValueError):
    """Eine andere aktive Aufgabe heißt schon so."""


class ChoreService:
    @staticmethod
    def _local_tz():
        try:
            return ZoneInfo(os.environ.get("TZ", "Europe/Berlin"))
        except ZoneInfoNotFoundError:
            return timezone.utc

    @staticmethod
    def _period_start_utc(period: str, now_local: datetime) -> datetime:
        if period == "month":
            start = now_local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        elif period == "year":
            start = now_local.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        else:  # week (Montag 00:00 der laufenden Kalenderwoche)
            start = (now_local - timedelta(days=now_local.weekday())).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
        return start.astimezone(timezone.utc)

    @staticmethod
    def _task_row_to_dict(row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "icon": row["icon"],
            "points": row["points"] if row["points"] is not None else 1,
            "interval_days": row["interval_days"] if "interval_days" in row.keys() else None,
            "sort_order": row["sort_order"],
            "active": bool(row["active"]),
        }

    def list_tasks(self, include_inactive: bool = False) -> list[dict[str, Any]]:
        query = "SELECT * FROM chore_tasks"
        if not include_inactive:
            query += " WHERE active = 1"
        query += " ORDER BY sort_order ASC, name ASC"
        with get_connection() as conn:
            rows = conn.execute(query).fetchall()
        return [self._task_row_to_dict(row) for row in rows]

    def create_task(self, name: str, icon: str | None = None, points: int = 1,
                    interval_days: Any = None) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        points = min(5, max(1, int(points)))
        interval = clean_interval(interval_days)
        with get_connection() as conn:
            next_sort = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) + 1 AS n FROM chore_tasks"
            ).fetchone()["n"]
            # Gleichnamige gelöschte Aufgabe → wiederherstellen (Statistik bleibt)
            old = conn.execute(
                "SELECT id FROM chore_tasks WHERE name = ? AND active = 0", (name,)).fetchone()
            if old:
                conn.execute(
                    "UPDATE chore_tasks SET active=1, icon=COALESCE(?, icon), points=?, interval_days=?, "
                    "sort_order=?, updated_at=? WHERE id=?",
                    (icon, points, interval, next_sort, now, old["id"]))
                row = conn.execute("SELECT * FROM chore_tasks WHERE id = ?", (old["id"],)).fetchone()
                return self._task_row_to_dict(row)
            existing = {
                row["name"]
                for row in conn.execute("SELECT name FROM chore_tasks").fetchall()
            }
            unique_name = name
            counter = 0
            while unique_name in existing:
                counter += 1
                unique_name = f"{name} {counter}"
            cur = conn.execute(
                """
                INSERT INTO chore_tasks(name, icon, points, interval_days, sort_order, active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (unique_name, icon, points, interval, next_sort, now, now),
            )
            row = conn.execute("SELECT * FROM chore_tasks WHERE id = ?", (cur.lastrowid,)).fetchone()
        return self._task_row_to_dict(row)

    def update_task(
        self,
        task_id: int,
        name: str | None = None,
        icon: str | None = None,
        points: int | None = None,
        sort_order: int | None = None,
        active: bool | None = None,
        interval_days: Any = _UNSET,
    ) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc).isoformat()
        with get_connection() as conn:
            row = conn.execute("SELECT * FROM chore_tasks WHERE id = ?", (task_id,)).fetchone()
            if not row:
                return None
            new_name = name if name is not None else row["name"]
            new_icon = icon if icon is not None else row["icon"]
            new_points = min(5, max(1, int(points))) if points is not None else (row["points"] if row["points"] is not None else 1)
            new_sort = sort_order if sort_order is not None else row["sort_order"]
            new_active = int(active) if active is not None else row["active"]
            new_interval = row["interval_days"] if interval_days is _UNSET else clean_interval(interval_days)
            if new_name != row["name"]:
                other = conn.execute(
                    "SELECT id, active FROM chore_tasks WHERE name = ? AND id != ?",
                    (new_name, task_id)).fetchone()
                if other and other["active"]:
                    raise TaskNameTaken(new_name)
                if other:
                    # Umbenennen auf den Namen einer gelöschten Aufgabe: die alte
                    # Aufgabe samt Statistik zurückholen (mit den Einstellungen
                    # dieser Zeile) und diese Zeile stattdessen ausblenden.
                    conn.execute(
                        "UPDATE chore_tasks SET active=0, updated_at=? WHERE id=?", (now, task_id))
                    conn.execute(
                        "UPDATE chore_tasks SET icon=?, points=?, interval_days=?, sort_order=?, active=?, "
                        "updated_at=? WHERE id=?",
                        (new_icon, new_points, new_interval, new_sort, new_active, now, other["id"]))
                    row = conn.execute("SELECT * FROM chore_tasks WHERE id = ?", (other["id"],)).fetchone()
                    return self._task_row_to_dict(row)
            conn.execute(
                "UPDATE chore_tasks SET name=?, icon=?, points=?, interval_days=?, sort_order=?, active=?, updated_at=? WHERE id=?",
                (new_name, new_icon, new_points, new_interval, new_sort, new_active, now, task_id),
            )
            row = conn.execute("SELECT * FROM chore_tasks WHERE id = ?", (task_id,)).fetchone()
        return self._task_row_to_dict(row)

    def tasks_with_due(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """Aktive Aufgaben plus Fälligkeit (nur für Aufgaben mit Intervall).

        Fällig ist eine Aufgabe ``interval_days`` Kalendertage nach der letzten
        Erledigung — egal durch wen. Nie erledigte Aufgaben mit Intervall
        gelten als heute fällig. Felder: ``last_done_local`` (TT.MM.),
        ``due_date`` (ISO), ``due_state`` ("ok" | "today" | "overdue" | None),
        ``days_overdue``."""
        tz = self._local_tz()
        today = (now or datetime.now(timezone.utc)).astimezone(tz).date()
        with get_connection() as conn:
            last = {r["task_id"]: r["last"] for r in conn.execute(
                "SELECT task_id, MAX(completed_at) AS last FROM chore_completions GROUP BY task_id").fetchall()}
        out = []
        for t in self.list_tasks():
            t = dict(t, last_done_local=None, due_date=None, due_state=None, days_overdue=0)
            raw = last.get(t["id"])
            last_date = None
            if raw:
                dt = datetime.fromisoformat(raw)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                last_date = dt.astimezone(tz).date()
                t["last_done_local"] = last_date.strftime("%d.%m.")
            if t.get("interval_days"):
                due = (last_date + timedelta(days=t["interval_days"])) if last_date else today
                t["due_date"] = due.isoformat()
                if due > today:
                    t["due_state"] = "ok"
                elif due == today:
                    t["due_state"] = "today"
                else:
                    t["due_state"] = "overdue"
                    t["days_overdue"] = (today - due).days
            out.append(t)
        return out

    def delete_task(self, task_id: int) -> bool:
        """Soft-Delete: deaktiviert die Aufgabe, behält historische Completions."""
        now = datetime.now(timezone.utc).isoformat()
        with get_connection() as conn:
            cur = conn.execute(
                "UPDATE chore_tasks SET active = 0, updated_at = ? WHERE id = ?",
                (now, task_id),
            )
        return cur.rowcount > 0

    def log_completion(self, task_id: int, person_id: int, days_ago: int = 0) -> dict[str, Any]:
        """Trägt eine Erledigung ein. Ein versehentlicher Doppeltipp zählt nur einmal, ein bewusster zweiter Eintrag schon.

        Jeder Eintrag bekommt eine eigene weltweite Kennung für den Abgleich. Die laufende Nummer taugt dafür nicht: Nach
        einer Wiederherstellung aus der Sicherung wird sie ein zweites Mal vergeben."""
        import uuid
        from app.services.sync_service import ensure_sync_schema
        ensure_sync_schema()
        now = datetime.now(timezone.utc) - timedelta(days=max(0, days_ago))
        with get_connection() as conn:
            if not conn.execute("SELECT 1 FROM chore_tasks WHERE id=?", (task_id,)).fetchone() or not conn.execute("SELECT 1 FROM persons WHERE id=?", (person_id,)).fetchone():
                raise UnknownEntry(f"Aufgabe {task_id} oder Person {person_id} gibt es nicht")
            twin = conn.execute("SELECT id, completed_at FROM chore_completions WHERE task_id=? AND person_id=? AND completed_at>=? AND completed_at<=? ORDER BY completed_at DESC LIMIT 1",
                                (task_id, person_id, (now - DOUBLE_TAP).isoformat(), now.isoformat())).fetchone()
            if twin:
                return {"id": twin["id"], "task_id": task_id, "person_id": person_id, "completed_at": twin["completed_at"]}
            cur = conn.execute(
                "INSERT INTO chore_completions(task_id, person_id, completed_at, sync_id) VALUES (?, ?, ?, ?)",
                (task_id, person_id, now.isoformat(), str(uuid.uuid4())),
            )
        return {"id": cur.lastrowid, "task_id": task_id, "person_id": person_id, "completed_at": now.isoformat()}

    def delete_completion(self, completion_id: int) -> tuple[bool, str | None]:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT sync_id FROM chore_completions WHERE id = ?", (completion_id,)
            ).fetchone()
            cur = conn.execute("DELETE FROM chore_completions WHERE id = ?", (completion_id,))
        sync_id = row["sync_id"] if row and row["sync_id"] else None
        return cur.rowcount > 0, sync_id

    def list_completions(
        self,
        task_id: int,
        period: str = "week",
        person_id: int | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        tz = self._local_tz()
        now_local = datetime.now(tz)
        start_utc = self._period_start_utc(period, now_local)
        query = """
            SELECT c.id AS id, p.id AS person_id, p.name AS name, c.completed_at AS completed_at
            FROM chore_completions c
            JOIN persons p ON p.id = c.person_id
            WHERE c.task_id = ? AND c.completed_at >= ?
        """
        params: list[Any] = [task_id, start_utc.isoformat()]
        if person_id is not None:
            query += " AND c.person_id = ?"
            params.append(person_id)
        query += " ORDER BY c.completed_at DESC, c.id DESC LIMIT ?"
        params.append(limit)
        with get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
        result = []
        for r in rows:
            completed_at = datetime.fromisoformat(r["completed_at"])
            if completed_at.tzinfo is None:
                completed_at = completed_at.replace(tzinfo=timezone.utc)
            local = completed_at.astimezone(tz)
            result.append({
                "id": r["id"],
                "person_id": r["person_id"],
                "name": r["name"],
                "completed_at_local": local.strftime("%d.%m. %H:%M"),
            })
        return result

    def task_stats(self, task_id: int, period: str = "week") -> dict[str, Any] | None:
        tz = self._local_tz()
        now_local = datetime.now(tz)
        start_utc = self._period_start_utc(period, now_local)
        with get_connection() as conn:
            task_row = conn.execute("SELECT name, points FROM chore_tasks WHERE id = ?", (task_id,)).fetchone()
            if not task_row:
                return None
            task_points = task_row["points"] if task_row["points"] is not None else 1
            rows = conn.execute(
                """
                SELECT p.id AS person_id, p.name AS name, COUNT(*) AS count
                FROM chore_completions c
                JOIN persons p ON p.id = c.person_id
                WHERE c.task_id = ? AND c.completed_at >= ?
                GROUP BY p.id, p.name
                ORDER BY count DESC, p.name ASC
                """,
                (task_id, start_utc.isoformat()),
            ).fetchall()
        persons = [
            {
                "person_id": r["person_id"],
                "name": r["name"],
                "count": r["count"],
                "points_total": r["count"] * task_points,
            }
            for r in rows
        ]
        return {
            "task_id": task_id,
            "task_name": task_row["name"],
            "task_points": task_points,
            "period": period,
            "persons": persons,
            "leader": persons[0] if persons else None,
        }

    def overall_weekly_stats(self, now: datetime | None = None) -> dict[str, Any]:
        tz = self._local_tz()
        now_local = (now or datetime.now(timezone.utc)).astimezone(tz)
        start_utc = self._period_start_utc("week", now_local)
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT p.id AS person_id, p.name AS name,
                       COUNT(*) AS total_completions,
                       SUM(COALESCE(t.points, 1)) AS total_points
                FROM chore_completions c
                JOIN persons p ON p.id = c.person_id
                JOIN chore_tasks t ON t.id = c.task_id
                WHERE c.completed_at >= ?
                GROUP BY p.id, p.name
                ORDER BY total_points DESC, total_completions DESC, p.name ASC
                """,
                (start_utc.isoformat(),),
            ).fetchall()
        persons = [
            {
                "person_id": r["person_id"],
                "name": r["name"],
                "total_completions": r["total_completions"],
                "total_points": r["total_points"],
            }
            for r in rows
        ]
        return {
            "period": "week",
            "persons": persons,
            "leader": persons[0] if persons else None,
            "leaders": leaders(persons),
        }

    def weekly_hall_of_fame(self) -> dict[str, Any]:
        """Wochensieger-Rangliste über alle abgeschlossenen Kalenderwochen.

        Zählt für jede vergangene Woche (Mo-So, Montag 00:00 lokale TZ als Grenze)
        wer die meisten Punkte hatte. Aktuelle Woche wird ausgeschlossen.
        Gibt hall_of_fame (Personen mit Gesamtsiegen) und weeks (neueste zuerst) zurück.
        """
        from collections import defaultdict
        tz = self._local_tz()
        now_local = datetime.now(tz)
        current_week_start_utc = self._period_start_utc("week", now_local).isoformat()

        with get_connection() as conn:
            rows = conn.execute("""
                SELECT p.id AS person_id, p.name AS person_name, c.completed_at AS completed_at,
                       COALESCE(t.points, 1) AS points
                FROM chore_completions c
                JOIN persons p ON p.id = c.person_id
                JOIN chore_tasks t ON t.id = c.task_id
                WHERE c.completed_at < ?
            """, (current_week_start_utc,)).fetchall()

        # ISO-Kalenderwoche in lokaler Zeit (SQLite-%W rechnet in UTC und
        # zerreißt die Woche über den Jahreswechsel)
        agg: dict[int, dict[int, dict[str, Any]]] = defaultdict(dict)
        for r in rows:
            try:
                ts = datetime.fromisoformat(r["completed_at"])
            except (TypeError, ValueError):
                continue
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            iso_year, iso_week, _ = ts.astimezone(tz).isocalendar()
            week_num = iso_year * 100 + iso_week
            entry = agg[week_num].setdefault(r["person_id"], {
                "person_id": r["person_id"],
                "name": r["person_name"],
                "total_points": 0,
                "total_completions": 0,
            })
            entry["total_points"] += r["points"]
            entry["total_completions"] += 1

        weeks_data: dict[int, list[dict[str, Any]]] = {
            wk: sorted(persons.values(), key=lambda p: (-p["total_points"], p["name"]))
            for wk, persons in agg.items()
        }

        winner_counts: dict[int, dict[str, Any]] = {}
        weeks: list[dict[str, Any]] = []
        for week_num in sorted(weeks_data.keys()):
            persons = weeks_data[week_num]  # sorted by total_points DESC
            winners = leaders(persons)
            winner = winners[0]
            year = week_num // 100
            week_n = week_num % 100
            week_label = f"KW {week_n:02d} / {year}"
            weeks.append({
                "week_num": week_num,
                "week_label": week_label,
                "persons": persons,
                "winner": winner,
                "winners": winners,
            })
            for w in winners:
                entry = winner_counts.setdefault(w["person_id"], {"person_id": w["person_id"], "name": w["name"], "wins": 0, "won_weeks": []})
                entry["wins"] += 1
                entry["won_weeks"].append({
                    "week_num": week_num,
                    "week_label": week_label,
                    "points": w["total_points"],
                    "completions": w["total_completions"],
                    "shared": len(winners) > 1,
                })

        hall_of_fame = sorted(winner_counts.values(), key=lambda x: (-x["wins"], x["name"]))
        return {
            "hall_of_fame": hall_of_fame,
            "weeks": list(reversed(weeks)),  # neueste Woche zuerst
        }

    def person_completions(self, person_id: int, period: str = "week") -> dict[str, Any]:
        tz = self._local_tz()
        now_local = datetime.now(tz)
        start_utc = self._period_start_utc(period, now_local)
        with get_connection() as conn:
            person_row = conn.execute(
                "SELECT name FROM persons WHERE id = ?", (person_id,)
            ).fetchone()
            if not person_row:
                return {"person_id": person_id, "person_name": "", "period": period, "completions": []}
            rows = conn.execute(
                """
                SELECT c.id, t.id AS task_id, t.name AS task_name,
                       COALESCE(t.points, 1) AS task_points, c.completed_at
                FROM chore_completions c
                JOIN chore_tasks t ON t.id = c.task_id
                WHERE c.person_id = ? AND c.completed_at >= ?
                ORDER BY c.completed_at DESC, c.id DESC LIMIT 100
                """,
                (person_id, start_utc.isoformat()),
            ).fetchall()
        completions = []
        for r in rows:
            completed_at = datetime.fromisoformat(r["completed_at"])
            if completed_at.tzinfo is None:
                completed_at = completed_at.replace(tzinfo=timezone.utc)
            local_dt = completed_at.astimezone(tz)
            completions.append({
                "id": r["id"],
                "task_id": r["task_id"],
                "task_name": r["task_name"],
                "task_points": r["task_points"],
                "completed_at_local": local_dt.strftime("%d.%m. %H:%M"),
            })
        return {
            "person_id": person_id,
            "person_name": person_row["name"],
            "period": period,
            "completions": completions,
        }
