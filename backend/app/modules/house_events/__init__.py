"""Ereignis-Meldungen: Erika meldet sich von selbst aufs Handy (Push) und in
der Glocke, wenn im Haus etwas passiert, das man wissen will:

* Müllabfuhr morgen — am Vorabend zur eingestellten Uhrzeit
* E-Auto fertig geladen / Laden beendet (Ladestatus aus dem Fahrzeug-Profil)
* Tore und Abpfiff des Lieblingsvereins (Liga-Modul)
* PV-Überschuss — es geht länger spürbar Strom ins Netz: guter Moment, das
  E-Auto oder große Verbraucher einzuschalten

Jede Meldung setzt das zugehörige Modul voraus (Müll, Fahrzeuge, Liga, PV).
Nur Push + Glocke, keine Ansage im Raum (quiet).
"""
from __future__ import annotations

import re
from typing import Any

from app.modules import ModuleSpec

from .loop import house_events_loop

_HM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def _hm(value: Any, default: str) -> str:
    v = str(value or "").strip()
    m = _HM.match(v)
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else default


def _int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        n = default
    return max(lo, min(n, hi))


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    section["enabled"] = bool(section.get("enabled", True))
    for key in ("waste_evening", "vehicle_charged", "football_goals", "pv_surplus"):
        section[key] = bool(section.get(key, True))
    section["waste_time"] = _hm(section.get("waste_time"), "19:00")
    section["pv_surplus_min_w"] = _int(section.get("pv_surplus_min_w"), 1500, 200, 50000)
    section["pv_surplus_minutes"] = _int(section.get("pv_surplus_minutes"), 10, 1, 120)
    section["pv_window_start"] = _hm(section.get("pv_window_start"), "09:00")
    section["pv_window_end"] = _hm(section.get("pv_window_end"), "18:00")
    return section


MODULE = ModuleSpec(
    id="house_events",
    name="Ereignis-Meldungen",
    loops=(house_events_loop,),
    config_defaults={
        "enabled": True,
        "waste_evening": True, "waste_time": "19:00",
        "vehicle_charged": True,
        "football_goals": True,
        "pv_surplus": True, "pv_surplus_min_w": 1500, "pv_surplus_minutes": 10,
        "pv_window_start": "09:00", "pv_window_end": "18:00",
    },
    normalize_config=normalize_config,
)
