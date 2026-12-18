"""Wächter anlegen, prüfen und auslösen.

Arten:
* ``fuel_below``     – {fuel, max}: Spritpreis der Sorte ≤ max
* ``appliance_done`` – {appliance_id, name}: Haushaltsgerät meldet „fertig“
* ``entity``         – {entity_id, name, op: is|lt|gt, value}: HA-Zustand

Ausgelöst wird einmal; daraus wird eine normale Erinnerung (Display + Handy).
"""
from __future__ import annotations

import json
import re
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

MAX_ACTIVE = 20

_STATE_WORDS = {
    "an": {"on"}, "ein": {"on"}, "eingeschaltet": {"on"},
    "aus": {"off"}, "ausgeschaltet": {"off"},
    "offen": {"open", "on", "unlocked", "opening"}, "auf": {"open", "on", "unlocked"},
    "zu": {"closed", "off", "locked"}, "geschlossen": {"closed", "off", "locked"},
    "abgeschlossen": {"locked"}, "verriegelt": {"locked"}, "aufgeschlossen": {"unlocked"},
    "zuhause": {"home"}, "daheim": {"home"}, "da": {"home", "on"}, "weg": {"not_home", "away"},
    "unterwegs": {"not_home", "away"},
}
_ENTITY_DOMAINS = ("sensor", "binary_sensor", "switch", "lock", "cover", "climate", "input_boolean",
                   "device_tracker", "person", "light", "fan", "media_player", "vacuum", "lawn_mower")


def _norm(s: Any) -> str:
    return re.sub(r"[^a-z0-9äöüß]+", " ", str(s or "").lower()).strip()


@contextmanager
def _conn():
    from app.database.db import get_connection
    with get_connection() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS watches (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,
        params TEXT NOT NULL,
        text TEXT NOT NULL,
        person_name TEXT,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        fired_at TEXT,
        cancelled INTEGER NOT NULL DEFAULT 0)""")
        yield conn


def _euro(v: float) -> str:
    return f"{v:.3f}".replace(".", ",") if round(v, 2) != v else f"{v:.2f}".replace(".", ",")


def describe(kind: str, p: dict[str, Any]) -> str:
    if kind == "fuel_below":
        return f"{p.get('fuel_label') or p.get('fuel')} kostet höchstens {_euro(float(p['max']))} Euro"
    if kind == "appliance_done":
        return f"{p.get('name')} ist fertig"
    if kind == "entity":
        op = {"is": "ist", "lt": "unter", "gt": "über"}.get(p.get("op"), "ist")
        return f"{p.get('name')} {op} {p.get('value_label') or p.get('value')}"
    return kind


def create(kind: str, params: dict[str, Any], text: str, person: str | None, days: float = 7) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    days = max(0.1, min(float(days or 7), 30))
    with _conn() as conn:
        active = conn.execute("SELECT COUNT(*) FROM watches WHERE fired_at IS NULL AND cancelled=0 AND expires_at > ?",
                              (now.isoformat(),)).fetchone()[0]
        if active >= MAX_ACTIVE:
            raise ValueError(f"Es laufen schon {MAX_ACTIVE} Wächter — bitte erst einen löschen.")
        cur = conn.execute(
            "INSERT INTO watches(kind, params, text, person_name, created_at, expires_at) VALUES (?,?,?,?,?,?)",
            (kind, json.dumps(params, ensure_ascii=False), text, person, now.isoformat(),
             (now + timedelta(days=days)).isoformat()))
        wid = cur.lastrowid
    return {"id": wid, "expires": now + timedelta(days=days)}


def active() -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM watches WHERE fired_at IS NULL AND cancelled=0 AND expires_at > ? ORDER BY id",
                            (now,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["params"] = json.loads(d["params"] or "{}")
        out.append(d)
    return out


def cancel(match: str) -> list[str]:
    """Wächter löschen, deren Text oder Bedingung zu ``match`` passt ('alle' = alle)."""
    m = _norm(match)
    gone = []
    with _conn() as conn:
        for w in active():
            label = f"{w['text']} {describe(w['kind'], w['params'])}"
            if m in ("alle", "alles") or (m and m in _norm(label)):
                conn.execute("UPDATE watches SET cancelled=1 WHERE id=?", (w["id"],))
                gone.append(w["text"])
    return gone


def _fire(w: dict[str, Any], reason: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    text = f"{w['text']} — {reason}" if reason else w["text"]
    with _conn() as conn:
        updated = conn.execute("UPDATE watches SET fired_at=? WHERE id=? AND fired_at IS NULL", (now, w["id"])).rowcount
        if not updated:
            return
        conn.execute(
            "INSERT INTO reminders(text, fire_at, person_name, notified, dismissed, created_at) VALUES (?,?,?,0,0,?)",
            (text[:240], now, w.get("person_name"), now))
    from app.audit.service import AuditService
    AuditService().log_info(source="watches", message=f"Wächter ausgelöst: {text[:160]}")


# ── Prüfungen ─────────────────────────────────────────────────────────

def fuel_prices(config: dict[str, Any]) -> list[dict[str, Any]]:
    """[{label, key, price}] aus den Kraftstoff-Karten."""
    from app.modules.fuel.service import FuelService
    data = FuelService().get_display_data(config) or {}
    out = []
    for card in data.get("cards") or []:
        primary = card.get("primary") or {}
        try:
            price = float(primary.get("price"))
        except (TypeError, ValueError):
            continue
        label = str(card.get("label") or primary.get("fuel_type") or "")
        out.append({"label": label, "key": _norm(f"{label} {primary.get('fuel_type') or ''}"), "price": price,
                    "station": str(primary.get("station") or primary.get("name") or ""),
                    "entity_id": primary.get("entity_id")})
    return out


def match_fuel(wanted: str, prices: list[dict[str, Any]]) -> dict[str, Any] | None:
    w = _norm(wanted)
    w = {"super": "e5", "benzin": "e5", "super e10": "e10", "super e5": "e5"}.get(w, w)
    for p in prices:
        if w and w in p["key"]:
            return p
    return prices[0] if len(prices) == 1 and w in ("sprit", "kraftstoff", "") else None


def _entity_hit(state: dict[str, Any] | None, p: dict[str, Any]) -> str | None:
    if not state:
        return None
    raw = str(state.get("state") or "")
    if raw in ("unavailable", "unknown", ""):
        return None
    op = p.get("op")
    if op in ("lt", "gt"):
        try:
            v, limit = float(raw), float(p["value"])
        except (TypeError, ValueError):
            return None
        if (op == "lt" and v < limit) or (op == "gt" and v > limit):
            unit = (state.get("attributes") or {}).get("unit_of_measurement") or ""
            return f"{p.get('name')} steht jetzt bei {raw.replace('.', ',')} {unit}".strip()
        return None
    wanted = set(p.get("states") or [])
    if raw.lower() in wanted or _norm(raw) in wanted:
        return f"{p.get('name')} ist jetzt {p.get('value_label') or raw}"
    return None


def check_all(config: dict[str, Any] | None = None, ha: Any = None) -> int:
    ws = [w for w in active() if w["kind"] in ("fuel_below", "entity")]
    if not ws:
        return 0
    if config is None:
        from app.services.integration_config_service import IntegrationConfigService
        config = IntegrationConfigService().get_config()
    fired = 0
    prices = None
    for w in ws:
        p = w["params"]
        try:
            if w["kind"] == "fuel_below":
                if prices is None:
                    prices = fuel_prices(config)
                hit = match_fuel(p.get("fuel", ""), prices)
                if hit and hit["price"] <= float(p["max"]) + 1e-9:
                    where = f" bei {hit['station']}" if hit.get("station") else ""
                    _fire(w, f"{hit['label']} kostet jetzt {_euro(hit['price'])} Euro{where}")
                    fired += 1
            else:
                if ha is None:
                    from app.search.providers.homeassistant import HomeAssistantProvider
                    ha = HomeAssistantProvider()
                reason = _entity_hit(ha.get_state(p["entity_id"]), p)
                if reason:
                    _fire(w, reason)
                    fired += 1
        except Exception:  # noqa: BLE001 — ein kaputter Wächter darf die anderen nicht stoppen
            continue
    return fired


def appliance_finished(appliance_id: str, name: str) -> int:
    """Vom Haushaltsgeräte-Modul aufgerufen, wenn ein Gerät fertig ist."""
    n = 0
    for w in active():
        if w["kind"] == "appliance_done" and w["params"].get("appliance_id") == appliance_id:
            _fire(w, f"{name} ist fertig")
            n += 1
    return n


# ── HA-Geräte nach Namen finden ───────────────────────────────────────

def find_entity(name: str, ha: Any = None) -> list[dict[str, Any]]:
    if ha is None:
        from app.search.providers.homeassistant import HomeAssistantProvider
        ha = HomeAssistantProvider()
    states = ha._get("/states") or []
    w = _norm(name)
    exact, part = [], []
    for s in states:
        eid = str(s.get("entity_id") or "")
        if eid.split(".", 1)[0] not in _ENTITY_DOMAINS:
            continue
        fn = _norm((s.get("attributes") or {}).get("friendly_name") or eid)
        item = {"entity_id": eid, "name": (s.get("attributes") or {}).get("friendly_name") or eid, "state": s}
        if fn == w:
            exact.append(item)
        elif w and (w in fn or all(t in fn for t in w.split())):
            part.append(item)
    return exact or part


def state_words(value: str) -> tuple[set[str], str]:
    v = _norm(value)
    return (_STATE_WORDS.get(v) or {v}), value.strip()


def situation_line(config: dict[str, Any]) -> str | None:
    try:
        ws = active()
    except Exception:  # noqa: BLE001
        return None
    if not ws:
        return None
    parts = []
    for w in ws[:8]:
        who = f" für {w['person_name']}" if w.get("person_name") else ""
        until = datetime.fromisoformat(w["expires_at"]).astimezone()
        parts.append(f"wenn {describe(w['kind'], w['params'])} → „{w['text']}“{who} (bis {until:%d.%m.})")
    return "Aktive Wächter (Erinnerung bei Bedingung): " + "; ".join(parts) + "."
