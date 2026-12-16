"""Roboter-Modul: Saug-/Wischroboter aus Home Assistant.

Router (``/ha/robots*``), Fehlerhistorie-Loop, Restlaufzeit (``eta.py``,
Lern-Loop alle 6 h), Standard-Konfiguration,
Bereinigung und Display-Schalter. Dienst: ``app/services/robot_service.py``.
Die Entitäts-Auswahl für die Einrichtung (``capabilities``) bleibt im
IntegrationConfigService, weil sie Lichter/Fahrzeuge gemeinsam erkennt.
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .context import highlight, situation_line
from .loop import robot_error_history_loop, robot_eta_learn_loop
from .router import router


def normalize_config(robots: dict[str, Any]) -> dict[str, Any]:
    from app.services.integration_config_service import IntegrationConfigService as ICS
    robots["enabled"] = bool(robots.get("enabled", True))
    robots["selected_entities"] = ICS._sanitize_string_list(robots.get("selected_entities"))
    robots["state_mappings"] = ICS._sanitize_robot_state_mappings(robots.get("state_mappings"))
    robots["vacuum_configs"] = ICS._sanitize_vacuum_configs(robots.get("vacuum_configs"))
    return robots


def _display_enabled(cfg: dict[str, Any]) -> bool:
    robots = cfg.get("robots") or {}
    return bool(robots.get("enabled", True)) and bool(robots.get("selected_entities"))


MODULE = ModuleSpec(
    id="robots",
    name="Roboter",
    routers=(router,),
    loops=(robot_error_history_loop, robot_eta_learn_loop),
    config_defaults={"enabled": True, "selected_entities": [], "state_mappings": {}, "vacuum_configs": {}},
    normalize_config=normalize_config,
    display_enabled=_display_enabled,
    context=situation_line,
    highlight=highlight,
)
