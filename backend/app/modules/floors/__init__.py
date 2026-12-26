"""Modul „Etagen“: „Saug oben“, „Mach unten alle Lichter aus“.

``config["floors"]``: ``robots`` und ``lights`` (``{entity_id: etage}``, Etagen siehe ``service.LEVELS``).
Leer heißt: keine Etagen, nichts ändert sich.
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .router import router
from .service import ORDER


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    def clean(raw: Any) -> dict[str, str]:
        return {str(k): v for k, v in (raw.items() if isinstance(raw, dict) else []) if v in ORDER and "." in str(k)}
    return {"robots": clean(section.get("robots")), "lights": clean(section.get("lights"))}


MODULE = ModuleSpec(id="floors", name="Etagen", routers=(router,), config_defaults={"robots": {}, "lights": {}}, normalize_config=normalize_config)
