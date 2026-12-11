"""Hintergrund-Loop: Fehlerhistorie der Roboter (vorher main.py)."""
from __future__ import annotations

import asyncio


async def robot_error_history_loop(interval_seconds: int = 15) -> None:
    from app.audit.service import AuditService
    from app.services.robot_service import RobotService
    _audit = AuditService()
    service = RobotService()
    while True:
        try:
            # Netzwerkzugriff auf die Roboter — im Thread, damit ein hängender
            # Roboter (Timeout) nicht die ganze Event-Loop blockiert
            await asyncio.to_thread(service.list_robots)
        except Exception as exc:
            _audit.log_warn(source="robot_error_history_loop", message=f"Roboter-Fehlerhistorie konnte nicht aktualisiert werden: {type(exc).__name__}: {exc}")
        await asyncio.sleep(interval_seconds)
