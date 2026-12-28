"""Werkzeug: Termin in den Home-Assistant-Kalender eintragen."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from app.brain.tools import Tool, ToolContext, local_tz, parse_local_datetime


def _add_event(args: dict[str, Any], ctx: ToolContext) -> str:
    from .service import CalendarWriteService
    title = " ".join(str(args.get("titel") or "").split())[:120]
    from . import change, titles
    title = titles.from_clause(title) or title
    if titles.problem(title):
        return "FEHLER: Titel fehlt oder ist unvollständig. Nichts eingetragen. Frag, wie der Termin heißen soll."
    svc = CalendarWriteService()
    entity = svc.resolve_entity(ctx.person_name)
    if not entity:
        return "FEHLER: Kein Schreibkalender eingerichtet (Admin → Kalender bzw. Personen)."
    start = parse_local_datetime(args.get("beginn"))
    try:
        minutes = int(args.get("dauer_minuten") or 60)
    except (TypeError, ValueError):
        minutes = 60
    minutes = max(5, min(minutes, 24 * 60))
    # HA erwartet lokale Zeit ohne Zone — erst umrechnen (z. B. "…Z"), dann Zone weg
    start = start.astimezone(local_tz()).replace(tzinfo=None)
    end = start + timedelta(minutes=minutes)
    if not svc.create_event(entity, title, start, end):
        return "FEHLER: Home Assistant hat den Termin nicht angenommen."
    change.note(ctx.person_name, entity, title, start.isoformat())
    from app.services.situation_service import WEEKDAYS
    return (f"OK: Termin „{title}“ eingetragen am {WEEKDAYS[start.weekday()]}, {start:%d.%m.%Y} "
            f"von {start:%H:%M} bis {end:%H:%M} Uhr.")


def tools(config: dict[str, Any]) -> list[Tool]:
    if not (config.get("calendar") or {}).get("enabled", True):
        return []
    return [Tool(
        name="termin_eintragen", label="Termine eintragen",
        description=("Trägt einen Termin in den Familienkalender ein. Nur wenn die Person das will "
                     "(z. B. 'trag ein', 'ich habe am … einen Termin', oder sie nimmt dein Angebot an). "
                     "Fehlt Tag oder Uhrzeit, frag nach und trag nichts ein."),
        parameters={"properties": {
            "titel": {"type": "string", "description": "Titel, z. B. 'Zahnarzt'"},
            "beginn": {"type": "string", "description": "Lokaler Beginn im ISO-Format, z. B. 2026-12-18T09:30"},
            "dauer_minuten": {"type": "integer", "description": "Dauer in Minuten, Standard 60"},
        }},
        required=("titel", "beginn"), run=_add_event,
    )]
