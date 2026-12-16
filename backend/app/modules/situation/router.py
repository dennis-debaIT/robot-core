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
    """Das Lagebild genau so, wie es das Sprachmodell gerade bekäme — dazu die
    Details, die es über „nachschlagen“ holen kann."""
    from app.brain.tools import LOOKUP, active_tools
    from app.services.situation_service import build_situation, is_enabled
    if not is_enabled():
        return {"enabled": False, "text": ""}
    brief = any(t.name == LOOKUP for t in active_tools())
    text = build_situation(use_cache=False, brief=brief)
    out = {"enabled": True, "brief": brief, "text": text, "chars": len(text)}
    if brief:
        details = build_situation(use_cache=False)
        out.update(details=details, details_chars=len(details))
    return out


@router.get("/situation/actions")
def get_situation_actions() -> dict[str, Any]:
    """Alle Werkzeuge (Aktionen) mit Bezeichnung und Schalterstand."""
    from app.brain.tools import all_tools
    from app.services.integration_config_service import IntegrationConfigService
    config = IntegrationConfigService().get_config()
    section = config.get("situation") or {}
    chosen = section.get("actions") or {}
    return {
        "enabled": bool(section.get("actions_enabled", True)),
        "actions": [{"id": t.name, "name": t.label, "enabled": bool(chosen.get(t.name, True))}
                    for t in all_tools(config)],
    }
