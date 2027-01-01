"""Winterschlaf für Mähroboter: Er steht ausgeschaltet im Schuppen, und das ist in Ordnung.

Statt „Nicht erreichbar“ zeigen Display, App und Sprache „Macht Winterschlaf“, und Ausfallmeldungen bleiben still.
Geweckt wird von Hand, oder er wacht selbst auf: sobald er mäht, oder wenn er von März bis Oktober nach
mindestens einem Tag Pause wieder erreichbar ist. Im Winter zählt das nicht, da hängt er nur kurz am Ladegerät."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.database.db import get_connection, read_state, write_state

STATE_KEY = "robot_winter"
STATE = "winter_sleep"
MONTHS = (11, 12, 1, 2)
OFF_FOR = timedelta(days=1)
_MOWS = {"mowing", "cutting", "edgecut"}


def _load() -> dict[str, dict[str, Any]]:
    with get_connection() as conn:
        data = read_state(conn, STATE_KEY, {})
    return data if isinstance(data, dict) else {}


def _save(data: dict[str, Any]) -> None:
    with get_connection() as conn:
        write_state(conn, STATE_KEY, data)


def asleep(entity_id: str) -> dict[str, Any] | None:
    """{since, off} oder None."""
    return _load().get(entity_id)


def put(robot: dict[str, Any], on: bool) -> None:
    """Schlafen legen oder wecken. War er schon weg, zählt der Winterschlaf ab da."""
    data, now = _load(), datetime.now(timezone.utc).isoformat()
    eid = str(robot.get("entity_id") or "")
    if not on:
        data.pop(eid, None)
    elif eid not in data:
        off = str(robot.get("base_state") or "").lower() == "unavailable"
        since = str(robot.get("last_changed") or "") if off else ""
        try:
            datetime.fromisoformat(since.replace("Z", "+00:00"))
        except ValueError:
            since = ""
        data[eid] = {"since": since or now, "off": now if off else ""}
    _save(data)


def apply(robots: list[dict[str, Any]], now: datetime | None = None) -> None:
    """Ergänzt ``winter`` bei schlafenden Mährobotern und weckt, wer wieder arbeitet."""
    data = _load()
    if not data:
        return
    now, changed = now or datetime.now(timezone.utc), False
    for r in robots:
        nap = data.get(r.get("entity_id"))
        if not nap:
            continue
        base = str(r.get("base_state") or "").lower()
        if base == "unavailable":
            if not nap.get("off"):
                nap["off"], changed = now.isoformat(), True
        elif base != "unknown":
            away = now - datetime.fromisoformat(nap["off"]) if nap.get("off") else timedelta(0)
            if base in _MOWS or str(r.get("state") or "").lower() in _MOWS or away >= OFF_FOR and now.astimezone().month not in MONTHS:
                del data[r["entity_id"]]
                changed = True
                continue
            if nap.get("off"):
                nap["off"], changed = "", True
        r["winter"] = {"since": nap["since"]}
        r["state"] = STATE
    if changed:
        _save(data)


def since(nap: dict[str, Any]) -> str:
    """„seit dem 17.12.“; am selben Tag leer."""
    from app.brain.tools import local_tz
    at = datetime.fromisoformat(str(nap["since"]).replace("Z", "+00:00")).astimezone(local_tz())
    return "" if at.date() == datetime.now(local_tz()).date() else f"seit dem {at:%d.%m.}"


def line(robot: dict[str, Any]) -> str:
    """„Willi macht Winterschlaf, seit dem 17.12.“, ohne Punkt am Ende, wenn kein Datum dasteht."""
    when = since(robot["winter"])
    return f"{robot['name']} macht Winterschlaf" + (f", {when}" if when else "")
