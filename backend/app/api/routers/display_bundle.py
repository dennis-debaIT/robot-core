"""Gebündelte Display-Abfrage.

Das Display fragte im Leerlauf sechs Endpunkte einzeln ab (Display-Status 2 s,
Klingel 3 s, Erinnerungen 5 s, Gerätestatus 5 s, Layout 10 s, Theme 10 s,
PV 5 s, Untertitel im Leerlauf 1,5 s) — rund 2 Anfragen pro Sekunde und Display. /display/bundle liefert mehrere
Teile in einer Antwort; welche Teile fällig sind, entscheidet das Display
(jeder Teil behält seinen bisherigen Takt). Die Einzel-Endpunkte bleiben
unverändert bestehen.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from fastapi import APIRouter, HTTPException

router = APIRouter()


def _parts() -> dict[str, Callable[[], Any]]:
    # Späte Imports: dieselben Funktionen wie hinter den Einzel-Endpunkten
    from app.api.routers import content, layout, reminders, system, theme
    parts: dict[str, Callable[[], Any]] = {
        "state": content.get_display_state,          # /display/state
        "reminders": reminders.get_pending_reminders, # /reminders/pending
        "status": system.status,                      # /status
        "layout": layout.get_layout,                  # /display/layout
        "theme": theme.get_effective_theme,           # /display/theme/effective
        "reply": content.get_reply_latest,            # /reply/latest (nur Leerlauf-Takt)
    }
    try:  # Modul-Endpunkte: fehlt ein Modul, fehlt nur dieser Teil
        from app.modules.cameras.router import get_doorbell_sensors
        parts["doorbell"] = get_doorbell_sensors      # /ha/doorbell
    except ImportError:
        pass
    try:
        from app.modules.radio.service import now_playing
        parts["radio"] = now_playing                  # /radio/now
    except ImportError:
        pass
    try:
        from app.modules.pv.router import get_pv_state
        parts["pv"] = get_pv_state                    # /ha/pv/state
    except ImportError:
        pass
    return parts


def _run(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except HTTPException as exc:
        return {"_error": exc.status_code}
    except Exception:
        return {"_error": 500}


@router.get("/display/bundle")
def display_bundle(parts: str = "state") -> dict[str, Any]:
    available = _parts()
    wanted = [p for p in dict.fromkeys(x.strip() for x in parts.split(",")) if p in available]
    if not wanted:
        return {}
    if len(wanted) == 1:
        return {wanted[0]: _run(available[wanted[0]])}
    # Parallel: eine langsame HA-Abfrage (Klingel) bremst den Display-Status nicht aus
    with ThreadPoolExecutor(max_workers=len(wanted)) as pool:
        futures = {name: pool.submit(_run, available[name]) for name in wanted}
        return {name: fut.result() for name, fut in futures.items()}
