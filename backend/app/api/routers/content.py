from __future__ import annotations

import concurrent.futures as _cf
import json as _json
import time as _t
import urllib.request as _req
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, RedirectResponse

from app.api.deps import DISPLAY_CHORES_JS, DISPLAY_CSS, DISPLAY_INDEX, DISPLAY_LIGA_JS, DISPLAY_PLUS_JS, DISPLAY_SYNC_JS, FAVICON_PNG
from app.database.db import get_connection, read_state
from app.services.integration_config_service import IntegrationConfigService
from app.services import last_good as _last_good


router = APIRouter()

@router.get("/weather")
def get_weather_display(location: str | None = None) -> dict[str, Any]:
    from app.search.providers.weather import get_weather_display_data

    config = IntegrationConfigService().get_weather_config()
    if not config.get("enabled", True):
        return {"enabled": False}
    key = "weather:" + (location or "").strip().lower()
    result = get_weather_display_data(config, location)
    if result:
        _last_good.remember(key, result)
        return result
    # Internet weg: letzten Stand (max. 24 h) mit Zeitstempel statt Fehler
    _last_good.mark_failed(key, "Wetter" + (f" ({location.strip()})" if (location or "").strip() else ""),
                           "api.open-meteo.com")
    stale = _last_good.recall(key, max_age_s=24 * 3600)
    if stale:
        return stale
    return {"enabled": True, "error": "unavailable"}


def _sync_has_feature() -> bool:
    from app.services.feature_service import FeatureService
    return FeatureService().has_feature("sync")


@router.get("/display/state")
def get_display_state() -> dict[str, Any]:
    import os as _os
    config = IntegrationConfigService().get_config()
    config_version = config.get("meta", {}).get("version", 1)
    app_hash = _os.environ.get("GIT_HASH", "").strip() or "dev"
    modules = {
        "sync":        bool((config.get("sync")         or {}).get("enabled", False)) and _sync_has_feature(),
        "messages":    bool((config.get("messages")     or {}).get("enabled", False)) and _sync_has_feature(),
    }
    # Module aus app/modules/* melden ihren Display-Schalter selbst
    from app.modules import display_flags
    modules.update(display_flags(config))
    cal_cfg = config.get("calendar") or {}
    calendar_config = {"open_trigger": cal_cfg.get("open_trigger", "both")}
    with get_connection() as conn:
        raw = read_state(conn, "display_intent")
    from app.services.health_service import get_health
    health = get_health()
    base = {"mode": "idle", "config_version": config_version, "modules": modules, "app_hash": app_hash, "calendar_config": calendar_config, "health": health}
    if not raw:
        return base
    try:
        intent = _json.loads(raw) if isinstance(raw, str) else raw
        intent["config_version"] = config_version
        intent["modules"] = modules
        intent["app_hash"] = app_hash
        intent["calendar_config"] = calendar_config
        intent["health"] = health
        expires = intent.get("expires_at")
        if expires and datetime.now(timezone.utc) > datetime.fromisoformat(expires):
            return base
        return intent
    except Exception:
        return base


@router.get("/display", response_model=None)
def display_panel() -> FileResponse | RedirectResponse:
    with get_connection() as conn:
        state = read_state(conn, "setup_state", {}) or {}
    if not state.get("completed"):
        return RedirectResponse(url="/setup", status_code=302)
    return FileResponse(
        DISPLAY_INDEX,
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@router.get("/display.css")
def display_styles() -> FileResponse:
    return FileResponse(
        DISPLAY_CSS,
        media_type="text/css",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@router.get("/display-plus.js")
def display_plus_js() -> FileResponse:
    # Erika Plus: fehlt die Datei (Community-Build), liefert das 404 —
    # window._pvPlus bleibt undefiniert und die Upgrade-Box greift.
    if not DISPLAY_PLUS_JS.exists():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(
        DISPLAY_PLUS_JS,
        media_type="application/javascript",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@router.get("/display-chores.js")
def display_chores_js() -> FileResponse:
    # Erika Plus: fehlt die Datei (Community-Build), liefert das 404 —
    # window._choresPlus bleibt undefiniert und die Upgrade-Box greift.
    if not DISPLAY_CHORES_JS.exists():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(
        DISPLAY_CHORES_JS,
        media_type="application/javascript",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@router.get("/display-liga.js")
def display_liga_js() -> FileResponse:
    if not DISPLAY_LIGA_JS.exists():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(
        DISPLAY_LIGA_JS,
        media_type="application/javascript",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@router.get("/display-sync.js")
def display_sync_js() -> FileResponse:
    if not DISPLAY_SYNC_JS.exists():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(
        DISPLAY_SYNC_JS,
        media_type="application/javascript",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@router.get("/favicon.png")
def favicon() -> FileResponse:
    if not FAVICON_PNG.exists():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(FAVICON_PNG, media_type="image/png", headers={"Cache-Control": "max-age=86400"})


@router.get("/reply/latest")
def get_reply_latest() -> dict[str, Any]:
    with get_connection() as conn:
        raw = read_state(conn, "last_reply_text")
    if not raw or not isinstance(raw, dict):
        return {"text": None, "done": True}
    expires = raw.get("expires_at")
    if expires:
        try:
            if datetime.now(timezone.utc) > datetime.fromisoformat(expires):
                return {"text": None, "done": True}
        except Exception:
            pass
    return {"text": raw.get("text"), "done": raw.get("done", True)}


@router.get("/speech/latest")
def get_speech_latest() -> dict[str, Any]:
    with get_connection() as conn:
        raw = read_state(conn, "last_speech_text")
    if not raw:
        return {"text": None}
    expires = raw.get("expires_at") if isinstance(raw, dict) else None
    if expires:
        try:
            if datetime.now(timezone.utc) > datetime.fromisoformat(expires):
                return {"text": None}
        except Exception:
            pass
    return {"text": raw.get("text") if isinstance(raw, dict) else None}


@router.get("/football/league/{league_id}")
def get_league_table(league_id: str) -> dict[str, Any]:
    from app.search.providers.football import FootballProvider

    fp = FootballProvider()
    season = fp._resolve_season_year()
    league_names = {"bl1": "1. Bundesliga", "bl2": "2. Bundesliga", "bl3": "3. Liga"}
    league_name = league_names.get(league_id, league_id)
    table = fp._fetch_table(league_id, season)
    if not table:
        raise HTTPException(status_code=503, detail="Tabelle nicht verfügbar")
    full_table = [
        {
            "rank": i + 1,
            "teamName": row.get("teamName", ""),
            "shortName": row.get("shortName", ""),
            "iconUrl": row.get("teamIconUrl", ""),
            "points": row.get("points", 0),
            "matches": row.get("matches", 0),
            "wins": row.get("wins", 0),
            "draws": row.get("draws", 0),
            "losses": row.get("losses", 0),
            "goals": row.get("goals", 0),
            "opponentGoals": row.get("opponentGoals", 0),
            "isHighlighted": False,
        }
        for i, row in enumerate(table)
    ]
    return {
        "league": {"name": league_name, "leagueId": league_id, "season": f"{season}/{season + 1}"},
        "table": {"full_table": full_table},
        "updatedAt": datetime.utcnow().isoformat() + "Z",
    }


@router.get("/football/{team_name}")
def get_football_data(team_name: str) -> dict[str, Any]:
    from app.search.providers.football import FootballProvider

    result = FootballProvider().get_team_display_data(team_name)
    if not result:
        raise HTTPException(status_code=404, detail=f"Team '{team_name}' nicht gefunden")
    return result
