"""Wächter anlegen, prüfen und auslösen.

Arten:
* ``fuel_below``     – {fuel, max}: Spritpreis der Sorte ≤ max
* ``appliance_done`` – {appliance_id, name}: Haushaltsgerät meldet „fertig“
* ``entity``         – {entity_id, name, op: is|lt|gt, value}: HA-Zustand
* ``weather``        – {cond: frost|regen|schnee|sturm|hitze, limit?}: Vorhersage
                       für morgen, geprüft ab 16 Uhr, höchstens 1× pro Tag
* ``time``           – {at: ISO-Zeit}: zu einer Uhrzeit
* ``presence``       – jemand geht oder kommt heim, siehe ``presence_rule.py`` (Erika Plus)
* ``car_charge``     – Auto laden, sobald das Kabel steckt, siehe ``car_charge.py``
* ``robot_after``    – {entity_id, name, action}: Roboter losschicken, sobald ein anderer Lauf fertig ist, siehe ``robot_after.py``
* ``routine``        – Ablauf mit Uhrzeit, Bedingung und Wiederholung, siehe ``routine.py``
* ``habit``          – übernommene Gewohnheit beim Licht, siehe ``plus/habits.py`` (Erika Plus)
* ``device_online``  – {entity_id, name, action}: Gerät war offline; alle
                       ONLINE_CHECK_S prüfen, dann die Aktion ausführen und
                       kontrollieren, ob es wirklich startet (bis zu 3 Versuche).
                       Ohne ``action`` nur melden, siehe ``online.py``
* ``device_offline`` – {entity_id, name, minutes}: Gerät ist so lange nicht erreichbar

Optional ``params.action`` = {type: "button", entity_id, label}: beim Auslösen
drückt Erika diese Taste (nur Fahrzeug-Tasten aus der Konfiguration) — so
wird aus „beende das Laden, wenn der Akku 60 % hat“ ein Auftrag, den Erika
selbst abarbeitet.

In der App heißen Wächter „Aufträge“. Ausgelöst wird einmal — oder mit
``repeat`` jedes Mal, wenn die Bedingung neu eintritt (erst wieder scharf,
wenn sie zwischendurch nicht mehr zutrifft). Die Meldung geht als Erika-
Nachricht in den Chat (Push + Glocke) und als Erinnerung aufs Display.
"""
from __future__ import annotations

import json
import re
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from app.services import switch_log

MAX_ACTIVE = 20
ONLINE_CHECK_S = 180
ONLINE_TRIES = 3
START_VERIFY_S = 45
_OFFLINE = ("", "unavailable", "unknown")
MAX_DAYS = 30
MAX_DAYS_REPEAT = 365
WEATHER_FROM_HOUR = 16
_WEATHER_LABELS = {
    "frost": "Frost", "regen": "Regen", "schnee": "Schnee", "sturm": "Sturm", "hitze": "Hitze",
}
_SNOW_CODES = {71, 73, 75, 77, 85, 86}
_RAIN_CODES = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}
_EXTRA_COLUMNS = {
    "repeat": "INTEGER NOT NULL DEFAULT 0",
    "armed": "INTEGER NOT NULL DEFAULT 1",
    "fire_count": "INTEGER NOT NULL DEFAULT 0",
    "last_value": "TEXT",
    "checked_at": "TEXT",
    "state": "TEXT",
}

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
        # neue Spalten nachrüsten (PRAGMA ist billig; pro DB-Datei, auch in Tests)
        have = {r[1] for r in conn.execute("PRAGMA table_info(watches)").fetchall()}
        for col, decl in _EXTRA_COLUMNS.items():
            if col not in have:
                conn.execute(f"ALTER TABLE watches ADD COLUMN {col} {decl}")
        yield conn


def _euro(v: float) -> str:
    return f"{v:.3f}".replace(".", ",") if round(v, 2) != v else f"{v:.2f}".replace(".", ",")


def describe(kind: str, p: dict[str, Any]) -> str:
    if kind == "fuel_below":
        return f"{p.get('fuel_label') or p.get('fuel')} kostet höchstens {_euro(float(p['max']))} Euro"
    if kind == "presence":
        from .presence_rule import describe as said
        return said(p)
    if kind == "habit":
        from app.modules.plus.habits import describe as said
        return said(p)
    if kind == "car_charge":
        from .car_charge import describe as said
        return said(p)
    if kind == "robot_after":
        from .robot_after import describe as said
        return said(p)
    if kind == "routine":
        from .routine import describe as said
        return said(p)
    if kind == "appliance_done":
        return f"{p.get('name')} ist fertig"
    if kind == "device_online":
        return f"{p.get('name') or 'das Gerät'} wieder erreichbar ist"
    if kind == "device_offline":
        from .online import span
        return f"{p.get('name') or 'das Gerät'} länger als {span(int(p.get('minutes') or 5))} nicht erreichbar ist"
    if kind == "time":
        try:
            at = datetime.fromisoformat(p["at"]).astimezone(_local_now().tzinfo)
            return f"es {at:%H:%M} Uhr ist ({at:%d.%m.})"
        except (KeyError, TypeError, ValueError):
            return "die Uhrzeit erreicht ist"
    if kind == "entity":
        op = {"is": "ist", "lt": "unter", "gt": "über", "ge": "mindestens", "le": "höchstens"}.get(p.get("op"), "ist")
        return f"{p.get('name')} {op} {p.get('value_label') or p.get('value')}"
    if kind == "weather":
        cond = p.get("cond")
        lim = p.get("limit")
        if cond == "frost":
            return "für morgen Frost angesagt ist" + (f" (unter {_num_de(lim)} Grad)" if lim is not None else "")
        if cond == "hitze":
            return f"für morgen Hitze angesagt ist (ab {_num_de(lim if lim is not None else 30)} Grad)"
        if cond == "sturm":
            return f"für morgen Sturm angesagt ist (ab {_num_de(lim if lim is not None else 50)} km/h)"
        return f"für morgen {_WEATHER_LABELS.get(cond, cond)} angesagt ist"
    return kind


def _num_de(v: Any) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return str(int(f)) if f == int(f) else f"{f:.1f}".replace(".", ",")


def create(kind: str, params: dict[str, Any], text: str, person: str | None, days: float = 7,
           repeat: bool = False) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    days = max(0.1, min(float(days or (30 if repeat else 7)), MAX_DAYS_REPEAT if repeat else MAX_DAYS))
    with _conn() as conn:
        active = conn.execute("SELECT COUNT(*) FROM watches WHERE (fired_at IS NULL OR repeat=1) AND cancelled=0 "
                              "AND expires_at > ?", (now.isoformat(),)).fetchone()[0]
        if active >= MAX_ACTIVE:
            raise ValueError(f"Es laufen schon {MAX_ACTIVE} Wächter — bitte erst einen löschen.")
        cur = conn.execute(
            "INSERT INTO watches(kind, params, text, person_name, created_at, expires_at, repeat) VALUES (?,?,?,?,?,?,?)",
            (kind, json.dumps(params, ensure_ascii=False), text, person, now.isoformat(),
             (now + timedelta(days=days)).isoformat(), 1 if repeat else 0))
        wid = cur.lastrowid
    return {"id": wid, "expires": now + timedelta(days=days)}


def active() -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM watches WHERE (fired_at IS NULL OR repeat=1) AND cancelled=0 "
                            "AND expires_at > ? ORDER BY id", (now,)).fetchall()
    return [_row(r) for r in rows]


def recent_device_tasks(since: str) -> list[dict[str, Any]]:
    """Aufträge „wieder online“ / „offline“, die laufen oder seit ``since`` gemeldet haben."""
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        rows = [_row(r) for r in conn.execute(
            "SELECT * FROM watches WHERE kind IN ('device_online', 'device_offline') AND cancelled=0 "
            "AND ((fired_at IS NULL OR repeat=1) AND expires_at > ? OR fired_at >= ?)", (now, since)).fetchall()]
    return [{"kind": w["kind"], "entity_id": w["params"].get("entity_id")} for w in rows if not w["params"].get("action")]


def _row(r: Any) -> dict[str, Any]:
    d = dict(r)
    d["params"] = json.loads(d.get("params") or "{}")
    try:
        d["state"] = json.loads(d.get("state") or "{}")
    except (TypeError, ValueError):
        d["state"] = {}
    return d


def disarm(watch_id: int) -> None:
    """Erst wieder auslösen, wenn die Bedingung zwischendurch nicht mehr zutraf."""
    with _conn() as conn:
        conn.execute("UPDATE watches SET armed=0 WHERE id=?", (int(watch_id),))


def extend(watch_id: int) -> None:
    """Eine Regel, die benutzt wird, läuft nicht nach einem Jahr stillschweigend ab."""
    with _conn() as conn:
        conn.execute("UPDATE watches SET expires_at=? WHERE id=?",
                     ((datetime.now(timezone.utc) + timedelta(days=MAX_DAYS_REPEAT)).isoformat(), int(watch_id)))


def keep_until(watch_id: int, until: datetime) -> None:
    """Mindestens bis dahin laufen lassen."""
    with _conn() as conn:
        conn.execute("UPDATE watches SET expires_at=max(expires_at, ?) WHERE id=?", (until.isoformat(), int(watch_id)))


def list_for_app(days_done: int = 7) -> list[dict[str, Any]]:
    """Aufträge für die App: laufende zuerst, dann kürzlich erledigte/abgelaufene."""
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=days_done)).isoformat()
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM watches WHERE cancelled=0 AND ((fired_at IS NULL OR repeat=1) AND expires_at > ? "
            "OR fired_at >= ? OR (expires_at <= ? AND expires_at >= ?)) ORDER BY id DESC",
            (now.isoformat(), since, now.isoformat(), since)).fetchall()
    out = []
    for r in rows:
        w = _row(r)
        running = bool(w["expires_at"] > now.isoformat() and (not w["fired_at"] or w["repeat"]))      # die App liest nur true und false
        status = "active" if running else ("done" if w["fired_at"] else "expired")
        out.append({
            "id": w["id"], "text": w["text"], "condition": describe(w["kind"], w["params"]),
            "kind": w["kind"], "person_name": w.get("person_name"), "repeat": bool(w["repeat"]),
            "status": status, "created_at": w["created_at"], "expires_at": w["expires_at"],
            "fired_at": w["fired_at"], "fire_count": int(w.get("fire_count") or (1 if w["fired_at"] else 0)),
            "can_pause": running and w["kind"] == "routine" and bool(w["repeat"]), "paused": bool(w["params"].get("paused")), "no_end": running and w["kind"] == "routine" and bool(w["repeat"]) and not w["params"].get("until"),
            "last_value": w.get("last_value"), "checked_at": w.get("checked_at"),
        })
    out.sort(key=lambda i: (i["status"] != "active", -i["id"]))
    return out


def cancel_id(watch_id: int) -> bool:
    with _conn() as conn:
        return bool(conn.execute("UPDATE watches SET cancelled=1 WHERE id=? AND cancelled=0", (int(watch_id),)).rowcount)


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


def allowed_buttons(config: dict[str, Any] | None = None) -> set[str]:
    """Tasten, die ein Auftrag drücken darf: nur die Fahrzeug-Tasten aus der Konfiguration."""
    if config is None:
        from app.services.integration_config_service import IntegrationConfigService
        config = IntegrationConfigService().get_config()
    out: set[str] = set()
    for item in (config.get("vehicles") or {}).get("items") or []:
        for key in ("climate_button_entity", "stop_charging_button_entity", "start_charging_button_entity"):
            ent = str((item or {}).get(key) or "").strip()
            if ent.startswith("button."):
                out.add(ent)
    return out


def _robot_offline(entity: str) -> bool:
    from app.services.homeassistant_service import HomeAssistantService
    return str((HomeAssistantService().get_state(entity) or {}).get("state") or "").lower() in _OFFLINE


def defer_until_online(action: dict[str, Any], name: str, person: str | None, text: str) -> dict[str, Any]:
    """Gerät offline → Auftrag merken; check_all schickt ihn los, sobald es wieder da ist."""
    return create("device_online", {"entity_id": action["entity_id"], "name": name, "action": action},
                  text, person, days=1)


def run_robot_clean(action: dict[str, Any], *, defer_if_offline: bool = False,
                    person: str | None = None, sleep: Any = None) -> tuple[str, bool]:
    """Reinigung starten und nachsehen, ob der Roboter wirklich losfährt.
    → (Ergebnissatz, gestartet). HA nimmt Befehle auch an, wenn die Dreame-Cloud
    den Roboter gar nicht findet (20.12.) — darum die Kontrolle."""
    import time as _time
    sleep = sleep or _time.sleep
    label = str(action.get("label") or "Reinigung")
    entity = str(action.get("entity_id") or "")
    name = str(action.get("name") or label)
    if _robot_offline(entity):
        if defer_if_offline:
            defer_until_online(action, name, person, label)
            return f"{label}: {name} ist gerade nicht erreichbar, ich schicke ihn los, sobald er wieder da ist", False
        return f"{label}: {name} ist nicht erreichbar", False
    body = {k: action[k] for k in ("entity_id", "segments", "cleaning_mode_option", "cleaning_times",
                                    "suction_level", "water_volume") if k in action}
    from app.services.robot_service import RobotService
    svc = RobotService()
    res = svc.clean_segments(body) or {}
    if not res.get("ok"):
        return f"{label}: Start hat nicht geklappt", False
    waited = 0.0
    while waited < START_VERIFY_S:
        sleep(5)
        waited += 5
        try:
            if svc._robot_started(entity):
                return f"{label}: losgefahren", True
        except Exception:  # noqa: BLE001
            pass
    return f"{label}: Befehl angenommen, aber {name} ist nicht losgefahren", False


def _run_action(action: dict[str, Any]) -> str:
    """Führt die hinterlegte Aktion aus → kurzer Ergebnissatz für die Meldung."""
    label = str(action.get("label") or "Aktion")
    entity = str(action.get("entity_id") or "")
    if action.get("type") == "robot_clean":
        from app.services.integration_config_service import IntegrationConfigService
        vc = ((IntegrationConfigService().get_config().get("robots") or {}).get("vacuum_configs") or {}).get(entity) or {}
        known = {x.get("id") for x in vc.get("rooms") or []}
        segments = list(action.get("segments") or [])
        if not segments or any(s not in known for s in segments):
            return f"{label}: nicht ausgeführt (Roboter oder Raum nicht mehr eingerichtet)"
        body = {k: action[k] for k in ("entity_id", "segments", "cleaning_mode_option", "cleaning_times",
                                        "suction_level", "water_volume") if k in action}
        text, _started = run_robot_clean(action, defer_if_offline=True)
        return text
    if action.get("type") == "car_charge":
        from .routine import charge
        return charge(action)
    if action.get("type") == "radio":
        from importlib import import_module
        import_module("app.skills.029_later_and_regular").run_radio(str(action.get("command") or ""))
        return "ich habe das Radio ausgeschaltet"
    if action.get("type") == "blink":
        from app.modules.lights import blink
        obj = str(action.get("object") or "das Licht")
        return f"ich habe {obj} blinken lassen" if blink.run(list(action.get("entities") or []), int(action.get("times") or blink.TIMES)) else f"{obj} konnte ich nicht schalten"
    if action.get("type") == "light":
        # Lichtbefehl wie gesprochen („schalte das Licht im Arbeitszimmer aus“) — nur über
        # die normale Lichtsteuerung, also nur Lichter, die Erika ohnehin schalten darf
        from app.search.providers.homeassistant import HomeAssistantProvider
        res = HomeAssistantProvider().execute_light_command(str(action.get("command") or "")) or ""
        obj = str(action.get("object") or "das Licht")
        if res.startswith(("Licht ", "Lichter gesetzt", "Alle Lichter")):
            return f"ich habe {obj} {'ausgeschaltet' if action.get('act') == 'aus' else 'eingeschaltet'}"
        return f"{obj} konnte ich nicht schalten" + (f" ({res.rstrip('.')})" if res else "")
    if action.get("type") != "button" or entity not in allowed_buttons():
        return f"{label}: nicht ausgeführt (Taste nicht freigegeben)"
    from app.modules.lights.service import LightService
    ok = bool(LightService().press_button(entity).get("ok"))
    return f"{label}: erledigt" if ok else f"{label}: hat nicht geklappt, bitte selbst prüfen"


def _fire(w: dict[str, Any], reason: str) -> bool:
    now = datetime.now(timezone.utc).isoformat()
    text = f"{w['text']} — {reason}" if reason else w["text"]
    action = (w.get("params") or {}).get("action")
    light = isinstance(action, dict) and action.get("type") in ("light", "radio", "blink")
    calm = False
    # Aufträge lösen zu beliebiger Zeit aus: außerhalb des Ansage-Zeitfensters
    # zeigt das Display sie still an (kein Piepen, kein Vorlesen)
    try:
        from app.services.notification_service import NotificationService
        quiet = 0 if NotificationService._is_within_announce_window() else 1
    except Exception:  # noqa: BLE001
        quiet = 0
    with _conn() as conn:
        if w.get("repeat"):
            updated = conn.execute(
                "UPDATE watches SET fired_at=?, armed=0, fire_count=fire_count+1 WHERE id=? AND armed=1",
                (now, w["id"])).rowcount
        else:
            updated = conn.execute(
                "UPDATE watches SET fired_at=?, fire_count=fire_count+1 WHERE id=? AND fired_at IS NULL",
                (now, w["id"])).rowcount
        if not updated:
            return False
    if isinstance(action, dict):
        # Erst nach dem Markieren ausführen: so wird nie doppelt gedrückt
        try:
            with switch_log.because("watch", str(w["text"])):
                result = _run_action(action)
        except Exception as exc:  # noqa: BLE001
            result = f"{action.get('label') or 'Aktion'}: Fehler ({type(exc).__name__})"
        # Licht: „Carsten ist jetzt fertig – ich habe das Licht im Arbeitszimmer ausgeschaltet.“
        text = f"{reason} – {result}." if light and reason else f"{text}. {result}"
        # Eine feste Regel meldet sich nur, wenn etwas nicht geklappt hat
        calm = w.get("kind") == "presence" and result.startswith("ich habe") or w.get("kind") == "presence" and result.endswith("losgefahren")
        calm = calm or w.get("kind") == "routine" and bool(w.get("repeat")) and (result.startswith("ich habe") or result.endswith(("losgefahren", ": erledigt")))
        from app.audit.service import AuditService
        AuditService().log_info(source="watches", message=f"Auftrag {w['id']} Aktion: {result}",
                                details={"entity_id": action.get("entity_id")})
    if calm:
        return True
    with _conn() as conn:
        # Erinnerung fürs Display (bereits „gemeldet“ — den Push macht unten die Benachrichtigung)
        conn.execute(
            "INSERT INTO reminders(text, fire_at, person_name, notified, dismissed, created_at, quiet) VALUES (?,?,?,1,0,?,?)",
            (text[:240], now, w.get("person_name"), now, quiet))
    try:
        from app.services.notification_service import NotificationService
        who = f" für {w['person_name']}" if w.get("person_name") else ""
        NotificationService().create_manual_notification(
            text[:400], entity_id=f"watch:{w['id']}", title=f"📌 Auftrag{who}", quiet=True, channel="reminders",
            person=w.get("person_name"))
    except Exception as exc:  # noqa: BLE001 — die Erinnerung steht trotzdem
        from app.audit.service import AuditService
        AuditService().log_warn(source="watches", message=f"Auftrags-Meldung fehlgeschlagen: {type(exc).__name__}: {exc}")
    from app.audit.service import AuditService
    AuditService().log_info(source="watches", message=f"Wächter ausgelöst: {text[:160]}")
    return True


def _note(w: dict[str, Any], value: str | None, *, rearm: bool = False, state: dict[str, Any] | None = None) -> None:
    """Aktuellen Stand merken (für die App) und Wiederholungs-Aufträge neu scharf schalten."""
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "UPDATE watches SET checked_at=?, last_value=COALESCE(?, last_value)"
            + (", armed=1" if rearm else "") + (", state=?" if state is not None else "") + " WHERE id=?",
            (now, value, *( [json.dumps(state, ensure_ascii=False)] if state is not None else [] ), w["id"]))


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
    if op in ("lt", "gt", "le", "ge"):
        try:
            v, limit = float(raw), float(p["value"])
        except (TypeError, ValueError):
            return None
        if ((op == "lt" and v < limit) or (op == "gt" and v > limit)
                or (op == "le" and v <= limit) or (op == "ge" and v >= limit)):
            unit = (state.get("attributes") or {}).get("unit_of_measurement") or ""
            return f"{p.get('name')} steht jetzt bei {raw.replace('.', ',')} {unit}".strip()
        return None
    wanted = set(p.get("states") or [])
    if raw.lower() in wanted or _norm(raw) in wanted:
        return f"{p.get('name')} ist jetzt {p.get('value_label') or raw}"
    return None


def _entity_value(state: dict[str, Any] | None) -> str | None:
    if not state:
        return None
    raw = str(state.get("state") or "")
    if raw in ("unavailable", "unknown", ""):
        return None
    unit = (state.get("attributes") or {}).get("unit_of_measurement") or ""
    return f"{raw.replace('.', ',')} {unit}".strip()


def weather_hit(p: dict[str, Any], day: dict[str, Any] | None) -> str | None:
    """Trifft die Bedingung auf den Vorhersage-Tag zu? → Begründung."""
    if not day:
        return None
    cond, lim = p.get("cond"), p.get("limit")
    tmin, tmax = day.get("temp_min"), day.get("temp_max")
    code = int(day.get("weathercode") or 0)
    rain = float(day.get("precipitation") or 0)
    wind = day.get("windspeed_max")
    if cond == "frost" and tmin is not None and tmin < (float(lim) if lim is not None else 0.5):
        return f"morgen früh bis {_num_de(tmin)} Grad"
    if cond == "hitze" and tmax is not None and tmax >= (float(lim) if lim is not None else 30):
        return f"morgen bis {_num_de(tmax)} Grad"
    if cond == "sturm" and wind is not None and wind >= (float(lim) if lim is not None else 50):
        return f"morgen Wind bis {_num_de(wind)} km/h"
    if cond == "schnee" and code in _SNOW_CODES:
        return f"morgen {day.get('description') or 'Schnee'}"
    if cond == "regen" and (rain >= 1.0 or code in _RAIN_CODES) and code not in _SNOW_CODES:
        return f"morgen {day.get('description') or 'Regen'} ({_num_de(rain)} mm)"
    return None


def _weather_summary(day: dict[str, Any] | None) -> str | None:
    if not day:
        return None
    return (f"morgen {_num_de(day.get('temp_min'))} bis {_num_de(day.get('temp_max'))} Grad, "
            f"{day.get('description') or ''}").strip(" ,")


def _local_now() -> datetime:
    try:
        from app.brain.tools import local_tz
        return datetime.now(local_tz())
    except Exception:  # noqa: BLE001
        return datetime.now().astimezone()


def check_all(config: dict[str, Any] | None = None, ha: Any = None, weather: Any = None) -> int:
    from . import robot_restore, robot_wait
    robot_wait.tell_expired()
    try:
        robot_restore.check()
    except Exception:  # noqa: BLE001 — beim nächsten Durchlauf wieder
        pass
    ws = [w for w in active() if w["kind"] in ("fuel_below", "entity", "weather", "time", "device_online", "device_offline", "presence", "car_charge", "habit", "robot_after", "routine")]
    if not ws:
        return 0
    if config is None:
        from app.services.integration_config_service import IntegrationConfigService
        config = IntegrationConfigService().get_config()
    fired = 0
    queued: set[str] = set()
    prices = None
    tomorrow: dict[str, Any] | None | bool = False   # False = noch nicht geholt
    local = _local_now()
    for w in ws:
        p = w["params"]
        armed = bool(w.get("armed", 1))
        try:
            if w["kind"] == "presence":
                from .presence_rule import check
                fired += check(w, local)
            elif w["kind"] == "routine":
                from .routine import check as routine
                fired += routine(w, local)
            elif w["kind"] == "habit":
                from app.modules.plus.habits import check as habit
                fired += habit(w, local)
            elif w["kind"] == "car_charge":
                from .car_charge import check as charge
                fired += charge(w, config)
            elif w["kind"] == "robot_after":
                from .robot_after import check as after
                fired += after(w, queued)
            elif w["kind"] == "fuel_below":
                if prices is None:
                    prices = fuel_prices(config)
                hit = match_fuel(p.get("fuel", ""), prices)
                value = f"aktuell {_euro(hit['price'])} €" if hit else None
                met = bool(hit and hit["price"] <= float(p["max"]) + 1e-9)
                _note(w, value, rearm=not met and not armed)
                if met and armed:
                    where = f" bei {hit['station']}" if hit.get("station") else ""
                    fired += _fire(w, f"{hit['label']} kostet jetzt {_euro(hit['price'])} Euro{where}")
            elif w["kind"] == "device_online" and not p.get("action"):
                from .online import check as check_online
                fired += check_online(w)
            elif w["kind"] == "device_offline":
                from .online import check_gone
                fired += check_gone(w)
            elif w["kind"] == "device_online":
                st = w.get("state") or {}
                last = w.get("checked_at")
                if last and (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds() < ONLINE_CHECK_S - 5:
                    continue
                if _robot_offline(p["entity_id"]):
                    _note(w, "noch nicht erreichbar", state=st)
                    continue
                if robot_wait.sleeps(w, local):
                    _note(w, "wieder da, fährt ab 7 Uhr", state=st)
                    continue
                tries = int(st.get("tries") or 0) + 1
                with switch_log.because("watch", str(w["text"])):
                    text, started = run_robot_clean(p["action"]) if p["action"].get("type") == "robot_clean" else (_run_action(p["action"]), True)
                if started or tries >= ONLINE_TRIES:
                    plain = {**w, "params": {k: v for k, v in p.items() if k != "action"}}
                    fired += _fire(plain, f"{p.get('name')} ist wieder erreichbar. {text}"
                                   + ("" if started else f" (nach {tries} Versuchen)"))
                else:
                    _note(w, f"Versuch {tries}: {text}", state={**st, "tries": tries})
            elif w["kind"] == "time":
                at = datetime.fromisoformat(p["at"])
                if datetime.now(timezone.utc) >= at and armed:
                    fired += _fire(w, f"es ist {at.astimezone(local.tzinfo):%H:%M} Uhr")
            elif w["kind"] == "entity":
                if ha is None:
                    from app.search.providers.homeassistant import HomeAssistantProvider
                    ha = HomeAssistantProvider()
                st = ha.get_state(p["entity_id"])
                reason = _entity_hit(st, p)
                if p.get("busy_first") and not (w.get("state") or {}).get("busy"):
                    # „wenn Carsten fertig ist“: erst auslösen, nachdem er wirklich gearbeitet hat
                    if reason is None and _entity_value(st) is not None:
                        _note(w, f"aktuell {_entity_value(st)}", state={**(w.get("state") or {}), "busy": True})
                    continue
                _note(w, (f"aktuell {_entity_value(st)}" if _entity_value(st) else None),
                      rearm=reason is None and not armed and _entity_value(st) is not None)
                if reason and armed:
                    fired += _fire(w, reason)
            else:  # weather — ab 16 Uhr, je Auftrag höchstens einmal pro Tag
                today = local.date().isoformat()
                if local.hour < WEATHER_FROM_HOUR or (w.get("state") or {}).get("day") == today:
                    continue
                if tomorrow is False:
                    if weather is None:
                        from app.search.providers.weather import WeatherProvider
                        weather = WeatherProvider()
                    tomorrow = (weather.get_display_data() or {}).get("tomorrow")
                if not tomorrow:
                    continue
                reason = weather_hit(p, tomorrow)
                _note(w, _weather_summary(tomorrow), rearm=bool(w.get("repeat")), state={"day": today})
                if reason:
                    w = {**w, "armed": 1}
                    fired += _fire(w, reason)
        except Exception:  # noqa: BLE001 — ein kaputter Wächter darf die anderen nicht stoppen
            continue
    return fired


def appliance_finished(appliance_id: str, name: str) -> int:
    """Vom Haushaltsgeräte-Modul aufgerufen, wenn ein Gerät fertig ist."""
    n = 0
    for w in active():
        if w["kind"] == "appliance_done" and w["params"].get("appliance_id") == appliance_id:
            if w.get("repeat"):
                _note(w, None, rearm=True)
                w = {**w, "armed": 1}
            n += _fire(w, f"{name} ist fertig")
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
        rep_ = ", jedes Mal" if w.get("repeat") else ""
        parts.append(f"wenn {describe(w['kind'], w['params'])} → „{w['text']}“{who} (bis {until:%d.%m.}{rep_})")
    return "Aktive Wächter (Erinnerung bei Bedingung): " + "; ".join(parts) + "."
