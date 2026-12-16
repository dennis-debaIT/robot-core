"""Abfall-Modul: Mülltonnen-Termine aus dem HA-Abfallkalender.

Pilot für das Modul-System (siehe ``app/modules/__init__.py``): Router,
Push-Loop, Standard-Konfiguration und Display-Schalter liegen hier statt in
``main.py``, ``content.py`` und ``IntegrationConfigService``.

Noch außerhalb (folgt in späteren Schritten): Display-/Admin-Oberfläche in
``frontend/``, Sync-Upload in ``sync_service.push_waste``.
"""
from __future__ import annotations

from app.modules import ModuleSpec

from .push import waste_push_loop
from .context import highlight, situation_line
from .router import router
from .service import DEFAULT_CALENDAR, normalize_config

MODULE = ModuleSpec(
    id="waste",
    name="Abfall",
    routers=(router,),
    loops=(waste_push_loop,),
    config_defaults={
        "enabled": False,
        "calendar_entity": DEFAULT_CALENDAR,
        "bins": [
            {"match": "gelb",  "label": "Gelbe Tonne", "color": "yellow"},
            {"match": "braun", "label": "Biotonne",    "color": "brown"},
            {"match": "grau",  "label": "Restmüll",    "color": "black"},
            {"match": "grün",  "label": "Grüne Tonne", "color": "green"},
        ],
        "push_notifications": {
            "enabled": True,
            "notify_time": "18:00",
            "second_time": "20:30",     # zweite Erinnerung, falls noch keiner "Müll ist draußen" gesagt hat ("" = aus)
        },
    },
    normalize_config=normalize_config,
    display_enabled=lambda cfg: bool((cfg.get("waste") or {}).get("enabled", False)),
    context=situation_line,
    highlight=highlight,
)
