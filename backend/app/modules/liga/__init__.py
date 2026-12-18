"""Liga-Modul: Bundesliga-Tabellen, Spiele, Live-Overlay, Vereinsdaten.

Router, Cache-Loop, Standard-Konfiguration und Display-Schalter liegen hier
(vorher main.py, IntegrationConfigService, content.py). Die Datendienste
(``app/services/liga_service.py``, ``openligadb_*``, ``transfermarkt_service``)
bleiben in ``app/services`` — sie werden auch von Skills/Insights genutzt.
Display-Oberfläche: ``frontend/display-liga.js``.
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .context import highlight, situation_line
from .loop import VALID_CODES, liga_cache_daemon
from .router import router


def normalize_config(liga: dict[str, Any]) -> dict[str, Any]:
    liga["enabled"] = bool(liga.get("enabled", False))
    liga["api_key"] = str(liga.get("api_key") or "").strip()
    liga["leagues"] = [c for c in (liga.get("leagues") or []) if c in VALID_CODES]
    try:
        liga["favorite_team_id"] = int(liga["favorite_team_id"]) if liga.get("favorite_team_id") else None
    except (TypeError, ValueError):
        liga["favorite_team_id"] = None
    liga["favorite_team_name"] = str(liga.get("favorite_team_name") or "").strip()
    return liga


def _display_enabled(cfg: dict[str, Any]) -> bool:
    liga = cfg.get("liga") or {}
    return bool(liga.get("enabled", False) and liga.get("api_key", "") and liga.get("leagues"))


MODULE = ModuleSpec(
    id="liga",
    name="Liga",
    routers=(router,),
    loops=(liga_cache_daemon,),
    config_defaults={
        "enabled": False,
        "api_key": "",
        "leagues": [],
        "favorite_team_id": None,
        "favorite_team_name": "",
    },
    normalize_config=normalize_config,
    display_enabled=_display_enabled,
    context=situation_line,
    highlight=highlight,
)
