"""Nachrichten-Modul: Nachrichten zwischen Display, Companion-App und
(optional) befreundeten Haushalten — über den Sync-Server (Plus-Lizenz).

* ``router.py`` – ``/messages/*`` (Posteingang, Senden, Gelesen, Fotos,
  Kontakte, Live-Stream)

Konfiguration: ``config["messages"]`` (``cross_tenant`` für andere Haushalte).
"""
from __future__ import annotations

from app.modules import ModuleSpec

from .router import router


def _enabled(cfg: dict) -> bool:
    from app.modules.sync import has_sync_feature
    return bool((cfg.get("messages") or {}).get("enabled", False)) and has_sync_feature()


MODULE = ModuleSpec(
    id="messages",
    name="Nachrichten",
    routers=(router,),
    config_defaults={"enabled": False, "cross_tenant": {"enabled": False, "trusted_emails": []}},
    display_enabled=_enabled,
)
