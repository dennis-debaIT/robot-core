"""Sync-Loops: Abgleich mit dem erika-sync-server (Companion-App).

* ``sync_loop`` – alle 60 s je nach ``sync.modules`` Notizen, Erinnerungen,
  Hausaufgaben, Abfall, News, PV, Kalender und Lichtszenen
* ``shopping_fast_sync_loop`` – Einkaufsliste alle 3 s
"""
from __future__ import annotations

import asyncio


async def sync_loop(interval_seconds: int = 60) -> None:
    """Synchronisiert alle 60 Sekunden mit dem erika-sync-server.
    Läuft still wenn keine Sync-Credentials verfügbar sind."""
    from app.services import sync_service as _sync
    from app.services.integration_config_service import IntegrationConfigService as _ICS
    from app.audit.service import AuditService
    _audit = AuditService()
    await asyncio.sleep(30)

    # Alle Sync-Aufrufe gehen übers Internet (Timeout bis 8 s je Request) —
    # im Thread, damit ein Aussetzer nicht das ganze Backend einfriert
    def _tick() -> None:
        try:
            url, tok = _sync.get_credentials()
            if url and tok:
                cfg     = _ICS().get_config()
                modules = (cfg.get("sync") or {}).get("modules", {})

                # Shopping läuft in shopping_fast_sync_loop() alle paar Sekunden,
                # nicht hier — sonst bleibt es beim 60s-Takt trotz Fast-Loop hängen.

                if modules.get("notes", False):
                    _sync.push_persons()
                    _sync.push_notes()
                    _sync.pull_notes()

                if modules.get("reminders", False):
                    _sync.push_reminders()
                    _sync.pull_reminders()

                if modules.get("chores", False):
                    _sync.push_persons()
                    _sync.push_chore_tasks()
                    _sync.push_chore_completions()
                    _sync.pull_chore_completions()

                if modules.get("waste", False):
                    _sync.push_waste()

                if modules.get("news", False):
                    _sync.push_news()

                if modules.get("pv", False):
                    _sync.push_pv()

                if modules.get("calendar", False):
                    _sync.push_calendar()

                if modules.get("lights", False):
                    _sync.push_light_scenes()
        except Exception as exc:
            _audit.log_warn(source="sync_loop", message=f"Sync mit Sync Server fehlgeschlagen: {type(exc).__name__}: {exc}")

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(interval_seconds)


async def shopping_fast_sync_loop(interval_seconds: int = 3) -> None:
    """Zieht Einkaufslisten-Änderungen von der Cloud alle 3 Sekunden nach —
    eigener schneller Takt statt der 60s aus sync_loop, damit sich das
    Mitschreiben beim Einkaufen live anfühlt. Lokale Änderungen werden schon
    bei jedem Schreibzugriff sofort gepusht (siehe router.py),
    push_unsynced() hier ist nur ein Sicherheitsnetz für fehlgeschlagene Pushes."""
    from app.services import sync_service as _sync
    from app.services.integration_config_service import IntegrationConfigService as _ICS
    from app.audit.service import AuditService
    _audit = AuditService()
    await asyncio.sleep(20)

    def _tick() -> None:
        try:
            url, tok = _sync.get_credentials()
            if url and tok:
                cfg     = _ICS().get_config()
                modules = (cfg.get("sync") or {}).get("modules", {})
                if modules.get("shopping", True):
                    _sync.push_unsynced()
                    since = _sync.get_last_sync_time()
                    _sync.pull_and_merge(since)
        except Exception as exc:
            _audit.log_warn(source="shopping_fast_sync_loop", message=f"Einkaufslisten-Sync fehlgeschlagen: {type(exc).__name__}: {exc}")

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(interval_seconds)
