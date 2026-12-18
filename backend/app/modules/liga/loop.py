"""Hintergrund-Loop: hält die Liga-Caches warm (vorher in main.py)."""
from __future__ import annotations

import asyncio

VALID_CODES = {"BL1", "BL2", "BL3"}


def run_cache_warm() -> None:
    """Synchrone Helferfunktion — läuft in einem Executor-Thread."""
    try:
        from app.services.integration_config_service import IntegrationConfigService
        from app.services.liga_service import LigaService
        cfg = IntegrationConfigService().get_config().get("liga") or {}
        if not (cfg.get("enabled") and cfg.get("api_key")):
            return
        codes = [c for c in (cfg.get("leagues") or []) if c in VALID_CODES]
        if not codes:
            return
        LigaService(cfg["api_key"], background=True).warm_all_league_caches(codes, cfg.get("favorite_team_name", ""))
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="liga_cache_daemon", message=f"Liga-Cache-Warmup fehlgeschlagen: {type(exc).__name__}: {exc}")


async def liga_cache_daemon(interval_hours: int = 12) -> None:
    """Hält Liga-Caches warm: Kader + Vereinsprofil + Transfers für alle
    konfigurierten Ligen. Lieblingsverein wird zuerst verarbeitet.
    Startet 90 Sekunden nach Hochfahren, danach alle 12 Stunden."""
    await asyncio.sleep(90)
    loop = asyncio.get_event_loop()
    while True:
        await loop.run_in_executor(None, run_cache_warm)
        await asyncio.sleep(interval_hours * 3600)
