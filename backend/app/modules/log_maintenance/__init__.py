"""Protokoll-Pflege: Aufbewahrung, nächtliche Bereinigung, Admin-Endpunkte.

* Nächtlich um 03:30 (Gerätezeit) werden Einträge über der eingestellten
  Grenze gelöscht (Standard: 30 Tage, höchstens 100.000 Einträge) und die
  Datenbank bei Bedarf verkleinert.
* Admin → Protokoll: Grenzen einstellen, „Jetzt bereinigen“, „Alles löschen“.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from app.modules import ModuleSpec

from .router import router

NIGHTLY_AT = (3, 30)


def _seconds_until_next_run(now: datetime | None = None) -> float:
    now = now or datetime.now()
    target = now.replace(hour=NIGHTLY_AT[0], minute=NIGHTLY_AT[1], second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


async def nightly_cleanup_loop() -> None:
    from app.audit.service import AuditService

    from . import service

    # Erster Lauf kurz nach dem Start: sonst bliebe ein bereits übergroßes
    # Protokoll (Altbestand) bis zur nächsten Nacht liegen.
    await asyncio.sleep(600)
    while True:
        try:
            await asyncio.to_thread(service.cleanup)
        except Exception as exc:  # noqa: BLE001
            AuditService().log_error(source="log_maintenance", message=f"Protokoll-Bereinigung fehlgeschlagen: {exc}")
        await asyncio.sleep(_seconds_until_next_run())


MODULE = ModuleSpec(
    id="log_maintenance",
    name="Protokoll-Pflege",
    routers=(router,),
    loops=(nightly_cleanup_loop,),
)
