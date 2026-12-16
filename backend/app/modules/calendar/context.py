"""Lagebild-Zeile: Termine der nächsten Tage (nur Uhrzeit und Titel)."""
from __future__ import annotations

from typing import Any

MAX_DAYS = 7      # höchstens so viele Tage mit Terminen aufzählen
MAX_CHARS = 520   # unter situation_service.MAX_LINE: nie mitten im Termin abschneiden


def _window_days(config: dict[str, Any]) -> int:
    """Abfragefenster wie in router.get_calendar (days_count, 1–30)."""
    try:
        n = int((config.get("calendar") or {}).get("days_count") or 7)
    except (TypeError, ValueError):
        n = 7
    return max(1, min(30, n))


def situation_line(config: dict[str, Any]) -> str | None:
    if not (config.get("calendar") or {}).get("enabled", True):
        return None
    from app.services.situation_service import short
    from .router import get_calendar

    data = get_calendar()
    days = data.get("days") if isinstance(data, dict) else None
    if not isinstance(days, list):
        return None
    # days enthält nur Tage MIT Terminen → Spanne aus der Konfiguration
    span = _window_days(config)
    truncated = len(days) > MAX_DAYS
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
    if not out:
        return f"Termine: keine in den nächsten {span} Tagen."
    tail = " (weitere Termine nicht aufgeführt)" if more or truncated else ""
    return f"Termine der nächsten {span} Tage{tail}: " + "; ".join(out) + "."


SOON_HOURS = 3


def highlight(config: dict[str, Any]) -> str | None:
    """Kurzlage: Termine, die gerade laufen oder in den nächsten Stunden beginnen."""
    if not (config.get("calendar") or {}).get("enabled", True):
        return None
    from app.services.situation_service import now_local, short
    from .router import get_calendar

    data = get_calendar()
    days = data.get("days") if isinstance(data, dict) else None
    if not isinstance(days, list) or not days:
        return None
    # days[0] kann ein früher begonnener Mehrtagestermin sein → "Heute" suchen
    today = next((d for d in days if isinstance(d, dict)
                  and str(d.get("label") or "").strip().lower() == "heute"), None)
    if today is None:
        return None
    now = now_local()
    now_min = now.hour * 60 + now.minute
    items = []
    for e in today.get("events") or []:
        if not isinstance(e, dict) or not e.get("title") or e.get("is_allday") or not e.get("time"):
            continue
        try:
            h, m = (int(x) for x in str(e["time"]).split(":")[:2])
            start = h * 60 + m
            eh, em = (int(x) for x in str(e.get("end_time") or e["time"]).split(":")[:2])
            end = eh * 60 + em
        except (TypeError, ValueError):
            continue
        title = short(e["title"], 60)
        if start <= now_min < end:
            items.append(f"{title} läuft gerade (bis {e.get('end_time')})")
        elif 0 <= start - now_min <= SOON_HOURS * 60:
            items.append(f"{e['time']} {title}")
    return "Termine gleich: " + ", ".join(items[:3]) + "." if items else None
