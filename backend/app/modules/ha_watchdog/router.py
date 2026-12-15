from __future__ import annotations

from typing import Any

from fastapi import APIRouter

router = APIRouter()


@router.get("/ha-watchdog/status")
def watchdog_status() -> dict[str, Any]:
    """Letzte Eingriffe des HA-Wächters (für die Admin-Seite)."""
    from .service import status
    return status()
