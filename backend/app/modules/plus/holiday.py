"""Urlaubsmodus (Erika Plus): Das Haus wirkt bewohnt, und Erika passt auf.

* Licht: Jeden Tag wird ein zurückliegender Tag aus dem eigenen Protokoll (``habit_log``) nachgespielt, um einige Minuten verschoben
  und nur im Dunkeln. Ohne Protokoll gibt es einen einfachen Abend. Ausgeschaltet wird nur, was der Urlaubsmodus eingeschaltet hat.
  Von selbst nimmt Erika keine Lampen am Bewegungsmelder. Wer die Lampen selbst wählt (``holiday_own``), bekommt genau diese, jeden Abend.
* Aufpassen: Tür oder Fenster geht auf, Rauch, Gas, Wasser, auf Wunsch Bewegung im Haus; dazu Klingel und Personen an den Kameras.
  Meldungen gehen nur aufs Handy, im leeren Haus sagt Erika nichts an.
* Ist jemand zu Hause (Anwesenheit über das Handy), ruht beides, und Erika fragt, ob der Urlaub vorbei ist. Weiß sie es nicht, beginnt das
  Aufpassen erst eine Weile nach dem Einschalten, sonst käme die erste Meldung beim Hinausgehen.
* Tage im Urlaub zählen nicht als Gewohnheit. Alles ohne Sprachmodell."""
from __future__ import annotations

import random
import re
from datetime import date, datetime, timedelta
from typing import Any

_I = re.IGNORECASE
KEY, FEATURE = "plus_holiday", "holiday"
GRACE_MIN, FIRST_DAY_FROM = 60, 18 * 60       # Anwesenheit unbekannt: erst dann ist das Haus sicher leer
REPEAT_MIN = 10                              # dieselbe Tür höchstens alle zehn Minuten
CAMERA_QUIET_MIN = 60                        # reine Bewegung im Garten höchstens einmal pro Stunde und Kamera
MORNING, NIGHT = 6 * 60, 23 * 60 + 45
SHIFT, MAX_LAMPS, MIN_LIT = 12, 6, 60
MAX_DAYS, KEEP_LOG = 60, 300
BACK, NO = "Wir sind wieder da", "Nein, kein Urlaubsmodus"
OPEN = {"door", "window", "garage_door", "opening"}
DANGER = {"smoke": "Rauchmelder schlägt an", "gas": "Gasmelder schlägt an", "carbon_monoxide": "CO-Melder schlägt an", "moisture": "Wasser gemeldet"}
MOTION = {"motion", "occupancy"}


# ── Zustand ───────────────────────────────────────────────────────────

def _state() -> dict[str, Any]:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        value = read_state(conn, KEY, {})
    return dict(value) if isinstance(value, dict) else {}


def _store(**changes: Any) -> None:
    from app.database.db import get_connection, read_state, write_state
    with get_connection() as conn:
        write_state(conn, KEY, {**(read_state(conn, KEY, {}) or {}), **changes})


def _note(run: dict[str, Any], **changes: Any) -> None:
    """In den laufenden Urlaub schreiben. Wurde er inzwischen beendet oder neu gestartet, verfällt die Änderung."""
    run.update(changes)
    now = _state().get("run")
    if now and now.get("id") == run["id"]:
        _store(run={**now, **changes})


def _now() -> datetime:
    from app.services.situation_service import now_local
    return now_local()


def _cfg(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    if cfg is None:
        from app.services import equipment
        cfg = equipment.config()
    return cfg.get("plus") or {}


def current() -> dict[str, Any] | None:
    from app.services import premium
    return _state().get("run") if premium.has(FEATURE) else None


def running(now: datetime | None = None) -> bool:
    run = current()
    return bool(run) and (now or _now()).date().isoformat() >= run["from"]


def covers(day: date) -> bool:
    """War an dem Tag Urlaub? Solche Tage sagen nichts über Gewohnheiten."""
    st, key = _state(), day.isoformat()
    run = st.get("run")
    return bool(run and run["from"] <= key and (not run.get("until") or key <= max(run["until"], _now().date().isoformat()))) or any(a <= key <= b for a, b in st.get("past") or [])


def someone_home() -> bool | None:
    """True, False oder None (nicht bekannt)."""
    from app.modules.presence import service as presence
    try:
        known = list(presence.people().values())
        if any(v is True for v in known):
            return True
        if not known or any(v is None for v in known):
            return None
        from app.modules.watches.presence_rule import someone_else_home
        return bool(someone_else_home())
    except Exception:  # noqa: BLE001
        return None


def empty(run: dict[str, Any], now: datetime, home: bool | None) -> bool:
    if home is not None:
        return not home
    if now.date().isoformat() > run["from"]:
        return True
    started = datetime.fromisoformat(run["started"])
    if started.date().isoformat() == run["from"]:
        return now - started >= timedelta(minutes=GRACE_MIN)
    return _minute(now) >= FIRST_DAY_FROM


# ── Einschalten und beenden ───────────────────────────────────────────

def _day(d: date, today: date) -> str:
    from app.services.household_plans import MONTHS, WEEKDAYS
    return {0: "heute", 1: "morgen", 2: "übermorgen"}.get((d - today).days) or f"{WEEKDAYS[d.weekday()]}, den {d.day}. {MONTHS[d.month - 1]}"


def _has(cfg: dict[str, Any]) -> tuple[bool, bool, bool]:
    """(Lichter, Tür-, Fenster- oder Gefahrenmelder, Kameras)"""
    from app.services import equipment
    states = _states()
    return (bool(equipment.lights()), any(_kind(s) in OPEN or _kind(s) in DANGER for s in states), equipment.cameras(cfg))


def _promise(plus: dict[str, Any], has: tuple[bool, bool, bool]) -> str:
    lights, sensors, cams = has
    parts = []
    if lights and plus.get("holiday_light", True):
        parts.append("Wenn es dunkel ist, schalte ich Licht so, wie es bei euch üblich ist.")
    if plus.get("holiday_watch", True):
        seen = [w for w, there in (("eine Tür oder ein Fenster aufgeht oder ein Melder anschlägt", sensors), ("jemand klingelt oder vor der Kamera steht", cams)) if there]
        if seen:
            parts.append(f"Aufs Handy melde ich mich, wenn {' oder '.join(seen)}.")
    return " ".join(parts) or "Lichter, Türsensoren oder Kameras kenne ich bei euch allerdings nicht, viel kann ich also nicht tun."


def start(person: str | None, first: date, until: date | None, now: datetime | None = None, cfg: dict[str, Any] | None = None) -> str:
    now, today = now or _now(), (now or _now()).date()
    first = max(first, today)
    if until and until < first:
        return "Das Ende liegt vor dem Anfang. Sag mir zum Beispiel: Urlaubsmodus bis Sonntag."
    if until and (until - first).days > MAX_DAYS:
        return f"So lange im Voraus geht es nicht, höchstens {MAX_DAYS} Tage."
    old = _state().get("run")
    new = {"from": first.isoformat(), "until": until.isoformat() if until else None}
    if old and old["from"] <= today.isoformat() and first == today:
        _note(old, until=new["until"])          # läuft schon: nur das Ende ändert sich
    else:
        if old:
            _release(old)
        _store(run={**new, "id": now.isoformat(), "started": now.isoformat(), "person": person, "mine": [], "open": None, "log": []})
    from . import discover
    discover.note(FEATURE)
    from app.audit.service import AuditService
    AuditService().log_info(source="holiday", message=f"Urlaubsmodus ab {new['from']}{f' bis {until.isoformat()}' if until else ''} eingeschaltet")
    if cfg is None:
        from app.services import equipment
        cfg = equipment.config()
    span = ("ab jetzt" if first == today else f"ab {_day(first, today)}") + (f" bis {_day(until, today)}" if until else "")
    return f"Gute Reise! Ich passe {span} auf das Haus auf. {_promise(_cfg(cfg), _has(cfg))} Seid ihr zurück, sag: {BACK}."


def _release(run: dict[str, Any]) -> None:
    for entity in list(run.get("mine") or []):
        _switch(entity, False)


def stop(now: datetime | None = None, lights_off: bool = False) -> str | None:
    """Beendet den Urlaub und erzählt, was war."""
    now = now or _now()
    run = _state().get("run")
    if not run:
        return None
    past = _state().get("past") or []
    begun = run["from"] <= now.date().isoformat()
    if begun:
        past = [*past, [run["from"], now.date().isoformat()]][-20:]
    _store(run=None, past=past)
    if lights_off:
        _release(run)
    from app.audit.service import AuditService
    AuditService().log_info(source="holiday", message="Urlaubsmodus beendet")
    return report(run, now) if begun else "Alles klar, der geplante Urlaubsmodus ist gestrichen."


def _times(n: int) -> str:
    return {1: "einmal", 2: "zweimal", 3: "dreimal"}.get(n) or f"{n}-mal"


def _cameras_said(run: dict[str, Any], now: datetime) -> list[str]:
    from app.modules.cameras import events
    from app.services import equipment, premium
    if not equipment.cameras(equipment.config()) or not premium.has(events.FEATURE):
        return []
    begin = datetime.fromisoformat(run.get("empty_since") or run["started"])
    rows = events.rows(since=begin, limit=2000)
    ring, person = (sum(k in r["kinds"] for r in rows) for k in ("ring", "person"))
    ago = "in den letzten zwei Wochen " if (now - begin).days > events.KEEP_DAYS else ""
    said = [f"es hat {ago}{_times(ring)} geklingelt"] if ring else []
    return said + ([f"{_times(person)} war jemand vor einer Kamera"] if person else [])


def report(run: dict[str, Any], now: datetime) -> str:
    if not run.get("empty_since"):
        return "Alles klar, der Urlaubsmodus ist aus."
    days = (now.date() - date.fromisoformat(run["from"])).days
    log = run.get("log") or []
    said = [f"{x['text']} {x['when']}" for x in log if x["kind"] == "danger"][:3]
    if opened := [x for x in log if x["kind"] == "open"]:
        names = list(dict.fromkeys(x["name"] for x in opened))
        said.append(f"{', '.join(names[:3])} {'ging' if len(names) == 1 else 'gingen zusammen'} {_times(len(opened))} auf, zuletzt {opened[-1]['when']}")
    if n := sum(x["kind"] == "motion" for x in log):
        said.append(f"{_times(n)} war Bewegung im Haus")
    try:
        said += _cameras_said(run, now)
    except Exception:  # noqa: BLE001 — der Rückblick geht auch ohne Kameras
        pass
    said = [s[0].upper() + s[1:] for s in said]
    length = f"{days} Tage" if days > 1 else "einen Tag" if days else "heute"
    return f"Willkommen zurück! Ich habe {length} aufgepasst. {'. '.join(said) + '.' if said else 'Mir ist nichts aufgefallen.'}"


# ── Licht wie sonst auch ──────────────────────────────────────────────

def _minute(at: datetime) -> int:
    return at.hour * 60 + at.minute


def _dark_hours(states: list[dict[str, Any]], now: datetime) -> tuple[int, int]:
    """(Sonnenaufgang, Sonnenuntergang) in Minuten."""
    a = next((s.get("attributes") or {} for s in states if s.get("entity_id") == "sun.sun"), {})
    out = []
    for key, default in (("next_rising", 7 * 60), ("next_setting", 18 * 60)):
        try:
            out.append(_minute(datetime.fromisoformat(str(a[key]).replace("Z", "+00:00")).astimezone(now.tzinfo)))
        except (KeyError, ValueError):
            out.append(default)
    return out[0], out[1]


def _spans(rows: list[tuple[str, str, str, str]], day: date, sunrise: int, sunset: int) -> list[dict[str, Any]]:
    """Wann an dem Tag welches Licht an war, nur soweit es dunkel ist. ``rows`` nach Zeit sortiert."""
    begin, end = datetime.combine(day, datetime.min.time()), datetime.combine(day + timedelta(days=1), datetime.min.time())
    lamps: dict[str, list[tuple[datetime, str, str]]] = {}
    for entity, name, state, at in rows:
        if (t := datetime.fromisoformat(at)) < end:
            lamps.setdefault(entity, []).append((t, state, name))
    out = []
    for entity, seen in lamps.items():
        before = [s for t, s, _n in seen if t < begin]
        on = begin if before and before[-1] == "on" else None
        lit: list[list[int]] = []
        for t, state, _name in [*[x for x in seen if x[0] >= begin], (end, "off", "")]:
            if state == "on" and on is None:
                on = t
            elif state == "off" and on is not None:
                a, b = _minute(on), 1440 if t == end else _minute(t)
                if lit and a - lit[-1][1] < 15:
                    lit[-1][1] = b
                else:
                    lit.append([a, b])
                on = None
        for a, b in lit:
            for lo, hi in ((MORNING, sunrise), (sunset, NIGHT)):
                if min(b, hi) - max(a, lo) >= 5:
                    out.append({"entity": entity, "name": seen[-1][2], "on": max(a, lo), "off": min(b, hi)})
    return out


def _evening(lamps: list[dict[str, Any]], sunset: int, rng: random.Random) -> list[dict[str, Any]]:
    """Noch kein brauchbares Protokoll: Wohnbereich bis zum Schlafengehen, zwischendurch und am Ende kurz ein zweites Licht."""
    rank = lambda x: next((i for i, w in enumerate(("wohn", "ess", "küche", "steh")) if w in str(x["name"]).lower()), 9)  # noqa: E731
    pick = sorted(lamps, key=lambda x: (rank(x), str(x["name"])))[:3]
    if not pick:
        return []
    bed = max(rng.randint(22 * 60, 23 * 60 + 10), min(sunset + 45, 23 * 60 + 30))
    out = [(pick[0], sunset + rng.randint(5, 30), bed)]
    if len(pick) > 1 and bed - sunset > 150:
        a = rng.randint(max(sunset + 20, 18 * 60), max(sunset + 40, 19 * 60 + 30))
        out.append((pick[1], a, a + rng.randint(35, 80)))
    out.append((pick[-1], bed - 5, bed + rng.randint(10, 25)))
    return [{"entity": x["entity_id"], "name": x["name"], "on": a, "off": b} for x, a, b in out if b > a]


def chosen(plus: dict[str, Any], lamps: list[dict[str, Any]], restless: set[str]) -> set[str] | None:
    """Die selbst gewählten Lampen; ``None``, wenn Erika wählen soll. Vor der ersten Wahl ist angehakt, was sie auch nehmen würde."""
    if not plus.get("holiday_own"):
        return None
    ids = {str(x["entity_id"]) for x in lamps}
    return ids - restless if plus.get("holiday_lamps") is None else ids & set(plus["holiday_lamps"])


def _complete(spans: list[dict[str, Any]], days: list[tuple[date, list[dict[str, Any]]]], lamps: list[dict[str, Any]], sunset: int, rng: random.Random) -> list[dict[str, Any]]:
    """Jede gewählte Lampe geht abends an: Fehlt sie an dem Tag, zählt ein anderer, und ohne Aufzeichnung ein Stück des Abends."""
    out, there = list(spans), {s["entity"] for s in spans if s["on"] >= sunset}
    for x in lamps:
        if (e := str(x["entity_id"])) in there:
            continue
        if other := [evening for _d, day in days if (evening := [s for s in day if s["entity"] == e and s["on"] >= sunset])]:
            out += rng.choice(other)
            continue
        on = rng.randint(sunset + 5, max(sunset + 10, min(20 * 60 + 30, NIGHT - 60)))
        if (off := min(on + rng.randint(45, 150), NIGHT)) > on:
            out.append({"entity": e, "name": x["name"], "on": on, "off": off})
    return out


def plan(rows: list[tuple[str, str, str, str]], lamps: list[dict[str, Any]], today: date, sunrise: int, sunset: int, skip: set[str], rng: random.Random,
         own: set[str] | None = None) -> list[dict[str, Any]]:
    """Der Lichtplan für heute, aus einem zurückliegenden Tag derselben Art (Werktag oder Wochenende). ``own``: nur und immer diese Lampen."""
    known = {str(x["entity_id"]) for x in lamps} - skip if own is None else own
    if own is not None:
        lamps = [x for x in lamps if str(x["entity_id"]) in own]
    mine = sorted((r for r in rows if r[0] in known), key=lambda r: r[3])
    days = {date.fromisoformat(r[3][:10]) for r in mine if r[2] == "on"}
    days = {d for d in days if d < today and not covers(d)}
    good, seen = [], []
    for d in sorted(days):
        spans = _spans(mine, d, sunrise, sunset)
        seen.append((d, spans))
        if sum(s["off"] - s["on"] for s in spans if s["on"] >= sunset) >= MIN_LIT:
            good.append((d, spans))
    same = [g for g in good if (g[0].weekday() >= 5) == (today.weekday() >= 5)] or good
    if not same:
        simple = _evening([x for x in lamps if str(x["entity_id"]) in known], sunset, rng)
        return simple if own is None else sorted(_complete(simple, seen, lamps, sunset, rng), key=lambda s: s["on"])
    spans = rng.choice(same)[1]
    if own is not None:
        spans = _complete(spans, seen, lamps, sunset, rng)
    longest = sorted({s["entity"] for s in spans}, key=lambda e: -sum(s["off"] - s["on"] for s in spans if s["entity"] == e))[:MAX_LAMPS if own is None else None]
    out = []
    for s in spans:
        if s["entity"] in longest:
            later = rng.randint(0, SHIFT)
            out.append({**s, "on": s["on"] + later, "off": s["off"] + later + rng.randint(-2, 2)})
    return sorted(out, key=lambda s: s["on"])


def _switch(entity: str, on: bool, dimmable: bool = False) -> bool:
    from app.modules.lights.service import LightService
    order = {"service": "turn_on", **({"brightness_pct": 60} if dimmable else {})} if on else {"service": "turn_off"}
    try:
        return bool(LightService().control_light({"entity_id": entity, **order}).get("success"))
    except Exception:  # noqa: BLE001 — in der nächsten Minute noch einmal
        return False


def _lights(run: dict[str, Any], cfg: dict[str, Any], states: list[dict[str, Any]], now: datetime, may: bool) -> None:
    from . import habits
    mine = list(run.get("mine") or [])
    todo: list[dict[str, Any]] = []
    plus = _cfg(cfg)
    choice = [bool(plus.get("holiday_own")), plus.get("holiday_lamps")]          # anders gewählt: gleich neu planen
    if may:
        today = now.date()
        if (run.get("plan") or {}).get("day") != today.isoformat() or (run["plan"].get("choice") or [False, None]) != choice:
            with habits._conn() as conn:
                habits._table(conn)
                rows = [tuple(r) for r in conn.execute("SELECT entity, name, state, at FROM habit_log ORDER BY at").fetchall()]
            lamps = [{"entity_id": x["entity_id"], "name": str(x["name"]).strip(), "dim": bool(x.get("supports_brightness"))} for x in habits._lamps(cfg) if x.get("state") in ("on", "off")]
            if not lamps:
                return                              # Home Assistant antwortet nicht, gleich noch einmal
            up, down = _dark_hours(states, now)
            restless = habits.restless(rows, today)
            made = plan(rows, lamps, today, up, down, restless, random.Random(), chosen(plus, lamps, restless))
            dim = {x["entity_id"] for x in lamps if x["dim"]}
            _note(run, plan={"day": today.isoformat(), "choice": choice, "spans": [{**s, "dim": s["entity"] in dim} for s in made]})
        minute = _minute(now)
        todo = [s for s in run["plan"]["spans"] if s["on"] <= minute < s["off"]]
    want = {s["entity"]: s for s in todo}
    is_on = {s["entity_id"]: s.get("state") == "on" for s in states}
    dark = {s["entity_id"] for s in states if s.get("state") == "off"} if choice[0] else set()     # ein Timer im Steckdosen-Zubehör hat sie ausgemacht
    for entity in [e for e in mine if e not in want]:
        if _switch(entity, False):
            mine.remove(entity)
    for entity, s in want.items():
        if entity in mine and entity in dark:
            _switch(entity, True, bool(s.get("dim")))
        elif entity not in mine and is_on.get(entity) is False and _switch(entity, True, bool(s.get("dim"))):
            mine.append(entity)
    if mine != (run.get("mine") or []):
        _note(run, mine=mine)


# ── Aufpassen ─────────────────────────────────────────────────────────

def _states() -> list[dict[str, Any]]:
    from app.services.homeassistant_service import HomeAssistantService
    try:
        from app.services.door_events import without_cars
        return without_cars(HomeAssistantService().get_states() or [])
    except Exception:  # noqa: BLE001
        return []


def _kind(s: dict[str, Any]) -> str:
    from app.services import door_events
    cls = str((s.get("attributes") or {}).get("device_class") or "")
    if not str(s.get("entity_id")).startswith("binary_sensor.") or cls in OPEN and door_events.is_shop(s):
        return ""
    return cls


def _name(s: dict[str, Any]) -> str:
    return str((s.get("attributes") or {}).get("friendly_name") or s.get("entity_id"))


def _send(text: str, title: str = "🏠 Urlaubsmodus", actions: Any = None, quiet: bool = True) -> None:
    from app.services.notification_service import NotificationService
    NotificationService().create_manual_notification(text, entity_id=FEATURE, title=title, quiet=quiet, actions=actions)


def _say(label: str, say: str) -> dict[str, str]:
    return {"type": "say", "label": label, "say": say}


def _inside(states: list[dict[str, Any]], cfg: dict[str, Any]) -> set[str]:
    """Bewegungsmelder im Haus: alle, die zu keiner Kamera gehören. Fährt ein Saugroboter, zählt keiner."""
    from app.modules.cameras import events
    if any(str(s.get("entity_id")).startswith("vacuum.") and s.get("state") in ("cleaning", "returning") for s in states):
        return set()
    cams = {e for c in events.cameras(cfg, states) for e in c["sensors"]}
    return {s["entity_id"] for s in states if _kind(s) in MOTION and s["entity_id"] not in cams}


def _watch(run: dict[str, Any], cfg: dict[str, Any], states: list[dict[str, Any]], now: datetime, vacant: bool) -> None:
    plus = _cfg(cfg)
    if not plus.get("holiday_watch", True) or not states:
        return
    inside = _inside(states, cfg) if plus.get("holiday_motion") else set()
    before, first = set(run.get("open") or []), run.get("open") is None
    known = {str(s["entity_id"]): s for s in states if _kind(s) in OPEN or _kind(s) in DANGER or s.get("entity_id") in inside}
    # Ein Melder ohne Verbindung behält seinen letzten Stand, sonst käme beim Wiederverbinden eine falsche Meldung
    on = {e for e, s in known.items() if s.get("state") == "on" or s.get("state") not in ("on", "off") and e in before}
    log, told = list(run.get("log") or []), dict(run.get("told") or {})
    clock = f"am {now.day}.{now.month}. um {now:%H:%M} Uhr"
    for e in sorted(on - before):
        kind, name = _kind(known[e]), _name(known[e])
        if kind in DANGER:
            log.append({"kind": "danger", "name": name, "text": f"{name}: {DANGER[kind]}", "when": clock})
            _send(f"{name}: {DANGER[kind]}! Bitte schau sofort nach oder ruf jemanden an, der hinfahren kann.", title="🚨 Alarm zu Hause")
            continue
        if not vacant or first:
            continue
        what = "motion" if kind in MOTION else "open"
        log.append({"kind": what, "name": name, "when": clock})
        if told.get(e) and now - datetime.fromisoformat(told[e]) < timedelta(minutes=REPEAT_MIN):
            continue
        told[e] = now.isoformat()
        said = f"Bewegung im Haus ({name})" if what == "motion" else f"{name} ist offen"
        _send(f"{said}, seit {now:%H:%M} Uhr. Eigentlich sollte niemand zu Hause sein.", title="⚠️ Zu Hause tut sich etwas", actions=[_say("Wir sind es", BACK)])
    if on != before or first:
        _note(run, open=sorted(on), log=log[-KEEP_LOG:], told=told)


def _waste(cfg: dict[str, Any], run: dict[str, Any], today: date) -> str:
    from app.services import equipment, premium
    if not equipment.waste(cfg) or not premium.has("waste"):
        return ""
    from app.modules.waste.service import WasteService
    last = run.get("until") or (today + timedelta(days=14)).isoformat()
    due = sorted({(str(b.get("date"))[:10], str(b.get("label"))) for b in (WasteService().get_display_data(cfg) or {}).get("bins") or [] if today.isoformat() < str(b.get("date") or "")[:10] <= last})
    return "Abgeholt wird in der Zeit: " + ", ".join(f"{label} am {int(d[8:])}.{int(d[5:7])}." for d, label in due[:4]) if due else ""


def _farewell(run: dict[str, Any], cfg: dict[str, Any], states: list[dict[str, Any]], now: datetime) -> None:
    """Sobald das Haus leer ist: was noch offen oder an ist."""
    from . import habits
    is_open = [_name(s) for s in states if _kind(s) in OPEN and s.get("state") == "on"]
    lit = [str(x["name"]).strip() for x in habits._lamps(cfg) if x.get("state") == "on"]
    try:
        waste = _waste(cfg, run, now.date())
    except Exception:  # noqa: BLE001
        waste = ""
    parts = [f"Noch offen: {', '.join(is_open[:5])}." if is_open else "", f"Noch an: {', '.join(lit[:5])}." if lit else "", waste]
    _send(" ".join(["Ihr seid unterwegs, ich passe auf.", *(p for p in parts if p)]), actions=[_say("Licht aus", "Schalte alle Lichter aus")] if lit else None)


def camera_wants(kinds: set[str], camera: str, now: datetime | None = None) -> set[str]:
    """Im Urlaub zählt an der Kamera mehr als sonst: Klingeln und Personen immer, bloße Bewegung höchstens einmal pro Stunde."""
    now = now or _now()
    run = current()
    if not run or not running(now) or not _cfg().get("holiday_watch", True) or not empty(run, now, someone_home()):
        return set()
    hit = kinds & {"ring", "person", "vehicle"}
    if not hit and "motion" in kinds:
        told = dict(run.get("cams") or {})
        if not told.get(camera) or now - datetime.fromisoformat(told[camera]) >= timedelta(minutes=CAMERA_QUIET_MIN):
            _note(run, cams={**told, camera: now.isoformat()})
            hit = {"motion"}
    return hit


# ── Vorher anbieten ───────────────────────────────────────────────────

_AWAY = re.compile(r"\b(?:\w*urlaub|kreuzfahrt|\w*reise|ferien(?:haus|wohnung|park)|flug)\b", _I)


def _upcoming(today: date) -> tuple[str, date, date] | None:
    from app.services import household_plans as plans
    for t in plans._load(today):
        if t.get("with") == "alle" and t.get("end") and t["start"] == (today + timedelta(days=1)).isoformat() and t["end"] > t["start"]:
            return f"Eure Reise nach {t['dest']}", date.fromisoformat(t["start"]), date.fromisoformat(t["end"])
    tomorrow = today + timedelta(days=1)
    for begin, end, _clock, title in plans.calendar_events(tomorrow, tomorrow, today)[0]:
        if begin == tomorrow and end > begin and _AWAY.search(title):
            return f"„{title}“", begin, end
    return None


def _offer(now: datetime) -> None:
    today = now.date()
    if not 17 <= now.hour < 20 or _state().get("looked") == today.isoformat():
        return
    _store(looked=today.isoformat())
    if hit := _upcoming(today):
        what, a, b = hit
        _send(f"{what} beginnt morgen. Ist dann niemand zu Hause? Dann passe ich mit dem Urlaubsmodus bis {_day(b, today)} auf.", quiet=False,
              actions=[_say("Ja", f"Urlaubsmodus vom {a.day}.{a.month}. bis {b.day}.{b.month}."), _say("Nein", NO)])


# ── Einmal pro Minute ─────────────────────────────────────────────────

def tick(cfg: dict[str, Any], now: datetime) -> None:
    from app.services import premium
    run = _state().get("run")
    if not premium.has(FEATURE):
        if run and run.get("mine"):
            _release(run)
            _note(run, mine=[])
        return
    if not run:
        _offer(now)
        return
    today = now.date().isoformat()
    if today < run["from"]:
        return
    home = someone_home()
    if run.get("until") and today > run["until"]:
        if home is not False:
            _send(stop(now, lights_off=home is None) or "", title="🏠 Urlaubsmodus beendet")
            return
        if not run.get("late"):
            _note(run, late=True)
            _send("Euer Urlaub sollte vorbei sein, aber es ist noch niemand zu Hause. Ich passe weiter auf.")
    vacant = empty(run, now, home)
    states = _states()
    if vacant and not run.get("empty_since") and states:
        _note(run, empty_since=now.isoformat())
        _farewell(run, cfg, states, now)
    if home and run.get("empty_since") and not run.get("asked"):
        _note(run, asked=True)
        _send("Willkommen zurück! Soll ich den Urlaubsmodus beenden?", quiet=False, actions=[_say("Ja", BACK), _say("Nein", "Nein, Urlaubsmodus anlassen")])
    elif home is False and run.get("asked"):
        _note(run, asked=False)
    _watch(run, cfg, states, now, vacant)
    if home:
        if run.get("mine"):
            _note(run, mine=[])                 # jemand ist da: Das Licht bleibt an und gehört wieder euch
        return
    last_day = run.get("until") == today and home is None     # Rückreisetag, vielleicht sind sie längst da
    _lights(run, cfg, states, now, vacant and not last_day and bool(_cfg(cfg).get("holiday_light", True)))


# ── Gespräch, Admin und App ───────────────────────────────────────────

_MODE = re.compile(r"\b(?:urlaubs|ferien|abwesenheits)modus\b", _I)
_GUARD = re.compile(r"(?:^|\W)pass(?:e|t)?\s+(?:(?:du|bitte|gut|mal|dann|solange)\s+)*auf\s*(?:s|das|unser)?\s+haus\s+auf\b|\bauf\s*(?:s|das|unser)?\s+haus\s+(?:gut\s+|mit\s+)?aufpassen\b", _I)
_CAN = re.compile(r"\b(?:kannst|könntest|würdest|passt)\s+du\b.*\baufpassen\b|\bpasst\s+du\b", _I)
_OFF = re.compile(r"\b(?:aus|ausschalten|ausmachen|abschalten|abstellen|beende\w*|deaktivier\w*|stopp\w*|abbrechen|brich|lösch\w*|streich\w*|vorbei)\b", _I)
_NEVER = re.compile(r"\b(?:kein\w*|nicht)\b", _I)
_KEEP = re.compile(r"\banlassen\b|\blass\b.*\ban\b", _I)
_WHAT_IS = re.compile(r"\bwas\s+(?:ist|macht|kann|bringt|bedeutet)\b|\bwie\s+(?:geht|funktioniert)\b|\berklär\w*\b", _I)
_ASK = re.compile(r"^\W*(?:erika\W+)?(?:ist|läuft|bis\s+wann|wie\s+lange|hast|seit\s+wann|wann)\b|\?\s*$", _I)
_LATER = re.compile(r"\b(?:wenn|falls|sobald|erinner\w*)\b", _I)
_RETURN = re.compile(r"^\W*(?:hallo\W+|hey\W+|hi\W+|erika\W+|so\W+|ja\W+)*(?:wir\s+sind|ich\s+bin)\s+(?:jetzt\s+|nun\s+|endlich\s+)*(?:wieder\s+|zurück\s*)(?:da|daheim|zu\s*hause|zurück|hier|aus\s+dem\s+urlaub)?(?:\s+aus\s+dem\s+urlaub)?\W*$", _I)
_NUM = {"ein": 1, "eine": 1, "einen": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "vierzehn": 14}
_FOR = re.compile(r"\bfür\s+(?P<n>\d{1,2}|" + "|".join(_NUM) + r")\s+(?P<u>tage?n?|wochen?)\b", _I)


_ABOUT = ("Im Urlaubsmodus schalte ich abends Licht wie an normalen Tagen, damit das Haus bewohnt aussieht, und melde mich aufs Handy, wenn zu Hause etwas passiert. "
          "Sag zum Beispiel: Urlaubsmodus bis Sonntag.")


def span(text: str, today: date) -> tuple[date, date | None] | None:
    """„bis zum 5. Januar“, „ab morgen für eine Woche“, „vom 22. bis 29.12.“; None: Datum nicht verstanden."""
    from app.services import household_plans as plans
    if both := plans.date_range(text, today):
        return both
    head, _, tail = re.sub(r"\s+", " ", text).partition(" bis ")
    first = plans.single_day(head, today) or today
    if tail:
        if m := re.match(r"(?:zum\s+)?(\d{1,2})\.?(?:\s*(?:an|ein|einschalten|aktivieren))?\W*$", tail, _I):
            day = first
            for _ in range(62):                 # nur „bis zum 5.“
                day += timedelta(days=1)
                if day.day == int(m[1]):
                    return first, day
            return None
        end = plans.single_day(tail, first if re.search(r"montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag", tail, _I) else today)
        return (first, end) if end else None
    if m := _FOR.search(text):
        n = _NUM.get(m["n"].lower()) or int(m["n"])
        return first, first + timedelta(days=n * (7 if m["u"].lower().startswith("w") else 1))
    return first, None


def status(now: datetime) -> str:
    run = current()
    if not run:
        return "Nein, der Urlaubsmodus ist aus. Sag zum Beispiel: Urlaubsmodus bis Sonntag."
    today = now.date()
    end = f" bis {_day(date.fromisoformat(run['until']), today)}" if run.get("until") else ", bis ihr euch zurückmeldet"
    if run["from"] > today.isoformat():
        return f"Er ist geplant: ab {_day(date.fromisoformat(run['from']), today)}{end}."
    seen = len(run.get("log") or [])
    return f"Ja, der Urlaubsmodus läuft{end}." + (f" Bisher gab es {seen} {'Meldung' if seen == 1 else 'Meldungen'}." if seen else " Bisher ist mir nichts aufgefallen." if run.get("empty_since") else "")


def handle(text: str, person: str | None, now: datetime | None = None) -> str | None:
    from app.services import premium
    t = " ".join((text or "").split())
    if len(t) > 120:
        return None
    mode = _MODE.search(t) or _GUARD.search(t)
    if not mode:
        now = now or _now()
        if not _RETURN.match(t) or not running(now):
            return None
        return stop(now)
    if not premium.has(FEATURE):
        return premium.refusal(FEATURE)
    if _CAN.search(t):
        return "Ja, dafür gibt es den Urlaubsmodus. " + _ABOUT
    if re.search(r"\bund\b", t, _I) or _LATER.search(t):
        return None
    now = now or _now()
    if _WHAT_IS.search(t):
        return _ABOUT
    if _KEEP.search(t):
        return "Gut, ich passe weiter auf." if current() else status(now)
    if _NEVER.search(t):
        if _OFF.search(t):
            return "Gut, ich passe weiter auf." if current() else status(now)
        if re.search(r"\bmehr\b", t, _I) and current():
            return stop(now, lights_off=someone_home() is False)
        return "Alles klar, dann nicht."
    if _ASK.search(t) and not re.search(r"\b(?:kannst|könntest|würdest)\s+du\b", t, _I):
        return status(now)
    if _OFF.search(t):
        return stop(now, lights_off=someone_home() is False) or "Der Urlaubsmodus ist gar nicht an."
    days = span(t, now.date())
    if days is None:
        return "Das Datum habe ich nicht verstanden. Sag zum Beispiel: Urlaubsmodus bis zum 5. Januar."
    return start(person, *days, now=now)


def view() -> dict[str, Any]:
    run = current()
    return {"on": bool(run), "from": run["from"] if run else "", "until": (run.get("until") or "") if run else "", "text": status(_now()) if run else "Der Urlaubsmodus ist aus."}


def lamp_choice(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Für Admin und App: alle Lampen mit Haken, auch Steckdosen, die unter Licht stehen."""
    from . import habits
    if cfg is None:
        from app.services import equipment
        cfg = equipment.config()
    plus, today = _cfg(cfg), _now().date()
    lamps = habits._lamps(cfg)
    with habits._conn() as conn:
        habits._table(conn)
        rows = [tuple(r) for r in conn.execute("SELECT entity, name, state, at FROM habit_log ORDER BY at").fetchall()]
    restless, logged = habits.restless(rows, today), {r[0] for r in rows}
    ticked = chosen({**plus, "holiday_own": True}, lamps, restless) or set()
    return {"own": bool(plus.get("holiday_own")), "lamps": [
        {"id": x["entity_id"], "name": str(x["name"]).strip(), "on": x["entity_id"] in ticked,
         "hint": "wird sehr oft geschaltet" if x["entity_id"] in restless else "" if x["entity_id"] in logged else "noch nichts aufgezeichnet"}
        for x in sorted(lamps, key=lambda x: str(x["name"]).strip().lower())]}


def choose(entity: str, on: bool) -> None:
    """Eine Lampe an- oder abwählen (App)."""
    from app.services.integration_config_service import IntegrationConfigService
    ticked = {x["id"] for x in lamp_choice()["lamps"] if x["on"]} - {entity} | ({entity} if on else set())
    kept = (_cfg().get("holiday_lamps") or [])                 # gerade nicht erreichbare Lampen bleiben gewählt
    IntegrationConfigService().update_config({"plus": {"holiday_lamps": [e for e in dict.fromkeys([*kept, *sorted(ticked)]) if e != entity or on]}})


def switch(on: bool, first: str = "", until: str = "") -> str:
    """Aus Admin und App. ``ValueError`` bei falschem Datum."""
    now = _now()
    if not on:
        return stop(now, lights_off=True) or "Der Urlaubsmodus ist aus."
    a = date.fromisoformat(first) if first else now.date()
    b = date.fromisoformat(until) if until else None
    if b and (b < max(a, now.date()) or (b - a).days > MAX_DAYS):
        raise ValueError(f"Bitte ein Ende nach dem Anfang wählen, höchstens {MAX_DAYS} Tage.")
    return start(None, a, b, now=now)
