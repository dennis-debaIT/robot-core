from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.services import last_good
from app.services.integration_config_service import IntegrationConfigService

from .service import FuelService

router = APIRouter()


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


@router.get("/fuel/details")
def get_fuel_details() -> dict[str, Any]:
    from .details import details
    if data := details(IntegrationConfigService().get_config()):
        return data
    raise HTTPException(status_code=503, detail="Kraftstoffpreise nicht verfügbar")


@router.get("/fuel/history")
def get_fuel_history(entity_id: str, days: int = 7) -> dict[str, Any]:
    """Preisverlauf einer eingerichteten Tankstelle, derselbe wie in der App."""
    from app.services import app_info
    try:
        return app_info._fuel_history(entity_id, days)
    except app_info.AppInfoError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
