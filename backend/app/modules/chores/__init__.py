"""Hausaufgaben-Modul (Erika Plus).

* Aufgaben verwalten, Erledigungen protokollieren, Punkte und Wochenstatistik
  (``service.py``, Endpunkte ``/chores/*`` in ``router.py``)
* Aufgaben mit „alle N Tage“ und Fälligkeit
* Erinnerungen (``reminders.py``/``loop.py``): tägliche Ansage fälliger
  Aufgaben und Sonntagabend der Wochensieger

Konfiguration: ``config["chores"]``. Im Community-Build wird der ganze Ordner
entfernt (``backend/Dockerfile``). Der Sprach-Skill liegt in
``app/skills/155_chores.py`` und bleibt stumm, wenn das Modul fehlt.
"""
from __future__ import annotations

import re
from typing import Any

from app.modules import ModuleSpec

from .loop import chore_reminders_loop
from .context import highlight, situation_line
from .router import router
from .tools import tools as _tools

_HM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _hm(value: Any, default: str) -> str:
    v = str(value or "").strip()
    if re.fullmatch(r"\d:[0-5]\d", v):
        v = "0" + v
    return v if _HM.match(v) else default


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    section["enabled"] = bool(section.get("enabled", False))
    section["overall_winner_enabled"] = bool(section.get("overall_winner_enabled", True))
    section["due_reminder_enabled"] = bool(section.get("due_reminder_enabled", True))
    section["due_reminder_time"] = _hm(section.get("due_reminder_time"), "17:30")
    section["weekly_winner_enabled"] = bool(section.get("weekly_winner_enabled", True))
    section["weekly_winner_time"] = _hm(section.get("weekly_winner_time"), "19:00")
    return section


MODULE = ModuleSpec(
    id="chores",
    name="Hausaufgaben",
    routers=(router,),
    loops=(chore_reminders_loop,),
    config_defaults={
        "enabled": False,
        "overall_winner_enabled": True,
        "due_reminder_enabled": True,
        "due_reminder_time": "17:30",
        "weekly_winner_enabled": True,
        "weekly_winner_time": "19:00",
    },
    normalize_config=normalize_config,
    display_enabled=lambda cfg: bool((cfg.get("chores") or {}).get("enabled", False)),
    context=situation_line,
    highlight=highlight,
    tools=_tools,
)
