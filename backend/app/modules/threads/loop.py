"""Hintergrund-Loop: alle 5 Minuten Fäden pflegen und App-Nachfragen senden."""
from __future__ import annotations

import asyncio


async def threads_loop() -> None:
    from app.audit.service import AuditService
    audit = AuditService()
    await asyncio.sleep(120)

    def _tick() -> None:
        from . import service as ts
        if not ts.enabled():
            return
        for name, fn in (("aufräumen", ts.expire_stale), ("app", ts.app_fallback_tick)):
            try:
                fn()
            except Exception as exc:  # noqa: BLE001
                audit.log_error(source="threads_loop", message=f"{name}: {type(exc).__name__}: {exc}")
        try:
            from .topics import tick as topics_tick
            topics_tick()
        except Exception as exc:  # noqa: BLE001
            audit.log_error(source="threads_loop", message=f"Themen: {type(exc).__name__}: {exc}")
        try:
            from .calendar_followup import tick as calendar_tick
            calendar_tick()
        except Exception as exc:  # noqa: BLE001
            audit.log_error(source="threads_loop", message=f"Kalender-Nachfragen: {type(exc).__name__}: {exc}")
        try:
            from .extract import extract_all
            extract_all()
        except Exception as exc:  # noqa: BLE001
            audit.log_error(source="threads_loop", message=f"Erkennung: {type(exc).__name__}: {exc}")

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(300)
