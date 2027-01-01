from __future__ import annotations

import asyncio


async def outage_alerts_loop() -> None:
    from app.audit.service import AuditService
    audit = AuditService()
    await asyncio.sleep(120)

    def _tick() -> None:
        try:
            from app.services.integration_config_service import IntegrationConfigService
            from .service import check
            from .devices import check as check_devices
            config = IntegrationConfigService().get_config()
            try:
                check(config)
            finally:
                check_devices(config)
        except Exception as exc:  # noqa: BLE001
            audit.log_error(source="outage_alerts_loop", message=f"{type(exc).__name__}: {exc}")

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(60)
