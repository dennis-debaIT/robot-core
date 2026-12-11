"""Hintergrund-Loop: PV-Echtzeitdaten an den Sync Server (vorher main.py)."""
from __future__ import annotations

import asyncio


async def pv_fast_sync_loop(interval_seconds: int = 5) -> None:
    """Pusht PV-Echtzeitdaten alle 5 Sekunden — unabhängig vom 60s-Sync-Loop."""
    from app.audit.service import AuditService
    from app.services import sync_service as _sync
    from app.services.integration_config_service import IntegrationConfigService as _ICS
    _audit = AuditService()
    await asyncio.sleep(35)

    def _tick() -> None:
        try:
            url, tok = _sync.get_credentials()
            if url and tok:
                cfg = _ICS().get_config()
                modules = (cfg.get("sync") or {}).get("modules", {})
                if modules.get("pv", False):
                    _sync.push_pv()
        except Exception as exc:
            _audit.log_warn(source="pv_fast_sync_loop", message=f"PV-Schnell-Sync fehlgeschlagen: {type(exc).__name__}: {exc}")

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(interval_seconds)
