from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.services import last_good
from app.services.ev_service import EvService
from app.services.fuel_service import FuelService
from app.services.integration_config_service import IntegrationConfigService
from app.services.vehicle_service import VehicleService


router = APIRouter()


@router.get("/ev")
def get_ev_status() -> dict[str, Any]:
    result = EvService().display_data(IntegrationConfigService().get_config())
    if not result:
        raise HTTPException(status_code=503, detail="EV-Daten nicht verfügbar")
    return result


@router.get("/fuel")
def get_fuel_prices() -> dict[str, Any]:
    config = IntegrationConfigService().get_config()
    result = FuelService().get_display_data(config)
    if result:
        last_good.remember("fuel", result)
        return result
    # HA/Tankerkönig liefert nichts (meist Internet weg): letzten Stand (max. 6 h)
    enabled = bool((config.get("fuel_prices") or {}).get("enabled", True))
    if enabled:
        last_good.mark_failed("fuel", "Kraftstoffpreise", "Tankerkönig über Home Assistant")
    stale = last_good.recall("fuel", max_age_s=6 * 3600) if enabled else None
    if stale:
        return stale
    raise HTTPException(status_code=503, detail="Kraftstoffpreise nicht verfügbar")


@router.get("/vehicles")
def get_vehicles() -> dict[str, Any]:
    result = VehicleService().list_vehicles(IntegrationConfigService().get_config())
    result["vehicles"] = [_vehicle_with_last_good(v) for v in result.get("vehicles") or []]
    return result


# Felder mit Live-Werten aus HA — fehlen alle, ist die Fahrzeug-Cloud weg
# (HA meldet "unavailable"); dann letzten Stand statt leerer Karte zeigen.
_VEHICLE_VALUE_KEYS = ("battery", "fuel_level", "range", "charging", "plug", "odometer", "activity",
                       "remaining_charge_time", "adblue_level")


def _vehicle_with_last_good(vehicle: dict[str, Any]) -> dict[str, Any]:
    vid = str(vehicle.get("id") or "")
    if not vid:
        return vehicle
    key = f"vehicle:{vid}"
    values = {k: vehicle[k] for k in _VEHICLE_VALUE_KEYS if vehicle.get(k)}
    if values:
        last_good.remember(key, values)
        return vehicle
    last_good.mark_failed(key, f"Fahrzeug {vehicle.get('label') or vid}", "Fahrzeug-Cloud über Home Assistant",
                          "Sensoren nicht verfügbar")
    stale = last_good.recall(key, max_age_s=48 * 3600)
    if isinstance(stale, dict):
        return {**vehicle, **stale}
    return vehicle


@router.get("/vehicles/{vehicle_id}/location-history")
def get_vehicle_location_history(vehicle_id: str, days: int = 14) -> dict[str, Any]:
    return VehicleService().location_history(vehicle_id, days)


@router.get("/vehicles/{vehicle_id}/location-history/addresses")
def get_vehicle_location_addresses(vehicle_id: str, days: int = 14) -> dict:
    return VehicleService().location_history_clustered(vehicle_id, days)


@router.get("/vehicles/geocode")
def geocode_single(lat: float, lon: float) -> dict:
    """Reverse-Geocoding für einen einzelnen Punkt (gecacht, mit Rate-Limit)."""
    address = VehicleService._reverse_geocode(lat, lon)
    return {"address": address, "lat": lat, "lon": lon}


@router.get("/vehicles/{vehicle_id}/charging-history")
def get_vehicle_charging_history(vehicle_id: str, period: str = "7days") -> dict[str, Any]:
    config = IntegrationConfigService().get_config()
    svc = VehicleService()
    # battery_entity aus Config ermitteln
    battery_entity = ""
    for item in (config.get("vehicles") or {}).get("items") or []:
        if str(item.get("id") or "") == vehicle_id:
            battery_entity = str(item.get("battery_entity") or "").strip()
            break
    return svc.charging_history(vehicle_id, period, battery_entity)


@router.post("/vehicles/location-history/poll")
def poll_vehicle_location_history() -> dict[str, Any]:
    return VehicleService().record_locations(IntegrationConfigService().get_config())


@router.get("/ha/doorbell")
def get_doorbell_sensors() -> dict[str, Any]:
    from app.search.providers.homeassistant import HomeAssistantProvider

    return {"doorbells": HomeAssistantProvider().get_doorbell_sensors()}
