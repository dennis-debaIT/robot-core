from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager, suppress
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.services import net_retry
from app.api import deps
from app.api.deps import BASE_DIR
from app.api.routers import (
    backup,
    chat,
    content,
    features,
    reminders as reminders_router,
    layout,
    license,
    local_admin,
    memory,
    notes as notes_router,
    notifications,
    people,
    personality_audio,
    setup,
    simulation,
    system,
    theme,
    timer,
)
from app.core.settings import SettingsService
from app.database.db import init_db
from app.integrations.robot_core import RobotCore
from app.modules import all_modules
from app.services.integration_config_service import IntegrationConfigService
from app.services.robot_service import RobotService


net_retry.install()


def _configure_logging() -> None:
    """Warnungen/Fehler zusätzlich auf stdout, damit ``docker logs`` nach einem
    Neustart nicht leer ist (das Protokoll steht sonst nur in der DB).
    uvicorn hat eigene Handler und propagiert nicht zum Root-Logger — daher
    keine doppelten Zeilen. Idempotent (Reload/Tests)."""
    import logging
    import sys
    root = logging.getLogger()
    if any(getattr(h, "_erika_stdout", False) for h in root.handlers):
        return
    if any(isinstance(h, logging.StreamHandler) and getattr(h, "stream", None) in (sys.stdout, sys.stderr)
           for h in root.handlers):
        return  # schon jemand anderes schreibt auf die Konsole
    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(logging.WARNING)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s"))
    handler._erika_stdout = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    if root.level == logging.NOTSET or root.level > logging.WARNING:
        root.setLevel(logging.WARNING)


_configure_logging()


def _timer_watcher_tick() -> None:
    """Ein Durchlauf des Timer-Wächters (synchron, läuft im Thread).
    Betrifft nur noch das alte Einzel-Timer-Format ``active_timer``."""
    from app.database.db import get_connection, read_state, write_state
    import time as _time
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


async def _timer_watcher_loop() -> None:
    # SQLite-Zugriff im Thread — läuft jede Sekunde und würde sonst bei
    # gesperrter DB (busy_timeout) die Event-Loop blockieren
    while True:
        try:
            await asyncio.to_thread(_timer_watcher_tick)
        except Exception:
            pass
        await asyncio.sleep(1)


async def _auto_update_loop() -> None:
    """Sucht nach Updates. Installiert wird nachts um 3 Uhr vom Gerät (cron, update.sh) oder auf Knopfdruck,
    nicht von hier: Sonst startete Erika mitten am Tag neu, je nachdem, wann sie zuletzt gestartet ist."""
    import time
    from app.api.routers.system import check_for_update, publish_auto_install, update_settings
    await asyncio.sleep(60)  # Startup-Verzögerung
    checked = None
    while True:
        try:
            await asyncio.to_thread(publish_auto_install)      # nach einem Update auf Knopfdruck steht dort „{}“
            every = {"hourly": 3600, "6h": 21600, "daily": 86400}.get((await asyncio.to_thread(update_settings))["interval"], 0)
            if every and (checked is None or time.monotonic() - checked >= every):
                checked = time.monotonic()
                await asyncio.to_thread(check_for_update)
        except Exception:
            pass
        await asyncio.sleep(900)


def _who(name: str | None) -> str | None:
    from app.services.person_resolve import resolve_person_name
    return resolve_person_name(name)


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
                    if str(row["light_command"]).startswith("radio:"):
                        from importlib import import_module
                        result = import_module("app.skills.029_later_and_regular").run_radio(row["light_command"])
                        _audit.log_info(source="reminder.radio", message=f"Radio nach Zeitplan: {result}")
                    else:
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
                    "SELECT id, text, person_name, fire_at FROM reminders "
                    "WHERE notified=0 AND dismissed=0 AND fire_at <= ? AND light_command IS NULL",
                    (now_iso,),
                ).fetchall()

            for row in pending_rows:
                try:
                    from app.services.push_service import send_notification
                    title = "Erinnerung"
                    from app.services import reminder_words
                    body  = str(row["text"] or "") + reminder_words.late_note(row["fire_at"])
                    try:  # auch als Erika-Nachricht in den Gesprächsverlauf der App
                        from app.services import chat_feed_service
                        with get_connection() as conn:
                            chat_feed_service.add(conn, body, title="⏰ Erinnerung", kind="reminder", person=_who(row["person_name"]))
                    except Exception:
                        pass
                    # persönliche Erinnerung: nur an die Handys dieser Person (falls zugeordnet)
                    send_notification(title, body, channel="reminders", data={"open": "chat"},
                                      person=row["person_name"])
                    _audit.log_info(source="reminder.push", message=f"Erinnerung ausgelöst: {body[:80]}")
                except Exception as exc:
                    _audit.log_warn(source="reminder.push", message=f"Push-Benachrichtigung fehlgeschlagen: {exc}")

            with get_connection() as conn:
                conn.execute(
                    "UPDATE reminders SET notified=1 WHERE notified=0 AND dismissed=0 AND fire_at <= ?",
                    (now_iso,),
                )
                from app.services import repeating
                repeating.advance(conn)
        except Exception as exc:
            _audit.log_error(source="reminder_watcher_loop", message=str(exc))

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(5)


def _llm_appointment_message(summary: str, local_time: str, minutes_until: float | None = None,
                             location: str = "") -> str | None:
    """Termin-Ansage per LLM (app.services.narration), bei Fehler None —
    der Aufrufer fällt dann auf einen festen Text zurück. Das LLM bekommt
    jetzt Uhrzeit und Abstand zum Termin: ohne das hat es z.B. um 6:30 zu
    "Theater um 07:00" behauptet, man müsse eher schlafen gehen als aufstehen."""
    from app.services import narration
    when = ""
    if minutes_until is not None:
        m = max(0, int(round(minutes_until)))
        when = "beginnt jetzt" if m <= 1 else f"beginnt in {m} Minuten"
    where = f", Ort: {location}" if location else ""
    prompt = (
        f"Termin: {summary} um {local_time} Uhr ({when}{where}). "
        "Formuliere eine kurze, natürliche Erinnerung für die Familie, dass der Termin gleich "
        "ansteht (max. 1 Satz, kein Markdown, keine Anführungszeichen, auf Deutsch). Nenne den "
        "Termin und wann er beginnt. Keine Vermutungen darüber, was die Familie gerade tut, ob "
        "sie wach ist oder wie der Termin abläuft."
    )
    system = (
        "Du bist Erika, ein sozialer Haushaltsassistent mit trocken-humorvollem Tonfall, "
        "leichter Sarkasmus ist willkommen, solange die Erinnerung eindeutig und korrekt bleibt. "
        "Erfinde keine Fakten, Orte, Personen oder Uhrzeiten, die nicht genannt wurden. "
        "Antworte ausschließlich auf Deutsch, kurz und natürlich."
    )
    text = narration.generate(system, prompt, avoid=narration.recent("appointment"))
    if text:
        narration.record("appointment", text)
    return text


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
            from app.modules.calendar import departure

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
                    if minutes_until < 0:
                        continue
                    summary = ev.get("summary") or "Termin"
                    key = f"{ev.get('_calendar', '')}|{start_raw}|{summary}"
                    if key in sent_keys:
                        continue
                    # Termin mit Ort: rechtzeitig zum Losfahren erinnern (Fahrzeit + Puffer)
                    location = str(ev.get("location") or "").strip()
                    trip = None
                    if location and minutes_until <= departure.MAX_TRAVEL_MIN + 30:
                        trip = departure.plan(location)
                    lead = (departure.lead_minutes(trip["travel_min"], trip["frost"], minutes_before)
                            if trip else minutes_before)
                    if minutes_until > lead:
                        continue

                    local_time = start_dt.astimezone().strftime("%H:%M")
                    if trip:
                        text = departure.message(summary, start_dt.astimezone(), location, trip)
                        title = "🚗 Abfahrt"
                    else:
                        from app.services import fixed_lines
                        text = _llm_appointment_message(summary, local_time, minutes_until, location) \
                            or fixed_lines.say("appointment", title=summary, time=local_time)
                        title = "📅 Termin-Erinnerung"
                    NotificationService().create_manual_notification(text, entity_id="calendar", title=title)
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


async def _notification_check_loop(interval_seconds: int = 30) -> None:
    from app.services.notification_service import NotificationService
    from app.audit.service import AuditService
    svc = NotificationService()
    _audit = AuditService()
    while True:
        try:
            # Meldungen landen in der Tabelle notifications (Glocke/Push/Relay)
            await asyncio.to_thread(svc.check_rules)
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
    # Groq bietet beide Llama-Modelle nicht mehr an (Live-Modellliste Dez. 2026)
    _REPLACEMENTS = {"llama-3.1-8b-instant": "openai/gpt-oss-20b",
                     "llama-3.3-70b-versatile": "qwen/qwen3.8-27b"}
    try:
        from app.database.db import get_connection, read_state, write_state
        with get_connection() as conn:
            cfg = dict(read_state(conn, "llm_config", {}) or {})
            changed = False
            for field in ("model", "fallback_model"):
                if cfg.get(field) in _REPLACEMENTS:
                    cfg[field] = _REPLACEMENTS[cfg[field]]
                    changed = True
            if changed:
                write_state(conn, "llm_config", cfg)
    except Exception:
        pass


async def _bootstrap_error_history(robot_service: Any) -> None:
    """Roboter-Fehlerhistorie aus HA nachladen — im Thread, damit ein
    langsames oder nicht erreichbares HA den Start nicht aufhält."""
    try:
        await asyncio.to_thread(robot_service.bootstrap_error_history)
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="robot_error_history", message=f"Fehlerhistorie beim Start nicht geladen: {type(exc).__name__}: {exc}")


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
    # HA-Abfragen (History/Logbook) nicht im Start blockieren
    error_history_task = asyncio.create_task(_bootstrap_error_history(robot_service))
    auto_update_task = asyncio.create_task(_auto_update_loop())
    timer_task = asyncio.create_task(_timer_watcher_loop())
    notification_task = asyncio.create_task(_notification_check_loop())
    reminder_task = asyncio.create_task(_reminder_watcher_loop())
    appointment_task = asyncio.create_task(_appointment_announce_loop())
    insights_task = asyncio.create_task(_proactive_insights_loop())
    # Hintergrund-Loops der Module (app/modules/*)
    module_tasks = [
        asyncio.create_task(loop(), name=f"module:{m.id}:{loop.__name__}")
        for m in all_modules() for loop in m.loops
    ]
    memory_task = asyncio.create_task(_memory_maintenance_loop())
    license_task = asyncio.create_task(_license_renewal_loop())
    deps.set_runtime(core, settings_service)
    warmup_task = asyncio.create_task(_warmup_task())
    try:
        yield
    finally:
        error_history_task.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await error_history_task
        auto_update_task.cancel()
        timer_task.cancel()
        notification_task.cancel()
        reminder_task.cancel()
        appointment_task.cancel()
        insights_task.cancel()
        for t in module_tasks:
            t.cancel()
        memory_task.cancel()
        license_task.cancel()
        warmup_task.cancel()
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
        for t in module_tasks:
            with suppress(asyncio.CancelledError):
                await t
        with suppress(asyncio.CancelledError):
            await memory_task
        with suppress(asyncio.CancelledError):
            await license_task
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

# Companion-App im Heimnetz: Geräteschlüssel prüfen, Person daraus ableiten
from app.services.app_keys import AppKeyMiddleware
app.add_middleware(AppKeyMiddleware)

# Statische Assets (z.B. Mülltonnen-Bilder unter /assets/waste/*.png)
app.mount("/assets", StaticFiles(directory=str(BASE_DIR / "frontend" / "assets")), name="assets")

app.include_router(system.router)
app.include_router(chat.router)
app.include_router(memory.router)
app.include_router(content.router)
from app.api.routers import module_web
app.include_router(module_web.router)
# Router der Module (app/modules/*) — automatisch gefunden
for _module in all_modules():
    for _router in _module.routers:
        app.include_router(_router)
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
app.include_router(reminders_router.router)
app.include_router(notes_router.router)
app.include_router(theme.router)
app.include_router(layout.router)
from app.api.routers import display_bundle
app.include_router(display_bundle.router)
app.include_router(features.router)
app.include_router(license.router)
from app.api.routers import stt
app.include_router(stt.router)

# ── Paid-Module (Erika Plus) — optional ──────────────────────
# Diese Module fehlen im Community-Build. Ist die Datei nicht vorhanden,
# werden die Endpunkte gar nicht registriert (404 statt 403).

try:
    from app.api.routers import admin_members
    app.include_router(admin_members.router)
    app.include_router(admin_members.auth_router)
except ImportError:
    pass
