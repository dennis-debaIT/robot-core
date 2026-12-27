"""Kalender-Modul: Home-Assistant-Kalender auf dem Display und per Sprache.

* ``router.py``  – ``/calendar`` (nächste Tage), ``/calendar/month``,
                   ``/ha/calendars``, ``/ha/calendar/entities``, ``/ha/calendar/create``
* ``events.py``  – anlegen, ändern, löschen (Display ``/calendar/event…``, App ``calendar_save/update/delete``)
* ``service.py`` – ``CalendarWriteService`` (Termine in HA anlegen)

Das Lesen der Termine übernimmt ``app/search/providers/homeassistant.py``,
weil die Sprachsuche es ebenfalls braucht. Der Abfallkalender
(``waste.calendar_entity``) wird hier immer ausgeblendet.

Konfiguration: ``config["calendar"]``.
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .context import highlight, situation_line
from .router import router
from .tools import tools as _tools


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    section["enabled"] = bool(section.get("enabled", True))
    try:
        days = int(section.get("days_count") or 7)
    except (TypeError, ValueError):
        days = 7
    section["days_count"] = max(1, min(30, days))
    raw = section.get("selected_calendars")
    section["selected_calendars"] = [str(i) for i in raw if str(i)] if isinstance(raw, list) else []
    section["colors"] = {k: str(v) for k, v in (section.get("colors") or {}).items()}
    if section.get("open_trigger") not in ("nav", "widget", "both"):
        section["open_trigger"] = "both"
    return section


MODULE = ModuleSpec(
    id="calendar",
    name="Kalender",
    routers=(router,),
    config_defaults={
        "enabled": True,
        "days_count": 7,
        "selected_calendars": [],
        "colors": {},
        "open_trigger": "both",
    },
    normalize_config=normalize_config,
    display_enabled=lambda cfg: bool((cfg.get("calendar") or {}).get("enabled", True)),
    context=situation_line,
    highlight=highlight,
    tools=_tools,
)
