from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from app.api.admin_auth import require_admin

from app.services.integration_config_service import IntegrationConfigService

from . import service

router = APIRouter()


@router.get("/appliances")
def get_appliances() -> dict[str, Any]:
    cfg = IntegrationConfigService().get_config()
    section = cfg.get("appliances") or {"enabled": False, "devices": []}
    return {**section, "status": service.live_status(cfg),
            "default_done_states": service.DEFAULT_DONE_STATES}


@router.put("/appliances", dependencies=[Depends(require_admin)])
def put_appliances(payload: dict[str, Any]) -> dict[str, Any]:
    section = service.normalize_config({
        "enabled": payload.get("enabled", False),
        "devices": payload.get("devices") or [],
    })
    IntegrationConfigService().update_config({"appliances": section})
    return get_appliances()


@router.post("/appliances/{device_id}/test")
def test_announcement(device_id: str) -> dict[str, Any]:
    """Probe-Ansage für ein Gerät (wie nach einem 1,5-stündigen Lauf)."""
    cfg = IntegrationConfigService().get_config()
    dev = next((d for d in (cfg.get("appliances") or {}).get("devices") or [] if d["id"] == device_id), None)
    if not dev:
        return {"ok": False, "error": "Gerät nicht gefunden"}
    return {"ok": True, "message": service.announce(dev, 90 * 60)}


_STATUS_HINT = ("wasch", "washer", "washing", "trockn", "dryer", "spül", "spuel", "dishwash",
                "geschirr", "operation_state", "program", "programm")


@router.get("/appliances/candidates")
def candidates() -> dict[str, Any]:
    """Vorschläge für die Admin-Auswahl: Leistungssensoren (W/kW) und
    Status-Sensoren, die nach Haushaltsgerät aussehen."""
    from app.search.providers.homeassistant import HomeAssistantProvider
    states = HomeAssistantProvider()._get("/states") or []
    power, status = [], []
    for s in states:
        eid = str(s.get("entity_id") or "")
        attrs = s.get("attributes") or {}
        name = str(attrs.get("friendly_name") or eid)
        if eid.startswith("sensor.") and attrs.get("unit_of_measurement") in ("W", "kW") \
                and attrs.get("device_class", "power") == "power":
            power.append({"entity_id": eid, "name": name, "state": s.get("state"),
                          "unit": attrs.get("unit_of_measurement")})
        elif eid.split(".")[0] in ("sensor", "binary_sensor", "select") and \
                any(h in (eid + " " + name).lower() for h in _STATUS_HINT):
            status.append({"entity_id": eid, "name": name, "state": s.get("state")})
    power.sort(key=lambda x: x["name"].lower())
    status.sort(key=lambda x: x["name"].lower())
    return {"power": power[:300], "status": status[:100]}
