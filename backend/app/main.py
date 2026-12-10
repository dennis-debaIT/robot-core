from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager, suppress
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api import deps
from app.api.deps import BASE_DIR
from app.api.routers import (
    backup,
    chat,
    content,
    features,
    ha_calendar,
    reminders as reminders_router,
    ha_cameras,
    ha_devices,
    ha_energy_costs,
    ha_lights,
    ha_printer,
    ha_pv,
    ha_robots,
    ha_waste,
    layout,
    license,
    local_admin,
    memory,
    messages as messages_router,
    notes as notes_router,
    notifications,
    people,
    personality_audio,
    setup,
    simulation,
    system,
    theme,
    timer,
    tournament,
)
from app.core.settings import SettingsService
from app.database.db import init_db
from app.integrations.robot_core import RobotCore
from app.services.integration_config_service import IntegrationConfigService
from app.services.robot_service import RobotService
from app.services.vehicle_service import VehicleService


async def _robot_error_history_loop(interval_seconds: int = 15) -> None:
    from app.audit.service import AuditService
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


async def _timer_watcher_loop() -> None:
    from app.database.db import get_connection, read_state, write_state
    import time as _time
    while True:
        try:
            with get_connection() as conn:
                t = read_state(conn, "active_timer")
            if t and not t.get("finished") and not t.get("notified"):
                elapsed = _time.time() - float(t["started_at"])
                if elapsed >= float(t["duration_seconds"]):
                    t["finished"] = True
                    t["notified"] = True
                    with get_connection() as conn:
                        write_state(conn, "active_timer", t)
                    # Nur als abgelaufen markieren; Piepton + TTS macht das Frontend
        except Exception:
            pass
        await asyncio.sleep(1)


async def _auto_update_loop() -> None:
    from app.database.db import get_connection, read_state
    from app.api.routers.system import check_for_update, trigger_install
    await asyncio.sleep(60)  # Startup-Verzögerung
    while True:
        try:
            with get_connection() as conn:
                settings = read_state(conn, "update_settings", {}) or {}
            interval = settings.get("interval", "daily")
            auto_install = bool(settings.get("auto_install", False))
            sleep_seconds = {"hourly": 3600, "6h": 21600, "daily": 86400}.get(interval, 0)
            if sleep_seconds == 0:
                await asyncio.sleep(3600)
                continue
            result = await asyncio.to_thread(check_for_update)
            if auto_install and result.get("update_available"):
                await asyncio.to_thread(trigger_install)
        except Exception:
            pass
        await asyncio.sleep(sleep_seconds if sleep_seconds > 0 else 3600)


async def _reminder_watcher_loop() -> None:
    from app.database.db import get_connection
    from app.audit.service import AuditService
    _audit = AuditService()

    # HA-Aufrufe und Push-Versand blockieren — läuft komplett im Thread
    def _tick() -> None:
        try:
            from datetime import datetime, timezone
            now_iso = datetime.now(timezone.utc).isoformat()

            # Rows erst fetchen, Verbindung danach schließen
            with get_connection() as conn:
                light_rows = conn.execute(
                    "SELECT id, light_command FROM reminders "
                    "WHERE notified=0 AND dismissed=0 AND fire_at <= ? AND light_command IS NOT NULL",
                    (now_iso,),
                ).fetchall()

            # Jede Licht-Erinnerung in eigener Transaktion — so ist das Commit unabhängig
            # vom Erfolg/Misserfolg der HA-Ausführung und von anderen parallelen Schreibern
            from app.search.providers.homeassistant import HomeAssistantProvider
            from app.database.db import write_state
            for row in light_rows:
                result = None
                error = None
                try:
                    result = HomeAssistantProvider().execute_light_command(row["light_command"])
                    _audit.log_info(source="reminder.light", message=f"Licht-Erinnerung ausgeführt: {row['light_command']}")
                except Exception as exc:
                    error = str(exc)
                    _audit.log_error(source="reminder_watcher.light", message=f"Licht konnte nicht angesteuert werden: {error}", details={"command": row["light_command"]})
                try:
                    with get_connection() as conn:
                        conn.execute(
                            "UPDATE reminders SET notified=1, dismissed=1 WHERE id=?",
                            (row["id"],),
                        )
                        write_state(conn, "last_light_schedule_result", {
                            "command": row["light_command"],
                            "result": result,
                            "error": error,
                            "executed_at": datetime.now(timezone.utc).isoformat(),
                        })
                except Exception:
                    pass

            # Normale Erinnerungen (ohne light_command): FCM senden + notified markieren
            with get_connection() as conn:
                pending_rows = conn.execute(
                    "SELECT id, text FROM reminders "
                    "WHERE notified=0 AND dismissed=0 AND fire_at <= ? AND light_command IS NULL",
                    (now_iso,),
                ).fetchall()

            for row in pending_rows:
                try:
                    from app.services.push_service import send_notification
                    title = "Erinnerung"
                    body  = str(row["text"] or "")
                    send_notification(title, body, channel="reminders")
                    _audit.log_info(source="reminder.push", message=f"Erinnerung ausgelöst: {body[:80]}")
                except Exception as exc:
                    _audit.log_warn(source="reminder.push", message=f"Push-Benachrichtigung fehlgeschlagen: {exc}")

            with get_connection() as conn:
                conn.execute(
                    "UPDATE reminders SET notified=1 WHERE notified=0 AND dismissed=0 AND fire_at <= ?",
                    (now_iso,),
                )
        except Exception as exc:
            _audit.log_error(source="reminder_watcher_loop", message=str(exc))

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(5)


def _llm_appointment_message(summary: str, local_time: str) -> str | None:
    """Wie NotificationService._llm_message — kleiner Prompt, LLM, bei Fehler
    None (Aufrufer fällt dann auf einen festen Text zurück)."""
    try:
        from app.brain.llm_client import LLMRouter
        prompt = (
            f"Termin steht bevor: {summary} um {local_time} Uhr. "
            "Formuliere eine kurze, natürliche Erinnerung für eine Familie "
            "(max. 1 Satz, kein Markdown, keine Anführungszeichen, auf Deutsch)."
        )
        result = LLMRouter().generate(
            {
                "messages": [
                    {"role": "system", "content": (
                        "Du bist Erika, ein sozialer Haushaltsassistent mit trocken-humorvollem Tonfall, "
                        "leichter Sarkasmus ist willkommen. Erfinde dabei keine Gegenstände, Werkzeuge, "
                        "Körperteile oder biologischen Handlungen, die zu einem erwähnten Gerät nicht passen "
                        "(z.B. hat ein Mähroboter Klingen, keine Gabel, und atmet nicht). "
                        "Antworte ausschließlich auf Deutsch, kurz und natürlich."
                    )},
                    {"role": "user", "content": prompt},
                ],
                "llm_max_tokens": 60,
            },
            timeout_seconds=8,
        )
        text = (result.get("reply") or "").strip()
        return text or None
    except Exception:
        return None


async def _appointment_announce_loop() -> None:
    """Kündigt bevorstehende Kalendertermine proaktiv an (opt-in über
    attention.appointment_reminder_enabled), mit vom LLM formulierter
    Nachricht. Zustellung läuft über die bestehende Benachrichtigungs-
    Glocke/TTS-Pipeline (NotificationService.create_manual_notification) —
    keine eigene Frontend-Logik nötig. Läuft alle 2 Minuten."""
    from app.audit.service import AuditService
    _audit = AuditService()
    await asyncio.sleep(60)

    # HA-Kalender + LLM (bis 8 s) — im Thread
    def _tick() -> None:
        try:
            from datetime import datetime, timezone
            from app.database.db import get_connection, read_state, write_state
            from app.services.integration_config_service import IntegrationConfigService
            from app.search.providers.homeassistant import HomeAssistantProvider
            from app.services.notification_service import NotificationService

            cfg = IntegrationConfigService().get_config()
            attention = cfg.get("attention", {})
            if attention.get("appointment_reminder_enabled"):
                minutes_before = int(attention.get("appointment_reminder_minutes_before", 15))
                cal_cfg = cfg.get("calendar", {})
                selected = cal_cfg.get("selected_calendars") or []
                events = HomeAssistantProvider().get_events_upcoming(days=1, selected_calendars=selected or None)
                now = datetime.now(timezone.utc)

                with get_connection() as conn:
                    sent = list(read_state(conn, "appointment_announcements_sent", []) or [])
                sent_keys = set(sent)
                changed = False

                for ev in events:
                    start_raw = (ev.get("start") or {}).get("dateTime")
                    if not start_raw:
                        continue  # ganztägige Termine haben keine feste Uhrzeit — nicht ankündigbar
                    try:
                        start_dt = datetime.fromisoformat(start_raw)
                    except ValueError:
                        continue
                    if start_dt.tzinfo is None:
                        start_dt = start_dt.replace(tzinfo=timezone.utc)
                    minutes_until = (start_dt - now).total_seconds() / 60
                    if not (0 <= minutes_until <= minutes_before):
                        continue

                    summary = ev.get("summary") or "Termin"
                    key = f"{ev.get('_calendar', '')}|{start_raw}|{summary}"
                    if key in sent_keys:
                        continue

                    local_time = start_dt.astimezone().strftime("%H:%M")
                    text = _llm_appointment_message(summary, local_time) \
                        or f"Gleich steht ein Termin an: {summary} um {local_time} Uhr."
                    NotificationService().create_manual_notification(text, entity_id="calendar", title="📅 Termin-Erinnerung")
                    _audit.log_info(source="appointment_reminder", message=f"Termin-Erinnerung ausgelöst: {summary} um {local_time}")
                    sent.append(key)
                    sent_keys.add(key)
                    changed = True

                if changed:
                    with get_connection() as conn:
                        write_state(conn, "appointment_announcements_sent", sent[-200:])
        except Exception as exc:
            _audit.log_error(source="appointment_announce_loop", message=str(exc))

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(120)


async def _proactive_insights_loop() -> None:
    """Wertet proaktiv Kraftstoff-Trend, PV-Überschuss und Wetter-morgen
    aus (jeweils opt-in über insights.*_enabled) und meldet Auffälligkeiten
    über dieselbe Benachrichtigungs-Pipeline wie Regeln/Kalender-Erinnerung.
    15-Minuten-Takt wegen PV-Überschuss — Kraftstoff/Wetter gaten sich
    intern selbst auf 1x/Tag."""
    from app.audit.service import AuditService
    _audit = AuditService()
    await asyncio.sleep(90)
    while True:
        try:
            from app.services.insight_service import InsightService
            await asyncio.to_thread(lambda: InsightService().run_checks())
        except Exception as exc:
            _audit.log_error(source="proactive_insights_loop", message=str(exc))
        await asyncio.sleep(900)


async def _waste_push_loop() -> None:
    """Sendet täglich zur konfigurierten Uhrzeit eine Push-Notification
    falls morgen Müllabfuhr ist. Verhindert Doppelsendungen per Tages-Flag."""
    from app.audit.service import AuditService
    _audit = AuditService()
    last_notified_date: str | None = None
    await asyncio.sleep(60)

    # Abfallkalender (HA) + Push-Versand — im Thread
    def _tick() -> None:
        nonlocal last_notified_date
        try:
            from datetime import datetime, timezone, date as _date
            from app.services.integration_config_service import IntegrationConfigService
            from app.services.waste_service import WasteService
            from app.services.push_service import send_notification

            cfg         = IntegrationConfigService().get_config()
            waste_cfg   = cfg.get("waste") or {}
            push_cfg    = waste_cfg.get("push_notifications") or {}
            if not push_cfg.get("enabled", True):
                return

            notify_time = str(push_cfg.get("notify_time", "18:00"))
            now_local   = datetime.now()
            today_str   = now_local.strftime("%Y-%m-%d")
            current_hm  = now_local.strftime("%H:%M")

            if current_hm == notify_time and last_notified_date != today_str:
                tomorrow = (_date.today().toordinal() + 1)
                tomorrow_str = _date.fromordinal(tomorrow).isoformat()

                waste_data = WasteService().get_display_data(cfg)
                bins_tomorrow = [
                    b["label"] for b in waste_data.get("bins", [])
                    if b.get("date") == tomorrow_str
                ]
                if bins_tomorrow:
                    from app.api.routers.ha_waste import format_waste_date
                    labels = ", ".join(bins_tomorrow)
                    date_label = format_waste_date(tomorrow_str)
                    send_notification(
                        title="🗑️ Müllabfuhr morgen",
                        body=f"{date_label} – {labels}",
                        channel="waste",
                    )
                    _audit.log_info(source="waste.push", message=f"Mülltonnen-Benachrichtigung gesendet: {labels} am {date_label}")
                    last_notified_date = today_str
        except Exception as exc:
            _audit.log_error(source="waste_push_loop", message=str(exc))

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(60)


async def _notification_check_loop(interval_seconds: int = 30) -> None:
    from app.services.notification_service import NotificationService
    from app.database.db import get_connection, read_state, write_state
    from app.audit.service import AuditService
    svc = NotificationService()
    _audit = AuditService()
    while True:
        try:
            triggered = await asyncio.to_thread(svc.check_rules)
            if triggered:
                with get_connection() as conn:
                    existing = read_state(conn, "pending_notifications") or []
                    write_state(conn, "pending_notifications", existing + triggered)
        except Exception as exc:
            _audit.log_error(source="notification_check_loop", message=str(exc))
        await asyncio.sleep(interval_seconds)


async def _memory_maintenance_loop() -> None:
    from app.services.memory_service import MemoryService
    from app.audit.service import AuditService
    _audit = AuditService()
    await asyncio.sleep(300)  # 5min Startup-Verzögerung

    # Zusammenfassungen laufen über das LLM — im Thread
    def _tick() -> None:
        try:
            svc = MemoryService()
            for person_name in svc.get_all_person_names():
                try:
                    svc.ensure_todays_daily_summary(person_name)
                    svc.refresh_active_topics(person_name)
                    svc.compress_dailies_to_weekly(person_name)
                    svc.prune_old_summaries(person_name)
                except Exception as exc:
                    _audit.log_error(source="memory_maintenance", message=str(exc), details={"person": person_name})
        except Exception as exc:
            _audit.log_error(source="memory_maintenance_loop", message=str(exc))

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(3600)


async def _vehicle_location_history_loop(interval_seconds: int = 30) -> None:
    from app.audit.service import AuditService
    _audit = AuditService()
    config_service = IntegrationConfigService()
    vehicle_service = VehicleService()
    def _tick() -> int:
        config = config_service.get_config()
        vehicle_service.record_locations(config)
        vehicle_service.record_charging(config)
        return int((config.get("vehicles") or {}).get("poll_seconds", interval_seconds))

    while True:
        try:
            # Fahrzeugdaten kommen über HA/Netz — im Thread
            interval_seconds = await asyncio.to_thread(_tick)
        except Exception as exc:
            _audit.log_warn(source="vehicle_location_history_loop", message=f"Fahrzeug-Standort/Ladehistorie konnte nicht aktualisiert werden: {type(exc).__name__}: {exc}")
        await asyncio.sleep(max(10, min(interval_seconds, 300)))


async def _sync_loop(interval_seconds: int = 60) -> None:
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

                # Shopping läuft in _shopping_fast_sync_loop() alle paar Sekunden,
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


async def _shopping_fast_sync_loop(interval_seconds: int = 3) -> None:
    """Zieht Einkaufslisten-Änderungen von der Cloud alle 3 Sekunden nach —
    eigener schneller Takt statt der 60s aus _sync_loop, damit sich das
    Mitschreiben beim Einkaufen live anfühlt. Lokale Änderungen werden schon
    bei jedem Schreibzugriff sofort gepusht (siehe api/routers/sync.py),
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


async def _pv_fast_sync_loop(interval_seconds: int = 5) -> None:
    """Pusht PV-Echtzeitdaten alle 5 Sekunden — unabhängig vom 60s-Sync-Loop."""
    from app.services import sync_service as _sync
    from app.services.integration_config_service import IntegrationConfigService as _ICS
    from app.audit.service import AuditService
    _audit = AuditService()
    await asyncio.sleep(35)

    def _tick() -> None:
        try:
            url, tok = _sync.get_credentials()
            if url and tok:
                cfg = _ICS().get_config()
                modules = (cfg.get("sync") or {}).get("modules", {})
                if modules.get("pv", False):
                    _sync.push_pv()
        except Exception as exc:
            _audit.log_warn(source="pv_fast_sync_loop", message=f"PV-Schnell-Sync fehlgeschlagen: {type(exc).__name__}: {exc}")

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(interval_seconds)


async def _light_command_poll_loop(interval_seconds: int = 1) -> None:
    """Pollt Licht-Befehle jede Sekunde für schnelle Reaktion auf App-Befehle."""
    from app.services import sync_service as _sync
    from app.services.integration_config_service import IntegrationConfigService as _ICS
    from app.audit.service import AuditService
    _audit = AuditService()
    await asyncio.sleep(38)

    def _poll() -> int:
        url, tok = _sync.get_credentials()
        if not (url and tok):
            return 0
        cfg = _ICS().get_config()
        if not (cfg.get("sync") or {}).get("modules", {}).get("lights", False):
            return 0
        return _sync.poll_light_commands()

    while True:
        try:
            executed = await asyncio.to_thread(_poll)
            if executed:
                # Sofort nach Befehlsausführung Status pushen — nicht auf HA-WS warten
                await asyncio.sleep(0.3)
                await asyncio.to_thread(_sync.push_lights)
        except Exception as exc:
            _audit.log_warn(source="light_command_poll_loop", message=f"Licht-Befehl-Polling fehlgeschlagen: {type(exc).__name__}: {exc}")
        await asyncio.sleep(interval_seconds)


async def _ha_lights_ws_loop() -> None:
    """Abonniert HA WebSocket für state_changed auf Licht-Entitäten und pusht
    sofort zum Sync Server — kein Polling-Intervall nötig."""
    import json as _json
    from app.services import sync_service as _sync
    from app.services.integration_config_service import IntegrationConfigService as _ICS
    from app.audit.service import AuditService
    _audit = AuditService()

    await asyncio.sleep(40)

    while True:
        try:
            # get_credentials kann einen Login am Sync Server auslösen — im Thread
            url, tok = await asyncio.to_thread(_sync.get_credentials)
            if not (url and tok):
                await asyncio.sleep(60)
                continue

            cfg = _ICS().get_config()
            if not (cfg.get("sync") or {}).get("modules", {}).get("lights", False):
                await asyncio.sleep(60)
                continue

            from app.services.homeassistant_runtime_config_service import HomeAssistantRuntimeConfigService as _HARCS
            runtime = _HARCS.to_public_payload()
            base_url = str(runtime.get("base_url") or "")
            ha_token = str(runtime.get("token") or "")
            if not (base_url and ha_token):
                await asyncio.sleep(60)
                continue

            ws_url = base_url.replace("https://", "wss://").replace("http://", "ws://") + "/api/websocket"

            import websockets
            async with websockets.connect(ws_url) as ws:
                # Authentifizierung
                msg = _json.loads(await ws.recv())
                if msg.get("type") != "auth_required":
                    await asyncio.sleep(30)
                    continue
                await ws.send(_json.dumps({"type": "auth", "access_token": ha_token}))
                msg = _json.loads(await ws.recv())
                if msg.get("type") != "auth_ok":
                    await asyncio.sleep(60)
                    continue

                # state_changed abonnieren
                await ws.send(_json.dumps({"id": 1, "type": "subscribe_events", "event_type": "state_changed"}))
                await ws.recv()  # result-Bestätigung

                async for raw in ws:
                    try:
                        event = _json.loads(raw)
                        if event.get("type") != "event":
                            continue
                        data = (event.get("event") or {}).get("data") or {}
                        entity_id = str(data.get("entity_id") or "")
                        if not (entity_id.startswith("light.") or entity_id.startswith("switch.")):
                            continue
                        await asyncio.to_thread(_sync.push_lights)
                    except Exception as exc:
                        _audit.log_warn(source="ha_lights_ws_loop", message=f"Licht-Event konnte nicht an Sync Server gepusht werden: {type(exc).__name__}: {exc}")
        except Exception as exc:
            _audit.log_warn(source="ha_lights_ws_loop", message=f"HA-Lichter-WebSocket-Verbindung fehlgeschlagen: {type(exc).__name__}: {exc}")
        await asyncio.sleep(10)  # Reconnect-Pause bei Verbindungsabbruch


async def _license_renewal_loop(interval_hours: int = 24) -> None:
    """Erneuert eine installierte Abo-Lizenz täglich beim Lizenzserver.
    Lifetime-Lizenzen und fehlende Lizenzen werden übersprungen (still)."""
    from app.api.routers.license import renew_license
    from app.audit.service import AuditService
    _audit = AuditService()

    await asyncio.sleep(120)  # Startup-Verzögerung (Netzwerk/HA erst hochfahren)
    while True:
        try:
            await asyncio.to_thread(renew_license)
        except Exception as exc:
            _audit.log_warn(source="license_renewal_loop", message=f"Lizenz-Erneuerung fehlgeschlagen: {type(exc).__name__}: {exc}")
        await asyncio.sleep(max(3600, interval_hours * 3600))


def _run_liga_cache_warm() -> None:
    """Synchrone Helferfunktion — läuft in einem Executor-Thread."""
    try:
        from app.services.integration_config_service import IntegrationConfigService
        from app.services.liga_service import LigaService
        cfg = IntegrationConfigService().get_config().get("liga") or {}
        if not (cfg.get("enabled") and cfg.get("api_key")):
            return
        codes = [c for c in (cfg.get("leagues") or []) if c in {"BL1", "BL2", "BL3"}]
        if not codes:
            return
        LigaService(cfg["api_key"]).warm_all_league_caches(codes, cfg.get("favorite_team_name", ""))
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="liga_cache_daemon", message=f"Liga-Cache-Warmup fehlgeschlagen: {type(exc).__name__}: {exc}")


async def _liga_cache_daemon(interval_hours: int = 12) -> None:
    """Hält Liga-Caches warm: Kader + Vereinsprofil + Transfers für alle
    konfigurierten Ligen. Lieblingsverein wird zuerst verarbeitet.
    Startet 90 Sekunden nach Hochfahren, danach alle 12 Stunden."""
    await asyncio.sleep(90)
    loop = asyncio.get_event_loop()
    while True:
        await loop.run_in_executor(None, _run_liga_cache_warm)
        await asyncio.sleep(interval_hours * 3600)


def _run_warmup() -> None:
    """Synchrone Helferfunktion — läuft in einem Executor-Thread.
    Erzwingt die teuren Erstzugriffe (TTS-Modell laden, LLM-Verbindung,
    STT-Modell-Download anstoßen) einmalig im Hintergrund, damit die erste
    echte Nutzeranfrage nach einem Neustart/Deploy nicht die volle
    Cold-Start-Kosten trägt (gemessen: ~5-6s statt ~0.2-0.8s im Warmzustand)."""
    try:
        deps.get_core().tts.synthesize("Bereit.")
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="warmup", message=f"TTS-Warmup fehlgeschlagen: {type(exc).__name__}: {exc}")
    try:
        from app.api.routers.system import _run_llm_test
        result = _run_llm_test()
        if not result.get("ok") and result.get("error") != "Keine LLM-URL konfiguriert":
            from app.audit.service import AuditService
            AuditService().log_warn(source="warmup", message=f"LLM-Warmup fehlgeschlagen: {result.get('error')}")
    except Exception:
        pass
    try:
        from app.voice import stt_service
        stt_service.ensure_downloaded()
    except Exception:
        pass


async def _warmup_task() -> None:
    """Startet 5 Sekunden nach Hochfahren, läuft einmalig (kein Loop)."""
    await asyncio.sleep(5)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, _run_warmup)


def _migrate_deprecated_llm_models() -> None:
    """Ersetzt abgekündigte LLM-Modelle automatisch durch den empfohlenen Nachfolger."""
    _REPLACEMENTS = {"llama-3.1-8b-instant": "openai/gpt-oss-20b"}
    try:
        from app.database.db import get_connection, read_state, write_state
        with get_connection() as conn:
            cfg = dict(read_state(conn, "llm_config", {}) or {})
            if cfg.get("model") in _REPLACEMENTS:
                cfg["model"] = _REPLACEMENTS[cfg["model"]]
                write_state(conn, "llm_config", cfg)
    except Exception:
        pass


@asynccontextmanager
async def lifespan(_: FastAPI) -> Any:
    # Die Hintergrund-Loops lagern Netzwerkzugriffe per asyncio.to_thread aus.
    # Der Standard-Pool (CPU-Kerne + 4) wäre bei einem Internet-Aussetzer schnell
    # mit wartenden Timeouts belegt — dann stauen sich auch die SSE-Streams.
    from concurrent.futures import ThreadPoolExecutor
    asyncio.get_running_loop().set_default_executor(
        ThreadPoolExecutor(max_workers=32, thread_name_prefix="bg")
    )
    init_db()
    _migrate_deprecated_llm_models()
    settings_service = SettingsService()
    settings_service.ensure_runtime_state()
    IntegrationConfigService().ensure_runtime_state()
    core = RobotCore()
    core.cloud.ensure_state()
    core.device.ensure_state()
    robot_service = RobotService()
    robot_service.bootstrap_error_history()
    history_task = asyncio.create_task(_robot_error_history_loop())
    vehicle_history_task = asyncio.create_task(_vehicle_location_history_loop())
    auto_update_task = asyncio.create_task(_auto_update_loop())
    timer_task = asyncio.create_task(_timer_watcher_loop())
    notification_task = asyncio.create_task(_notification_check_loop())
    reminder_task = asyncio.create_task(_reminder_watcher_loop())
    appointment_task = asyncio.create_task(_appointment_announce_loop())
    insights_task = asyncio.create_task(_proactive_insights_loop())
    waste_push_task = asyncio.create_task(_waste_push_loop())
    memory_task = asyncio.create_task(_memory_maintenance_loop())
    license_task = asyncio.create_task(_license_renewal_loop())
    misc_sync_task = asyncio.create_task(_sync_loop())
    shopping_fast_sync_task = asyncio.create_task(_shopping_fast_sync_loop())
    pv_fast_sync_task = asyncio.create_task(_pv_fast_sync_loop())
    light_cmd_poll_task = asyncio.create_task(_light_command_poll_loop())
    ha_lights_ws_task = asyncio.create_task(_ha_lights_ws_loop())
    liga_cache_task = asyncio.create_task(_liga_cache_daemon())
    deps.set_runtime(core, settings_service)
    warmup_task = asyncio.create_task(_warmup_task())
    try:
        yield
    finally:
        history_task.cancel()
        vehicle_history_task.cancel()
        auto_update_task.cancel()
        timer_task.cancel()
        notification_task.cancel()
        reminder_task.cancel()
        appointment_task.cancel()
        insights_task.cancel()
        waste_push_task.cancel()
        memory_task.cancel()
        license_task.cancel()
        misc_sync_task.cancel()
        shopping_fast_sync_task.cancel()
        pv_fast_sync_task.cancel()
        light_cmd_poll_task.cancel()
        ha_lights_ws_task.cancel()
        liga_cache_task.cancel()
        warmup_task.cancel()
        with suppress(asyncio.CancelledError):
            await history_task
        with suppress(asyncio.CancelledError):
            await vehicle_history_task
        with suppress(asyncio.CancelledError):
            await auto_update_task
        with suppress(asyncio.CancelledError):
            await timer_task
        with suppress(asyncio.CancelledError):
            await notification_task
        with suppress(asyncio.CancelledError):
            await reminder_task
        with suppress(asyncio.CancelledError):
            await appointment_task
        with suppress(asyncio.CancelledError):
            await insights_task
        with suppress(asyncio.CancelledError):
            await waste_push_task
        with suppress(asyncio.CancelledError):
            await memory_task
        with suppress(asyncio.CancelledError):
            await license_task
        with suppress(asyncio.CancelledError):
            await liga_cache_task
        with suppress(asyncio.CancelledError):
            await warmup_task
        deps.clear_runtime()


app = FastAPI(title="Robot Core", version="0.3.0", lifespan=lifespan)

# Sicherheit: Frontend wird same-origin von dieser API ausgeliefert, daher
# normalerweise kein Cross-Origin-Zugriff nötig. ROBOT_CORS_ORIGINS (kommagetrennt)
# erlaubt zusätzliche Origins für lokale Entwicklung (z.B. Vite-Dev-Server).
# Ohne Angabe ist Cross-Origin-Zugriff komplett deaktiviert — verhindert, dass
# eine im selben Netzwerk geöffnete fremde Webseite per Browser-JS Antworten
# dieser API (z.B. /llm/config, /audit-log) auslesen kann.
_cors_origins = [o.strip() for o in os.environ.get("ROBOT_CORS_ORIGINS", "").split(",") if o.strip()]
if _cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

# Statische Assets (z.B. Mülltonnen-Bilder unter /assets/waste/*.png)
app.mount("/assets", StaticFiles(directory=str(BASE_DIR / "frontend" / "assets")), name="assets")

app.include_router(system.router)
app.include_router(chat.router)
app.include_router(memory.router)
app.include_router(content.router)
app.include_router(ha_devices.router)
app.include_router(ha_cameras.router)
app.include_router(ha_robots.router)
app.include_router(ha_lights.router)
app.include_router(ha_printer.router)
app.include_router(ha_pv.router)
app.include_router(ha_energy_costs.router)
app.include_router(ha_waste.router)
app.include_router(local_admin.router)
app.include_router(backup.router)
from app.api.routers import diagnostics
app.include_router(diagnostics.router)
from app.api.routers import admin_pin
app.include_router(admin_pin.router)
app.include_router(setup.router)
app.include_router(simulation.router)
app.include_router(personality_audio.router)
app.include_router(people.router)
app.include_router(timer.router)
app.include_router(notifications.router)
app.include_router(messages_router.router)
app.include_router(ha_calendar.router)
app.include_router(reminders_router.router)
app.include_router(notes_router.router)
app.include_router(theme.router)
app.include_router(layout.router)
app.include_router(features.router)
app.include_router(license.router)
app.include_router(tournament.router)
from app.api.routers import liga
app.include_router(liga.router)
from app.api.routers import stt
app.include_router(stt.router)

# ── Paid-Module (Erika Plus) — optional ──────────────────────
# Diese Module fehlen im Community-Build. Ist die Datei nicht vorhanden,
# werden die Endpunkte gar nicht registriert (404 statt 403).
try:
    from app.api.routers import ha_pv_stats
    app.include_router(ha_pv_stats.router)
except ImportError:
    pass

try:
    from app.api.routers import chores
    app.include_router(chores.router)
except ImportError:
    pass

from app.api.routers import sync
app.include_router(sync.router)

try:
    from app.api.routers import admin_members
    app.include_router(admin_members.router)
    app.include_router(admin_members.auth_router)
except ImportError:
    pass
