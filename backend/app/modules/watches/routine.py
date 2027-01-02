"""Abläufe: „Werktags um 7 Uhr, wenn es unter 3 Grad ist, die Klimaanlage im Auto einschalten“ (``kind = "routine"``).

``params``:
* ``trigger``: {type: time, rule, next} | {type: sun, up, shift, rule?} | {type: ring} | {type: cond}
* ``cond``: Liste aus {type: temp, op: lt|gt, value} | {type: rain|snow|dark, is: bool} | {type: home, event, who, name}. Alle müssen stimmen.
* ``action``: wie bei allen Aufträgen, dazu {type: car_charge, vehicle_id, pct}
* ``until``: letzter Tag (ISO) oder fehlt, ``paused``: bool, ``skip_until``: bis zu diesem Tag aussetzen

Die Bedingung wird erst geprüft, wenn es so weit ist. Lässt sie sich nicht feststellen, wird nicht geschaltet."""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

KIND = "routine"
LATE = timedelta(minutes=30)          # war Erika aus, wird Verpasstes nicht Stunden später nachgeholt
PATIENCE = timedelta(minutes=10)      # so lange auf einen fehlenden Messwert warten
WEATHER_S = 600
ROBOT_HOURS = (8, 20)                 # ohne feste Uhrzeit fährt kein Roboter nachts los
_weather: tuple[float, dict[str, Any] | None] = (0.0, None)
_RAIN = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}
_SNOW = {71, 73, 75, 77, 85, 86}


def num(v: float) -> str:
    return f"{'minus ' if v < 0 else ''}{abs(v):g}".replace(".", ",")


# ── In Worten ───────────────────────────────────────────────────────────────

def said_cond(c: dict[str, Any]) -> str:
    """Nebensatz ohne „wenn“."""
    kind, yes = c["type"], c.get("is", True)
    if kind == "temp":
        return f"es draußen {'kälter' if c['op'] == 'lt' else 'wärmer'} als {num(float(c['value']))} Grad ist"
    if kind == "home":
        from .presence_rule import describe as said
        return {"any_home": "jemand zu Hause ist"}.get(c["event"]) or (f"{c['name']} zu Hause ist" if c["event"] == "home" else said(c))
    if kind == "car":
        from app.services.equipment import car_grammar
        value = "voll ist" if c["value"] >= 99 else f"{'unter' if c['op'] == 'lt' else 'mindestens'} {num(float(c['value']))} Prozent hat"
        return car_grammar(f"der {c['label']} {value}", [c["label"]])
    if kind == "dark":
        return "es dunkel ist" if yes else "es hell ist"
    word = "regnet" if kind == "rain" else "schneit"
    return f"es {word}" if yes else f"es nicht {word}"


def _joined(conds: list[dict[str, Any]]) -> str:
    return " und ".join(said_cond(c) for c in conds)


def _clock(at: datetime) -> str:
    return f"um {at.hour} Uhr" if not at.minute else f"um {at.hour}:{at.minute:02} Uhr"


def _rule_de(rule: str) -> str:
    from app.services.repeating import spoken
    return "jedes Wochenende" if rule == "w1:5,6" else spoken(rule)


def said_when(p: dict[str, Any], today: date | None = None) -> str:
    """„an jedem Werktag um 7 Uhr“, „morgen um 7 Uhr“, „jedes Mal, wenn es klingelt“."""
    t = p["trigger"]
    often = _rule_de(t["rule"]) if t.get("rule") else ""
    if t["type"] == "time":
        at = datetime.fromisoformat(t["next"])
        clock = _clock(at)
        if not often and today:
            days = (at.date() - today).days
            often = {0: "heute", 1: "morgen", 2: "übermorgen"}.get(days, f"am {at.day}.{at.month}.")
        text = f"{often} {clock}".strip()
    elif t["type"] == "sun":
        shift, sun = int(t.get("shift") or 0), "Sonnenaufgang" if t["up"] else "Sonnenuntergang"
        text = f"{often or 'einmal'} {f'{abs(shift)} Minuten ' + ('vor ' if shift < 0 else 'nach ') if shift else 'bei '}{sun}"
    else:
        cond = " und ".join(x for x in ("es klingelt" if t["type"] == "ring" else "", _joined(p["cond"])) if x)
        text = f"{'jedes Mal' if p.get('always') else 'beim nächsten Mal'}, wenn {cond},"
    if p.get("until"):
        d = date.fromisoformat(p["until"])
        text = f"heute {text}" if d == today else f"bis zum {d.day}.{d.month}. {text}"
    return text


def describe(p: dict[str, Any]) -> str:
    """Für die App, dort steht „wenn“ davor."""
    t = p["trigger"]
    conds = list(p.get("cond") or [])
    if t["type"] == "time":
        at = datetime.fromisoformat(t["next"])
        head = f"es {at:%H:%M} Uhr ist (" + (_rule_de(t["rule"]) if t.get("rule") else f"am {at.day}.{at.month}.") + ")"
    elif t["type"] == "sun":
        head = f"die Sonne {'auf' if t['up'] else 'unter'}geht ({said_when({**p, 'until': None})})"
    elif t["type"] == "ring":
        head = "es klingelt"
    else:
        head = ""
    text = " und ".join(x for x in (head, _joined(conds)) if x)
    if p.get("until"):
        d = date.fromisoformat(p["until"])
        text += f", bis zum {d.day}.{d.month}."
    return text


# ── Messwerte ───────────────────────────────────────────────────────────────

def weather(fresh: bool = False) -> dict[str, Any] | None:
    global _weather
    if time.monotonic() - _weather[0] < (120 if fresh else WEATHER_S) and _weather[0]:
        return _weather[1]
    from app.search.providers.weather import WeatherProvider
    try:
        now = (WeatherProvider().get_display_data() or {}).get("current")
    except Exception:  # noqa: BLE001
        now = None
    _weather = (time.monotonic(), now)
    return now


def _state(c: dict[str, Any], fresh: bool) -> tuple[bool | None, str]:
    """(trifft zu, Messwert in Worten). ``None``: nicht feststellbar."""
    kind = c["type"]
    if kind == "dark":
        from app.services.homeassistant_service import HomeAssistantService
        sun = str((HomeAssistantService().get_state("sun.sun") or {}).get("state") or "")
        return (None, "") if sun not in ("above_horizon", "below_horizon") else ((sun == "below_horizon") is c.get("is", True), "")
    if kind == "home":
        from .presence_rule import met, someone_else_home
        now = met(c)
        if now and c.get("who") == "*" and c.get("event") == "away" and someone_else_home():
            now = False
        return now, ""
    if kind == "car":
        from app.services.homeassistant_service import HomeAssistantService
        try:
            level = float((HomeAssistantService().get_state(c["entity_id"]) or {})["state"])
        except (KeyError, TypeError, ValueError):
            return None, ""                 # Cloud weg: abwarten, nicht raten
        return (level < c["value"] if c["op"] == "lt" else level >= c["value"]), f"{round(level)} Prozent"
    data = weather(fresh)
    if not data:
        return None, ""
    if kind == "temp":
        try:
            t = round(float(data["temperature"] if data.get("exact") is None else data["exact"]), 1)
        except (KeyError, TypeError, ValueError):
            return None, ""
        return (t < c["value"] if c["op"] == "lt" else t > c["value"]), f"{num(t)} Grad"
    try:
        code, wet = int(data["weathercode"]), float(data.get("precipitation") or 0) > 0
    except (KeyError, TypeError, ValueError):
        return None, ""
    there = code in _SNOW if kind == "snow" else code in _RAIN or wet and code not in _SNOW
    return there is c.get("is", True), ""


def conditions(conds: list[dict[str, Any]], fresh: bool = True) -> tuple[bool | None, str, dict[str, Any] | None]:
    """(alles erfüllt, Messwerte, erste nicht erfüllte)."""
    values, unknown, failed = [], False, None
    for c in conds:
        ok, value = _state(c, fresh)
        if value:
            values.append(value)
        if ok is None:
            unknown = True
        elif not ok:
            failed = failed or c
    return (False if failed else None if unknown else True), ", ".join(values), failed


# ── Ablauf ──────────────────────────────────────────────────────────────────

def _next(p: dict[str, Any], last: datetime, now: datetime) -> datetime | None:
    from app.services.repeating import following
    rule = p["trigger"].get("rule")
    if not rule:
        return None
    at = following(rule, last, now)
    while p.get("skip_until") and at.date().isoformat() <= p["skip_until"]:
        at = following(rule, at, at)
    return None if p.get("until") and at.date().isoformat() > p["until"] else at


def _plus() -> bool:
    """Läuft die Lizenz ab, ruhen regelmäßige Abläufe, einmalige bleiben."""
    from app.services import premium
    return premium.has("routines")


def save(watch_id: int, params: dict[str, Any]) -> None:
    from .service import _conn
    with _conn() as conn:
        conn.execute("UPDATE watches SET params=? WHERE id=?", (json.dumps(params, ensure_ascii=False), int(watch_id)))


def pause(watch_id: int, on: bool, skip_until: date | None = None) -> bool:
    """Ruhen lassen oder fortsetzen. ``skip_until``: nur bis zu diesem Tag aussetzen."""
    from . import service as ws
    w = next((w for w in ws.active() if w["id"] == int(watch_id) and w["kind"] == KIND), None)
    if w is None:
        return False
    p = dict(w["params"])
    p.pop("skip_until", None)
    p["paused"] = bool(on)
    if skip_until:
        p.update(paused=False, skip_until=skip_until.isoformat())
    t = p["trigger"]
    if t["type"] == "time" and t.get("rule"):
        now = ws._local_now()
        at = datetime.fromisoformat(t["next"]).astimezone(now.tzinfo)
        if not on and not skip_until and t["rule"][:3] in ("d1", "w1:"):        # fortsetzen: auch der ausgesetzte Tag gilt wieder
            from app.services.repeating import first
            p["trigger"] = {**t, "next": first(t["rule"], at.hour, at.minute, now)[1].isoformat()}
        elif at <= now or skip_until and at.date() <= skip_until:          # Verpasstes nicht nachholen
            nxt = _next(p, at, now)
            if nxt is None:
                return ws.cancel_id(w["id"])
            p["trigger"] = {**t, "next": nxt.isoformat()}
    save(w["id"], p)
    return True


def _run(w: dict[str, Any], reason: str, value: str) -> int:
    from . import service as ws
    if w.get("repeat"):
        if not w["params"].get("until"):
            ws.extend(w["id"])
        w = {**w, "armed": 1}
        ws._note(w, None, rearm=True)
    done = ws._fire(w, reason)
    if done and w.get("repeat"):
        ws._note(w, f"zuletzt {ws._local_now():%d.%m. %H:%M}" + (f" bei {value}" if value else ""), rearm=True)
    return int(bool(done))


def _skipped(w: dict[str, Any], why: str, value: str) -> int:
    """Nicht geschaltet: Ein einmaliger Auftrag sagt es, ein regelmäßiger vermerkt es nur in der App."""
    from . import service as ws
    if w.get("repeat"):
        ws._note(w, f"{ws._local_now():%d.%m.} nicht nötig" + (f", {value}" if value else ""))
        return 0
    plain = {**w, "params": {k: v for k, v in w["params"].items() if k != "action"}}
    return int(bool(ws._fire(plain, why)))


def _due(w: dict[str, Any], at: datetime, now: datetime, clock: str) -> tuple[str, int]:
    """Zeitpunkt ist da → ("wait" | "done", ausgelöst)."""
    if now - at > LATE:
        return "done", _skipped(w, f"{_clock(at)} war ich nicht bereit, ich habe nichts geschaltet", "verpasst")
    conds = w["params"].get("cond") or []
    ok, value, failed = conditions(conds)
    if ok is None:
        if now - at < PATIENCE:
            return "wait", 0
        plain = {**w, "params": {k: v for k, v in w["params"].items() if k != "action"}, "armed": 1}
        from . import service as ws
        ws._note(w, None, rearm=True)
        fired = ws._fire(plain, "Ich konnte die Bedingung nicht prüfen und habe nichts geschaltet")
        if w.get("repeat"):
            ws._note(w, "Bedingung nicht prüfbar", rearm=True)
        return "done", int(bool(fired))
    if not ok:
        return "done", _skipped(w, f"nicht geschaltet, denn das galt {clock} nicht: {said_cond(failed or conds[0])}" + (f" ({value})" if value else ""), value)
    return "done", -1


def check(w: dict[str, Any], local: datetime) -> int:
    """Einmal pro Minute."""
    from . import service as ws
    p, st = w["params"], dict(w.get("state") or {})
    t, day = p["trigger"], local.date()
    if p.get("paused") or w.get("repeat") and not _plus():
        return 0
    if t["type"] == "time":
        at = datetime.fromisoformat(t["next"]).astimezone(local.tzinfo)
        if local < at:
            return 0
        what, fired = _due(w, at, local, _clock(at))
        if what == "wait":
            return 0
        nxt = _next(p, at, local)
        if nxt:                              # erst weiterstellen, dann schalten: nach einem Neustart nie doppelt
            p = {**p, "trigger": {**t, "next": nxt.isoformat()}}
            p.pop("skip_until", None)
            save(w["id"], p)
        if fired == -1:
            fired = _run({**w, "params": p}, f"es ist {at:%H:%M} Uhr", conditions(p.get("cond") or [], fresh=False)[1])
        if w.get("repeat") and not nxt:
            ws.cancel_id(w["id"])
        return fired
    if p.get("until") and day.isoformat() > p["until"]:
        ws.cancel_id(w["id"])
        return 0
    if p.get("skip_until") and day.isoformat() <= p["skip_until"]:
        return 0
    if t["type"] == "sun":
        return _sun(w, p, st, t, local)
    if t["type"] == "cond":
        return _edge(w, p, st, local)
    return 0                                 # Klingel: kommt über ``ring``


def _sun(w: dict[str, Any], p: dict[str, Any], st: dict[str, Any], t: dict[str, Any], local: datetime) -> int:
    from app.services.homeassistant_service import HomeAssistantService
    from app.services.repeating import _fits

    from . import service as ws
    if not st.get("at"):
        try:
            sun = (HomeAssistantService().get_state("sun.sun") or {}).get("attributes") or {}
            event = datetime.fromisoformat(str(sun["next_rising" if t["up"] else "next_setting"])).astimezone(local.tzinfo)
        except (KeyError, ValueError, TypeError):
            return 0
        if event.date().isoformat() == st.get("day") or t.get("rule") and not _fits(t["rule"], event.date()):
            return 0
        st = {**st, "at": (event + timedelta(minutes=int(t.get("shift") or 0))).isoformat(), "event": event.date().isoformat()}
        ws._note(w, None, state=st)
    at = datetime.fromisoformat(st["at"])
    if local < at:
        return 0
    what, fired = _due(w, at, local, "da")
    if what == "wait":
        return 0
    ws._note(w, None, state={"day": st["event"]})
    return _run(w, f"die Sonne geht {'auf' if t['up'] else 'unter'}", "") if fired == -1 else fired


def _edge(w: dict[str, Any], p: dict[str, Any], st: dict[str, Any], local: datetime) -> int:
    """Nur eine Bedingung, keine Uhrzeit: schalten, sobald sie eintritt, und erst wieder, wenn sie zwischendurch weg war."""
    from . import service as ws
    ok, value, _ = conditions(p.get("cond") or [], fresh=False)
    if ok is None:
        return 0
    if not ok:
        if st.get("met") is not False:
            ws._note(w, value and f"aktuell {value}", state={**st, "met": False})
        return 0
    if st.get("met"):
        return 0
    robot = (p.get("action") or {}).get("type") == "robot_clean"
    if robot and (not ROBOT_HOURS[0] <= local.hour < ROBOT_HOURS[1] or st.get("day") == local.date().isoformat()):
        return 0
    ws._note(w, None, state={"met": True, "day": local.date().isoformat()})
    said = _joined(p["cond"])
    return _run(w, f"es ist so weit ({said})", value)


def ring() -> int:
    """Es hat geklingelt (``cameras/watch.py``)."""
    from . import service as ws
    fired, today = 0, ws._local_now().date().isoformat()
    for w in ws.active():
        p = w["params"]
        if w["kind"] != KIND or p["trigger"]["type"] != "ring" or p.get("paused") or w.get("repeat") and not _plus() or p.get("until") and today > p["until"] or p.get("skip_until") and today <= p["skip_until"]:
            continue
        ok, value, _ = conditions(p.get("cond") or [], fresh=False)
        if ok:
            fired += _run(w, "es hat geklingelt", value)
    return fired


def charge(action: dict[str, Any]) -> str:
    """Regelmäßig laden: jedes Mal neu vormerken, den Rest (Kabel, Akkustand) macht ``car_charge``."""
    from app.services.integration_config_service import IntegrationConfigService

    from . import car_charge
    items = ((IntegrationConfigService().get_config().get("vehicles") or {}).get("items") or [])
    v = next((v for v in items if isinstance(v, dict) and v.get("id") == action.get("vehicle_id")), None)
    if v is None:
        return "Laden: nicht ausgeführt (Auto nicht mehr eingerichtet)"
    car_charge.plan(v, str(action.get("name") or v.get("label") or "Auto"), action.get("pct"), datetime.now(timezone.utc), None)
    return "Laden: erledigt"
