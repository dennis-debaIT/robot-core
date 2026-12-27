"""Was sich Erika zu einem Termin merkt: Vorlauf der Erinnerung und beteiligte Personen.

Der Kalender selbst kann das nicht aufnehmen (Home Assistant reicht beides nicht durch).
Wiedergefunden wird der Termin über Kalender, Titel und Beginn, denn seine Kennung ist
beim Anlegen noch unbekannt und wechselt, wenn er zum Ändern neu entsteht. Ist sie
bekannt, zählt auch sie: So überlebt die Angabe ein Verschieben am Handy.
Bei Serien gilt ein Eintrag (``repeats``) ab seinem Beginn für alle folgenden Termine.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

MAX_REMIND = 14 * 1440
KEEP_DAYS = 60
_cache: dict[str, Any] = {"at": 0.0, "rows": None}
_lock = threading.Lock()


def stamp(raw: str) -> str:
    """Beginn als Schlüssel: Datum bei ganztägigen Terminen, sonst Weltzeit auf die Minute."""
    raw = str(raw or "")
    if len(raw) <= 10:
        return raw
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        from app.services.situation_service import local_tz
        dt = dt.replace(tzinfo=local_tz())
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M")


def start_of(ev: dict[str, Any], key: str = "start") -> str:
    raw = ev.get(key) or {}
    return str(raw.get("dateTime") or raw.get("date") or "")


def _title(text: Any) -> str:
    return " ".join(str(text or "").split()).lower()


def rows(fresh: bool = False) -> list[dict[str, Any]]:
    with _lock:
        if not fresh and _cache["rows"] is not None and time.monotonic() - _cache["at"] < 5:
            return _cache["rows"]
    from app.database.db import get_connection
    with get_connection() as conn:
        found = [{**dict(r), "people": json.loads(r["people"] or "[]")} for r in conn.execute("SELECT * FROM calendar_extras").fetchall()]
    with _lock:
        _cache.update(at=time.monotonic(), rows=found)
    return found


def _forget_cache() -> None:
    with _lock:
        _cache["rows"] = None


def lookup(ev: dict[str, Any], entity: str, known: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    mine = [r for r in (rows() if known is None else known) if r["entity_id"] == entity]
    if not mine:
        return None
    try:
        title, at = _title(ev.get("summary")), stamp(start_of(ev))
    except ValueError:
        return None
    uid, series = str(ev.get("uid") or ""), bool(ev.get("rrule") or ev.get("recurrence_id"))
    for r in mine:
        if r["title"] == title and r["start"] == at:
            return r
    for r in mine:
        if uid and r["uid"] == uid and not r["repeats"] and not series:
            return r
    if series:
        before = [r for r in mine if r["repeats"] and r["title"] == title and r["start"] <= at and len(r["start"]) == len(at)]
        return max(before, key=lambda r: r["start"]) if before else None
    return None


def people_names() -> list[str]:
    from app.database.db import get_connection
    with get_connection() as conn:
        return [str(r["name"]) for r in conn.execute("SELECT name FROM persons ORDER BY id").fetchall() if r["name"]]


def read(data: dict[str, Any]) -> dict[str, Any]:
    """``remind`` (Minuten vorher) und ``people`` aus dem Formular; nur was mitgeschickt wurde."""
    out: dict[str, Any] = {}
    if "remind" in data:
        raw = data["remind"]
        if raw is None or str(raw).strip() == "":
            out["remind"] = None
        else:
            try:
                n = int(float(raw))
            except (TypeError, ValueError):
                from .events import CalendarError
                raise CalendarError("Diese Vorlaufzeit kenne ich nicht.")
            out["remind"] = min(MAX_REMIND, max(0, n))
    if "people" in data:
        raw = data["people"]
        said = raw if isinstance(raw, list) else str(raw or "").split(",")
        wanted = {" ".join(str(x).split()).lower() for x in said}
        out["people"] = [n for n in people_names() if n.lower() in wanted]
    return out


def save(entity: str, title: str, start: str, *, remind: int | None, people: list[str], repeats: bool = False, uid: str = "") -> None:
    from app.database.db import get_connection
    now = datetime.now(timezone.utc)
    key = (entity, _title(title), stamp(start))
    with get_connection() as conn:
        conn.execute("DELETE FROM calendar_extras WHERE repeats=0 AND start<?", ((now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d"),))
        conn.execute("DELETE FROM calendar_extras WHERE entity_id=? AND title=? AND start=?", key)
        conn.execute("INSERT INTO calendar_extras(entity_id,title,start,uid,repeats,remind,people,saved_at) VALUES(?,?,?,?,?,?,?,?)",
                     (*key, uid, int(repeats), remind, json.dumps(people, ensure_ascii=False), now.isoformat()))
    _forget_cache()


def after_change(old: dict[str, Any] | None, old_entity: str, event: dict[str, Any], entity: str, given: dict[str, Any], scope: str = "one") -> None:
    """Nach dem Anlegen (``old`` leer) oder Ändern. Fehlende Angaben behalten ihren alten Wert."""
    had = lookup(old, old_entity) if old else None
    remind = given.get("remind", had["remind"] if had else None)
    people = given.get("people", had["people"] if had else [])
    if old:
        drop(old, old_entity, scope)
    if had or remind is not None or people:       # bei Serien auch „nichts“ merken: sonst gälte für den Einzelfall die Serie
        save(entity, event["summary"], event["dtstart"], remind=remind, people=people, repeats=bool(event.get("rrule")))


def drop(old: dict[str, Any], entity: str, scope: str = "one") -> None:
    from app.database.db import get_connection
    try:
        key = (entity, _title(old.get("summary")), stamp(start_of(old)))
    except ValueError:
        return
    series = bool(old.get("recurrence_id") or old.get("rrule"))
    with get_connection() as conn:
        if not series:
            conn.execute("DELETE FROM calendar_extras WHERE entity_id=? AND title=? AND start=?", key)
            if old.get("uid"):
                conn.execute("DELETE FROM calendar_extras WHERE entity_id=? AND uid=? AND repeats=0", (entity, old["uid"]))
        elif scope == "all":
            conn.execute("DELETE FROM calendar_extras WHERE entity_id=? AND title=?", key[:2])
        elif scope == "future":
            conn.execute("DELETE FROM calendar_extras WHERE entity_id=? AND title=? AND start>=?", key)
        else:
            conn.execute("DELETE FROM calendar_extras WHERE entity_id=? AND title=? AND start=? AND repeats=0", key)
    _forget_cache()


def note_uids(events: list[dict[str, Any]]) -> None:
    """Kennungen nachtragen, sobald der Kalender den neuen Termin kennt."""
    from app.database.db import get_connection
    todo = []
    known = rows(True)
    for ev in events:
        r = lookup(ev, str(ev.get("_entity_id") or ""), known) if ev.get("uid") else None
        if r and not r["repeats"] and not r["uid"] and not ev.get("recurrence_id"):
            todo.append((ev["uid"], r["id"]))
    if todo:
        with get_connection() as conn:
            conn.executemany("UPDATE calendar_extras SET uid=? WHERE id=?", todo)
        _forget_cache()


def view(ev: dict[str, Any], entity: str) -> dict[str, Any]:
    """Für Display und App."""
    try:
        r = lookup(ev, entity)
    except Exception:  # noqa: BLE001 — der Kalender zeigt den Termin auch ohne diese Angaben
        r = None
    return {"remind": r["remind"] if r else None, "people": list(r["people"]) if r else []}
