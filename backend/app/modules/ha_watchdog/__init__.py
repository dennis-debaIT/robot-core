"""HA-Wächter: lädt hängende Integrationen in Home Assistant neu.

Erkennt nur sichere Fälle (fehlgeschlagene Integration laut HA; Roboter, bei
dem eine Integration "reinigt" meldet und die andere seitdem still ist), lädt
je Integration höchstens alle 6 Stunden neu und meldet jeden Eingriff.
Einstellung und Protokoll: Admin → Erweiterungen → HA-Wächter.
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .loop import ha_watchdog_loop
from .router import router


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    return {"enabled": bool(section.get("enabled", True))}


MODULE = ModuleSpec(
    id="ha_watchdog",
    name="HA-Wächter",
    routers=(router,),
    loops=(ha_watchdog_loop,),
    config_defaults={"enabled": True},
    normalize_config=normalize_config,
)
