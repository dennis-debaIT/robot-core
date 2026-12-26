"""Hintergrund-Loop: Fehlerhistorie der Roboter (vorher main.py)."""
from __future__ import annotations

import asyncio
from typing import Any


def robots_active(cfg: dict[str, Any]) -> bool:
    """Roboter-Modul an und mindestens ein Roboter ausgewählt? Sonst muss die
    Fehlerhistorie nicht alle 15 s sämtliche HA-Zustände laden."""
    robots = cfg.get("robots") or {}
    if robots.get("enabled", True) is False:
        return False
    return bool(robots.get("selected_entities"))


def error_history_tick(service: Any, config_service: Any) -> bool:
    """Ein Durchlauf (synchron, im Thread). True, wenn HA abgefragt wurde."""
    if not robots_active(config_service.get_config()):
        return False
    service.list_robots()
    return True


async def robot_error_history_loop(interval_seconds: int = 15) -> None:
    from app.audit.service import AuditService
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.robot_service import RobotService
    _audit = AuditService()
    service = RobotService()
    config_service = IntegrationConfigService()
    while True:
        try:
            # Netzwerkzugriff auf die Roboter — im Thread, damit ein hängender
            # Roboter (Timeout) nicht die ganze Event-Loop blockiert.
            # Abgeschaltet/keine Roboter gewählt: nichts tun.
            await asyncio.to_thread(error_history_tick, service, config_service)
        except Exception as exc:
            _audit.log_warn(source="robot_error_history_loop", message=f"Roboter-Fehlerhistorie konnte nicht aktualisiert werden: {type(exc).__name__}: {exc}")
        await asyncio.sleep(interval_seconds)


CHECK_S = 1800


async def robot_eta_learn_loop(interval_seconds: int = 6 * 3600) -> None:
    """Lernt alle 6 Stunden aus der HA-Historie, wie lange die Saugroboter pro
    Auftrag/Raum brauchen (für die Restlaufzeit, siehe eta.py)."""
    from app.audit.service import AuditService
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.robot_service import RobotService
    from .eta import EtaService
    from .history import catch_up
    audit = AuditService()
    await asyncio.sleep(180)   # nach dem Start versetzt

    def _learn_all(only_new: bool = False) -> None:
        cfg = IntegrationConfigService().get_config()
        if (cfg.get("robots") or {}).get("enabled") is False:
            return
        svc = EtaService()
        for robot in RobotService().list_robots_with_config(cfg):
            if robot.get("domain") != "vacuum":
                continue
            try:
                if only_new and not catch_up(robot["entity_id"]):
                    continue
                svc.learn(robot["entity_id"])
            except Exception as exc:  # noqa: BLE001
                audit.log_warn(source="robot_eta", message=f"Restlaufzeit-Lernen für {robot['entity_id']} fehlgeschlagen: {type(exc).__name__}: {exc}")

    # Zwischendurch nur nachsehen, ob eine Reinigung fertig geworden ist
    checks, n = max(1, interval_seconds // CHECK_S), 0
    while True:
        try:
            await asyncio.to_thread(_learn_all, n % checks != 0)
        except Exception as exc:  # noqa: BLE001
            audit.log_warn(source="robot_eta", message=f"Restlaufzeit-Lernen fehlgeschlagen: {type(exc).__name__}: {exc}")
        n += 1
        await asyncio.sleep(min(interval_seconds, CHECK_S))
