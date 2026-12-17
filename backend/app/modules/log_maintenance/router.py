from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends
from app.api.admin_auth import require_admin
from pydantic import BaseModel, Field

from . import service

router = APIRouter()
_running = asyncio.Lock()


class RetentionUpdate(BaseModel):
    days: int | None = Field(default=None, ge=1, le=3650)
    max_entries: int | None = Field(default=None, ge=1000, le=5_000_000)


class CleanupRequest(BaseModel):
    delete_all: bool = False


@router.get("/audit-log/stats")
async def audit_log_stats() -> dict[str, Any]:
    return await asyncio.to_thread(service.stats)


@router.put("/audit-log/retention", dependencies=[Depends(require_admin)])
def update_audit_retention(payload: RetentionUpdate) -> dict[str, Any]:
    return service.set_settings(payload.model_dump(exclude_none=True))


@router.post("/audit-log/cleanup", dependencies=[Depends(require_admin)])
async def run_audit_cleanup(payload: CleanupRequest | None = None) -> dict[str, Any]:
    if _running.locked():
        return {"ok": False, "error": "Bereinigung läuft bereits."}
    async with _running:
        delete_all = bool(payload and payload.delete_all)
        result = await asyncio.to_thread(service.cleanup, delete_all=delete_all)
    return {"ok": True, **result}


@router.get("/audit-log/outages")
async def audit_outages(days: int = 30) -> dict[str, Any]:
    """Internet-/Dienst-Ausfälle (Wetter, Kraftstoff, News, Fahrzeug,
    Sprachmodell) der letzten Tage — offene und beendete."""
    from app.services import last_good
    return await asyncio.to_thread(last_good.outage_report, max(1, min(int(days), 30)))
