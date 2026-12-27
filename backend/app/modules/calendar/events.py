"""Termine anlegen, ändern und löschen (Display und App).

Home Assistant kann das nur über die WebSocket-Schnittstelle, und nicht jeder
Kalender kann alles (``supported_features``): Google etwa legt an und löscht,
ändert aber nicht. Dann entsteht der geänderte Termin neu, und erst wenn er
steht, verschwindet der alte.

Ein bestehender Termin wird über ``entity_id``, ``uid``, ``recurrence_id`` und
``start`` angesprochen und vor jeder Änderung frisch nachgeschlagen.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Any

from . import extras, overlap

logger = logging.getLogger(__name__)

CREATE, DELETE, UPDATE = 1, 2, 4
SCOPES = ("one", "future", "all")
REPEATS = {"daily": "FREQ=DAILY", "weekly": "FREQ=WEEKLY", "biweekly": "FREQ=WEEKLY;INTERVAL=2",
           "monthly": "FREQ=MONTHLY", "yearly": "FREQ=YEARLY"}
_FEATURES_FOR_S = 300
_features: dict[str, Any] = {"at": 0.0, "map": {}}
_lock = threading.Lock()


class CalendarError(ValueError):
    """Meldung, die so auf dem Display und in der App stehen darf."""


def _provider():
    from app.search.providers.homeassistant import HomeAssistantProvider
    return HomeAssistantProvider()


def features() -> dict[str, int]:
    """Was jeder Kalender kann. Fehlt die Angabe, ist er nur lesbar."""
    with _lock:
        if _features["map"] and time.monotonic() - _features["at"] < _FEATURES_FOR_S:
            return dict(_features["map"])
    states = _provider()._get("/states")
    if not isinstance(states, list):
        return dict(_features["map"])
    found = {s["entity_id"]: int((s.get("attributes") or {}).get("supported_features") or 0)
             for s in states if str(s.get("entity_id") or "").startswith("calendar.")}
    with _lock:
        _features.update(at=time.monotonic(), map=found)
    return dict(found)


def ref(ev: dict[str, Any], entity: str, known: dict[str, int]) -> dict[str, Any]:
    """Angaben, mit denen Display und App den Termin später wieder ansprechen."""
    uid = str(ev.get("uid") or "")
    return {"entity_id": entity, "uid": uid, "recurrence_id": str(ev.get("recurrence_id") or ""),
            "repeats": bool(ev.get("rrule") or ev.get("recurrence_id")),
            "editable": bool(uid and known.get(entity, 0) & DELETE), **extras.view(ev, entity)}


async def _ws(url: str, token: str, message: dict[str, Any]) -> dict[str, Any]:
    import websockets
    ws_url = url.replace("https://", "wss://").replace("http://", "ws://") + "/api/websocket"
    async with websockets.connect(ws_url, open_timeout=8, close_timeout=2) as ws:
        await asyncio.wait_for(ws.recv(), 8)
        await ws.send(json.dumps({"type": "auth", "access_token": token}))
        if json.loads(await asyncio.wait_for(ws.recv(), 8)).get("type") != "auth_ok":
            return {"success": False, "error": {"code": "auth"}}
        await ws.send(json.dumps({"id": 1, **message}))
        while True:
            answer = json.loads(await asyncio.wait_for(ws.recv(), 20))
            if answer.get("id") == 1:
                return answer


def _send(message: dict[str, Any]) -> None:
    """Befehl an Home Assistant; wirft CalendarError, wenn er nicht sicher angekommen ist."""
    p = _provider()
    if not p._token:
        raise CalendarError("Home Assistant ist nicht verbunden.")
    try:
        with ThreadPoolExecutor(1) as pool:         # eigener Thread: läuft auch aus einer Ereignisschleife heraus
            answer = pool.submit(lambda: asyncio.run(_ws(p._base_url, p._token, message))).result()
    except Exception as exc:  # noqa: BLE001
        logger.error("Kalenderbefehl %s fehlgeschlagen: %s", message.get("type"), type(exc).__name__)
        raise CalendarError("Home Assistant hat nicht geantwortet. Schau bitte nach, ob die Änderung im Kalender steht.")
    if not answer.get("success"):
        err = answer.get("error") or {}
        logger.error("Kalenderbefehl %s abgelehnt: %s", message.get("type"), err)
        raise CalendarError("Dieser Kalender lässt das nicht zu." if err.get("code") in ("not_supported", "unauthorized")
                            else "Home Assistant hat die Änderung nicht angenommen.")


# ── Eingaben ────────────────────────────────────────────────────────────────

def _text(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _local(value: str) -> datetime:
    from app.services.situation_service import local_tz
    dt = datetime.fromisoformat(value)
    return dt.replace(tzinfo=local_tz()) if dt.tzinfo is None else dt.astimezone(local_tz())


def _fields(data: dict[str, Any]) -> dict[str, Any]:
    """Formular → Home-Assistant-Termin. ``end`` ist bei ganztägigen Terminen der letzte Tag."""
    title = _text(data.get("title"), 120)
    if not title:
        raise CalendarError("Der Termin braucht einen Titel.")
    start, end = str(data.get("start") or "").strip(), str(data.get("end") or "").strip()
    try:
        if data.get("all_day"):
            first = date.fromisoformat(start[:10])
            last = date.fromisoformat(end[:10]) if end else first
            if last < first:
                raise CalendarError("Das Ende liegt vor dem Beginn.")
            out = {"dtstart": first.isoformat(), "dtend": (last + timedelta(days=1)).isoformat()}
        else:
            begin = _local(start)
            stop = _local(end) if end else begin + timedelta(hours=1)
            if stop <= begin:
                raise CalendarError("Das Ende liegt vor dem Beginn.")
            out = {"dtstart": begin.isoformat(), "dtend": stop.isoformat()}
    except CalendarError:
        raise
    except (ValueError, OverflowError):
        raise CalendarError("Datum oder Uhrzeit passen nicht.")
    out["summary"] = title
    if loc := _text(data.get("location"), 200):
        out["location"] = loc
    if note := str(data.get("description") or "").strip()[:4000]:
        out["description"] = note
    return out


def _need(entity: str, what: int) -> int:
    from app.services.integration_config_service import IntegrationConfigService
    if not re.fullmatch(r"calendar\.[a-z0-9_]+", entity or ""):
        raise CalendarError("Diesen Kalender gibt es hier nicht.")
    known = features()
    if entity not in known:
        raise CalendarError("Diesen Kalender gibt es hier nicht." if known else "Home Assistant antwortet gerade nicht.")
    waste = str((IntegrationConfigService().get_config().get("waste") or {}).get("calendar_entity") or "")
    if entity == waste or known[entity] & what != what:
        raise CalendarError("In diesem Kalender kann ich nichts ändern, er ist nur lesbar.")
    return known[entity]


def _start_of(ev: dict[str, Any], key: str = "start") -> str:
    raw = ev.get(key) or {}
    return str(raw.get("dateTime") or raw.get("date") or "")


def _find(data: dict[str, Any]) -> dict[str, Any]:
    entity, uid = str(data.get("entity_id") or ""), str(data.get("uid") or "")
    rid, start = str(data.get("recurrence_id") or ""), str(data.get("old_start") or "")
    if not uid or not start:
        raise CalendarError("Diesen Termin kann ich nicht ändern.")
    try:
        day = date.fromisoformat(start[:10])
    except ValueError:
        raise CalendarError("Diesen Termin kann ich nicht ändern.")
    params = urllib.parse.urlencode({"start": f"{day - timedelta(days=1)}T00:00:00", "end": f"{day + timedelta(days=2)}T00:00:00"})
    events = _provider()._get(f"/calendars/{entity}?{params}")
    if not isinstance(events, list):
        raise CalendarError("Home Assistant antwortet gerade nicht. Es wurde nichts geändert.")
    for ev in events:
        if str(ev.get("uid") or "") == uid and str(ev.get("recurrence_id") or "") == rid and _start_of(ev) == start:
            return ev
    raise CalendarError("Der Termin wurde inzwischen geändert oder gelöscht. Es wurde nichts geändert.")


# ── Aktionen ────────────────────────────────────────────────────────────────

def _create(entity: str, event: dict[str, Any]) -> None:
    _send({"type": "calendar/event/create", "entity_id": entity, "event": event})


def _delete(entity: str, ev: dict[str, Any], scope: str) -> None:
    msg = {"type": "calendar/event/delete", "entity_id": entity, "uid": ev["uid"]}
    if ev.get("recurrence_id") and scope != "all":
        msg["recurrence_id"] = ev["recurrence_id"]
        if scope == "future":
            msg["recurrence_range"] = "THISANDFUTURE"
    _send(msg)


def _rule_for(ev: dict[str, Any], event: dict[str, Any]) -> str:
    """Regel der Serie für den Rest ab diesem Termin; ein neuer Tag darf ihr nicht widersprechen."""
    rule = str(ev.get("rrule") or "")
    if not rule or "COUNT=" in rule.upper():
        raise CalendarError("Diese Serie kann ich nicht im Ganzen ändern. Ändere nur diesen Termin.")
    if event["dtstart"][:10] == _start_of(ev)[:10]:
        return rule
    parts = [p for p in rule.split(";") if p]
    by = [p for p in parts if p.upper().startswith("BY")]
    if any("," in p or re.search(r"=-?\d+[A-Z]{2}$", p) for p in by) or (by and any(p.upper().startswith("BYSETPOS") for p in by)):
        raise CalendarError("Diese Serie läuft an mehreren oder besonderen Tagen. Ändere den Tag nur für diesen Termin.")
    return ";".join(p for p in parts if p not in by)


def create(data: dict[str, Any], who: str = "Display", rule: str = "") -> dict[str, Any]:
    entity = str(data.get("entity_id") or "")
    event = _fields(data)
    repeat = str(data.get("repeat") or "")
    if repeat and repeat not in REPEATS:
        raise CalendarError("Diese Wiederholung kenne ich nicht.")
    given = extras.read(data)
    _need(entity, CREATE)
    hits = overlap.find(event, entity, given.get("people") or [])
    if hits and data.get("check"):
        return _ask_first(hits)
    if repeat or rule:
        event["rrule"] = rule or REPEATS[repeat]
    _create(entity, event)
    extras.after_change(None, entity, event, entity, given)
    _done(f"Termin angelegt ({who}): {event['summary']} {event['dtstart']}")
    return {"ok": True, "conflicts": hits}


def _ask_first(hits: list[dict[str, str]]) -> dict[str, Any]:
    """Noch nichts gespeichert: Display und App fragen nach und schicken dasselbe ohne ``check`` noch einmal."""
    return {"ok": True, "saved": False, "conflicts": hits, "message": overlap.sentence(hits)}


def update(data: dict[str, Any], who: str = "Display") -> dict[str, Any]:
    entity = str(data.get("entity_id") or "")
    target = str(data.get("new_entity_id") or "") or entity
    scope = _scope(data)
    event = _fields(data)
    given = extras.read(data)
    can = _need(entity, DELETE)
    _need(target, CREATE)
    old = _find(data)
    series = bool(old.get("recurrence_id"))
    if series and scope == "all":
        raise CalendarError("Eine Serie kann ich nur ab einem Termin ändern, nicht rückwirkend.")
    if series and scope == "future":
        event["rrule"] = _rule_for(old, event)
    had = extras.lookup(old, entity)
    moved = extras.stamp(event["dtstart"]) != extras.stamp(_start_of(old)) or extras.stamp(event["dtend"]) != extras.stamp(_start_of(old, "end"))
    hits = overlap.find(event, target, given.get("people", had["people"] if had else []), old) if moved else []
    if hits and data.get("check"):
        return _ask_first(hits)
    if target == entity and can & UPDATE:
        msg = {"type": "calendar/event/update", "entity_id": entity, "uid": old["uid"], "event": event}
        if series:
            msg["recurrence_id"] = old["recurrence_id"]
            if scope == "future":
                msg["recurrence_range"] = "THISANDFUTURE"
        elif old.get("rrule"):
            event["rrule"] = old["rrule"]
        _send(msg)
    else:
        _create(target, event)
        try:
            _delete(entity, old, scope)
        except CalendarError:
            _done(f"Termin geändert ({who}), alter Eintrag blieb stehen: {event['summary']}")
            raise CalendarError("Der geänderte Termin steht im Kalender, der alte ließ sich aber nicht entfernen. Lösch ihn bitte noch.")
    extras.after_change(old, entity, event, target, given, scope)
    _done(f"Termin geändert ({who}): {old.get('summary')} {_start_of(old)} → {event['summary']} {event['dtstart']}")
    return {"ok": True, "conflicts": hits}


def delete(data: dict[str, Any], who: str = "Display") -> dict[str, Any]:
    entity = str(data.get("entity_id") or "")
    scope = _scope(data)
    _need(entity, DELETE)
    old = _find(data)
    _delete(entity, old, scope)
    extras.drop(old, entity, scope)
    _done(f"Termin gelöscht ({who}): {old.get('summary')} {_start_of(old)}"
          + ({"future": " und alle folgenden", "all": " (ganze Serie)"}.get(scope, "") if old.get("recurrence_id") else ""))
    return {"ok": True}


def _scope(data: dict[str, Any]) -> str:
    scope = str(data.get("scope") or "one")
    if scope not in SCOPES:
        raise CalendarError("Unbekannte Auswahl.")
    return scope


def _done(message: str) -> None:
    try:
        from app.audit.service import AuditService
        AuditService().log_info(source="calendar", message=message)
    except Exception:  # noqa: BLE001
        pass


def push_now() -> None:
    """Die App liest den Kalender vom Sync-Server: gleich nachreichen statt beim nächsten Durchlauf."""
    try:
        from app.services import sync_service
        from app.services.integration_config_service import IntegrationConfigService
        modules = (IntegrationConfigService().get_config().get("sync") or {}).get("modules") or {}
        if modules.get("calendar") and all(sync_service.get_credentials()):
            sync_service.push_calendar()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Kalender nicht sofort zum Sync-Server geschickt: %s", type(exc).__name__)
