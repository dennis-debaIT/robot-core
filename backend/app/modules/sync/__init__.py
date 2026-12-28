"""Sync-Modul: Abgleich mit dem erika-sync-server für die Companion-App (Plus-Lizenz).

* ``router.py`` – ``/sync/*`` (Einkaufsliste, Verbindung, Konto, Trigger)
* ``loop.py``   – 60-s-Abgleich je Bereich und 3-s-Takt für die Einkaufsliste

Der Client für den Sync-Server (Anmeldung, Requests, Push-Tokens) liegt in
``app/services/sync_service.py`` und bleibt im Kern, weil auch Lizenz,
Backup, Push und Haushaltsmitglieder ihn nutzen.

Konfiguration: ``config["sync"]`` mit ``modules.<bereich>`` (welche Daten
abgeglichen werden).
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .loop import erika_relay_loop, shopping_fast_sync_loop, sync_loop
from .router import router

# Bereich → Standardwert
SYNC_AREAS = {
    "shopping": True, "notes": False, "reminders": False, "chores": True, "recipes": True, "waste": False,
    "news": False, "pv": False, "calendar": False, "lights": False,
    # Erika-Relay für die App unterwegs (modules/sync/erika_relay.py) — opt-in
    "notifications": False, "vehicles": False, "robots": False, "chat": False,
}


def normalize_config(sync: dict[str, Any]) -> dict[str, Any]:
    sync["enabled"] = bool(sync.get("enabled", False))
    modules = sync.get("modules") if isinstance(sync.get("modules"), dict) else {}
    for area, default in SYNC_AREAS.items():
        modules[area] = bool(modules.get(area, default))
    sync["modules"] = modules
    # Personen, die Alltags-Einstellungen in der App ändern dürfen (services/app_settings.py), anfangs niemand
    ids = sync.get("settings_persons") if isinstance(sync.get("settings_persons"), list) else []
    sync["settings_persons"] = sorted({i for i in ids if isinstance(i, int) and not isinstance(i, bool)})
    return sync


def has_sync_feature() -> bool:
    from app.services.feature_service import FeatureService
    return FeatureService().has_feature("sync")


MODULE = ModuleSpec(
    id="sync",
    name="Companion-App-Sync",
    routers=(router,),
    loops=(sync_loop, shopping_fast_sync_loop, erika_relay_loop),
    normalize_config=normalize_config,
    display_enabled=lambda cfg: bool((cfg.get("sync") or {}).get("enabled", False)) and has_sync_feature(),
)
