from __future__ import annotations

from typing import Any

from fastapi import APIRouter

router = APIRouter()


@router.get("/floors/devices")
def floor_devices() -> dict[str, Any]:
    """Saugroboter und Lichter mit ihrer Etage, für die Admin-Seite."""
    from app.modules.lights.service import LightService
    from app.services import equipment
    from . import service as F
    cfg = equipment.config()
    configs = (cfg.get("robots") or {}).get("vacuum_configs") or {}
    fixed = F.section(cfg)
    robots = [{"entity_id": r["entity_id"], "name": r.get("name") or r["entity_id"], "floor": fixed["robots"].get(r["entity_id"], ""),
               "rooms": [str(x["name"]) for x in (configs.get(r["entity_id"]) or {}).get("rooms") or [] if x.get("name")]}
              for r in equipment.robots(cfg)]
    lights = LightService().list_lights(cfg) or []
    where = F.light_floors(lights, cfg)
    members = {str(m) for l in lights if l.get("is_group") for m in l.get("members") or []}
    rows = [{"entity_id": l["entity_id"], "name": str(l.get("name") or l["entity_id"]).strip(), "floor": fixed["lights"].get(l["entity_id"], ""),
             "auto": "" if where[l["entity_id"]][1] else where[l["entity_id"]][0]}
            for l in lights if l["entity_id"] not in members]
    return {"levels": [{"id": k, "name": n} for k, n in F.LEVELS], "robots": robots, "lights": rows}
