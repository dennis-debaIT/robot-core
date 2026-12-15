"""Hintergrund-Loop des HA-Wächters (alle 5 Minuten)."""
from __future__ import annotations

import asyncio


async def ha_watchdog_loop(interval_seconds: int = 300) -> None:
    from app.audit.service import AuditService
    from app.services.integration_config_service import IntegrationConfigService
    from .service import WatchdogService
    audit = AuditService()
    await asyncio.sleep(300)   # nach dem Start versetzt; HA darf erst selbst hochkommen

    def _tick() -> None:
        cfg = IntegrationConfigService().get_config().get("ha_watchdog") or {}
        if not cfg.get("enabled", True):
            return
        WatchdogService().check()

    while True:
        try:
            await asyncio.to_thread(_tick)
        except Exception as exc:  # noqa: BLE001
            audit.log_warn(source="ha_watchdog", message=f"HA-Wächter fehlgeschlagen: {type(exc).__name__}: {exc}")
        await asyncio.sleep(interval_seconds)
