"""Lagebild-Zeile: fällige Hausaufgaben."""
from __future__ import annotations

from typing import Any


def situation_line(config: dict[str, Any]) -> str | None:
    if not (config.get("chores") or {}).get("enabled", False):
        return None
    from datetime import timedelta

    from app.services.situation_service import now_local
    from .router import list_chore_tasks

    tomorrow_iso = (now_local().date() + timedelta(days=1)).isoformat()

    tasks = [t for t in (list_chore_tasks().get("tasks") or []) if t.get("active", True)]
    overdue, today, tomorrow = [], [], []
    for t in tasks:
        name = str(t.get("name") or "").strip()
        if not name:
            continue
        state = t.get("due_state")
        if state == "overdue":
            n = int(t.get("days_overdue") or 0)
            overdue.append(f"{name} (seit {n} {'Tag' if n == 1 else 'Tagen'})" if n else name)
        elif state == "today":
            today.append(name)
        elif state == "ok" and str(t.get("due_date") or "") == tomorrow_iso:
            tomorrow.append(name)
    parts = []
    if overdue:
        parts.append("überfällig: " + ", ".join(overdue))
    if today:
        parts.append("heute fällig: " + ", ".join(today))
    if tomorrow:
        parts.append("morgen fällig: " + ", ".join(tomorrow))
    if not parts:
        return "Hausaufgaben: heute nichts fällig." if tasks else None
    return "Hausaufgaben – " + "; ".join(parts) + "."


def highlight(config: dict[str, Any]) -> str | None:
    """Kurzlage: überfällige und heute fällige Hausaufgaben."""
    if not (config.get("chores") or {}).get("enabled", False):
        return None
    from .router import list_chore_tasks

    tasks = [t for t in (list_chore_tasks().get("tasks") or []) if t.get("active", True)]
    overdue = [str(t.get("name")).strip() for t in tasks if t.get("due_state") == "overdue" and t.get("name")]
    today = [str(t.get("name")).strip() for t in tasks if t.get("due_state") == "today" and t.get("name")]
    parts = []
    if overdue:
        parts.append("überfällig: " + ", ".join(overdue[:4]))
    if today:
        parts.append("heute fällig: " + ", ".join(today[:4]))
    return "Hausaufgaben – " + "; ".join(parts) + "." if parts else None
