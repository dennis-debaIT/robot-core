"""Wochenrückblick: was im Haus los war, aus den Aufzeichnungen dieses Haushalts.

Jede Quelle liefert höchstens einen Satz oder nichts; wer keine Solaranlage, kein Auto und keinen Roboter hat, bekommt eben einen
kürzeren Rückblick. Gerechnet wird hier, formuliert vom Sprachmodell (mit Zahlenprüfung) oder aus festen Fassungen."""
from __future__ import annotations

import random
import re
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta, timezone
from typing import Any

_I = re.IGNORECASE
KEY = "plus_week"
BUDGET_S = 20
WD = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
_ASK = re.compile(r"\b(?:fass\w*|zusammenfass\w*)\b.*\b(?:die|diese|unsere|letzte)\s+woche\b|\bwochen(?:rückblick|bericht|zusammenfassung|bilanz)\b|\bwie\s+(?:war|lief)\s+(?:(?:denn|so|eigentlich)\s+)*(?:die|unsere|diese|unsre|die\s+letzte|letzte)\s+woche\b(?!\s+(?:das|der|die|beim|mit))"
                  r"|\bwas\s+war\s+(?:(?:denn|so|hier|bei\s+uns)\s+)*(?:diese|letzte)\s+woche\s+(?:(?:so|hier|bei\s+uns|im\s+haus|zu\s+hause)\s+)*los\b", _I)


def wanted(text: str) -> bool:
    t = " ".join((text or "").split())
    return len(t) <= 90 and bool(_ASK.search(t))


def _n(x: float, digits: int = 0) -> str:
    return f"{x:.{digits}f}".replace(".", ",")


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " und " + items[-1]


def said_week(text: str) -> str:
    """„diese“ oder „letzte“, wenn die Frage es sagt."""
    m = re.search(r"\b(diese|letzte|vorige|vergangene)[nrs]?\s+woche\b", text or "", _I)
    return "" if not m else "diese" if m[1].lower() == "diese" else "letzte"


def period(now: datetime, said: str = "") -> tuple[date, date, str]:
    """Wie gefragt, sonst ab Freitag die laufende Woche, davor die letzte: (erster Tag, letzter Tag, „diese“/„letzte“)."""
    monday = now.date() - timedelta(days=now.weekday())
    return (monday, now.date(), "diese") if said == "diese" or not said and now.weekday() >= 4 else (monday - timedelta(days=7), monday - timedelta(days=1), "letzte")


def _utc(day: date, tz: Any) -> str:
    return datetime(day.year, day.month, day.day, tzinfo=tz).astimezone(timezone.utc).isoformat()


def _energy(cfg: dict[str, Any], first: date, last: date, tz: Any) -> list[str]:
    from app.database.db import get_connection, read_state, write_state
    from app.modules.pv.today import energy_for_day
    from app.services import equipment
    from app.services.homeassistant_service import HomeAssistantService
    if not (equipment.meter(cfg) or equipment.solar(cfg)):
        return []
    ha = HomeAssistantService().provider
    states = ha._get("/states") or []
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(lambda d: energy_for_day(cfg, d, ha, None, states, pv_only=True) or {}, days))
    full = [(d, r) for d, r in zip(days, rows) if r and not r.get("partial_day")]
    out = []
    used = [float(r["house_kwh"]) for _, r in full if float(r.get("house_kwh") or 0) > 0.05]
    if len(used) >= 3:
        mean = sum(used) / len(used)
        with get_connection() as conn:
            kept = read_state(conn, KEY, {}) or {}
            before = (kept.get("mean") or {}).get((first - timedelta(days=7)).isoformat())
            kept["mean"] = {**{k: v for k, v in (kept.get("mean") or {}).items() if k >= (first - timedelta(days=60)).isoformat()}, first.isoformat(): round(mean, 2)}
            write_state(conn, KEY, kept)
        text = f"Ihr habt im Schnitt {_n(mean, 1)} Kilowattstunden Strom am Tag verbraucht"
        if before and abs(mean - before) / before >= 0.03:
            text += f", das sind {_n(abs(mean - before) / before * 100)} Prozent {'mehr' if mean > before else 'weniger'} als in der Woche davor"
        out.append(text + ".")
    sun = [(d, float(r["pv_kwh"])) for d, r in full if float(r.get("pv_kwh") or 0) > 0.05]
    if len(sun) >= 3:
        best = max(sun, key=lambda x: x[1])
        out.append(f"Die Solaranlage hat {_n(sum(v for _, v in sun))} Kilowattstunden geliefert, am meisten am {WD[best[0].weekday()]}.")
    return out


def _robots(cfg: dict[str, Any], first: date, last: date, tz: Any, only: list[str] | None = None) -> list[str]:
    from app.modules.robots import history
    from app.services import equipment
    start, end = datetime(first.year, first.month, first.day, tzinfo=tz), datetime(last.year, last.month, last.day, tzinfo=tz) + timedelta(days=1)
    runs, rooms = [], {}
    for r in equipment.robots(cfg):
        if only and r["entity_id"] not in only:
            continue
        jobs = history.between(history.load(r, days=(datetime.now(tz) - start).days + 1), start, end)
        if jobs:
            runs.append((str(r.get("name")), len(jobs)))
        for j in jobs:
            for room in j["rooms"]:
                rooms[room] = rooms.get(room, 0) + 1
    if not runs:
        return []
    runs.sort(key=lambda x: -x[1])
    many = len(runs) > 1
    text = f"Geputzt {'haben' if many else 'hat'} {_join([f'{n} {c}-mal' if c > 1 else f'{n} einmal' for n, c in runs[:3]])}"
    top = max(rooms.items(), key=lambda x: x[1]) if rooms else None
    return [text + (f", am häufigsten den Bereich {top[0]}." if top and top[1] >= 2 else ".")]


def _chores(cfg: dict[str, Any], first: date, last: date, tz: Any) -> list[str]:
    from app.database.db import get_connection
    from app.services import equipment
    if not equipment.chores(cfg):
        return []
    with get_connection() as conn:
        rows = conn.execute("SELECT p.name AS name, COUNT(*) AS n, SUM(COALESCE(t.points,1)) AS pts FROM chore_completions c JOIN persons p ON p.id=c.person_id JOIN chore_tasks t ON t.id=c.task_id "
                            "WHERE c.completed_at >= ? AND c.completed_at < ? GROUP BY p.id ORDER BY pts DESC", (_utc(first, tz), _utc(last + timedelta(days=1), tz))).fetchall()
    total = sum(r["n"] for r in rows)
    if not total:
        return []
    text = f"Im Haushalt {'wurden ' + str(total) + ' Aufgaben' if total > 1 else 'wurde eine Aufgabe'} erledigt"
    if len(rows) > 1 and rows[0]["pts"] > rows[1]["pts"]:
        text += f", die meisten Punkte hat {rows[0]['name']}"
    return [text + "."]


def _cars(cfg: dict[str, Any], first: date, last: date, tz: Any) -> list[str]:
    from app.database.db import get_connection
    from app.services import equipment
    out = []
    with get_connection() as conn:
        for car in equipment.cars(cfg):
            if not car.get("battery_entity"):
                continue
            row = conn.execute("SELECT SUM(charged_pct) AS pct, COUNT(CASE WHEN charged_pct >= 3 THEN 1 END) AS n FROM vehicle_charging_daily WHERE vehicle_id=? AND day >= ? AND day <= ?",
                               (str(car.get("id")), first.isoformat(), last.isoformat())).fetchone()
            if row and row["n"] and float(row["pct"] or 0) >= 5:
                label = car.get("label") or car.get("id")
                out.append(f"{label} hat an {'einem Tag' if row['n'] == 1 else str(row['n']) + ' Tagen'} geladen, zusammen {_n(float(row['pct']))} Prozent einer Akkufüllung.")
    return out[:2]


def _machines(cfg: dict[str, Any], first: date, last: date, tz: Any) -> list[str]:
    from app.database.db import get_connection
    with get_connection() as conn:
        rows = conn.execute("SELECT summary FROM audit_log WHERE action='appliances' AND created_at >= ? AND created_at < ?", (_utc(first, tz), _utc(last + timedelta(days=1), tz))).fetchall()
    count: dict[str, int] = {}
    for r in rows:
        name, sep, _ = str(r["summary"] or "").partition(" fertig (")
        if sep and name.strip():
            count[name.strip()] = count.get(name.strip(), 0) + 1
    top = sorted(count.items(), key=lambda x: -x[1])[:2]
    return [f"Gelaufen {'sind' if len(top) > 1 or top[0][1] > 1 else 'ist'}: {_join([f'{n} {c}-mal' if c > 1 else f'{n} einmal' for n, c in top])}."] if top else []


def _talks(cfg: dict[str, Any], first: date, last: date, tz: Any) -> list[str]:
    from app.database.db import get_connection
    with get_connection() as conn:
        n = conn.execute("SELECT COUNT(*) AS n FROM conversation_messages WHERE role='user' AND created_at >= ? AND created_at < ?",
                         (_utc(first, tz)[:19], _utc(last + timedelta(days=1), tz)[:19])).fetchone()["n"]
        done = conn.execute("SELECT COUNT(*) AS n FROM reminders WHERE notified=1 AND fire_at >= ? AND fire_at < ?", (_utc(first, tz), _utc(last + timedelta(days=1), tz))).fetchone()["n"]
    out = []
    if n >= 5:
        out.append(f"Ihr habt {n}-mal mit mir gesprochen" + (f", und an {done} Dinge habe ich euch erinnert." if done >= 2 else "."))
    return out


def _outlook(cfg: dict[str, Any], first: date, last: date, tz: Any) -> list[str]:
    if (cfg.get("calendar") or {}).get("enabled", True) is False:
        return []
    from app.search.providers.homeassistant import HomeAssistantProvider
    from app.services.summary_service import _parse_event_time, spoken_title
    selected = (cfg.get("calendar") or {}).get("selected_calendars") or None
    today, seen = datetime.now(tz).date(), []
    for ev in HomeAssistantProvider().get_events_upcoming(days=8, selected_calendars=selected) or []:
        raw = (ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date") or ""
        title = spoken_title(ev.get("summary") or "")
        try:
            at = _parse_event_time(raw, tz)
        except (TypeError, ValueError):
            continue
        if title and today < at.date() <= today + timedelta(days=7):
            seen.append((at, title))
    if not seen:
        return []
    seen.sort(key=lambda x: x[0])
    at, title = seen[0]
    return [f"In den nächsten sieben Tagen {'steht ein Termin' if len(seen) == 1 else f'stehen {len(seen)} Termine'} an{', als Erstes' if len(seen) > 1 else ':'} „{title}“ am {WD[at.weekday()]}."]


SOURCES = (_energy, _robots, _chores, _cars, _machines, _talks, _outlook)


def collect(sources: tuple, cfg: dict[str, Any], first: date, last: date, tz: Any) -> list[str]:
    pool = ThreadPoolExecutor(max_workers=len(sources))
    jobs = [pool.submit(fn, cfg, first, last, tz) for fn in sources]
    wait(jobs, timeout=BUDGET_S)
    out: list[str] = []
    for fn, job in zip(sources, jobs):
        try:
            if job.done():
                out += job.result()
        except Exception as exc:  # noqa: BLE001 — eine fehlende Quelle kürzt nur den Rückblick
            from app.audit.service import AuditService
            AuditService().log_warn(source="week_review", message=f"Wochenrückblick ohne {fn.__name__.strip('_')}: {type(exc).__name__}: {exc}")
    pool.shutdown(wait=False)
    return out


def facts(cfg: dict[str, Any], now: datetime, said: str = "") -> tuple[list[str], str]:
    first, last, which = period(now, said)
    return collect(SOURCES, cfg, first, last, now.tzinfo), which


def phrase(found: list[str], what: str, key: str, lead: str, end: str, banned: str = "") -> str:
    """Vom Sprachmodell erzählt oder als feste Fassung. ``banned``: Wörter, mit denen das Modell den Zeitraum verwechselt hätte."""
    from app.services import narration
    from .character import prompt_line
    system = ("Du bist Erika und erzählst einer Familie, was zu Hause war: freundlich, lebendig und mit einem kleinen Augenzwinkern. Du sprichst Deutsch. "
              "Verwende nur die Angaben, bewerte sie höchstens kurz und erfinde keine Gründe, Vergleiche oder Ereignisse. " + prompt_line())
    prompt = (f"Rückblick auf {what}. Angaben:\n" + "\n".join(f"- {f}" for f in found)
              + f"\nSchreib {'vier bis sechs' if len(found) > 3 else 'zwei bis vier'} Sätze zum Vorlesen, kurze Hauptsätze ohne „wobei“ und „während“, in denen alle Angaben vorkommen, Zahlen genau wie angegeben. Fließtext ohne Überschrift, Liste oder Emojis.")
    text = narration.generate(system, prompt, avoid=narration.recent(key, limit=2), max_tokens=300, timeout_seconds=20, with_time=False, angle="wie ein kurzer, netter Brief an die Familie") if len(found) > 1 else None
    if not text or len(text) < 60 or re.search(r"[*#\[\]]", text) or banned and re.search(banned, text, _I):
        return " ".join(x for x in (lead, *found, end) if x)
    narration.record(key, text, keep=3)
    return text


_LEAD = {"diese": ("Euer Wochenrückblick.", "Die Woche ist fast geschafft, hier kommt der Rückblick.", "Einmal zurückgeschaut auf diese Woche:"),
         "letzte": ("So war eure letzte Woche.", "Hier kommt der Rückblick auf die letzte Woche.")}
_END = ("Das war es von mir, macht es gut!", "Auf eine schöne neue Woche!", "So kann es weitergehen.")


def build(cfg: dict[str, Any] | None = None, now: datetime | None = None, said: str = "") -> str | None:
    """Fertiger Text oder None, wenn es nichts zu erzählen gibt."""
    from app.services import equipment
    from app.services.situation_service import now_local
    now = now or now_local()
    found, which = facts(cfg if cfg is not None else equipment.config(), now, said)
    if not found:
        return None
    return phrase(found, "die laufende, fast geschaffte Woche (sag „diese Woche“)" if which == "diese" else "die letzte Woche (sag „letzte Woche“)", KEY, random.choice(_LEAD[which]), random.choice(_END),
                  r"\b(?:letzte|vergangene|vorige)[nr]?\s+woche\b" if which == "diese" else r"\bdiese[rn]?\s+woche\b")


# „Was haben die Roboter diese Woche geschafft?“
_ROBOTS = re.compile(r"\b(?:was|wie\s+oft|wie\s+viel)\b.*\b(?:geschafft|gemacht|gesaugt|gewischt|geputzt|gereinigt|gearbeitet|gefahren)\b", _I)


def robots_week(text: str) -> str | None:
    said = said_week(text)
    if not said or not _ROBOTS.search(text) or len(text) > 100:
        return None
    from app.services import equipment, premium
    from app.services.situation_service import now_local
    cfg, low = equipment.config(), text.lower()
    named = [r for r in equipment.robots(cfg) if str(r.get("name") or "").lower() in low or str(r.get("name") or "").replace(" ", "").lower() in low]
    if not named and not re.search(r"\b(?:roboter|\w*sauger|\w*roboter|gesaugt|gewischt)\b", low):
        return None
    if not equipment.robots(cfg):
        return "Einen Saugroboter habe ich hier nicht eingerichtet."
    if not premium.has("week_review"):
        return premium.refusal("week_review")
    now = now_local()
    first, last, which = period(now, said)
    lines = _robots(cfg, first, last, now.tzinfo, [r["entity_id"] for r in named])
    return f"{which.capitalize()} Woche: {lines[0]}" if lines else f"{which.capitalize()} Woche habe ich keine Reinigung aufgezeichnet."


def due(cfg: dict[str, Any], now: datetime) -> bool:
    """Sonntags ab der eingestellten Uhrzeit, höchstens zwei Stunden später, einmal je Woche."""
    from app.database.db import get_connection, read_state
    plus = cfg.get("plus") or {}
    if now.weekday() != 6 or not plus.get("week_review", True):
        return False
    h, m = str(plus.get("week_review_time") or "18:30").split(":")
    late = now.hour * 60 + now.minute - (int(h) * 60 + int(m))
    if not 0 <= late < 120:
        return False
    with get_connection() as conn:
        return (read_state(conn, KEY, {}) or {}).get("sent") != now.date().isoformat()


def tick(cfg: dict[str, Any], now: datetime, announce: Any = None) -> str | None:
    from app.database.db import get_connection, read_state, write_state
    from app.services import premium
    if not premium.has("week_review") or not due(cfg, now):
        return None
    with get_connection() as conn:                  # vor dem Aufbau merken: lieber keinmal als zweimal
        kept = read_state(conn, KEY, {}) or {}
        write_state(conn, KEY, {**kept, "sent": now.date().isoformat()})
    text = build(cfg, now)
    if not text:
        return None
    from . import discover
    if new := discover.tip(cfg, remember=True):         # höchstens ein Tipp pro Woche, jeder nur einmal
        text += f" Und ein Tipp von mir: Sag doch mal {new}{'' if new.endswith('?“') else '.'}"
    if announce is None:
        from app.services.notification_service import NotificationService
        announce = lambda t: NotificationService().create_manual_notification(t, entity_id="week_review", title="Wochenrückblick")  # noqa: E731
    announce(text)
    return text


def handle(text: str) -> str | None:
    from . import day_review
    from . import discover
    from app.services import premium
    if said := day_review.handle(text):
        if premium.has("week_review"):
            discover.note("day")
        return said
    if said := robots_week(text):
        return said
    if not wanted(text):
        return None
    if not premium.has("week_review"):
        return premium.refusal("week_review")
    discover.note("week")
    return build(said=said_week(text)) or "Für einen Rückblick habe ich noch zu wenig aufgezeichnet. Frag mich in ein paar Tagen noch einmal."
