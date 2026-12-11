"""Turnier-Modul: WM/EM-Turnieransicht (football-data.org).

Router (``/tournament/*``), Standard-Konfiguration, Bereinigung und
Display-Schalter. Dienste: ``app/services/tournament_service.py``,
``worldcup26_service.py``.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.modules import ModuleSpec

from .router import router


def normalize_config(t: dict[str, Any]) -> dict[str, Any]:
    t["enabled"] = bool(t.get("enabled", False))
    t["api_key"] = str(t.get("api_key") or "").strip()
    t["competition_code"] = str(t.get("competition_code") or "WC").strip() or "WC"
    t["next_competition_code"] = str(t.get("next_competition_code") or "").strip()
    next_start = str(t.get("next_start_date") or "").strip()
    try:
        date.fromisoformat(next_start)
    except ValueError:
        next_start = ""
    t["next_start_date"] = next_start
    return t


MODULE = ModuleSpec(
    id="tournament",
    name="Turnier",
    routers=(router,),
    config_defaults={
        "enabled": False,
        "api_key": "",
        "competition_code": "WC",
        "next_competition_code": "",
        "next_start_date": "",
    },
    normalize_config=normalize_config,
    display_enabled=lambda cfg: bool((cfg.get("tournament") or {}).get("enabled", False)
                                     and (cfg.get("tournament") or {}).get("api_key", "")),
)
