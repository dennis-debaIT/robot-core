from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.api.admin_auth import require_admin
from app.services import last_good, premium
from app.services.integration_config_service import IntegrationConfigService

from . import carfile
from .ev import EvService
from .service import VehicleService


router = APIRouter()


@router.get("/ev")
def get_ev_status() -> dict[str, Any]:
    result = EvService().display_data(IntegrationConfigService().get_config())
    if not result:
        raise HTTPException(status_code=503, detail="EV-Daten nicht verfügbar")
    return result


@router.get("/vehicles")
def get_vehicles() -> dict[str, Any]:
    config = IntegrationConfigService().get_config()
    return carfile.extend(current_vehicles(config), config)


@router.get("/vehicles/due")
def get_vehicles_due() -> dict[str, Any]:
    """Nur die Hinweise der Auto-Akte, ohne Home Assistant zu fragen (Startseite)."""
    return {"due": carfile.all_due(IntegrationConfigService().get_config())}


@router.post("/vehicles/due/answer", dependencies=[Depends(premium.require("car_file"))])
def answer_vehicle_due(payload: dict[str, Any]) -> dict[str, Any]:
    return _saved(lambda: carfile.answer(str(payload.get("vehicle_id") or ""), str(payload.get("kind") or ""), str(payload.get("answer") or "")))


@router.get("/vehicles/files", dependencies=[Depends(require_admin)])
def get_vehicle_files() -> dict[str, Any]:
    return carfile.for_admin()


@router.get("/vehicles/type", dependencies=[Depends(require_admin)])
def get_vehicle_type(hsn: str = "", tsn: str = "") -> dict[str, Any]:
    from app.modules.vehicles import car_types
    return {"found": car_types.lookup(hsn, tsn), "available": car_types.FILE.exists()}


@router.post("/vehicles/papers", dependencies=[Depends(require_admin), Depends(premium.require("car_file"))])
def read_vehicle_papers(payload: dict[str, Any]) -> dict[str, Any]:
    """Foto des Fahrzeugscheins vom Computer. Gespeichert wird erst mit dem Formular."""
    from app.modules.plus.photo_note import PhotoError
    from app.modules.vehicles import registration
    try:
        return registration.read(payload.get("image"))
    except PhotoError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.patch("/vehicles/files/{vehicle_id}", dependencies=[Depends(require_admin), Depends(premium.require("car_file"))])
def patch_vehicle_file(vehicle_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    _saved(lambda: carfile.save(vehicle_id, payload))
    return carfile.for_admin()


def _saved(run: Any) -> dict[str, Any]:
    try:
        return {"ok": True, "text": run()}
    except carfile.CarFileError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


def current_vehicles(config: dict[str, Any]) -> dict[str, Any]:
    """Alle Autos; was Home Assistant gerade nicht liefert, aus dem letzten Stand (``stale``/``as_of`` bei einem Ausfall)."""
    result = VehicleService().list_vehicles(config)
    result["vehicles"] = [_vehicle_with_last_good(v) for v in result.get("vehicles") or []]
    return result


# Felder mit Live-Werten aus HA — fehlen alle, ist die Fahrzeug-Cloud weg
# (HA meldet "unavailable"); dann letzten Stand statt leerer Karte zeigen.
_VEHICLE_VALUE_KEYS = ("battery", "fuel_level", "range", "charging", "plug", "odometer", "activity",
                       "remaining_charge_time", "adblue_level")


# Wie lange ein einzelner Wert ersatzweise gezeigt wird, wenn HA ihn gerade
# nicht liefert (z.B. Akku kurz "unavailable", Rest da).
_FIELD_MAX_AGE_S = 48 * 3600
# Unveränderte Werte nur alle 10 Min neu datieren → kein Schreibzugriff pro Abruf
_FIELD_REFRESH_S = 600


def _stored_fields(key: str) -> dict[str, dict[str, Any]]:
    prev = last_good.recall(key, max_age_s=_FIELD_MAX_AGE_S)
    if not isinstance(prev, dict):
        return {}
    if isinstance(prev.get("_fields"), dict):
        return {k: f for k, f in prev["_fields"].items()
                if k in _VEHICLE_VALUE_KEYS and isinstance(f, dict) and "v" in f and "t" in f}
    # älteres Format: alle Werte gemeinsam mit einem Zeitstempel
    try:
        t = datetime.fromisoformat(str(prev.get("as_of"))).timestamp()
    except ValueError:
        t = time.time()
    return {k: {"v": v, "t": t} for k, v in prev.items() if k in _VEHICLE_VALUE_KEYS and v}


def _vehicle_with_last_good(vehicle: dict[str, Any]) -> dict[str, Any]:
    """Fehlende Live-Werte einzeln durch den letzten guten Wert ersetzen.

    HA meldet einzelne Sensoren gelegentlich kurz als "unavailable" — dann
    fehlte z.B. nur der Akkustand und das Widget sprang. Jetzt wird jeder
    Wert für sich bis zu 48 h ersetzt; fehlen alle, gilt das als Ausfall."""
    vid = str(vehicle.get("id") or "")
    if not vid:
        return vehicle
    key = f"vehicle:{vid}"
    now = time.time()
    values = {k: vehicle[k] for k in _VEHICLE_VALUE_KEYS if vehicle.get(k)}
    fields = _stored_fields(key)

    for k, v in values.items():
        old = fields.get(k)
        if old and old["v"] == v and now - float(old["t"]) < _FIELD_REFRESH_S:
            continue
        fields[k] = {"v": v, "t": now}
    fields = {k: f for k, f in fields.items() if now - float(f["t"]) <= _FIELD_MAX_AGE_S}

    if values:
        last_good.remember(key, {"_fields": fields})
    else:
        last_good.mark_failed(key, f"Fahrzeug {vehicle.get('label') or vid}", "Fahrzeug-Cloud über Home Assistant",
                              "Sensoren nicht verfügbar")

    missing = {k: f for k, f in fields.items() if k not in values}
    if not missing:
        return vehicle
    out = {**vehicle, **{k: f["v"] for k, f in missing.items()}}
    if not values:
        newest = max(float(f["t"]) for f in missing.values())
        out["stale"] = True
        out["as_of"] = datetime.fromtimestamp(newest, timezone.utc).isoformat(timespec="seconds")
    return out


@router.get("/vehicles/{vehicle_id}/location-history", dependencies=[Depends(premium.require("vehicle_history"))])
def get_vehicle_location_history(vehicle_id: str, days: int = 14) -> dict[str, Any]:
    return VehicleService().location_history(vehicle_id, days)


@router.get("/vehicles/{vehicle_id}/location-history/addresses", dependencies=[Depends(premium.require("vehicle_history"))])
def get_vehicle_location_addresses(vehicle_id: str, days: int = 14) -> dict:
    return VehicleService().location_history_clustered(vehicle_id, days)


@router.get("/vehicles/geocode")
def geocode_single(lat: float, lon: float) -> dict:
    """Reverse-Geocoding für einen einzelnen Punkt (gecacht, mit Rate-Limit)."""
    address = VehicleService._reverse_geocode(lat, lon)
    return {"address": address, "lat": lat, "lon": lon}


@router.get("/vehicles/{vehicle_id}/charging-history", dependencies=[Depends(premium.require("vehicle_history"))])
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
