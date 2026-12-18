"""Kraftstoff-Modul: Spritpreise (Tankerkönig über Home Assistant).

* ``service.py`` – ``FuelService`` (Tankstellen-Katalog, Preise fürs Display)
* ``router.py``  – ``/fuel`` (Offline-Stand bis 6 h)

Konfiguration: ``config["fuel_prices"]`` (deshalb weicht die Modul-ID vom
Ordnernamen ab). Ist keine Tankstelle gewählt, wird beim Lesen die erste
aus Home Assistant genommen.
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .context import situation_line
from .router import router


def _allowed_types() -> set[str]:
    from .service import FuelService
    return {item["id"] for item in FuelService().type_options()}


def sanitize_fuel_types(value: Any) -> list[str]:
    if not isinstance(value, list):
        return ["diesel"]
    allowed = _allowed_types()
    return [str(item) for item in value if str(item) in allowed]


def sanitize_fuel_assignments(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    allowed = _allowed_types()
    assignments: dict[str, str] = {}
    for key, entity_id in value.items():
        type_id = str(key)
        entity = str(entity_id or "").strip()
        if type_id in allowed and entity:
            assignments[type_id] = entity
    return assignments


def _default_station_id() -> str:
    from .service import FuelService
    stations = FuelService().station_catalog()
    return str(stations[0]["id"]) if stations else ""


def normalize_config(fuel: dict[str, Any]) -> dict[str, Any]:
    fuel["enabled"] = bool(fuel.get("enabled", True))
    fuel["fuel_types"] = sanitize_fuel_types(fuel.get("fuel_types"))
    fuel["selected_station_id"] = str(fuel.get("selected_station_id") or "").strip() or _default_station_id()
    raw = fuel.get("selected_entities")
    fuel["selected_entities"] = [str(i) for i in raw if str(i)] if isinstance(raw, list) else []
    fuel["fuel_assignments"] = sanitize_fuel_assignments(fuel.get("fuel_assignments"))
    return fuel


MODULE = ModuleSpec(
    id="fuel_prices",
    name="Kraftstoffpreise",
    routers=(router,),
    config_defaults={"enabled": True, "fuel_types": ["diesel"], "selected_station_id": "", "selected_entities": []},
    normalize_config=normalize_config,
    context=situation_line,
)
