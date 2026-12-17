from __future__ import annotations

from fastapi import APIRouter, Depends
from app.api.admin_auth import require_admin

from app.services.layout_service import LayoutService

router = APIRouter()


@router.get("/display/layout")
def get_layout() -> dict:
    return LayoutService().get_layout()


@router.post("/display/layout", dependencies=[Depends(require_admin)])
def save_layout(payload: dict) -> dict:
    return LayoutService().save_layout(payload)


@router.post("/display/layout/reset", dependencies=[Depends(require_admin)])
def reset_layout() -> dict:
    return LayoutService().reset_layout()
