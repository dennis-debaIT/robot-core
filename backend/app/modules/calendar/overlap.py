"""Termine in einem Zeitraum und Überschneidungen mit einem neuen oder geänderten Termin."""
from __future__ import annotations

import urllib.parse
from datetime import date, datetime, timedelta
from typing import Any

from . import extras

LONG_H = 16          # „Messe, Mo 8 Uhr bis Mi 18 Uhr“ sperrt nicht jeden einzelnen Termin


def between(first: date, last: date) -> list[dict[str, Any]] | None:
    """Rohe Termine der angezeigten Kalender mit ``_entity_id``. None: Home Assistant antwortet nicht vollständig."""
    from app.search.providers.homeassistant import HomeAssistantProvider
    from app.services.integration_config_service import IntegrationConfigService
    ha = HomeAssistantProvider()
    chosen = [c for c in ((IntegrationConfigService().get_config().get("calendar") or {}).get("selected_calendars") or []) if c] or None
    query = urllib.parse.urlencode({"start": f"{first}T00:00:00", "end": f"{last + timedelta(days=1)}T00:00:00"})
    out: list[dict[str, Any]] = []
    for cal in ha._filter_calendars(ha.list_calendars(), chosen, None):
        found = ha._get(f"/calendars/{cal.get('entity_id')}?{query}")
        if not isinstance(found, list):
            return None
        out += [{**ev, "_entity_id": cal["entity_id"], "_calendar": cal.get("name") or cal["entity_id"]} for ev in found if isinstance(ev, dict)]
    return sorted(out, key=lambda ev: extras.start_of(ev))


def local(ev: dict[str, Any], key: str = "start") -> datetime | None:
    """Zeitpunkt in Ortszeit, None bei ganztägigen Terminen."""
    from app.services.situation_service import local_tz
    raw = (ev.get(key) or {}).get("dateTime")
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=local_tz()) if dt.tzinfo is None else dt.astimezone(local_tz())


def _who(ev: dict[str, Any], entity: str, own: dict[str, str], names: list[str]) -> set[str]:
    from app.modules.threads.calendar_followup import owner_of
    if (r := extras.lookup(ev, entity)) and r["people"]:
        return set(r["people"])
    one = owner_of(ev, entity, own, names)
    return {one} if one else set()


def find(event: dict[str, Any], entity: str, people: list[str], old: dict[str, Any] | None = None) -> list[dict[str, str]]:
    """Termine mit Uhrzeit, die sich mit ``event`` (dtstart/dtend/summary) überschneiden. Betreffen beide erkennbar
    verschiedene Personen, ist das keine Überschneidung. Fehler führen nie dazu, dass ein Termin nicht entsteht."""
    try:
        if len(event["dtstart"]) <= 10:
            return []
        from app.modules.threads.calendar_followup import person_calendars
        from app.modules.threads.worth import _MEDIA
        from .events import _local
        begin, stop = _local(event["dtstart"]), _local(event["dtend"])
        if stop - begin > timedelta(hours=LONG_H):
            return []
        own, names = person_calendars()
        mine = set(people) or _who({"summary": event["summary"], "start": {"dateTime": event["dtstart"]}}, entity, own, names)
        out, seen = [], set()
        for ev in between(begin.date(), stop.date()) or []:
            s, e = local(ev), local(ev, "end")
            if not s or not e or s >= stop or e <= begin or e - s > timedelta(hours=LONG_H):
                continue
            title = " ".join(str(ev.get("summary") or "").split())
            same = old and extras.start_of(ev) == extras.start_of(old) and (ev.get("uid") == old.get("uid") or title == " ".join(str(old.get("summary") or "").split()))
            theirs = _who(ev, ev["_entity_id"], own, names)
            if not title or same or _MEDIA.search(title) or (title.lower(), s) in seen or mine and theirs and not mine & theirs:
                continue
            seen.add((title.lower(), s))
            out.append({"title": title, "when": f"{s:%H:%M} bis {e:%H:%M} Uhr"})
        return out
    except Exception as exc:  # noqa: BLE001
        from app.audit.service import AuditService
        AuditService().log_warn(source="calendar", message=f"Überschneidungen nicht geprüft: {type(exc).__name__}: {exc}")
        return []


def sentence(hits: list[dict[str, str]]) -> str:
    if not hits:
        return ""
    more = f" und {len(hits) - 3} weitere" if len(hits) > 3 else ""
    return "Um diese Zeit steht schon im Kalender: " + "; ".join(f"{h['title']}, {h['when']}" for h in hits[:3]) + more + "."
