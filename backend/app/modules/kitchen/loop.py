"""Abgleich der Küche: alle fünf Sekunden Neues holen, eigene Änderungen sofort. Ohne Server still und immer seltener."""
from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

EVERY_S = 5.0
_done = -1                              # bis zu diesem Stand sind Timer und Wünsche erledigt
_wake: asyncio.Event | None = None
_loop: Any = None


def nudge() -> None:
    """Gleich abgleichen, nicht erst im nächsten Takt (darf aus jedem Thread kommen)."""
    if _wake is not None and _loop is not None:
        try:
            _loop.call_soon_threadsafe(_wake.set)
        except RuntimeError:
            pass


def wanted() -> bool:
    from app.services import premium
    from app.services.integration_config_service import IntegrationConfigService
    cfg = IntegrationConfigService().get_config()
    sync = cfg.get("sync") or {}
    return (premium.has("sync") and bool(sync.get("enabled")) and bool((sync.get("modules") or {}).get("recipes", True))
            and bool((cfg.get("kitchen") or {}).get("enabled", True)))


def tick() -> bool:
    """False = Server nicht erreichbar."""
    global _done
    from . import ideas, pictures, service, store
    ok = store.sync() if wanted() else True
    # Nicht nur, was dieser Abgleich brachte: Aus dem Heimnetz schreibt das Handy direkt in den Speicher
    if (now := store.version) != _done:
        service.ring()
        _done = now
        threading.Thread(target=ideas.work, name="kitchen-idea", daemon=True).start()      # ein Rezept schreiben dauert, der Abgleich läuft weiter
    if ok and wanted():
        threading.Thread(target=pictures.work, name="kitchen-pictures", daemon=True).start()      # Bilder halten den Abgleich nicht auf
    return ok


async def kitchen_loop() -> None:
    global _wake, _loop
    from app.audit.service import AuditService
    from app.modules.sync.loop import Backoff
    from . import freezer, service
    _wake, _loop = asyncio.Event(), asyncio.get_running_loop()
    backoff, cleaned, looked = Backoff(EVERY_S), 0.0, -1e9
    await asyncio.sleep(15)
    while True:
        ok = True
        try:
            ok = await asyncio.to_thread(tick)
            if time.monotonic() - cleaned > 86400 or not cleaned:
                cleaned = time.monotonic()
                await asyncio.to_thread(service.clean_up)
            if time.monotonic() - looked > 600:
                looked = time.monotonic()
                await asyncio.to_thread(freezer.tick)
        except Exception as exc:  # noqa: BLE001
            ok = False
            AuditService().log_warn(source="kitchen", message=f"Abgleich fehlgeschlagen: {type(exc).__name__}: {str(exc)[:160]}")
        try:
            await asyncio.wait_for(_wake.wait(), backoff.success() if ok else backoff.failure())
        except asyncio.TimeoutError:
            pass
        _wake.clear()
