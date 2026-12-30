"""„Kombi: Tür vorne links ist seit 6 Minuten offen.“ — nur, wenn der Wagen nicht abgeschlossen ist.

Hersteller-Clouds schicken beim Aussteigen „Tür offen“ und danach oft nur noch „verriegelt“ (30.12.2026: Push über eine Tür, die längst zu
war, dreimal für dieselbe). Deshalb gilt: Abgeschlossen schlägt offen, wer weiterfährt hat die Türen zu, und je Auto kommt eine Meldung.

Manche Wagen melden sich nach dem Aussteigen gar nicht mehr: Der letzte Stand bleibt „offen, nicht verriegelt“, auch wenn die Cloud ihn alle
paar Minuten neu schickt. Nennt das Auto, wann es sich selbst zuletzt gemeldet hat, muss das nach Ablauf der Wartezeit gewesen sein."""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

KEY = "vehicle_doors"
EVERY_S = 60
MOVED = timedelta(minutes=2)

_I = re.IGNORECASE
_PART = re.compile(r"tür|tuer|\btur|door|klappe|haube|kofferraum|trunk|\bhood\b|bonnet|tailgate|\bboot\b", _I)
_SKIP = re.compile(r"lade|charg|plug|stecker|tank|fuel|fenster|window|dach|roof|sicher|gesichert|secure|spoiler|service|warn|status|safe|garage", _I)
_LOCK = re.compile(r"verriegel|schloss|schlöss|locked|\block\b|abgeschlossen", _I)
_NOT_LOCKED = re.compile(r"entriegelt|unverriegelt|nicht|unlocked", _I)
_ALL = re.compile(r"\b(?:türen|tueren|turen|doors)\b", _I)
# Wann der Wagen selbst zuletzt sprach, nicht wann die Cloud abgefragt wurde
_REPORTED = re.compile(r"zuletzt\s+(?:gemeldet|verbunden|online|gesehen)|letztes\s+(?:fahrzeug|auto)|last\s+(?:connected|connection|seen|reported)|(?:car|vehicle)\s+last", _I)
_LAST_WORD = re.compile(r"\s*\b(?:offen|geöffnet|open|opened|verriegelt|locked|lock)\s*$", _I)
_GONE = ("unavailable", "unknown", "", "none")

_found: dict[str, tuple[float, dict[str, str]]] = {}
_last = [-1e9]


def _utc() -> datetime:
    return datetime.now(timezone.utc)


def _at(s: dict[str, Any]) -> datetime:
    try:
        at = datetime.fromisoformat(str(s.get("last_changed")).replace("Z", "+00:00"))
        return at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    except ValueError:
        return _utc()


def _same_device(anchors: list[str]) -> set[str]:
    from app.search.providers.homeassistant import HomeAssistantProvider
    if not (safe := [a for a in anchors if re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", a)]):
        return set()
    raw = HomeAssistantProvider()._post("/template", {"template": "{% set ns = namespace(e=[]) %}" + "".join(
        "{% set ns.e = ns.e + (device_entities(device_id('" + a + "')) | list if device_id('" + a + "') else []) %}" for a in safe) + "{{ ns.e | join(',') | tojson }}"})
    return set(re.findall(r"[a-z_]+\.[a-z0-9_]+", str(raw or "")))


def entities(vehicle: dict[str, Any], ha: Any) -> dict[str, str]:
    """{Entität: Name ohne den Namen des Autos} — Türen, Klappen, Schlösser und „zuletzt gemeldet“ vom selben Gerät in Home Assistant."""
    anchors = sorted({str(v) for k, v in vehicle.items() if k.endswith("_entity") and v and not str(v).startswith("button.")})
    key = "|".join(anchors)
    at, hit = _found.get(key, (-1e9, {}))
    if time.monotonic() - at < (6 * 3600 if hit else 3600):
        return hit
    from app.services.door_events import car_prefix
    states = {str(s.get("entity_id")): s for s in ha.get_states()}
    if not states:
        return hit
    try:
        mine = _same_device(anchors)
    except Exception:  # noqa: BLE001 — dann bleibt der gemeinsame Namensanfang
        mine = set()
    known = {p for p in (car_prefix(e) for e in states) if p and any(a.partition(".")[2].startswith(p) for a in anchors)}
    mine |= {e for e in states if known and e.partition(".")[2].startswith(tuple(known))}
    groups: dict[str, list[str]] = {}
    for e in mine & set(states):
        groups.setdefault(next((p for p in known if e.partition(".")[2].startswith(p)), ""), []).append(e)
    out: dict[str, str] = {}
    for ids in groups.values():
        names = {e: str((states[e].get("attributes") or {}).get("friendly_name") or e.partition(".")[2].replace("_", " ")).split() for e in ids}
        same = 0
        while len(names) > 2 and all(len(n) > same + 1 for n in names.values()) and len({n[same].lower() for n in names.values()}) == 1:
            same += 1
        for e, words in names.items():
            name = " ".join(words[same:])
            if e.startswith("lock.") or e.startswith("binary_sensor.") and not _SKIP.search(name) and (_PART.search(name) or _LOCK.search(name)):
                out[e] = name
            elif e.startswith("sensor.") and _REPORTED.search(name):
                out[e] = name
    _found[key] = (time.monotonic(), out)
    return out


def _is_locked(entity: str, name: str, s: dict[str, Any]) -> bool | None:
    """None: nicht zu sagen. Home Assistant meint mit „an“ bei Schlössern „offen“, manche Integration nennt den Sensor aber „verriegelt“."""
    state = str(s.get("state") or "").lower()
    if entity.startswith("lock."):
        return {"locked": True, "unlocked": False, "open": False}.get(state)
    if state not in ("on", "off"):
        return None
    says_locked = re.search(r"verriegelt|locked|abgeschlossen", name, _I) and not _NOT_LOCKED.search(name)
    if (s.get("attributes") or {}).get("device_class") == "lock":
        return None if says_locked and state == "on" else state == "off"
    return (state == "on") == bool(says_locked or not _NOT_LOCKED.search(name))


def look(vehicle: dict[str, Any], ha: Any) -> tuple[dict[str, datetime], bool, datetime | None]:
    """→ ({offenes Teil: seit wann}, abgeschlossen oder nicht zu sagen, letzte eigene Meldung des Autos)"""
    reported: list[datetime] = []
    parts: dict[str, tuple[datetime, bool]] = {}
    locks: dict[str, bool | None] = {}
    for e, name in entities(vehicle, ha).items():
        s = ha.get_state(e) or {}
        if str(s.get("state") or "").lower() in _GONE:
            continue
        if e.startswith("sensor."):
            try:
                at = datetime.fromisoformat(str(s["state"]).replace("Z", "+00:00"))
                reported.append(at if at.tzinfo else at.replace(tzinfo=timezone.utc))
            except ValueError:
                pass
            continue
        label = _LAST_WORD.sub("", name).strip()
        if e.startswith("lock.") or _LOCK.search(name) or (s.get("attributes") or {}).get("device_class") == "lock":
            locks[f"{e}|{label}"] = _is_locked(e, name, s)
            continue
        at, old = _at(s), parts.get(label)
        if old is None or at > old[0]:            # zwei Integrationen fürs selbe Auto: die neuere Meldung gilt
            parts[label] = (at, s.get("state") == "on")
    whole = [v for k, v in locks.items() if not re.search(r"klappe|haube|kofferraum|trunk|hood|bonnet|tailgate|boot", k.partition("|")[2], _I)]
    central = [v for k, v in locks.items() if k.startswith("lock.") or _ALL.search(k.partition("|")[2])]
    if any(v is not None for v in whole):         # ein eindeutiges Türschloss klärt den zweideutigen Sensor
        whole, central = [v for v in whole if v is not None], [v for v in central if v is not None]
    shut = any(v is not False for v in central) or bool(whole) and all(v is not False for v in whole)
    opened = {k: at for k, (at, is_open) in parts.items() if is_open}
    single = {k: v for k, v in opened.items() if not _ALL.search(k)}
    return single or opened, shut, max(reported, default=None)


def check(config: dict[str, Any], ha: Any = None) -> list[str]:
    """Einmal pro Minute. → verschickte Meldungen"""
    cfg = config.get("vehicles") or {}
    if not cfg.get("enabled", True) or not cfg.get("door_alert", True) or time.monotonic() - _last[0] < EVERY_S - 5:
        return []
    _last[0] = time.monotonic()
    if ha is None:
        from app.services.homeassistant_service import HomeAssistantService
        ha = HomeAssistantService()
    from app.database.db import get_connection, read_state, write_state
    with get_connection() as conn:
        before = read_state(conn, KEY, {}) or {}
    now, limit, after, sent = _utc(), timedelta(minutes=int(cfg.get("door_alert_minutes") or 5)), {}, []
    for v in cfg.get("items") or []:
        if not v.get("enabled", True):
            continue
        vid, label = str(v.get("id")), str(v.get("label") or "Auto")
        opened, shut, reported = look(v, ha)
        old = dict(before.get(vid) or {})
        if shut:
            after[vid] = {"locked": now.isoformat()}
            continue
        locked = {"locked": old["locked"]} if old.get("locked") else {}
        if not opened:
            if locked:
                after[vid] = locked
            continue
        # Nach einem Neustart von Home Assistant steht „last_changed“ auf der Startzeit: der gemerkte Beginn bleibt
        since = min([*opened.values(), *([datetime.fromisoformat(old["since"])] if old.get("since") else [])])
        if locked:
            since = max(since, datetime.fromisoformat(old["locked"]))
        entry = {**locked, "since": since.isoformat(), "told": bool(old.get("told"))}
        after[vid] = entry
        if entry["told"] or now - since < limit:
            continue
        if reported and reported < since + limit:
            continue                              # seitdem schweigt der Wagen: ob die Tür noch offen ist, weiß niemand
        odo = ha.get_state(v["odometer_entity"]) if v.get("odometer_entity") else None
        if odo and str(odo.get("state")).lower() not in _GONE and _at(odo) > since + MOVED:
            continue                              # er ist seitdem gefahren, die Meldung ist alt
        entry["told"] = True
        names = sorted(opened)
        said = f"{', '.join(names[:-1])} und {names[-1]}" if len(names) > 1 else names[0]
        minutes = int((now - since).total_seconds() // 60)
        text = f"{label}: {said} {'sind' if len(names) > 1 or _ALL.search(said) else 'ist'} seit {minutes if minutes < 120 else minutes // 60} {'Minuten' if minutes < 120 else 'Stunden'} offen."
        sent.append(text)
    if after != before:
        with get_connection() as conn:
            write_state(conn, KEY, after)
    if sent:
        from app.services.notification_service import NotificationService
        for text in sent:
            NotificationService().create_manual_notification(text, entity_id="vehicle_doors", title="🚗 Auto offen")
    return sent
