from __future__ import annotations

import asyncio


async def presence_loop() -> None:
    from app.audit.service import AuditService
    await asyncio.sleep(20)

    def _tick() -> None:
        try:
            from .service import tick
            tick()
        except Exception as exc:  # noqa: BLE001
            AuditService().log_error(source="presence", message=f"{type(exc).__name__}: {exc}")

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(50)
