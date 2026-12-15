"""Lagebild-Zeile: Termine der nächsten Tage (nur Uhrzeit und Titel)."""
from __future__ import annotations

from typing import Any

MAX_DAYS = 7
MAX_CHARS = 520   # unter situation_service.MAX_LINE: nie mitten im Termin abschneiden


def situation_line(config: dict[str, Any]) -> str | None:
    if not (config.get("calendar") or {}).get("enabled", True):
        return None
    from app.services.situation_service import short
    from .router import get_calendar

    data = get_calendar()
    days = data.get("days") if isinstance(data, dict) else None
    if not isinstance(days, list):
        return None
    days = days[:MAX_DAYS]
    out: list[str] = []
    used = 0
    more = False
    for day in days:
        events = [e for e in (day.get("events") or []) if isinstance(e, dict) and e.get("title")]
        label = str(day.get("label") or "").strip()
        head = f"{day.get('weekday') or ''} {day.get('date') or ''}".strip()
        if label and label.lower() not in {str(day.get("weekday") or "").lower()}:
            head = f"{label} ({head})"
        if not events:
            continue
        items = []
        for e in events:
            title = short(e.get("title"), 60)
            if e.get("is_allday") or not e.get("time"):
                item = f"ganztägig {title}"
            else:
                end = f"–{e['end_time']}" if e.get("end_time") else ""
                item = f"{e['time']}{end} {title}"
            cost = len(item) + (len(head) + 4 if not items else 2)
            if used + cost > MAX_CHARS:
                more = True
                break
            used += cost
            items.append(item)
        if items:
            out.append(f"{head}: " + ", ".join(items))
        if more:
            break
    span = len(days)
    if not out:
        return f"Termine: keine in den nächsten {span} Tagen." if span else None
    tail = " (weitere Termine nicht aufgeführt)" if more else ""
    return f"Termine der nächsten {span} Tage{tail}: " + "; ".join(out) + "."
