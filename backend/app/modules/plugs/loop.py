"""Alle fünf Minuten: neue Steckdosen, ausgeschaltete Kühlgeräte, auffälliger Verbrauch."""
from __future__ import annotations

import asyncio


async def plugs_loop() -> None:
    from app.audit.service import AuditService
    audit = AuditService()
    await asyncio.sleep(150)

    def _tick() -> None:
        try:
            from app.services import equipment
            from .service import check
            check(equipment.config())
        except Exception as exc:  # noqa: BLE001
            audit.log_warn(source="plugs", message=f"{type(exc).__name__}: {exc}")

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(300)
