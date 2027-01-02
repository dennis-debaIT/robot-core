"""Unwetter-Wächter: amtliche Warnungen des Deutschen Wetterdienstes für den eigenen Ort, mit dem, was im Haus zu tun ist.

* ``alerts.py``  – Warnungen holen und lesbar machen (Bright Sky, offene Daten des DWD, ohne Schlüssel)
* ``advice.py``  – was bei euch zu tun ist: offene Fenster, Markise, Mähroboter, Tonnen, Termine
* ``service.py`` – einmal melden, kurz vorher an Offenes erinnern, Auskunft für Sprache, Display und App

Kostenlos, denn es geht um Sicherheit. Alle Sätze sind fest: Eine Warnung formuliert kein Sprachmodell um."""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .loop import storm_loop
from .service import highlight, situation_line


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    return {"enabled": bool(section.get("enabled", True)), "ice": bool(section.get("ice", True)), "minor": bool(section.get("minor", False))}


MODULE = ModuleSpec(
    id="storm",
    name="Unwetter-Wächter",
    loops=(storm_loop,),
    config_defaults={"enabled": True, "ice": True, "minor": False},
    normalize_config=normalize_config,
    context=situation_line,
    highlight=highlight,
)
