"""Fernwartung: Techniker greifen über den Sync-Server auf dieses Gerät zu
(SSH, Admin-/Display-Seite, Display live über Chromium-DevTools).

Erika baut dafür ausgehend eine Verbindung auf (``agent.py``); es braucht
keine Portfreigabe. Standard: eingeschaltet (Testphase, Tester haben
zugestimmt), abschaltbar im Admin unter System → Sicherheit.
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .agent import remote_maintenance_loop
from .router import router


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    section["enabled"] = bool(section.get("enabled", True))
    return section


MODULE = ModuleSpec(
    id="remote_maintenance",
    name="Fernwartung",
    routers=(router,),
    loops=(remote_maintenance_loop,),
    config_defaults={"enabled": True},
    normalize_config=normalize_config,
)
