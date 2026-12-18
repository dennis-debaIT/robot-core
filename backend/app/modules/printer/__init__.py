"""Drucker-Modul: 3D-Drucker-Status (Anycubic über Home Assistant/MQTT).

Router (``/ha/printer*``), Standard-Konfiguration, Bereinigung und
Display-Schalter. Dienst: ``app/services/printer_service.py``.
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .context import highlight, situation_line
from .router import router


def normalize_config(printer: dict[str, Any]) -> dict[str, Any]:
    printer["enabled"] = bool(printer.get("enabled", False))
    printer["printer_ip"] = str(printer.get("printer_ip") or "").strip()
    printer["mqtt_user"] = str(printer.get("mqtt_user") or "").strip()
    printer["mqtt_pass"] = str(printer.get("mqtt_pass") or "")
    printer["entity_prefix"] = str(printer.get("entity_prefix") or "anycubic_kobra_s1").strip()
    printer.setdefault("entity_overrides", {})
    return printer


MODULE = ModuleSpec(
    id="printer",
    name="Drucker",
    routers=(router,),
    config_defaults={
        "enabled": False,
        "printer_ip": "",
        "mqtt_user": "",
        "mqtt_pass": "",
        "entity_prefix": "anycubic_kobra_s1",
        "entity_overrides": {},
    },
    normalize_config=normalize_config,
    display_enabled=lambda cfg: bool((cfg.get("printer") or {}).get("enabled", False)),
    context=situation_line,
    highlight=highlight,
)
