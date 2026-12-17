from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Body, Depends

from app.api.admin_auth import require_admin

from . import agent

router = APIRouter()


@router.get("/remote-maintenance/status", dependencies=[Depends(require_admin)])
def remote_status() -> dict[str, Any]:
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.license_service import LicenseService
    cfg = IntegrationConfigService().get_config().get("remote_maintenance") or {}
    s = agent.state
    last = s.get("last_session") or None
    return {
        "enabled": bool(cfg.get("enabled", True)),
        "connected": bool(s.get("connected")),
        "connected_minutes": round((time.time() - s["since"]) / 60) if s.get("connected") and s.get("since") else None,
        "active_sessions": int(s.get("sessions") or 0),
        "last_session": ({"label": last.get("label"), "started": last.get("started")} if last else None),
        "last_error": s.get("last_error") or "",
        "device_id": LicenseService.device_id(),
        "targets": [{"id": k, "label": v[2]} for k, v in agent.TARGETS.items()],
    }


@router.post("/remote-maintenance", dependencies=[Depends(require_admin)])
def set_remote(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from app.audit.service import AuditService
    from app.services.integration_config_service import IntegrationConfigService
    enabled = bool(payload.get("enabled"))
    IntegrationConfigService().update_config({"remote_maintenance": {"enabled": enabled}})
    AuditService().log(action="remote.toggle", target_type="remote_maintenance",
                       summary=f"Fernwartung {'eingeschaltet' if enabled else 'ausgeschaltet'}.",
                       level="info" if enabled else "warning")
    return remote_status()
