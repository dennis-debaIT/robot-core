"""Logik der Hausaufgaben-Erinnerungen — ohne Loop testbar."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from app.database.db import get_connection, read_state, write_state

_STATE_KEY = "chore_reminders_state"
# Nach dieser Uhrzeit wird nichts mehr nachgeholt (z. B. nach Neustart am Abend)
LATEST = "22:00"


def _pts(n: int) -> str:  # Dativ: „mit 4 Punkten“
    return "1 Punkt" if n == 1 else f"{n} Punkten"


def _pts_nom(n: int) -> str:  # „je 4 Punkte“
    return "1 Punkt" if n == 1 else f"{n} Punkte"


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " und " + items[-1]


def due_text(tasks: list[dict[str, Any]]) -> str | None:
    """Ansagetext für fällige Aufgaben — None, wenn nichts fällig ist."""
    due = [t for t in tasks if t.get("due_state") in ("today", "overdue")]
    if not due:
        return None
    due.sort(key=lambda t: (-int(t.get("days_overdue") or 0), t.get("name", "")))
    parts = []
    for t in due[:6]:
        d = int(t.get("days_overdue") or 0)
        if d == 1:
            parts.append(f"{t['name']} (seit gestern)")
        elif d > 1:
            parts.append(f"{t['name']} (seit {d} Tagen)")
        else:
            parts.append(t["name"])
    more = f" und {len(due) - 6} weitere" if len(due) > 6 else ""
    noun = "ist" if len(due) == 1 else "sind"
    return f"Hausaufgaben-Erinnerung: Fällig {noun} {_join(parts)}{more}."


def winner_text(stats: dict[str, Any]) -> str | None:
    persons = [p for p in (stats.get("persons") or []) if int(p.get("total_points") or 0) > 0]
    if not persons:
        return None
    top = int(persons[0]["total_points"])
    winners = [p["name"] for p in persons if int(p["total_points"]) == top]
    if len(winners) > 1:
        text = f"Diese Woche gibt es einen Gleichstand: {_join(winners)} haben je {_pts_nom(top)}."
    else:
        text = f"Wochensieger bei den Hausaufgaben ist {winners[0]} mit {_pts(top)}"
        rest = [p for p in persons if p["name"] != winners[0]][:2]
        if rest:
            text += ", vor " + _join([f"{p['name']} mit {_pts(int(p['total_points']))}" for p in rest])
        text += ". Glückwunsch!"
    return text


def _in_window(now_local: datetime, start: str) -> bool:
    hm = now_local.strftime("%H:%M")
    # wer selbst eine späte Uhrzeit einstellt, bekommt sie auch: eine Stunde ab dann, längstens bis Mitternacht
    until = LATEST if start < "21:00" else "24:00" if start >= "23:00" else f"{int(start[:2]) + 1:02d}{start[2:]}"
    return start <= hm < until


def check(config: dict[str, Any], svc: Any = None, announce: Callable[[str, str], Any] | None = None,
          now: datetime | None = None) -> list[str]:
    """Ein Durchlauf. Gibt die angesagten Texte zurück."""
    if not (config.get("chores") or {}).get("enabled"):
        return []
    section = config.get("chores") or {}
    if svc is None:
        from app.modules.chores.service import ChoreService
        svc = ChoreService()
    if announce is None:
        from app.services.notification_service import NotificationService
        announce = lambda title, text: NotificationService().create_manual_notification(text, entity_id="chores", title=title)  # noqa: E731
    now_local = (now or datetime.now(timezone.utc)).astimezone(svc._local_tz())
    today = now_local.date().isoformat()
    with get_connection() as conn:
        state = read_state(conn, _STATE_KEY, {})
    state = state if isinstance(state, dict) else {}
    out: list[str] = []

    if (section.get("due_reminder_enabled", True) and state.get("due_date") != today
            and _in_window(now_local, section.get("due_reminder_time", "17:30"))):
        state["due_date"] = today
        text = due_text(svc.tasks_with_due(now=now))
        if text:
            announce("🧹 Hausaufgaben", text)
            out.append(text)

    # Sonntag (weekday 6) — Woche Mo–So, also ist die laufende Woche komplett
    week = now_local.strftime("%G-W%V")
    if (section.get("weekly_winner_enabled", True) and now_local.weekday() == 6
            and state.get("winner_week") != week
            and _in_window(now_local, section.get("weekly_winner_time", "19:00"))):
        state["winner_week"] = week
        stats = svc.overall_weekly_stats(now=now) if _accepts_now(svc.overall_weekly_stats) else svc.overall_weekly_stats()
        text = winner_text(stats)
        if text:
            announce("🏆 Wochensieger", text)
            out.append(text)

    if out or state:
        with get_connection() as conn:
            write_state(conn, _STATE_KEY, state)
    return out


def _accepts_now(fn: Callable) -> bool:
    import inspect
    try:
        return "now" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
