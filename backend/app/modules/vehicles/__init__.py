"""Fahrzeug-Modul: Autos aus Home Assistant (Akku/Tank, Reichweite, Laden,
Standort-Verlauf, Ladehistorie).

* ``service.py`` – ``VehicleService``
* ``ev.py``      – ``EvService`` (alter E-Auto-Abschnitt ``config["ev"]``)
* ``router.py``  – ``/vehicles*``, ``/ev`` (Offline-Stand bis 48 h)
* ``carfile.py`` – Auto-Akte: TÜV, Inspektion, Reifen, Versicherung (Erika Plus)
* ``loop.py``    – Standorte und Ladevorgänge mitschreiben

Konfiguration: ``config["vehicles"]``. Der alte Abschnitt ``config["ev"]`` und
die einmalige Übernahme von dort in ``vehicles.items`` bleiben in
``IntegrationConfigService`` (braucht den gespeicherten Rohzustand).
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .loop import vehicle_location_history_loop
from .context import highlight, situation_line
from .router import router


def _int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(n, hi))


def sanitize_ev_vehicles(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    vehicles: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or f"E-Fahrzeug {index + 1}").strip()
        vehicle_id = str(item.get("id") or label.lower().replace(" ", "_")).strip() or f"ev_{index + 1}"
        vehicles.append({
            "id": vehicle_id,
            "label": label,
            "battery_entity": str(item.get("battery_entity") or "").strip(),
            "range_entity": str(item.get("range_entity") or "").strip(),
            "charging_entity": str(item.get("charging_entity") or "").strip(),
            "remaining_charge_time_entity": str(item.get("remaining_charge_time_entity") or "").strip(),
            "stop_charging_button_entity": str(item.get("stop_charging_button_entity") or "").strip(),
            "start_charging_button_entity": str(item.get("start_charging_button_entity") or "").strip(),
            "climate_button_entity": str(item.get("climate_button_entity") or "").strip(),
        })
    return vehicles


def normalize_config(vehicles: dict[str, Any]) -> dict[str, Any]:
    from .service import VehicleService
    vehicles["enabled"] = bool(vehicles.get("enabled", True))
    vehicles["location_history_days"] = _int(vehicles.get("location_history_days", 14), 14, 1, 14)
    vehicles["poll_seconds"] = _int(vehicles.get("poll_seconds", 30), 30, 10, 300)
    vehicles["door_alert"] = bool(vehicles.get("door_alert", True))
    vehicles["door_alert_minutes"] = _int(vehicles.get("door_alert_minutes", 5), 5, 1, 120)
    items = vehicles.get("items")
    vehicles["items"] = [
        VehicleService.sanitize_vehicle(item, index)
        for index, item in enumerate(items if isinstance(items, list) else [])
        if isinstance(item, dict)
    ]
    return vehicles


def _has_vehicles(cfg: dict[str, Any]) -> bool:
    section = cfg.get("vehicles") or {}
    from .carfile import plain
    return bool(section.get("enabled", True)) and any(
        v.get("enabled", True) and plain(v) or v.get("location_entity") or v.get("battery_entity") or v.get("odometer_entity") or v.get("fuel_level_entity")
        for v in section.get("items") or []
    )


MODULE = ModuleSpec(
    id="vehicles",
    name="Fahrzeuge",
    routers=(router,),
    loops=(vehicle_location_history_loop,),
    config_defaults={"enabled": True, "location_history_days": 14, "poll_seconds": 30, "door_alert": True, "door_alert_minutes": 5, "items": []},
    normalize_config=normalize_config,
    display_enabled=_has_vehicles,
    context=situation_line,
    highlight=highlight,
)
