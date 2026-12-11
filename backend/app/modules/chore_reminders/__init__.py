"""Hausaufgaben-Erinnerungen (Plus, gehört zum Hausaufgaben-Modul).

* Tägliche Erinnerung zur eingestellten Uhrzeit an fällige/überfällige
  Aufgaben (Aufgaben mit „alle N Tage“).
* Sonntagabend: Ansage des Wochensiegers.

Ansage + Glocke + Push über ``create_manual_notification``. Läuft nur, wenn
``chores.enabled`` aktiv ist. Im Community-Build wird der Ordner entfernt.
"""
from __future__ import annotations

import re
from typing import Any

from app.modules import ModuleSpec

from .loop import chore_reminders_loop

_HM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _hm(value: Any, default: str) -> str:
    v = str(value or "").strip()
    if re.fullmatch(r"\d:[0-5]\d", v):
        v = "0" + v
    return v if _HM.match(v) else default


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    section["due_reminder_enabled"] = bool(section.get("due_reminder_enabled", True))
    section["due_reminder_time"] = _hm(section.get("due_reminder_time"), "17:30")
    section["weekly_winner_enabled"] = bool(section.get("weekly_winner_enabled", True))
    section["weekly_winner_time"] = _hm(section.get("weekly_winner_time"), "19:00")
    return section


MODULE = ModuleSpec(
    id="chore_reminders",
    name="Hausaufgaben-Erinnerungen",
    loops=(chore_reminders_loop,),
    config_defaults={"due_reminder_enabled": True, "due_reminder_time": "17:30",
                     "weekly_winner_enabled": True, "weekly_winner_time": "19:00"},
    normalize_config=normalize_config,
)
