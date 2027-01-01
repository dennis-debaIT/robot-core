from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.api.admin_auth import require_admin
from app.services import premium

from . import service
from .find import KINDS

router = APIRouter()


@router.get("/plugs", dependencies=[Depends(require_admin)])
def get_plugs() -> dict[str, Any]:
    from app.services import equipment
    cfg = equipment.config()
    section = cfg.get("plugs") or {}
    done = {d.get("power_entity") for d in (cfg.get("appliances") or {}).get("devices") or [] if d.get("enabled", True)} if (cfg.get("appliances") or {}).get("enabled") else set()
    return {"enabled": section.get("enabled", True), "alerts": section.get("alerts", True), "plus": premium.has(service.FEATURE), "price": bool(service.price(cfg)),
            "devices": [{**d, "done": d["id"] in done} for d in service.view(cfg)]}


@router.put("/plugs/{entity_id}", dependencies=[Depends(require_admin)])
def put_plug(entity_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    row = next((r for r in service.found() if r["id"] == entity_id), None)
    if row is None:
        raise HTTPException(404, "Diese Steckdose sehe ich gerade nicht.")
    name = str(payload["name"]).strip() if payload.get("name") is not None else None
    if name == "":
        raise HTTPException(400, "Bitte einen Namen eintragen.")
    kind = payload.get("kind")
    if kind is not None and kind not in KINDS:
        raise HTTPException(400, "Unbekannte Art.")
    hours = payload.get("hours")
    if hours is not None and (not isinstance(hours, int) or not 1 <= hours <= 12):
        raise HTTPException(400, "Bitte 1 bis 12 Stunden eintragen.")
    service.assign(entity_id, None if name == row["name"] else name, kind, None if payload.get("watch") is None else bool(payload["watch"]), hours=hours)
    if payload.get("done") is not None:
        service.tell_when_done(entity_id, name or row["name"], bool(payload["done"]))
    return {"ok": True}
