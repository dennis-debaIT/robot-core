from __future__ import annotations

from typing import Any

from fastapi import APIRouter

router = APIRouter()


@router.get("/situation/sources")
def get_situation_sources() -> dict[str, Any]:
    """Alle Quellen des Lagebilds mit Namen und ob sie eingeschaltet sind."""
    from app.services.situation_service import list_sources
    return {"sources": list_sources()}


@router.get("/situation/preview")
def get_situation_preview() -> dict[str, Any]:
    """Das Lagebild genau so, wie es das Sprachmodell gerade bekäme."""
    from app.services.situation_service import build_situation, is_enabled
    if not is_enabled():
        return {"enabled": False, "text": ""}
    text = build_situation(use_cache=False)
    return {"enabled": True, "text": text, "chars": len(text)}
