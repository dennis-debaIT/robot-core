"""Kalender-Nachfragen (Stufe 3): nach einem Termin fragt Erika, wie es lief.

Ist ein Termin einer Person zu Ende, legt Erika einen Faden der Art „termin“
an („Wie war es beim Zahnarzt?“). Zugestellt wird über die normalen
Fäden-Wege (Begrüßung am Display, abends App) mit deren Grenzen.

Wessen Termin? Der eigene Kalender einer Person (Profil „Schreibkalender“,
nur wenn ihn sonst niemand nutzt) oder der Vorname im Titel bei
gemeinsamen Kalendern („Lina Zahnarzt“). Sonst niemand — lieber nicht
fragen als die falsche Person.

Gefragt wird nur nach Terminen, die ``worth.event_question`` kennt (Arzt,
Prüfung, Friseur, Konzert …). Routine (Arbeit, Schule, Müll …),
Serientermine, Radio- und Fernsehsendungen, ganztägige und sehr lange
Termine werden übergangen. Jeder Termin höchstens einmal.
"""
from __future__ import annotations

import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any

LOOKBACK_H = 6
MAX_EVENT_H = 12
RUN_EVERY_S = 30 * 60
STATE_KEY = "threads_calendar_seen"
KEEP_DAYS = 4
_ROUTINE = re.compile(
    r"\b(?:arbeit|dienst|schicht|schule|unterricht|büro|buero|home\s*office|homeoffice|müll|muell|abfuhr|tonne|"
    r"tonnen|sack|ferien|urlaub|feiertag|frei|erinnerung|geburtstag|namenstag|kita|kindergarten|hort|"
    r"betreuung|blocker|fokuszeit|mittagspause|pause)\b", re.IGNORECASE)


def _ts(raw: Any) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else None


def person_calendars() -> tuple[dict[str, str], list[str]]:
    """(Kalender → Person nur bei eindeutigem Besitzer, alle Vornamen der Personen)."""
    from app.database.db import get_connection
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT p.name, ppf.value FROM person_profile_facts ppf JOIN persons p ON p.id = ppf.person_id "
            "WHERE ppf.trait_type = 'write_calendar_entity'").fetchall()
        names = [r["name"] for r in conn.execute("SELECT name FROM persons").fetchall()]
    owners: dict[str, set[str]] = {}
    for r in rows:
        ent = str(r["value"] or "").strip()
        if ent:
            owners.setdefault(ent, set()).add(r["name"])
    return {ent: next(iter(p)) for ent, p in owners.items() if len(p) == 1}, names


def owner_of(event: dict[str, Any], entity: str, own: dict[str, str], names: list[str]) -> str | None:
    title = str(event.get("summary") or "")
    if entity in own:
        return own[entity]
    hits = [n for n in names if n and re.search(rf"\b{re.escape(n.split()[0])}\b", title, re.IGNORECASE)]
    return hits[0] if len(hits) == 1 else None


def due_events(events: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """Gerade beendete, nicht-routinemäßige Termine mit Uhrzeit."""
    out = []
    for ev in events or []:
        start = _ts((ev.get("start") or {}).get("dateTime"))
        end = _ts((ev.get("end") or {}).get("dateTime"))
        title = " ".join(str(ev.get("summary") or "").split())
        if not (start and end and title) or _ROUTINE.search(title):
            continue
        if end > now or end < now - timedelta(hours=LOOKBACK_H) or end - start > timedelta(hours=MAX_EVENT_H):
            continue
        out.append(ev)
    return out


def _event_key(ev: dict[str, Any], entity: str) -> str:
    start = (ev.get("start") or {}).get("dateTime") or ""
    return f"{entity}|{ev.get('uid') or ev.get('summary')}|{start}"[:300]


def tick(now: datetime | None = None, provider: Any = None, force: bool = False) -> int:
    """Legt Fäden für gerade beendete Termine an. Gibt die Anzahl neuer Fäden zurück."""
    from app.database.db import get_connection, read_state, write_state
    from app.services.integration_config_service import IntegrationConfigService
    from . import service as ts, worth
    cfg = IntegrationConfigService().get_config()
    if not ts.enabled(cfg) or not ((cfg.get("threads") or {}).get("calendar_followups", True)):
        return 0
    now = now or datetime.now(timezone.utc)
    with get_connection() as conn:
        state = read_state(conn, STATE_KEY, {}) or {}
    last = _ts(state.get("last_run"))
    if not force and last and (now - last).total_seconds() < RUN_EVERY_S - 30:
        return 0
    seen: dict[str, str] = {k: v for k, v in (state.get("seen") or {}).items()
                            if (_ts(v) or now) > now - timedelta(days=KEEP_DAYS)}
    own, names = person_calendars()
    if provider is None:
        from app.search.providers.homeassistant import HomeAssistantProvider
        provider = HomeAssistantProvider()
    calendars = [c.get("entity_id") for c in (provider.list_calendars() or []) if c.get("entity_id")]
    fmt = "%Y-%m-%dT%H:%M:%S"
    params = urllib.parse.urlencode({"start": (now - timedelta(hours=LOOKBACK_H + MAX_EVENT_H)).strftime(fmt),
                                     "end": now.strftime(fmt)})
    created = 0
    for entity in calendars:
        if entity not in own and not names:
            continue
        events = provider._get(f"/calendars/{entity}?{params}")
        for ev in due_events(events if isinstance(events, list) else [], now):
            key = _event_key(ev, entity)
            if key in seen:
                continue
            seen[key] = now.isoformat()
            person = owner_of(ev, entity, own, names)
            question = worth.event_question(ev)
            if not person or not question or not ts.person_enabled(person):
                continue
            title = " ".join(str(ev.get("summary") or "").split())[:120]
            res = ts.create(person, title, question, kind="termin", days=0, source="calendar")
            created += int(bool(res.get("created")))
    with get_connection() as conn:
        write_state(conn, STATE_KEY, {"last_run": now.isoformat(), "seen": seen})
    return created
