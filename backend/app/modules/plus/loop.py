from __future__ import annotations

import asyncio


def _fuel() -> None:
    """Spritpreise sammeln, in jedem Haushalt mit Tankstelle: Der Tipp braucht einige Wochen Vorlauf."""
    from app.modules.fuel import history
    from app.services import equipment
    history.collect(equipment.config())


def _solar() -> None:
    from app.services import equipment
    from app.services.situation_service import now_local
    from . import power_check
    power_check.watch_solar(equipment.config(), now_local())


def _holiday() -> None:
    from app.services import equipment
    from app.services.situation_service import now_local
    from . import holiday
    holiday.tick(equipment.config(), now_local())


def _score() -> None:
    from app.services import equipment
    from app.services.situation_service import now_local
    from . import forecast
    forecast.keep_score(equipment.config(), now_local())


def _receipts() -> None:
    from . import receipts
    receipts.tick()


def _documents() -> None:
    from . import documents
    documents.tick()


async def week_review_loop() -> None:
    from app.audit.service import AuditService
    audit = AuditService()
    await asyncio.sleep(120)

    def _tick() -> None:
        try:
            from app.services.integration_config_service import IntegrationConfigService
            from app.services.situation_service import now_local
            from . import habits, month_report
            from .week_review import tick
            cfg = IntegrationConfigService().get_config() or {}
            tick(cfg, now_local())
            month_report.tick(cfg, now_local())
            habits.tick(cfg, now_local())
        except Exception as exc:  # noqa: BLE001
            audit.log_error(source="week_review", message=f"{type(exc).__name__}: {exc}")
        for name, job in (("fuel_history", _fuel), ("forecast", _score), ("solar_watch", _solar), ("holiday", _holiday), ("receipts", _receipts), ("documents", _documents)):
            try:
                job()
            except Exception as exc:  # noqa: BLE001
                audit.log_warn(source=name, message=f"{type(exc).__name__}: {exc}")

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(60)
