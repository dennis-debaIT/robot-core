"""Hintergrund-Loop: prüft alle 30 s die konfigurierten Geräte."""
from __future__ import annotations

import asyncio


async def appliances_loop() -> None:
    from app.audit.service import AuditService
    audit = AuditService()
    await asyncio.sleep(75)

    def _tick() -> None:
        try:
            from app.services.integration_config_service import IntegrationConfigService
            from .service import check
            check(IntegrationConfigService().get_config())
        except Exception as exc:  # noqa: BLE001
            audit.log_error(source="appliances_loop", message=f"{type(exc).__name__}: {exc}")

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(30)
