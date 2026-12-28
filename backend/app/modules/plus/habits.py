"""Gewohnheiten: Erika merkt, welches Licht fast jeden Tag zur selben Zeit geschaltet wird, und bietet an, das zu übernehmen.

Home Assistant hebt den Verlauf nur gut zehn Tage auf und merkt sich die Helligkeit gar nicht. Deshalb führt Erika ein eigenes
Protokoll (sechs Wochen, nur Lichter und Lampen-Steckdosen, bleibt auf dem Gerät): ``habit_log`` mit jedem Schalten und
``habit_level`` mit dem Stand an jedem Abend alle halbe Stunde. So erkennt sie auch „abends ist der Flur aus oder auf 1 %“ und
„abends ist das Wohnzimmer gedimmt“. Was eine Automation schaltet, zählt nicht. Lieber keinen Vorschlag als einen
zufälligen: Ein Licht, das ständig geschaltet wird, trifft jede Uhrzeit irgendwann. Höchstens ein Vorschlag pro Woche, ein Nein
gilt für immer. Übernommenes steht als Auftrag in der App (``kind = "habit"``) und lässt sich dort löschen."""
from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import quote

_I = re.IGNORECASE
KEY = "plus_habits"
KEEP_DAYS, LOOK_DAYS, BACK_DAYS = 42, 28, 10
WINDOW_MIN, LATE_MIN = 30, 5
SHARE, MIN_HITS, MIN_DAYS = 0.7, 7, 10
MAX_PER_DAY = 10                     # Bewegungsmelder und Kinderzimmer: kein Rhythmus erkennbar
OFFER_EVERY_DAYS, OFFER_VALID_DAYS = 7, 7
QUESTION = "Soll ich das übernehmen?"
TAKE, REFUSE = "Übernimm das", "Nein, nicht übernehmen"
BUTTONS = [{"type": "say", "label": "Ja", "say": TAKE}, {"type": "say", "label": "Nein", "say": REFUSE}]
_WEEK, _END = (0, 1, 2, 3, 4), (5, 6)
_EVENING, _LAST = 17 * 60, 23 * 60 + 30
SAMPLE_MIN = 5
DARK, DIM = 5, 60                    # bis 5 % gilt als „so gut wie aus“, bis 60 % als gedimmt
ON_UNKNOWN = -1                      # an, Helligkeit nicht bekannt (aus dem Verlauf von Home Assistant)


def _conn():
    from app.database.db import get_connection
    conn = get_connection()
    return conn


def _table(conn: Any) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS habit_log (entity TEXT NOT NULL, name TEXT NOT NULL, state TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY (entity, state, at))")
    conn.execute("CREATE TABLE IF NOT EXISTS habit_level (entity TEXT NOT NULL, name TEXT NOT NULL, day TEXT NOT NULL, minute INTEGER NOT NULL, level INTEGER NOT NULL, "
                 "peak INTEGER NOT NULL, PRIMARY KEY (entity, day, minute))")


def _state() -> dict[str, Any]:
    from app.database.db import read_state
    with _conn() as conn:
        value = read_state(conn, KEY, {})
    return dict(value) if isinstance(value, dict) else {}


def _store(**changes: Any) -> None:
    from app.database.db import read_state, write_state
    with _conn() as conn:
        write_state(conn, KEY, {**(read_state(conn, KEY, {}) or {}), **changes})


def enabled(cfg: dict[str, Any]) -> bool:
    from app.services import premium
    return bool((cfg.get("plus") or {}).get("habits", True)) and premium.has("habits")


# ── Mitschreiben ──────────────────────────────────────────────────────

def _lamps(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    from app.modules.lights.service import LightService
    lights = LightService().list_lights(cfg)
    members = {str(m) for x in lights for m in x.get("members") or []}
    return [x for x in lights if x.get("entity_id") not in members and not re.search(r"printer|drucker", str(x.get("entity_id")), _I)]


def by_automation(e: dict[str, Any]) -> bool:
    return e.get("context_event_type") in ("automation_triggered", "script_started") or str(e.get("context_domain")) in ("automation", "script") \
        or str(e.get("context_entity_id") or "").split(".")[0] in ("automation", "script")


def collect(cfg: dict[str, Any], now: datetime) -> bool:
    """Einmal am Tag die vergangenen Tage nachtragen. Antwortet Home Assistant nicht, beim nächsten Mal."""
    yesterday = now.date() - timedelta(days=1)
    done = _state().get("logged")
    first = max(date.fromisoformat(done) + timedelta(days=1), now.date() - timedelta(days=BACK_DAYS)) if done else now.date() - timedelta(days=BACK_DAYS)
    if first > yesterday:
        return True
    lamps = {str(x["entity_id"]): str(x["name"]).strip() for x in _lamps(cfg)}
    if not lamps:
        return False
    from . import holiday
    from app.search.providers.homeassistant import HomeAssistantProvider
    start = datetime.combine(first, datetime.min.time(), now.tzinfo)
    end = datetime.combine(now.date(), datetime.min.time(), now.tzinfo)
    found = HomeAssistantProvider()._get(f"/logbook/{quote(start.isoformat())}?end_time={quote(end.isoformat())}&entity={quote(','.join(lamps))}")
    if not isinstance(found, list):
        return False
    rows = []
    for e in found:
        if e.get("entity_id") in lamps and e.get("state") in ("on", "off") and not by_automation(e):
            at = datetime.fromisoformat(str(e["when"]).replace("Z", "+00:00")).astimezone(now.tzinfo)
            if holiday.covers(at.date()):
                continue
            rows.append((e["entity_id"], lamps[e["entity_id"]], e["state"], at.replace(tzinfo=None).isoformat(timespec="seconds")))
    with _conn() as conn:
        _table(conn)
        conn.executemany("INSERT OR IGNORE INTO habit_log(entity, name, state, at) VALUES (?,?,?,?)", rows)
        conn.execute("DELETE FROM habit_log WHERE at < ?", ((now.date() - timedelta(days=KEEP_DAYS)).isoformat(),))
    _backfill(lamps, start, end)
    _store(logged=yesterday.isoformat(), since=_state().get("since") or first.isoformat())
    return True


def _backfill(lamps: dict[str, str], start: datetime, end: datetime) -> None:
    """Abende, an denen Erika noch nicht selbst mitgeschrieben hat: Der Verlauf kennt nur an und aus."""
    from . import holiday
    from app.search.providers.homeassistant import HomeAssistantProvider
    got = HomeAssistantProvider()._get(f"/history/period/{quote(start.isoformat())}?end_time={quote(end.isoformat())}&filter_entity_id={quote(','.join(lamps))}&minimal_response&no_attributes")
    rows = []
    for series in got if isinstance(got, list) else []:
        if not series or series[0].get("entity_id") not in lamps:
            continue
        entity = series[0]["entity_id"]
        changes = [(datetime.fromisoformat(str(s.get("last_changed") or s.get("last_updated")).replace("Z", "+00:00")).astimezone(start.tzinfo), s.get("state")) for s in series]
        day = start.date()
        while day < end.date():
            for minute in () if holiday.covers(day) else range(_EVENING, _LAST + 1, 30):
                at = datetime.combine(day, datetime.min.time(), start.tzinfo) + timedelta(minutes=minute)
                state = next((s for t, s in reversed(changes) if t <= at), None)
                if state in ("on", "off"):
                    level = ON_UNKNOWN if state == "on" else 0
                    rows.append((entity, lamps[entity], day.isoformat(), minute, level, level))
            day += timedelta(days=1)
    with _conn() as conn:
        _table(conn)
        conn.executemany("INSERT OR IGNORE INTO habit_level(entity, name, day, minute, level, peak) VALUES (?,?,?,?,?,?)", rows)


def _level(lamp: dict[str, Any]) -> int | None:
    if lamp.get("state") == "off":
        return 0
    if lamp.get("state") != "on":
        return None
    if not lamp.get("supports_brightness"):
        return 100
    return max(1, min(100, round(float(lamp.get("brightness_pct") or 0))))      # unter einem halben Prozent kommt als 0 an


def sample(cfg: dict[str, Any], now: datetime) -> None:
    """Der erste Stand der halben Stunde zählt, dazu das Hellste bis zur nächsten: So fällt auf, dass jemand heruntergedimmt hat."""
    minute = _minute(now) // 30 * 30
    rows = [(str(x["entity_id"]), str(x["name"]).strip(), now.date().isoformat(), minute, lv, lv) for x in _lamps(cfg) if (lv := _level(x)) is not None]
    with _conn() as conn:
        _table(conn)
        conn.executemany("INSERT INTO habit_level(entity, name, day, minute, level, peak) VALUES (?,?,?,?,?,?) "
                         "ON CONFLICT(entity, day, minute) DO UPDATE SET peak=max(peak, excluded.level)", rows)
        conn.execute("DELETE FROM habit_level WHERE day < ?", ((now.date() - timedelta(days=KEEP_DAYS)).isoformat(),))


# ── Erkennen ──────────────────────────────────────────────────────────

def _minute(at: datetime) -> int:
    return at.hour * 60 + at.minute


def _best(times: list[datetime], days: set[date]) -> tuple[int, list[int]]:
    """Das halbstündige Fenster, das an den meisten Tagen getroffen wird. Über Mitternacht hinweg sucht Erika nicht."""
    top: tuple[int, list[int]] = (0, [])
    mine = [t for t in times if t.date() in days]
    for begin in {_minute(t) for t in mine}:
        first: dict[date, int] = {}
        for t in mine:
            if begin <= _minute(t) <= begin + WINDOW_MIN:
                first[t.date()] = min(first.get(t.date(), 9999), _minute(t))
        if len(first) > top[0]:
            top = (len(first), sorted(first.values()))
    return top


def find(rows: list[tuple[str, str, str, str]], today: date) -> list[dict[str, Any]]:
    """``rows``: (entity, name, state, at in Ortszeit)."""
    events: dict[tuple[str, str], list[datetime]] = {}
    names, active = {}, set()
    for entity, name, state, at in rows:
        t = datetime.fromisoformat(at)
        if today - timedelta(days=LOOK_DAYS) <= t.date() < today:
            events.setdefault((entity, state), []).append(t)
            names[entity] = name
            active.add(t.date())
    out = []
    for (entity, state), times in events.items():
        if len(times) > MAX_PER_DAY * max(1, len(active)):
            continue
        for days in ((0, 1, 2, 3, 4, 5, 6), _WEEK, _END):
            seen = {d for d in active if d.weekday() in days}
            few = days == _END
            if len(seen) < (5 if few else MIN_DAYS):
                continue
            hits, minutes = _best(times, seen)
            share = hits / len(seen)
            chance = 1 - math.exp(-len([t for t in times if t.date() in seen]) / len(seen) * WINDOW_MIN / 960)
            rest = {d for d in seen if d.weekday() in _END}
            if len(days) == 7 and len(rest) >= 2 and _best(times, rest)[0] < len(rest) / 2:
                continue                                    # nur unter der Woche
            if hits < (5 if few else MIN_HITS) or share < SHARE or share < 2.5 * chance:
                continue
            at = min(1435, round(minutes[len(minutes) // 2] / 5) * 5)
            out.append({"key": f"{entity}:{state}", "entity": entity, "name": names[entity], "state": state, "at": f"{at // 60:02}:{at % 60:02}",
                        "days": list(days), "hits": hits, "of": len(seen)})
            break
    return sorted(out, key=lambda h: (-h["hits"] / h["of"], -h["hits"]))


def restless(rows: list[tuple[str, str, str, str]], today: date) -> set[str]:
    """Lampen am Bewegungsmelder und Ähnliches: so oft geschaltet, dass der Abendstand nichts aussagt."""
    seen: dict[str, list[str]] = {}
    for entity, _name, state, at in rows:
        if state == "on" and (today - timedelta(days=LOOK_DAYS)).isoformat() <= at[:10] < today.isoformat():
            seen.setdefault(entity, []).append(at[:10])
    return {e for e, days in seen.items() if len(days) > MAX_PER_DAY * len(set(days))}


def find_levels(rows: list[tuple[str, str, str, int, int, int]], today: date, skip: set[str] = frozenset()) -> list[dict[str, Any]]:
    """``rows``: (entity, name, day, minute, level, peak). Ab wann ist ein Licht abends so gut wie aus, und ab wann gedimmt?"""
    lamps: dict[str, dict[str, dict[int, tuple[int, int]]]] = {}
    names = {}
    for entity, name, day, minute, level, peak in rows:
        if entity not in skip and today - timedelta(days=LOOK_DAYS) <= date.fromisoformat(day) < today:
            lamps.setdefault(entity, {}).setdefault(day, {})[minute] = (level, peak)
            names[entity] = name
    out = []
    for entity, days in lamps.items():
        for low, search in (("off", _dark), ("dim", _dimmed)):
            for minute in range(_EVENING + 30, _LAST + 1, 30):
                if hit := search(days, minute):
                    level, hits, of = hit
                    out.append({"key": f"{entity}:{low}", "entity": entity, "name": names[entity], "state": low, "level": level, "at": f"{minute // 60:02}:{minute % 60:02}",
                                "days": [0, 1, 2, 3, 4, 5, 6], "hits": hits, "of": of})
                    break
    return sorted(out, key=lambda h: (-h["hits"] / h["of"], -h["hits"]))


def _brighter_before(day: dict[int, tuple[int, int]], minute: int, than: int) -> bool:
    return any(peak == ON_UNKNOWN or peak > than for m, (_l, peak) in day.items() if m < minute)


def _dark(days: dict[str, dict[int, tuple[int, int]]], minute: int) -> tuple[int, int, int] | None:
    known = [d for d in days.values() if minute in d]
    hits = [d for d in known if 0 <= d[minute][0] <= DARK]
    later = [d for d in known if minute + 30 in d]
    if len(known) < MIN_DAYS or len(hits) < max(MIN_HITS, 0.8 * len(known)) or sum(0 <= d[minute + 30][0] <= DARK for d in later) < 0.7 * len(later):
        return None
    if sum(_brighter_before(d, minute, DARK) for d in hits) < max(5, 0.4 * len(hits)):
        return None                                         # war abends ohnehin aus, da gibt es nichts zu übernehmen
    low = sorted(d[minute][0] for d in hits if d[minute][0])
    return (low[len(low) // 2] if len(low) * 2 > len(hits) else 0), len(hits), len(known)


def _dimmed(days: dict[str, dict[int, tuple[int, int]]], minute: int) -> tuple[int, int, int] | None:
    lit = [d for d in days.values() if minute in d and d[minute][0] > 0]
    if len(lit) < MIN_HITS:
        return None
    level = sorted(d[minute][0] for d in lit)[len(lit) // 2]
    hits = [d for d in lit if abs(d[minute][0] - level) <= 10]
    if level > DIM or len(hits) < max(MIN_HITS, SHARE * len(lit)) or sum(_brighter_before(d, minute, level + 20) for d in hits) < max(5, 0.4 * len(hits)):
        return None                                         # niemand dimmt von Hand herunter
    return (max(1, level) if level <= DARK else round(level / 5) * 5), len(hits), len(lit)


# ── Vorschlagen und übernehmen ────────────────────────────────────────

def _when(days: Any) -> str:
    return {_WEEK: "unter der Woche", _END: "am Wochenende"}.get(tuple(days), "jeden Tag")


def describe(p: dict[str, Any]) -> str:
    return f"es {_when(p.get('days') or ())} {p.get('at')} Uhr ist"


def task(h: dict[str, Any]) -> str:
    """„Flur ausschalten“, „Wohnzimmer auf 30 % dimmen“"""
    return f"{h['name']} auf {h['level']} % dimmen" if h.get("level") else f"{h['name']} {'ein' if h['state'] == 'on' else 'aus'}schalten"


def _doing(h: dict[str, Any]) -> str:
    does = f"dimme ich „{h['name']}“ {{}} auf {h['level']} %" if h.get("level") else f"schalte ich „{h['name']}“ {{}} {'ein' if h['state'] == 'on' else 'aus'}"
    return does.format(f"{_when(h['days'])} {'ab' if h['state'] == 'dim' else 'um'} {h['at']} Uhr") + (", sobald es an ist" if h["state"] == "dim" else ", falls es noch heller ist" if h.get("level") else "")


def sentence(h: dict[str, Any]) -> str:
    if "level" in h:
        low = f"abends ab etwa {h['at']} Uhr " + (f"meist auf rund {h['level']} % gedimmt" if h["state"] == "dim" else f"fast immer aus oder nur auf {h['level']} %" if h["level"] else "fast immer aus")
        return f"Mir ist etwas aufgefallen: „{h['name']}“ ist {low}. Ich könnte das von selbst machen. {QUESTION}"
    often = {"jeden Tag": "fast jeden Tag"}.get(_when(h["days"]), f"{_when(h['days'])} fast immer")
    return (f"Mir ist etwas aufgefallen: „{h['name']}“ wird {often} gegen {h['at']} Uhr {'ein' if h['state'] == 'on' else 'aus'}geschaltet. "
            f"{QUESTION}")


def _running() -> list[dict[str, Any]]:
    from app.modules.watches import service as ws
    return [w for w in ws.active() if w["kind"] == "habit"]


def open_offer(now: datetime) -> dict[str, Any] | None:
    offer = _state().get("offer")
    return offer if offer and (now.date() - date.fromisoformat(offer["day"])).days <= OFFER_VALID_DAYS else None


def suggest(now: datetime) -> dict[str, Any] | None:
    st = _state()
    if st.get("offered") and (now.date() - date.fromisoformat(st["offered"])).days < OFFER_EVERY_DAYS:
        return None
    with _conn() as conn:
        _table(conn)
        rows = [tuple(r) for r in conn.execute("SELECT entity, name, state, at FROM habit_log").fetchall()]
        levels = [tuple(r) for r in conn.execute("SELECT entity, name, day, minute, level, peak FROM habit_level").fetchall()]
    skip = {str(k) for k in st.get("declined") or []} | {f"{w['params'].get('entity')}:{w['params'].get('state')}" for w in _running()}
    today = now.date()
    return next((h for h in [*find_levels(levels, today, restless(rows, today)), *find(rows, today)] if h["key"] not in skip), None)


def tick(cfg: dict[str, Any], now: datetime, announce: Any = None) -> None:
    """Einmal pro Minute: nachts mitschreiben, am frühen Abend höchstens einmal nachfragen."""
    if not enabled(cfg):
        return
    st, today = _state(), now.date().isoformat()
    if now.hour >= 4 and st.get("logged") != (now.date() - timedelta(days=1)).isoformat() and st.get("tried") != f"{today} {now.hour}":
        _store(tried=f"{today} {now.hour}")
        collect(cfg, now)
    from . import holiday
    if holiday.running(now):
        return                                  # im Urlaub gibt es keine Gewohnheiten
    if _minute(now) >= _EVENING and st.get("sampled") != (spot := f"{today} {_minute(now) // SAMPLE_MIN}"):
        _store(sampled=spot)
        sample(cfg, now)
    if 17 <= now.hour < 20 and st.get("checked") != today:
        _store(checked=today)
        if h := suggest(now):
            _store(offer={**h, "day": today, "asked": now.isoformat()}, offered=today)
            if announce is None:
                from app.services.notification_service import NotificationService
                announce = lambda t: NotificationService().create_manual_notification(t, entity_id="habit", title="Erika ist etwas aufgefallen", actions=BUTTONS)  # noqa: E731
            announce(sentence(h))


def accept(now: datetime, person: str | None) -> str | None:
    h = open_offer(now)
    if not h:
        return None
    from app.modules.watches import service as ws
    try:
        ws.create("habit", {k: h[k] for k in ("entity", "name", "state", "at", "days", "level") if k in h}, task(h), person, days=365, repeat=True)
    except ValueError as exc:
        return str(exc)
    _store(offer=None, answered=now.date().isoformat())
    from . import discover
    discover.note("habits")
    return f"Gern. Ab jetzt {_doing(h)}. Du findest das in der App unter Aufträge."


def decline(now: datetime) -> str | None:
    h = open_offer(now)
    if not h:
        return None
    _store(offer=None, answered=now.date().isoformat(), declined=[*(_state().get("declined") or []), h["key"]][-100:])
    return "Alles klar, danach frage ich nicht mehr."


def _nobody_home() -> bool:
    from app.modules.presence import service as presence
    try:
        known = presence.people()
        return bool(known) and not any(v is not False for v in known.values())
    except Exception:  # noqa: BLE001
        return False


def check(w: dict[str, Any], local: datetime) -> int:
    """Vom Auftrags-Prüfer einmal pro Minute. Meldet sich nicht, wenn alles klappt."""
    from app.modules.lights.service import LightService
    from app.modules.watches import service as ws
    from app.services import premium, switch_log
    from . import holiday
    p, day = w["params"], local.date().isoformat()
    h, m = (int(x) for x in str(p["at"]).split(":"))
    dim, level = p["state"] == "dim", p.get("level") or 0
    if local.weekday() not in p["days"] or not 0 <= _minute(local) - (h * 60 + m) <= (1440 if dim else LATE_MIN) or (w.get("state") or {}).get("day") == day or not premium.has("habits"):
        return 0
    svc = LightService()
    now_is = svc.ha.get_state(p["entity"]) or {}
    if dim and str(now_is.get("state")) != "on":
        return 0                                # wartet, bis das Licht abends angeht
    ws._note(w, None, state={"day": day})       # erst merken, dann schalten: nie zweimal am Tag, danach gilt, was ihr einstellt
    ws.extend(w["id"])
    if level:
        bright = (now_is.get("attributes") or {}).get("brightness")
        if str(now_is.get("state")) != "on" or bright is not None and float(bright) / 2.55 <= level + 3:
            return 0
        order = {"service": "turn_on", "brightness_pct": level}
    elif str(now_is.get("state")) == p["state"] or p["state"] == "on" and (_nobody_home() or holiday.running(local)):
        return 0
    else:
        order = {"service": "turn_on" if p["state"] == "on" else "turn_off"}
    with switch_log.because("habit", w["text"]):
        ok = svc.control_light({"entity_id": p["entity"], **order}).get("success")
    from app.audit.service import AuditService
    (AuditService().log_info if ok else AuditService().log_warn)(source="habits", message=f"Gewohnheit: {w['text']}{'' if ok else ' hat nicht geklappt'}")
    return int(bool(ok))


# ── Gespräch ──────────────────────────────────────────────────────────

_TAKE = re.compile(r"^\W*(?:erika\W+)?(?:ja\W+)?(?:bitte\s+)?(?:übernimm|übernehme?)\s+(?:das|es|die\s+gewohnheit)(?:\s+(?:bitte|gerne?|ab\s+jetzt|für\s+mich|für\s+uns))*\W*$", _I)
_REFUSE = re.compile(r"^\W*(?:erika\W+)?(?:nein\W+)?(?:bitte\s+)?(?:übernimm\s+(?:das|es)\s+(?:bitte\s+)?nicht|(?:das\s+)?nicht\s+übernehmen)\W*$", _I)
_LEAVE = re.compile(r"^\W*(?:erika\W+)?(?:nein\W+)?(?:lass|vergiss)\s+(?:das|es)(?:\s+(?:bitte|lieber|sein|mal))*\W*$", _I)
_LIST = re.compile(r"\b(?:welche|kennst|hast|was\s+(?:für|sind))\b.*\bgewohnheit\w*\b|\bwas\s+(?:ist\s+dir|hast\s+du)\s+(?:so\s+)?(?:bei\s+uns\s+)?(?:aufgefallen|bemerkt)\b", _I)
_DROP = re.compile(r"\b(?:vergiss|lösch\w*|streich\w*|beende)\s+(?:die\s+)?gewohnheit\w*\s*(?P<x>[\wäöüß -]*?)\W*$", _I)
_YES = re.compile(r"^\W*(?:ja|jo|gerne?|klar|okay|ok|mach\s+das)(?:\W+(?:bitte|gerne?|mach\w*|das))*\W*$", _I)
_NO = re.compile(r"^\W*(?:nein|nee|nö)(?:\W+(?:danke|bitte|lass|das))*\W*$", _I)


def handle(text: str, person: str | None, last: str = "") -> str | None:
    from app.services import premium
    from app.services.situation_service import now_local
    t, now = " ".join((text or "").split()), now_local()
    if len(t) > 100:
        return None
    asks, drop = _LIST.search(t), _DROP.search(t)
    if (asks or drop) and not premium.has("habits"):
        return premium.refusal("habits")
    if not premium.has("habits"):
        return None
    if drop:
        want = drop["x"].strip().lower()
        hits = [w for w in _running() if not want or want in w["text"].lower()]
        if len(hits) != 1:
            return "Übernommen habe ich dazu nichts." if not hits else f"Welche meinst du: {' oder '.join(w['text'] for w in hits)}?"
        from app.modules.watches import service as ws
        ws.cancel_id(hits[0]["id"])
        _store(declined=[*(_state().get("declined") or []), f"{hits[0]['params']['entity']}:{hits[0]['params']['state']}"][-100:])
        return f"Erledigt, „{hits[0]['text']}“ mache ich nicht mehr von selbst."
    if asks:
        mine = [f"{task(w['params'])}, {_when(w['params']['days'])} {'ab' if w['params']['state'] == 'dim' else 'um'} {w['params']['at']} Uhr" for w in _running()]
        said = f"Das mache ich schon von selbst: {'; '.join(mine)}." if mine else ""
        if h := open_offer(now):
            return f"{said} {sentence(h)}".strip()
        from app.services import equipment
        if not (equipment.config().get("plus") or {}).get("habits", True):
            return said or "Das Beobachten von Gewohnheiten ist ausgeschaltet."
        since = _state().get("since")
        n = (now.date() - date.fromisoformat(since)).days if since else 0
        return said or (f"Noch nichts Verlässliches. Ich achte seit {n} Tagen darauf, welche Lichter ihr regelmäßig schaltet, und melde mich, wenn mir etwas auffällt." if n > 1
                        else "Noch nichts, ich fange gerade erst an, darauf zu achten.")
    offer = open_offer(now)
    # Die Frage kommt als Meldung, steht also nicht im Gespräch: „Ja“ zählt, solange danach nichts anderes gesagt wurde
    just_asked = last.rstrip().endswith(QUESTION) or bool(offer and not last and now - datetime.fromisoformat(offer["asked"]) < timedelta(minutes=10))
    take, refuse = _TAKE.match(t), _REFUSE.match(t)
    if take or just_asked and _YES.match(t):
        said = accept(now, person)
    elif refuse or just_asked and (_NO.match(t) or _LEAVE.match(t)):
        said = decline(now)
    else:
        return None
    if said is None and (take or refuse) and _state().get("answered"):
        return "Das hatten wir schon geklärt."
    return said
