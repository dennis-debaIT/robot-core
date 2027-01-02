from __future__ import annotations

import asyncio


async def house_events_loop() -> None:
    from app.audit.service import AuditService
    audit = AuditService()
    await asyncio.sleep(90)

    def _tick() -> None:
        try:
            from app.services.integration_config_service import IntegrationConfigService
            from .service import check
            check(IntegrationConfigService().get_config())
        except Exception as exc:  # noqa: BLE001
            audit.log_error(source="house_events_loop", message=f"{type(exc).__name__}: {exc}")

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(60)


async def progress_loop() -> None:
    """Eigene Schleife: Ein Timer soll nicht erst nach einer Minute auf dem Handy erscheinen."""
    from app.audit.service import AuditService
    await asyncio.sleep(75)

    def _tick() -> None:
        try:
            from app.services.integration_config_service import IntegrationConfigService
            from .progress import check
            check(IntegrationConfigService().get_config())
        except Exception as exc:  # noqa: BLE001
            AuditService().log_error(source="progress_loop", message=f"{type(exc).__name__}: {exc}")

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(20)
