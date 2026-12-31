"""Fahrzeug-Loop: Standorte und Ladevorgänge regelmäßig mitschreiben
(Takt aus ``vehicles.poll_seconds``)."""
from __future__ import annotations

import asyncio


async def vehicle_location_history_loop(interval_seconds: int = 30) -> None:
    from app.audit.service import AuditService
    _audit = AuditService()
    from app.services.integration_config_service import IntegrationConfigService

    from .logbook import record_odometer, repair_charging
    from .service import VehicleService
    config_service = IntegrationConfigService()
    vehicle_service = VehicleService()
    def _tick() -> int:
        config = config_service.get_config()
        try:                                      # zuerst und für sich: Die Auto-Akte braucht kein Home Assistant
            from .carfile import tick as carfile
            carfile(config)
        except Exception as exc:  # noqa: BLE001
            _audit.log_warn(source="car_file", message=f"Auto-Akte: {type(exc).__name__}: {exc}")
        vehicle_service.record_locations(config)
        vehicle_service.record_charging(config)
        record_odometer(config, vehicle_service)
        repair_charging(config)
        from .doors import check as doors
        doors(config)
        return int((config.get("vehicles") or {}).get("poll_seconds", interval_seconds))

    while True:
        try:
            # Fahrzeugdaten kommen über HA/Netz — im Thread
            interval_seconds = await asyncio.to_thread(_tick)
        except Exception as exc:
            _audit.log_warn(source="vehicle_location_history_loop", message=f"Fahrzeug-Standort/Ladehistorie konnte nicht aktualisiert werden: {type(exc).__name__}: {exc}")
        await asyncio.sleep(max(10, min(interval_seconds, 300)))
