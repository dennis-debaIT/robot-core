"""Hintergrund-Loop: prüft aktive Wächter einmal pro Minute."""
from __future__ import annotations

import asyncio


async def watches_loop() -> None:
    from app.audit.service import AuditService
    audit = AuditService()
    await asyncio.sleep(90)

    def _tick() -> None:
        try:
            from .service import check_all
            check_all()
        except Exception as exc:  # noqa: BLE001
            audit.log_error(source="watches_loop", message=f"{type(exc).__name__}: {exc}")

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(60)
