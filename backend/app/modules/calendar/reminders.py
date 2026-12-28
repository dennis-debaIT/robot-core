"""Vor Terminen erinnern: Vorlauf am Termin, allgemeiner Vorlauf und „rechtzeitig los“.

Reihenfolge je Termin mit Uhrzeit:
- Steht am Termin ein eigener Vorlauf, gilt der statt des allgemeinen.
- Mit Ort und eingeschaltetem Abfahrtshinweis kommt der Hinweis zum Losfahren; fällt der eigene
  Vorlauf in die Fahrzeit, bleibt es bei dieser einen Meldung.
- Personen am Termin: nur sie bekommen die Meldung (Handy; ohne Handy am Display).
"""
from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from . import departure, extras, overlap

STATE = "appointment_announcements_sent"
GRACE_MIN = 5


def _day_word(day: date, today: date) -> str:
    names = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
    return {0: "heute", 1: "morgen", 2: "übermorgen"}.get((day - today).days) or f"am {names[day.weekday()]}, {day.day}.{day.month}."


def own_text(title: str, start: datetime | None, day: date, now: datetime, place: str = "") -> str:
    where = f" ({departure.short_place(place)})" if place else ""
    word = _day_word(day, now.date())
    if start is None:
        return f"{word[:1].upper()}{word[1:]}: {title}{where}."
    left = round((start - now).total_seconds() / 60)
    if left <= 1:
        return f"Jetzt beginnt: {title}{where}."
    if left <= 180 and day == now.date():
        hours, rest = divmod(left, 60)
        span = f"{left} Minuten" if left < 58 else "einer Stunde" if 58 <= left <= 62 else f"{hours} Stunden" if rest < 3 else f"{hours} Stunde{'n' if hours > 1 else ''} und {rest} Minuten"
        return f"In {span}: {title} um {start:%H:%M} Uhr{where}."
    return f"{word[:1].upper()}{word[1:]} um {start:%H:%M} Uhr: {title}{where}."


def all_day_due(day: date, remind: int) -> datetime:
    """Ganztägig: am Tag selbst um 8 Uhr, sonst entsprechend viele Tage vorher um 18 Uhr."""
    from app.services.situation_service import local_tz
    back = math.ceil(remind / 1440)
    return datetime.combine(day - timedelta(days=back), time(18 if back else 8), tzinfo=local_tz())


def deliver(people: list[str], title: str, text: str) -> None:
    from app.database.db import get_connection
    from app.services import chat_feed_service, push_service
    from app.services.notification_service import NotificationService
    if not people:
        NotificationService().create_manual_notification(text, entity_id="calendar", title=title)
        return
    missed = []
    for person in people:
        if push_service.own_tokens(person) and push_service.send_notification(title, text, data={"open": "chat", "area": "calendar"}, person=person):
            with get_connection() as conn:
                chat_feed_service.add(conn, text, title=title, kind="reminder", person=person)
        else:
            missed.append(person)
    if missed:                  # ohne Handy sagt es das Display, ohne die anderen Handys zu stören
        with get_connection() as conn:
            NotificationService()._create_notification(conn, None, f"{' und '.join(missed)}: {text}", "calendar", title=title)


def due(ev: dict[str, Any], row: dict[str, Any] | None, now: datetime, *, general: int | None, trips: bool, sent: set[str]) -> tuple[str, str, list[str]] | None:
    """(Art, Merkschlüssel, weitere erledigte Schlüssel) der jetzt fälligen Meldung. Arten: eigen, abfahrt, allgemein."""
    raw, title = extras.start_of(ev), ev.get("summary") or "Termin"
    key = f"{ev.get('_calendar', '')}|{raw}|{title}"
    own_key = f"{key}|eigen"
    remind = row["remind"] if row else None
    start = overlap.local(ev)
    saved = datetime.fromisoformat(row["saved_at"]) if row else now
    if start is None:
        if remind is None or own_key in sent or not raw:
            return None
        at = all_day_due(date.fromisoformat(raw[:10]), remind)
        return ("eigen", own_key, []) if at <= now < at + timedelta(hours=5) and at > saved else None
    left = (start - now).total_seconds() / 60
    if left < -GRACE_MIN:
        return None
    place = str(ev.get("location") or "").strip()
    trip = departure.plan(place) if trips and place and 0 <= left <= departure.MAX_TRAVEL_MIN + 30 and key not in sent else None
    lead = departure.lead_minutes(trip["travel_min"], trip["frost"], general if general and remind is None else 0) if trip else None
    if trip and left <= lead:
        ev["_trip"] = trip
        return "abfahrt", key, [own_key] if remind is not None and remind <= lead else []
    if remind is not None:
        at = start - timedelta(minutes=remind)
        return ("eigen", own_key, []) if own_key not in sent and at <= now and at > saved else None
    if general and not trip and key not in sent and 0 <= left <= general:
        return "allgemein", key, []
    return None


def tick(now: datetime | None = None, provider: Any = None) -> int:
    from app.audit.service import AuditService
    from app.database.db import get_connection, read_state, write_state
    from app.services import fixed_lines
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.situation_service import local_tz
    cfg = IntegrationConfigService().get_config()
    att = cfg.get("attention") or {}
    on = bool(att.get("appointment_reminder_enabled"))
    general = int(att.get("appointment_reminder_minutes_before", 15)) if on else None
    trips = departure.enabled(att)
    known = extras.rows(True)
    longest = max([r["remind"] for r in known if r["remind"] is not None], default=None)
    if general is None and longest is None and not trips:
        return 0
    if provider is None:
        from app.search.providers.homeassistant import HomeAssistantProvider
        provider = HomeAssistantProvider()
    now = (now or datetime.now(timezone.utc)).astimezone(local_tz())
    chosen = [c for c in ((cfg.get("calendar") or {}).get("selected_calendars") or []) if c]
    if chosen:
        chosen += sorted({r["entity_id"] for r in known} - set(chosen))
    events = provider.get_events_upcoming(days=2 + math.ceil((longest or 0) / 1440), selected_calendars=chosen or None)
    if longest is not None:
        extras.note_uids(events)
    with get_connection() as conn:
        sent = list(read_state(conn, STATE, []) or [])
    count = 0
    for ev in events:
        try:
            row = extras.lookup(ev, str(ev.get("_entity_id") or ""), known)
            hit = due(ev, row, now, general=general, trips=trips, sent=set(sent))
            if not hit:
                continue
            kind, key, also = hit
            title, start, place = ev.get("summary") or "Termin", overlap.local(ev), str(ev.get("location") or "").strip()
            sent += [key, *also]
            with get_connection() as conn:                 # vor dem Zustellen: lieber einmal zu wenig als alle zwei Minuten
                write_state(conn, STATE, sent[-300:])
            if kind == "abfahrt":
                head, text = "🚗 Abfahrt", departure.message(title, start, place, ev["_trip"])
            elif kind == "eigen":
                head, text = "📅 Termin", own_text(title, start, start.date() if start else date.fromisoformat(extras.start_of(ev)[:10]), now, place)
            else:
                from app.main import _llm_appointment_message
                head = "📅 Termin-Erinnerung"
                text = _llm_appointment_message(title, f"{start:%H:%M}", (start - now).total_seconds() / 60, place) \
                    or fixed_lines.say("appointment", title=title, time=f"{start:%H:%M}")
            deliver(row["people"] if row else [], head, text)
            count += 1
            AuditService().log_info(source="appointment_reminder", message=f"Termin-Erinnerung ({kind}): {title}")
        except Exception as exc:  # noqa: BLE001 — ein kaputter Termin hält die anderen nicht auf
            AuditService().log_error(source="appointment_reminder", message=f"{type(exc).__name__}: {exc}")
    return count
