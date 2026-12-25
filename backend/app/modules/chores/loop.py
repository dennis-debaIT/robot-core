from __future__ import annotations

import asyncio


async def chore_reminders_loop() -> None:
    from app.audit.service import AuditService
    audit = AuditService()
    await asyncio.sleep(90)

    def _tick() -> None:
        try:
            from app.services.integration_config_service import IntegrationConfigService
            from .reminders import check
            from app.services import premium
            if not premium.has("chores"):
                return
            for text in check(IntegrationConfigService().get_config()):
                audit.log_info(source="chore_reminders", message=text)
        except ImportError:
            pass  # Community-Build ohne Hausaufgaben
        except Exception as exc:  # noqa: BLE001
            audit.log_error(source="chores_reminder_loop", message=f"{type(exc).__name__}: {exc}")

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(60)
