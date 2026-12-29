"""Zustimmung, Stand und Verlauf der Anwesenheit.

* Ohne Zustimmung der Person wird nichts gemerkt, auch nicht, wann ihr Handy da war. Zustimmen kann nur die Person selbst:
  in der App (Geräteschlüssel oder Konto), nie am Display. Abschalten geht überall und löscht den Verlauf.
* „Zu Hause“ gilt sofort, „weg“ erst nach ``AWAY_AFTER``: Handys verlieren das WLAN auch mal für ein paar Minuten.
* Ist das Heimnetz selbst gestört (Router antwortet nicht), ändert sich nichts. Sonst wären plötzlich alle weg."""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from . import network

FEATURE = "presence"
KEY = "presence"
AWAY_AFTER = timedelta(minutes=10)
KEEP_DAYS = 14
CONTACT_EVERY_S = 60
_TABLET = re.compile(r"\b(?:tablet|tab|pad|mediapad|ipad)\b|\bSM-[TX]\d", re.IGNORECASE)

_lock = threading.RLock()
_recent: dict[int, tuple[str, float]] = {}      # letzter Kontakt je Handy, nur im Arbeitsspeicher
_missing: dict[str, datetime] = {}              # Person → seit wann ihr Handy fehlt


def available() -> bool:
    from app.services import premium
    return premium.has(FEATURE)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _load() -> dict[str, Any]:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        d = read_state(conn, KEY, {}) or {}
    for k in ("consent", "devices", "people"):
        if not isinstance(d.get(k), dict):
            d[k] = {}
    return d


def _save(d: dict[str, Any]) -> None:
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, KEY, d)


def _table(conn: Any) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS presence_log (id INTEGER PRIMARY KEY AUTOINCREMENT, person TEXT NOT NULL, home INTEGER NOT NULL, at TEXT NOT NULL)")


def _audit(text: str) -> None:
    from app.audit.service import AuditService
    AuditService().log_info(source="presence", message=text)


# ── Zustimmung ──────────────────────────────────────────────────────────

def consented(person: str | None) -> bool:
    return bool(person) and person.lower() in _load()["consent"]


def set_consent(person: str, on: bool) -> None:
    key = person.lower()
    with _lock:
        d = _load()
        if on == (key in d["consent"]):
            return
        if on:
            d["consent"][key] = {"name": person, "since": _now().isoformat()}
        else:
            from app.database.db import get_connection
            d["consent"].pop(key, None)
            d["people"].pop(key, None)
            _missing.pop(key, None)
            for i in [str(x["id"]) for x in _phones() if str(x.get("person") or "").lower() == key]:
                d["devices"].pop(i, None)
            with get_connection() as conn:
                _table(conn)
                conn.execute("DELETE FROM presence_log WHERE person=?", (key,))
        _save(d)
    _audit(f"Anwesenheit für {person} {'eingeschaltet' if on else 'ausgeschaltet, Verlauf gelöscht'}")
    if on:
        for x in _phones():
            seen = _recent.get(int(x["id"]))
            if seen and str(x.get("person") or "").lower() == key and time.monotonic() - seen[1] < 300:
                contact(x, seen[0], force=True)


# ── Handys ──────────────────────────────────────────────────────────────

def _phones() -> list[dict[str, Any]]:
    from app.services import app_keys
    return [x for x in app_keys.list_devices() if not x.get("revoked_at")]


def counts(phone: dict[str, Any], d: dict[str, Any] | None = None) -> bool:
    """Zählt dieses Gerät? Ein Tablet liegt meist zu Hause und zählt deshalb nur auf Wunsch."""
    use = ((d or _load())["devices"].get(str(phone["id"])) or {}).get("use")
    return bool(use) if use is not None else not _TABLET.search(str(phone.get("label") or ""))


def set_counts(device_id: int, on: bool) -> None:
    with _lock:
        d = _load()
        d["devices"].setdefault(str(device_id), {})["use"] = bool(on)
        _save(d)


def contact(phone: dict[str, Any], address: str, *, force: bool = False) -> None:
    """Das Handy hat sich gerade mit seinem Schlüssel gemeldet: Adresse merken, die Person ist zu Hause."""
    pid, person = int(phone["id"]), str(phone.get("person") or "")
    before = _recent.get(pid)
    if not person or not force and before and before[0] == address and time.monotonic() - before[1] < CONTACT_EVERY_S:
        return
    _recent[pid] = (address, time.monotonic())
    if not available() or not consented(person):
        return
    mac = network.table().get(address)
    if not mac or address == network.gateway():
        return                      # über Tunnel oder VPN: das sagt nichts über zu Hause
    with _lock:
        d = _load()
        dev = d["devices"].setdefault(str(pid), {})
        if (dev.get("ip"), dev.get("mac")) != (address, mac):
            dev.update(ip=address, mac=mac)
            _save(d)
        if counts(phone, d):
            _set(d, person, True, _now())


# ── Stand ───────────────────────────────────────────────────────────────

def _set(d: dict[str, Any], person: str, home: bool, at: datetime) -> None:
    key = person.lower()
    if home:
        _missing.pop(key, None)
    was = d["people"].get(key)
    if was and was.get("home") == home:
        return
    d["people"][key] = {"home": home, "since": at.isoformat()}
    _save(d)
    from app.database.db import get_connection
    with get_connection() as conn:
        _table(conn)
        conn.execute("INSERT INTO presence_log(person, home, at) VALUES (?,?,?)", (key, int(home), at.isoformat()))
        conn.execute("DELETE FROM presence_log WHERE at < ?", ((_now() - timedelta(days=KEEP_DAYS)).isoformat(),))


def tick(now: datetime | None = None, ask: Any = None) -> None:
    if not available():
        return
    d = _load()
    mine: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for x in _phones():
        key = str(x.get("person") or "").lower()
        dev = d["devices"].get(str(x["id"])) or {}
        if key in d["consent"] and dev.get("ip") and counts(x, d):
            mine.setdefault(key, []).append((str(x["id"]), dev))
    if not mine:
        return
    router = network.gateway()
    there = (ask or network.ask)([dev["ip"] for devs in mine.values() for _i, dev in devs] + ([router] if router else []))
    if router not in there if router else not there:
        _missing.clear()
        return
    now = now or _now()
    by_mac = {mac: ip for ip, mac in there.items()}
    with _lock:
        d = _load()                 # während des Wartens kann sich etwas geändert haben
        for key, devs in mine.items():
            if key not in d["consent"]:
                continue
            seen = False
            for i, dev in devs:
                at = by_mac.get(dev.get("mac"))
                if at:
                    seen = True
                    if at != dev["ip"]:     # neue Adresse vom Router
                        d["devices"].setdefault(i, {}).update(ip=at, mac=dev["mac"])
                        _save(d)
            name = d["consent"][key]["name"]
            if seen:
                _set(d, name, True, now)
            else:
                gone = _missing.setdefault(key, now)
                if now - gone >= AWAY_AFTER:
                    _set(d, name, False, gone)


def people() -> dict[str, bool | None]:
    """{Name klein: zu Hause?} für alle, die zugestimmt haben. ``None``: das Handy war noch nie im Heimnetz zu sehen."""
    if not available():
        return {}
    d = _load()
    return {k: (d["people"].get(k) or {}).get("home") for k in d["consent"]}


def is_home(person: str | None) -> bool | None:
    return people().get(str(person or "").lower())


def current(person: str | None) -> tuple[bool, datetime] | None:
    """(zu Hause?, seit wann) aus dem Handy der Person."""
    key = str(person or "").lower()
    d = _load() if key and available() else {}
    now = d["people"].get(key) if d and key in d["consent"] else None
    return (bool(now["home"]), datetime.fromisoformat(now["since"])) if now else None


def since(person: str) -> datetime | None:
    c = _load()["consent"].get(person.lower())
    return datetime.fromisoformat(c["since"]) if c else None


def history(person: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
    """Verlauf in der Form von Home Assistant, mit dem Stand zu Beginn."""
    from app.database.db import get_connection
    a, b, key = start.astimezone(timezone.utc).isoformat(), end.astimezone(timezone.utc).isoformat(), person.lower()
    with get_connection() as conn:
        _table(conn)
        rows = conn.execute("SELECT home, at FROM presence_log WHERE person=? AND at<=? ORDER BY at DESC, id DESC LIMIT 1", (key, a)).fetchall()
        rows += conn.execute("SELECT home, at FROM presence_log WHERE person=? AND at>? AND at<? ORDER BY at, id", (key, a, b)).fetchall()
    return [{"state": "home" if r["home"] else "not_home", "last_changed": r["at"]} for r in rows]
