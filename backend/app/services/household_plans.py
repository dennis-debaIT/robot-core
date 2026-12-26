"""Reisen und Pläne der Familie: merken, was gesagt wurde, und nur das wiedergeben.

„Was machen wir an Weihnachten?“ beantwortete das Sprachmodell mit erfundenen Plänen. Fragen
nach eigenen Vorhaben beantwortet Erika deshalb selbst, aus dem Kalender und aus Reisen, die
jemand erwähnt hat („ich fahre vom 22.12. bis 24.12. nach Oslo“, „es kommen alle mit“).

Eine Reise liegt in ``system_state`` und verschwindet nach ihrem Ende. „Ich fahre …“ gehört nur
der Person selbst (könnte eine Überraschung sein); erst wenn alle oder jemand Bestimmtes
mitkommt, erfahren es auch diese Personen.
"""
from __future__ import annotations

import random
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

STATE_KEY = "household_trips"
MAX_TRIPS = 20
AMEND_MIN = 30          # so lange gilt „es kommen alle mit“ für die gerade genannte Reise
NEAR_DAYS = 7           # ab dann steht die Reise in jedem Gespräch
_I = re.IGNORECASE

WEEKDAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September",
          "Oktober", "November", "Dezember")
_MONTH_RE = "|".join(MONTHS)

# ------------------------------------------------------------------ Datum

_TOKEN = (rf"(?:(?P<d{{n}}>\d{{{{1,2}}}})\.\s?(?:(?P<m{{n}}>\d{{{{1,2}}}})\.?(?:\s?(?P<y{{n}}>\d{{{{4}}}}))?(?!\d)"
          rf"|(?P<mn{{n}}>{_MONTH_RE})(?:\s(?P<yn{{n}}>\d{{{{4}}}}))?)?"
          rf"|(?P<w{{n}}>heute|übermorgen|morgen|{'|'.join(WEEKDAYS)})(?=(?:abend|nachmittag|mittag|morgen|früh|s)?\b))")
_RANGE = re.compile(rf"\b(?:(?:von|vom|ab)\s+)?{_TOKEN.format(n=1)}(?:\s+(?:früh|abend|mittag))?\s*(?:-|–|bis(?:\s+(?:zum|einschließlich))?)\s*"
                    rf"{_TOKEN.format(n=2)}", _I)
_SINGLE = re.compile(rf"\b{_TOKEN.format(n=1)}", _I)


def _resolve(m: re.Match[str], n: int, today: date, after: date | None = None) -> date | None:
    g = m.groupdict()
    word = (g[f"w{n}"] or "").lower()
    if word:
        base = {"heute": 0, "morgen": 1, "übermorgen": 2}.get(word)
        if base is not None:
            return today + timedelta(days=base)
        ref = after or today
        ahead = ([w.lower() for w in WEEKDAYS].index(word) - ref.weekday()) % 7
        return ref + timedelta(days=ahead or 7)
    month = int(g[f"m{n}"]) if g[f"m{n}"] else \
        [x.lower() for x in MONTHS].index(g[f"mn{n}"].lower()) + 1 if g[f"mn{n}"] else None
    if month is None:
        return None                     # nur „22.“ → ergibt sich beim Bereich aus dem Ende
    year = g[f"y{n}"] or g[f"yn{n}"]
    try:
        d = date(int(year) if year else today.year, month, int(g[f"d{n}"]))
        if not year and d < today - timedelta(days=14):
            d = d.replace(year=d.year + 1)
    except ValueError:
        return None
    return d


def date_range(text: str, today: date) -> tuple[date, date] | None:
    """„vom 22. bis 24.12.“, „22.12 - 24.12“, „von heute bis Donnerstag“."""
    m = _RANGE.search(text or "")
    if not m:
        return None
    start = _resolve(m, 1, today)
    end = _resolve(m, 2, today, start)
    if start is None and end is not None and m.group("d1"):
        day = int(m.group("d1"))
        try:
            start = end.replace(day=day)
            if start > end:             # „vom 28. bis 3. Januar“
                start = (end.replace(day=1) - timedelta(days=1)).replace(day=day)
        except ValueError:
            return None
    if start is None or end is None:
        return None
    if end < start:
        try:
            end = end.replace(year=end.year + 1)
        except ValueError:
            return None
    return (start, end) if (end - start).days <= 60 else None


def single_day(text: str, today: date) -> date | None:
    for m in _SINGLE.finditer(text or ""):
        if d := _resolve(m, 1, today):
            return d
    return None


# ---------------------------------------------------------------- Reisen

_GO = re.compile(r"\b(?:ich|wir)\s+(?:\w+\s+){0,2}?(?:fahre|fahren|fliege|fliegen|reise|reisen|verreise|verreisen)\b"
                 r"|\b(?:fahre|fahren|fliege|fliegen|reise|reisen|verreise|verreisen)\s+(?:ich|wir)\b"
                 r"|\b(?:ich|wir)\s+(?:bin|sind|gehe|gehen|mache|machen)\b.*\b(?:urlaub|verreist|unterwegs|kreuzfahrt)\b"
                 r"|\b(?:mein|unser)e?n?\s+(?:reise|urlaub|trip|flug|kreuzfahrt)\b", _I)
_UNSURE = re.compile(r"\b(?:nicht|kein\w*|vielleicht|eventuell|würd\w*|könnt\w*|möcht\w*|wollt\w*|wenn|falls|überleg\w*|früher|damals|letzte\w*)\b", _I)
_DEST = re.compile(r"\b(?:nach|in\s+den|in\s+die|in|auf|an\s+die|an\s+den)\s+([A-ZÄÖÜ][\wäöüß\-]+(?:\s+[A-ZÄÖÜ][\wäöüß\-]+)?)")
_NOT_PLACE = frozenset((*WEEKDAYS, *MONTHS, "Urlaub", "Ordnung", "Zukunft", "Ruhe", "Hause", "Arbeit", "Büro", "Schule",
                        "Minuten", "Stunden", "Tagen", "Wochen", "Reise", "Deutsch"))
_ALL = re.compile(r"\b(?:alle|allesamt|zu\s+(?:viert|fünft|sechst))\b.*\b(?:mit|zusammen|dabei|gemeinsam)\b|\balle\s+(?:zusammen|gemeinsam)\b"
                  r"|\bwir\b.*\balle\b|\b(?:ganze|gesamte)\s+familie\b|\bmit\s+(?:der|meiner|unserer)\s+(?:ganzen\s+)?familie\b", _I)
_ALONE = re.compile(r"\b(?:ich\b.*\balleine?|alleine?\b.*\bich|ohne\s+(?:euch|die\s+anderen|die\s+familie))\b", _I)
_CANCEL = re.compile(r"\b(?:reise|fahrt|urlaub|trip|kreuzfahrt|flug)\b.*\b(?:fällt\s+aus|abgesagt|storniert|findet\s+nicht\s+statt|gestrichen)\b"
                     r"|\b(?:fahre|fahren|fliege|fliegen|verreise|verreisen)\s+(?:ich|wir)\s+(?:nun\s+|jetzt\s+)?doch\s+nicht\b"
                     r"|\b(?:ich|wir)\s+(?:fahre|fahren|fliege|fliegen|verreise|verreisen)\s+(?:nun\s+|jetzt\s+)?doch\s+nicht\b", _I)
_JOIN = re.compile(r"\b(?:mit|dabei)\b", _I)


def _names() -> list[str]:
    from app.integrations.robot_core import RobotCore
    return RobotCore._person_names()


def _sentences(text: str) -> list[str]:
    # nicht nach Zahlen trennen („22.12. bis 24.12.“)
    return [s for s in re.split(r"(?<=[^\d][.!?])\s+", text or "") if s.strip()]


def _companions(text: str, person: str, names: list[str]) -> Any:
    """"alle", Liste von Namen oder None (nichts dazu gesagt)."""
    if _ALL.search(text):
        return "alle"
    if _JOIN.search(text) and not _UNSURE.search(text):
        found = [n for n in names if n.lower() != person.lower() and re.search(rf"\b{re.escape(n)}\b", text, _I)]
        if found:
            return found
    return None


def apply_message(trips: list[dict[str, Any]], person: str, message: str, now: datetime, today: date,
                  names: list[str]) -> bool:
    """Trägt eine Äußerung in die Reiseliste ein. True, wenn sich etwas geändert hat."""
    own = [t for t in trips if t["person"].lower() == person.lower()]
    recent = max((t for t in own if now - datetime.fromisoformat(t["touched"]) <= timedelta(minutes=AMEND_MIN)),
                 key=lambda t: t["touched"], default=None)
    if _CANCEL.search(message):
        named = [t for t in own if t["dest"].lower() in message.lower()]
        gone = named or ([recent] if recent else own if len(own) == 1 else [])
        for t in gone:
            trips.remove(t)
        return bool(gone)
    statements = [s for s in _sentences(message) if not s.rstrip().endswith("?")]
    said = " ".join(statements)
    changed = False
    go = next((s for s in statements if _GO.search(s) and not _UNSURE.search(s)), None)
    place = lambda s: next((d for d in reversed(_DEST.findall(s)) if d.split()[0] not in _NOT_PLACE), None)  # noqa: E731
    dest = (place(go) or place(message)) if go else None
    trip = None
    if go and dest:
        trip = next((t for t in own if t["dest"].lower() == dest.lower()), None)
        span = date_range(go, today)
        day = None if span else single_day(go, today)
        if span and span[1] >= today:
            if trip is None:
                trip = {"person": person, "dest": dest, "with": None}
                trips.append(trip)
            trip.update(start=span[0].isoformat(), end=span[1].isoformat(), touched=now.isoformat())
            changed = True
        elif trip is None and day and day >= today:
            trip = {"person": person, "dest": dest, "with": None, "start": day.isoformat(), "end": None,
                    "touched": now.isoformat()}
            trips.append(trip)
            changed = True
        elif trip is not None:
            trip["touched"] = now.isoformat()
            changed = True
        if trip is not None and not trip.get("with") and re.search(r"\bwir\b", go, _I):
            trip["with"] = "wir"
            changed = True
    target = trip or recent
    if target is not None and said:
        if _ALONE.search(said):
            target["with"], changed = [], True
        elif (who := _companions(said, person, names)) is not None:
            old = target.get("with")
            target["with"] = who if who == "alle" or not isinstance(old, list) else sorted({*old, *who})
            changed = True
    if changed and len(trips) > MAX_TRIPS:
        del trips[:len(trips) - MAX_TRIPS]
    return changed


def _last_day(trip: dict[str, Any]) -> date:
    # Rückkehr unbekannt: nur kurz behalten
    return date.fromisoformat(trip["end"]) if trip.get("end") else date.fromisoformat(trip["start"]) + timedelta(days=1)


def _allowed(person: str | None) -> bool:
    try:
        from app.modules.threads import service as ts
    except ImportError:                 # Edition ohne dieses Modul
        return bool(person)
    return bool(person) and ts.enabled() and ts.person_enabled(person)


def _load(today: date) -> list[dict[str, Any]]:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        trips = read_state(conn, STATE_KEY, None)
    if not isinstance(trips, list):
        trips = _seed(today)
    return [t for t in trips if isinstance(t, dict) and t.get("start") and _last_day(t) >= today]


def _save(trips: list[dict[str, Any]]) -> None:
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, STATE_KEY, trips)


def _seed(today: date) -> list[dict[str, Any]]:
    """Beim ersten Mal: schon erwähnte Reisen aus den letzten 30 Tagen übernehmen."""
    from app.database.db import get_connection
    from app.services.situation_service import local_tz
    since = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    with get_connection() as conn:
        rows = conn.execute("SELECT person_name, message, created_at FROM conversation_messages WHERE role='user'"
                            " AND coalesce(person_name,'')<>'' AND created_at >= ? ORDER BY id", (since,)).fetchall()
    trips: list[dict[str, Any]] = []
    names, allowed = _names(), {}
    for r in rows:
        person = r["person_name"]
        if allowed.setdefault(person, _allowed(person)):
            at = datetime.fromisoformat(r["created_at"])
            at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
            apply_message(trips, person, r["message"], at, at.astimezone(local_tz()).date(), names)
    trips = [t for t in trips if _last_day(t) >= today]
    _save(trips)
    return trips


def _today() -> date:
    from app.services.situation_service import now_local
    return now_local().date()


def observe(person: str | None, message: str) -> None:
    """Aus jeder Äußerung lernen (Aufruf in ``RobotCore._learn_from_interaction``)."""
    if not _allowed(person):
        return
    today = _today()
    trips = _load(today)
    if apply_message(trips, str(person), message, datetime.now(timezone.utc), today, _names()):
        _save(trips)


def visible_trips(person: str | None, today: date | None = None) -> list[dict[str, Any]]:
    if not person:
        return []
    low = person.lower()

    def sees(t: dict[str, Any]) -> bool:
        who = t.get("with")
        return t["person"].lower() == low or who == "alle" or isinstance(who, list) and low in (n.lower() for n in who)
    return sorted((t for t in _load(today or _today()) if sees(t)), key=lambda t: t["start"])


# ------------------------------------------------------------ Formulieren

def _day(d: date, today: date) -> str:
    near = {0: "heute", 1: "morgen", 2: "übermorgen"}.get((d - today).days)
    return near or f"am {WEEKDAYS[d.weekday()]}, dem {d.day}. {MONTHS[d.month - 1]}"


def _span(t: dict[str, Any]) -> str:
    a = date.fromisoformat(t["start"])
    if not t.get("end"):
        return f"ab {a.day}. {MONTHS[a.month - 1]}"
    b = date.fromisoformat(t["end"])
    first = f"{a.day}." if (a.month, a.year) == (b.month, b.year) else f"{a.day}. {MONTHS[a.month - 1]}"
    return f"am {b.day}. {MONTHS[b.month - 1]}" if a == b else f"vom {first} bis {b.day}. {MONTHS[b.month - 1]}"


def _join(items: list[str]) -> str:
    return " und ".join(items) if len(items) < 3 else ", ".join(items[:-1]) + " und " + items[-1]


def _who(t: dict[str, Any], person: str) -> tuple[str, bool]:
    """(„ihr alle“ / „ihr“ / „du“, Mehrzahl?)"""
    who = t.get("with")
    if who == "alle":
        return "ihr alle", True
    if who == "wir":
        return "ihr", True
    if isinstance(who, list) and who:
        others = [n for n in [t["person"], *who] if n.lower() != person.lower()]
        return f"du und {_join(others)}", True
    return "du", False


def prompt_line(person: str | None, related: bool, today: date | None = None) -> str:
    """Zeile fürs Sprachmodell: laufende und baldige Reisen immer, spätere nur beim Thema."""
    today = today or _today()
    out = []
    for t in visible_trips(person, today)[:3]:
        start = date.fromisoformat(t["start"])
        if not related and (start - today).days > NEAR_DAYS:
            continue
        who = t.get("with")
        names = {"alle": "alle aus dem Haushalt", "wir": f"{t['person']} und Begleitung"}.get(who) if isinstance(who, str) \
            else _join([t["person"], *who]) if who else t["person"]
        state = "läuft gerade" if start <= today else f"beginnt {_day(start, today)}"
        back = f", zurück {_day(date.fromisoformat(t['end']), today)}" if t.get("end") else ", Rückkehr unbekannt"
        out.append(f"{t['dest']} {_span(t)} ({state}{back}); es reisen: {names}")
    return "REISE: " + ". ".join(out) + "." if out else ""


# ------------------------------------------------------- Fragen nach Plänen

_WE = r"(?:ich|wir|uns|mir|bei\s+uns)"
_WHAT = re.compile(rf"\bwas\s+(?:machen|mache|unternehmen|planen)\s+{_WE}\b"
                   rf"|\bwas\s+(?:haben|habe)\s+{_WE}\b.*\b(?:vor|geplant)\b|\bwas\s+(?:ist|steht|liegt)\b.*\b(?:geplant\b|an\W*$)"
                   rf"|\b(?:haben|habe)\s+{_WE}\b.*\b(?:vor|geplant|pläne)\b|\bwelche\s+pläne\b|\b(?:steht|liegt)\b.*\ban\W*$"
                   rf"|\bwas\s+(?:haben|habe)\s+{_WE}\b", _I)
_ADVICE = re.compile(r"\b(?:könn\w*|soll\w*|würde\w*|essen|abendessen|mittagessen|kochen|schenk\w*|falls|wenn|mit\s+(?:dem|der|den)|gegen|idee\w*|falsch|gemacht|erzählt|gesagt|gefragt|bekommen|gekriegt|gekauft|vergessen)\b", _I)
_BACK = re.compile(rf"\bwann\s+(?:sind|bin|kommen|komme|kehren|kehre|fahren|fahre|fliegen|fliege)\s+{_WE}\b.*"
                   r"\b(?:zurück|heim|zu\s*hause|nach\s*hause|daheim|wieder\s+da)\b"
                   rf"|\bwie\s+lange\s+(?:sind|bin|bleiben|bleibe)\s+{_WE}\b.*\b(?:weg|unterwegs|verreist|dort|da|fort|in\s+\w+)\b", _I)
_LEAVE = re.compile(rf"\bwann\s+(?:fahren|fahre|fliegen|fliege|reisen|reise|verreisen|verreise)\s+{_WE}\b"
                    r"|\bwann\s+(?:geht|ist|beginnt|startet)\b.*\b(?:urlaub|reise|kreuzfahrt|trip)\b", _I)
_WHERE = re.compile(rf"\bwohin\s+(?:fahren|fahre|fliegen|fliege|reisen|reise|verreisen|geht\s+(?:es|unsere|die))\b", _I)
_WHO = re.compile(r"\bwer\s+(?:kommt|fährt|fliegt|reist|ist)\b.*\b(?:mit|dabei)\b", _I)
_TRAVEL_EVENT = re.compile(r"urlaub|kreuzfahrt|reise|flug|ferienhaus|hotel|fähre|city\s*trip", _I)
_HOLIDAY_TITLE = re.compile(r"^(?:heiligabend|heiliger abend|\d?\.?\s*(?:erster|zweiter)?\s*weihnacht\w*(?:feiertag|tag)?|weihnachten|silvester|neujahr\w*|"
                            r"karfreitag|ostern|oster(?:sonntag|montag)|pfingst\w*)$", _I)


def _easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    d = (19 * a + b - b // 4 - ((b - (b + 8) // 25 + 1) // 3) + 15) % 30
    e = (32 + 2 * (b % 4) + 2 * (c // 4) - d - (c % 4)) % 7
    f = d + e - 7 * ((a + 11 * d + 22 * e) // 451) + 114
    return date(year, f // 31, f % 31 + 1)


def period(text: str, today: date) -> tuple[date, date, str, bool] | None:
    """(erster Tag, letzter Tag, „an Weihnachten“, besonderer Tag?)"""
    low = " ".join((text or "").lower().split())

    def feast(make: Any, name: str) -> tuple[date, date, str, bool]:
        a, b = make(today.year)
        if b < today:
            a, b = make(today.year + 1)
        return a, b, name, True
    rules: tuple[tuple[str, Any, str], ...] = (
        (r"heilig\s?abend|heiligen abend", lambda y: (date(y, 12, 24),) * 2, "an Heiligabend"),
        (r"(?:ersten|1\.)\s*(?:weihnachts)?feiertag|(?:ersten|1\.) weihnachtstag", lambda y: (date(y, 12, 25),) * 2, "am ersten Weihnachtstag"),
        (r"(?:zweiten|2\.)\s*(?:weihnachts)?feiertag|(?:zweiten|2\.) weihnachtstag", lambda y: (date(y, 12, 26),) * 2, "am zweiten Weihnachtstag"),
        (r"zwischen den (?:jahren|feiertagen|tagen)", lambda y: (date(y, 12, 27), date(y, 12, 30)), "zwischen den Jahren"),
        (r"weihnacht|feiertag", lambda y: (date(y, 12, 24), date(y, 12, 26)), "an Weihnachten"),
        (r"silvester|sylvester", lambda y: (date(y, 12, 31),) * 2, "an Silvester"),
        (r"neujahr", lambda y: (date(y, 1, 1),) * 2, "an Neujahr"),
        (r"\bostern|\bosterwochenende", lambda y: (_easter(y) - timedelta(days=2), _easter(y) + timedelta(days=1)), "an Ostern"),
        (r"pfingst", lambda y: (_easter(y) + timedelta(days=48), _easter(y) + timedelta(days=50)), "an Pfingsten"),
    )
    for pattern, make, name in rules:
        if re.search(pattern, low):
            return feast(make, name)
    if span := date_range(text, today):
        a, b = span
        return a, b, f"vom {a.day}.{a.month}. bis {b.day}.{b.month}.", True
    monday = today - timedelta(days=today.weekday())
    if "wochenende" in low:
        off = 7 if re.search(r"nächste\w* wochenende", low) and today.weekday() < 5 else 0
        return max(today, monday + timedelta(days=5 + off)), monday + timedelta(days=6 + off), \
            "am nächsten Wochenende" if off else "am Wochenende", False
    if re.search(r"(?:nächste|kommende)\w? woche", low):
        return monday + timedelta(days=7), monday + timedelta(days=13), "nächste Woche", False
    if re.search(r"diese\w? woche", low):
        return today, monday + timedelta(days=6), "diese Woche", False
    if m := re.search(r"\bam\s+(\d{1,2})\.(?!\s*\d)(?!\s*(?:jan|feb|mär|apr|mai|jun|jul|aug|sep|okt|nov|dez|advent|geburtstag))", low):
        # „Was steht am 27. an?“ → der nächste 27.
        for ahead in range(0, 62):
            d = today + timedelta(days=ahead)
            if d.day == int(m.group(1)):
                return d, d, _day(d, today), True
    if d := single_day(text, today):
        return d, d, _day(d, today), bool(re.search(r"\d", low))
    return None


def calendar_events(first: date, last: date, today: date) -> tuple[list[tuple[date, date, str, str]], bool]:
    """([(erster Tag, letzter Tag, Uhrzeit, Titel)], Kalender erreichbar?) — auch Mehrtagestermine, die hineinreichen."""
    from app.search.providers.homeassistant import HomeAssistantProvider
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.summary_service import spoken_title
    cfg = IntegrationConfigService().get_config().get("calendar") or {}
    if not cfg.get("enabled", True):
        return [], True
    ha = HomeAssistantProvider()
    raw = ha.get_events_upcoming(days=max(1, min(370, (last - today).days + 2)),
                                 selected_calendars=[c for c in (cfg.get("selected_calendars") or []) if c] or None)
    out: list[tuple[date, date, str, str]] = []
    for ev in raw:
        s, e = ev.get("start") or {}, ev.get("end") or {}
        try:
            if s.get("dateTime"):
                begin, clock = date.fromisoformat(s["dateTime"][:10]), s["dateTime"][11:16]
                end = date.fromisoformat((e.get("dateTime") or s["dateTime"])[:10])
            else:
                begin, clock = date.fromisoformat(s["date"][:10]), ""
                end = max(begin, date.fromisoformat((e.get("date") or s["date"])[:10]) - timedelta(days=1))
        except (KeyError, ValueError):
            continue
        title = spoken_title(str(ev.get("summary") or "").strip())
        if not title or end < first or begin > last or _HOLIDAY_TITLE.match(re.sub(r"\s*\(.*?\)\s*$", "", title)):
            continue
        if (item := (begin, end, clock, title)) not in out:
            out.append(item)
    return sorted(out, key=lambda x: (x[0], x[2])), bool(getattr(ha, "last_fetch_ok", True))


def _event_text(ev: tuple[date, date, str, str], first: date, last: date, today: date) -> str:
    begin, end, clock, title = ev
    if begin != end:
        return f"{title} (bis {_day(end, today).removeprefix('am ')})"
    when = f"um {clock} Uhr " if clock else ""
    return f"{'' if first == last else WEEKDAYS[begin.weekday()] + ' '}{when}{title}"


_NOTHING = ("{P} steht noch nichts im Kalender. Habt ihr schon etwas vor?",
            "{P} weiß ich noch von keinen Plänen. Was habt ihr denn vor?",
            "Dazu steht nichts im Kalender. Habt ihr {p} schon etwas geplant?")
_NO_TRIP = ("Von einer Reise weiß ich gerade nichts, und im Kalender finde ich auch keine. Erzähl mir gern davon.",
            "Dazu hast du mir noch nichts gesagt, und im Kalender steht keine Reise. Wohin geht es denn?")
_NO_CAL = "Ich komme gerade nicht an euren Kalender, deshalb kann ich dir das nicht sicher sagen."


def asks_about_plans(text: str) -> str | None:
    """'back' | 'leave' | 'where' | 'who' | 'what' oder None."""
    t = " ".join((text or "").split())
    if _BACK.search(t):
        return "back"
    for kind, rx in (("where", _WHERE), ("leave", _LEAVE), ("who", _WHO)):
        if rx.search(t):
            return kind
    return "what" if _WHAT.search(t) and not _ADVICE.search(t) else None


def _trip_answer(kind: str, person: str, today: date, text: str) -> str | None:
    trips = visible_trips(person, today)
    named = [t for t in trips if t["dest"].lower() in text.lower()]
    if kind == "who":
        if not trips:
            return None                     # „wer kommt mit zum Einkaufen?“
        t = (named or trips)[0]
        who = t.get("with")
        if who == "alle":
            return f"Nach {t['dest']} kommen alle mit: {_join(_names())}."
        if isinstance(who, list) and who:
            return f"Nach {t['dest']} reisen {_join([t['person'], *who])}."
        return f"Wer mit nach {t['dest']} kommt, hast du mir noch nicht gesagt."
    if named or trips:
        t = (named or trips)[0]
        who, plural = _who(t, person)
        start = date.fromisoformat(t["start"])
        end = date.fromisoformat(t["end"]) if t.get("end") else None
        if kind == "back":
            if end is None:
                # Rückkehr nicht gesagt, aber vielleicht im Kalender („Kreuzfahrt“ bis Donnerstag)
                events, _ = calendar_events(start, start + timedelta(days=21), today)
                if ev := next((e for e in events if _TRAVEL_EVENT.search(e[3]) and e[0] <= start and e[1] > e[0]), None):
                    return f"Im Kalender steht „{ev[3]}“ bis {_day(ev[1], today).removeprefix('am ')}."
                return f"Wann {who} aus {t['dest']} zurückkomm{'t' if plural else 'st'}, hast du mir noch nicht gesagt."
            return f"{who[0].upper()}{who[1:]} komm{'t' if plural else 'st'} {_day(end, today)} aus {t['dest']} zurück."
        if start <= today:
            seid = "seid" if plural else "bist"
            return f"{who[0].upper()}{who[1:]} {seid} schon unterwegs: {t['dest']}, {_span(t)}."
        return f"Nach {t['dest']} geht es {_day(start, today)}" + (f", {_span(t)}." if end else ".")
    events, ok = calendar_events(today, today + timedelta(days=120), today)
    ev = next((e for e in events if _TRAVEL_EVENT.search(e[3])), None)
    if ev is None:
        return random.choice(_NO_TRIP) if ok else _NO_CAL
    begin, end, _, title = ev
    if kind == "back":
        return f"Im Kalender steht „{title}“" + (f" bis {_day(end, today).removeprefix('am ')}." if begin != end else
                                                 f" nur {_day(begin, today)} eingetragen. Wann ihr zurück seid, steht dort nicht.")
    return f"Im Kalender steht „{title}“ {_day(begin, today)}" + (f" bis {_day(end, today).removeprefix('am ')}." if begin != end else ".")


def answer(person: str | None, text: str, today: date | None = None) -> str | None:
    """Antwort auf eine Frage nach eigenen Plänen — nur aus Kalender und Gemerktem. None = nicht zuständig."""
    kind = asks_about_plans(text)
    if not kind:
        return None
    today = today or _today()
    if kind != "what":
        return _trip_answer(kind, person or "", today, text)
    when = period(text, today)
    if when is None:
        return None
    first, last, label, _special = when
    out = []
    trips = [t for t in visible_trips(person, today) if date.fromisoformat(t["start"]) <= last and _last_day(t) >= first]
    for t in trips[:2]:
        who, plural = _who(t, person or "")
        out.append(f"{who[0].upper()}{who[1:]} {'seid' if plural else 'bist'} {_span(t)} in {t['dest']}.")
    events, ok = calendar_events(first, last, today)
    if events:
        shown = [_event_text(e, first, last, today) for e in events[:4]]
        more = f" und {len(events) - 4} weitere Termine" if len(events) > 4 else ""
        out.append(f"{'Außerdem steht' if out else label[0].upper() + label[1:] + ' steht'} im Kalender: {', '.join(shown)}{more}.")
    elif not ok and not out:
        return _NO_CAL
    if not out:
        big = "Für " + label[3:] if label.startswith("an ") else label[0].upper() + label[1:]
        return random.choice(_NOTHING).format(P=big, p=label)
    return " ".join(out)


_THEME = re.compile(r"\b(?:weihnacht\w*|heiligabend|feiertag\w*|silvester|neujahr|ostern|pfingst\w*|urlaub\w*|ferien|reise\w*|verreis\w*|kreuzfahrt|"
                    r"vorhaben|pläne|geplant|unternehmen|unterwegs|zurück|zu\s?hause|wochenende|koffer|packen)\b", _I)


def is_theme(text: str) -> bool:
    return bool(_THEME.search(text or ""))


PLAN_RULE = ("PLÄNE: Was die Familie vorhat, weißt du nur, wenn es unter REISE oder LAGE steht oder im Gespräch gesagt wurde. "
             "Denke dir keine Pläne, Gäste oder Essen aus. Sag sonst, dass du davon nichts weißt, und frag nach.")
