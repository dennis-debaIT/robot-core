"""Hintergrund-Loop: Erinnerung am Vorabend der Müllabfuhr.

Ablauf an einem Abend vor der Abholung:
1. ab ``notify_time`` (Standard 18:00): Erinnerung über Glocke, Ansage am
   Display und Push ("Morgen wird die Biotonne abgeholt …"),
2. ab ``second_time`` (Standard 20:30) noch einmal, falls noch niemand
   "Müll ist draußen" gesagt hat (Skill ``156_waste_done``).

Der Stand liegt in system_state (``waste_reminder``), damit ein Neustart
weder doppelt erinnert noch die Erinnerung verschluckt. Früher wurde nur
genau in der Minute 18:00 gesendet: lief der Loop in dieser Minute nicht
(Neustart, langsamer HA-Abruf), kam gar nichts.
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from typing import Any

STATE_KEY = "waste_reminder"
LATEST = "23:00"          # danach nicht mehr erinnern (Nachtruhe)


def _hm(value: str, default: str) -> str:
    v = str(value or "").strip()
    try:
        datetime.strptime(v, "%H:%M")
        return v
    except ValueError:
        return default


def reminder_step(now: datetime, state: dict[str, Any], bins_tomorrow: list[str],
                  first_time: str, second_time: str,
                  calendar_ok: bool = False) -> tuple[str | None, dict[str, Any]]:
    """Was ist jetzt zu tun? → ("first" | "second" | None, neuer Stand).
    calendar_ok: Kalender lieferte Termine (also kein HA-Fehler) — dann wird
    "morgen keine Abholung" für den Abend gemerkt."""
    today = now.date().isoformat()
    if state.get("date") != today:
        state = {"date": today}
    if not bins_tomorrow and calendar_ok and not state.get("none"):
        state = {**state, "none": now.strftime("%H:%M")}
    if not bins_tomorrow or state.get("done"):
        return None, state
    hm = now.strftime("%H:%M")
    if hm >= LATEST:
        return None, state
    if not state.get("first"):
        if hm >= first_time:
            state = {**state, "first": hm, "bins": bins_tomorrow}
            return "first", state
        return None, state
    if second_time and not state.get("second") and hm >= second_time:
        state = {**state, "second": hm}
        return "second", state
    return None, state


def reminder_text(kind: str, bins: list[str], date_label: str) -> tuple[str, str]:
    names = " und ".join([", ".join(bins[:-1]), bins[-1]] if len(bins) > 1 else bins)
    if kind == "first":
        return ("🗑️ Müllabfuhr morgen",
                f"Morgen ({date_label}) wird abgeholt: {names}. Bitte heute Abend rausstellen.")
    return ("🗑️ Schon rausgestellt?",
            f"Kurze Erinnerung, morgen früh wird abgeholt: {names}. "
            f"Sag mir \"Müll ist draußen\", dann erinnere ich nicht mehr.")


def mark_done(now: datetime | None = None) -> dict[str, Any] | None:
    """Jemand hat den Müll rausgebracht. Gibt den Stand zurück, wenn heute
    erinnert wurde (oder morgen Abholung ist), sonst None."""
    from app.database.db import get_connection, read_state, write_state
    now = now or datetime.now()
    today = now.date().isoformat()
    with get_connection() as conn:
        state = dict(read_state(conn, STATE_KEY, {}) or {})
        if state.get("date") != today:
            state = {"date": today}
        state["done"] = now.strftime("%H:%M")
        write_state(conn, STATE_KEY, state)
    return state


def nothing_left_today(state: dict[str, Any], today: str, second_time: str) -> bool:
    """Heute nichts mehr zu tun → HA nicht erneut abfragen."""
    if state.get("date") != today:
        return False
    return bool(state.get("done") or state.get("second") or state.get("none")
                or (state.get("first") and not second_time))


def _bins_status(cfg: dict[str, Any], today: date | None = None) -> tuple[list[str], bool]:
    """(Tonnen morgen, Kalender lieferte überhaupt Termine)."""
    from .service import WasteService
    tomorrow = ((today or date.today()) + timedelta(days=1)).isoformat()
    data = WasteService().get_display_data(cfg)
    bins = data.get("bins", [])
    return [b["label"] for b in bins if b.get("date") == tomorrow], bool(bins)


def bins_tomorrow(cfg: dict[str, Any], today: date | None = None) -> list[str]:
    return _bins_status(cfg, today)[0]


async def waste_push_loop() -> None:
    from app.audit.service import AuditService
    audit = AuditService()
    await asyncio.sleep(60)

    # Abfallkalender (HA) + Zustellung — im Thread
    def _tick() -> None:
        try:
            from app.database.db import get_connection, read_state, write_state
            from app.services.integration_config_service import IntegrationConfigService
            from app.services.notification_service import NotificationService

            from .service import format_waste_date
            from app.services import premium
            if not premium.has("waste"):
                return

            cfg = IntegrationConfigService().get_config()
            waste_cfg = cfg.get("waste") or {}
            push_cfg = waste_cfg.get("push_notifications") or {}
            if not push_cfg.get("enabled", True):
                return
            first = _hm(push_cfg.get("notify_time"), "18:00")
            second = str(push_cfg.get("second_time", "20:30") or "").strip()
            second = _hm(second, "") if second else ""
            now = datetime.now()
            if now.strftime("%H:%M") < first:
                return
            with get_connection() as conn:
                state = dict(read_state(conn, STATE_KEY, {}) or {})
            if nothing_left_today(state, now.date().isoformat(), second):
                return      # heute nichts mehr zu tun — HA nicht abfragen
            bins, calendar_ok = _bins_status(cfg, now.date())
            kind, state = reminder_step(now, state, bins, first, second, calendar_ok)
            with get_connection() as conn:
                write_state(conn, STATE_KEY, state)
            if not kind:
                return
            date_label = format_waste_date((now.date() + timedelta(days=1)).isoformat())
            title, text = reminder_text(kind, bins, date_label)
            NotificationService().create_manual_notification(text, entity_id="waste", title=title)
            audit.log_info(source="waste.push", message=f"Müll-Erinnerung ({kind}): {', '.join(bins)} am {date_label}")
        except Exception as exc:
            audit.log_error(source="waste_push_loop", message=str(exc))

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(60)
