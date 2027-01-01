from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from app.api.admin_auth import require_admin

from app.services.theme_service import DISPLAY_STYLES, ThemeService

router = APIRouter()


@router.get("/display/theme")
def get_theme() -> dict:
    return ThemeService().get_theme()


@router.post("/display/theme", dependencies=[Depends(require_admin)])
def save_theme(payload: dict) -> dict:
    return ThemeService().save_theme(payload)


@router.post("/display/theme/reset", dependencies=[Depends(require_admin)])
def reset_theme() -> dict:
    return ThemeService().reset_theme()


@router.get("/display/theme/effective")
def get_effective_theme() -> dict:
    """Aktuell anzuzeigendes Theme — berücksichtigt Zeitabhängiges Design (Plus)."""
    return ThemeService().get_effective_theme()


@router.get("/display/theme/schedule")
def get_theme_schedule() -> dict:
    return ThemeService().get_schedule()


@router.post("/display/theme/schedule", dependencies=[Depends(require_admin)])
def save_theme_schedule(payload: dict) -> dict:
    return ThemeService().save_schedule(payload)


@router.get("/display/style")
def get_display_style() -> dict:
    return {"style": ThemeService().get_style(), "options": list(DISPLAY_STYLES)}


@router.post("/display/style", dependencies=[Depends(require_admin)])
def save_display_style(payload: dict) -> dict:
    try:
        return {"style": ThemeService().save_style(payload.get("style"))}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/display/nav")
def get_display_nav() -> dict:
    from app.services.theme_service import NAV_ITEMS, NAV_MAX
    return {"items": ThemeService().get_nav(), "options": list(NAV_ITEMS), "max": NAV_MAX}


@router.post("/display/nav", dependencies=[Depends(require_admin)])
def save_display_nav(payload: dict) -> dict:
    try:
        return {"items": ThemeService().save_nav(payload.get("items"))}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
