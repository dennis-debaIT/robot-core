"""Sync-Loops: Abgleich mit dem erika-sync-server (Companion-App).

* ``sync_loop`` – alle 60 s je nach ``sync.modules`` Notizen, Erinnerungen,
  Hausaufgaben, Abfall, News, PV, Kalender und Lichtszenen
* ``shopping_fast_sync_loop`` – Einkaufsliste alle 3 s
* ``erika_relay_loop`` – jede Sekunde Befehle/Fragen aus der App (nur wenn ein
  Relay-Bereich an ist, siehe ``erika_relay.py``)

Beide schnellen Loops verlängern ihre Pause bei nicht erreichbarem Server
exponentiell bis 60 s (``Backoff``).
"""
from __future__ import annotations

import asyncio

# Ist der Sync-Server weg, liefen Relay (1 s) und Einkaufsliste (3 s) im
# Normaltakt weiter — jeder Abruf hing bis zum 8-s-Timeout, pausenlos.
# Jetzt verdoppelt sich die Pause nach jedem Fehlschlag bis BACKOFF_MAX_S und
# springt nach dem ersten Erfolg sofort auf den Normaltakt zurück.
BACKOFF_MAX_S = 60.0


class Backoff:
    def __init__(self, base: float, maximum: float = BACKOFF_MAX_S, factor: float = 2.0) -> None:
        self.base = base
        self.maximum = maximum
        self.factor = factor
        self.failures = 0

    def success(self) -> float:
        self.failures = 0
        return self.base

    def failure(self) -> float:
        self.failures += 1
        return min(self.maximum, self.base * self.factor ** self.failures)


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

                from app.modules.sync import erika_relay as _relay
                _relay.push_snapshots()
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

    backoff = Backoff(interval_seconds)

    def _tick() -> bool:
        """False = Sync-Server nicht erreichbar."""
        try:
            url, tok = _sync.get_credentials()
            if url and tok:
                cfg     = _ICS().get_config()
                modules = (cfg.get("sync") or {}).get("modules", {})
                if modules.get("shopping", True):
                    _sync.push_unsynced()
                    since = _sync.get_last_sync_time()
                    _sync.pull_and_merge(since)
                    return bool(_sync.last_items_pull_ok)
        except Exception as exc:
            _audit.log_warn(source="shopping_fast_sync_loop", message=f"Einkaufslisten-Sync fehlgeschlagen: {type(exc).__name__}: {exc}")
        return True

    while True:
        ok = await asyncio.to_thread(_tick)
        await asyncio.sleep(backoff.success() if ok else backoff.failure())


async def erika_relay_loop(interval_seconds: float = 1.0) -> None:
    """Holt jede Sekunde Befehle, Fragen und (wenn das Lichtmodul an ist)
    Lichtbefehle in EINEM Abruf. Ruht, solange kein Relay-Bereich an ist —
    dann übernimmt light_command_poll_loop die Lichtbefehle wie bisher."""
    from app.modules.sync import erika_relay as _relay
    from app.services import sync_service as _sync
    from app.services.integration_config_service import IntegrationConfigService as _ICS
    from app.audit.service import AuditService
    _audit = AuditService()
    await asyncio.sleep(36)

    backoff = Backoff(interval_seconds)

    def _tick() -> tuple[bool, int]:
        cfg = _ICS().get_config()
        if not _relay.active_areas(cfg):
            return False, 0
        url, tok = _sync.get_credentials()
        if not (url and tok):
            return False, 0
        return True, _relay.poll(cfg)

    while True:
        active = False
        ok = True
        try:
            active, executed_lights = await asyncio.to_thread(_tick)
            ok = not active or bool(_relay.last_poll_ok)
            if executed_lights:
                await asyncio.sleep(0.3)
                await asyncio.to_thread(_sync.push_lights)
        except Exception as exc:
            ok = False
            _audit.log_warn(source="erika_relay_loop", message=f"Relay-Abruf fehlgeschlagen: {type(exc).__name__}: {exc}")
        if not ok:
            await asyncio.sleep(backoff.failure())
        elif active:
            await asyncio.sleep(backoff.success())
        else:
            backoff.success()
            await asyncio.sleep(10)
