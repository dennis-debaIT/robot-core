from __future__ import annotations

import asyncio


async def week_review_loop() -> None:
    from app.audit.service import AuditService
    audit = AuditService()
    await asyncio.sleep(120)

    def _tick() -> None:
        try:
            from app.services.integration_config_service import IntegrationConfigService
            from app.services.situation_service import now_local
            from . import month_report
            from .week_review import tick
            cfg = IntegrationConfigService().get_config() or {}
            tick(cfg, now_local())
            month_report.tick(cfg, now_local())
        except Exception as exc:  # noqa: BLE001
            audit.log_error(source="week_review", message=f"{type(exc).__name__}: {exc}")

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(60)
