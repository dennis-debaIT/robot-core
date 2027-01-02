"""Ereignis-Meldungen: Erika meldet sich von selbst aufs Handy (Push) und in
der Glocke, wenn im Haus etwas passiert, das man wissen will:

* Müllabfuhr morgen — am Vorabend zur eingestellten Uhrzeit
* Essen morgen — am Vorabend, falls etwas aufzutauen oder anzusetzen ist
* Tore und Abpfiff des Lieblingsvereins (Liga-Modul)
* Fortschritt von Roboter, Timer und ladendem Auto als Balken (progress.py)

PV-Überschuss, Laden beendet, Akku niedrig, Wetter, Sprit usw. sind die
„Proaktiven Hinweise" (services/insight_service.py) — nicht doppelt hier.
Jede Meldung setzt das zugehörige Modul voraus (Müll, Liga).
Nur Push + Glocke, keine Ansage im Raum (quiet).
"""
from __future__ import annotations

import re
from typing import Any

from app.modules import ModuleSpec

from .loop import house_events_loop, progress_loop

_HM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def _hm(value: Any, default: str) -> str:
    v = str(value or "").strip()
    m = _HM.match(v)
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else default


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    section["enabled"] = bool(section.get("enabled", True))
    for key in ("waste_evening", "kitchen_evening", "football_goals", "progress"):
        section[key] = bool(section.get(key, True))
    section["waste_time"] = _hm(section.get("waste_time"), "19:00")
    section["kitchen_time"] = _hm(section.get("kitchen_time"), "18:00")
    return section


MODULE = ModuleSpec(
    id="house_events",
    name="Ereignis-Meldungen",
    loops=(house_events_loop, progress_loop),
    config_defaults={
        "enabled": True,
        "waste_evening": True, "waste_time": "19:00",
        "kitchen_evening": True, "kitchen_time": "18:00",
        "football_goals": True,
        "progress": True,
    },
    normalize_config=normalize_config,
)
