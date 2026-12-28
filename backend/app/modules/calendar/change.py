"""Termine per Sprache verschieben, löschen und mit einer Erinnerung versehen, ohne Sprachmodell.

„Verschieb den Zahnarzt auf Freitag um 10“ · „Lösch den Friseur morgen“ · „Erinnere mich eine Stunde vor dem Zahnarzt“

Gelöscht wird nur nach einem Ja. Passen mehrere Termine, fragt Erika nach; bei einer Serie
geht es immer nur um den einen Termin. „Doch nicht“ macht die letzte Änderung rückgängig.
"""
from __future__ import annotations

import re
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Callable

from . import extras, overlap

_I = re.IGNORECASE
TTL_S = 120
_LEAD = re.compile(r"^\W*(?:erika\W+)?(?:(?:bitte|mal|hey|ok(?:ay)?|und|dann|also|du|mir|kannst\s+du|könntest\s+du|würdest\s+du|ich\s+(?:möchte|will|muss)|wir\s+(?:möchten|wollen|müssen))\b[\s,]*)*", _I)
_NOT = re.compile(r"\b(?:wecker|timer|erinnerung\w*|licht\w*|liste|einkauf\w*|noti[zt]\w*|auftrag|aufträge|erzähl\w*|schrank|sofa|tisch|fliesen|kabel|abo\w*|bestellung|"
                  r"heizung|temperatur|lautstärke|musik|radio|szene|roboter|sauger|aufgabe\w*|punkte?|passwort|namen?|farbe)\b", _I)
_MOVE_V = r"(?:verschieb|verleg|änder)\w*"
_MOVE = re.compile(rf"^{_MOVE_V}\s+(?P<a>.+)$|^(?:leg|setz)\w*\s+(?P<c>.+\btermin\b.+)$|^(?P<b>.+?)\s+(?:zu\s+)?(?:verschieben|verlegen|umlegen|ändern)$", _I)
_DROP = re.compile(r"^(?:lösch|streich|entfern|storni)\w*\s+(?P<a>.+)$|^(?P<b>.+?)\s+(?:löschen|streichen|entfernen|absagen|stornieren)$|^sag\w*\s+(?P<c>.+?)\s+ab$|^nimm\s+(?P<d>.+\bkalender\b.*)$", _I)
_OFF = re.compile(r"^\W*(?:erika\W+)?(?:(?:der|die|das|mein\w*|unser\w*)\s+)?(?P<x>.+?)\s+(?:fällt\s+(?:leider\s+)?aus|(?:ist|wurde)\s+(?:leider\s+)?(?:abgesagt|gestrichen))\W*$", _I)
_LATER = re.compile(r"\b(?:um\s+)?(?P<n>\d{1,3}|[a-zäöüß]+(?:\s+halbe)?)\s*(?P<u>minuten?|stunden?|tage?n?|wochen?|viertelstunde)\s+(?P<w>später|früher|nach\s+hinten|nach\s+vorne?|eher|vor)\b", _I)
_REMIND = re.compile(r"^erinner\w*\s+(?:(?:bitte|mal)\s+)*(?P<who>\w+)\s+(?:(?:bitte|mal)\s+)*(?:(?P<n>.+?)\s+)?(?:vor|vorher\s+an)\s+(?P<x>(?!an\b|um\b).+)$", _I)
_CAL = re.compile(r"\b(?:aus|in|im)\s+(?:dem\s+|meinem\s+|unserem\s+)?(?:\w*kalender)\b", _I)
_SMALL = {"den", "die", "das", "der", "dem", "des", "mein", "meine", "meinen", "meinem", "meiner", "unser", "unsere", "unseren", "unserem", "unserer", "termin", "termine", "kalendereintrag",
          "eintrag", "beim", "bei", "mit", "zum", "zur", "an", "am", "um", "von", "vom", "für", "auf", "im", "in", "bitte", "mal", "doch", "noch", "wieder", "nächsten", "nächste", "uhr", "einen", "eine",
          "ein", "kommenden", "kommende", "diesen", "diese", "heutigen", "morgigen", "ersten", "zweiten", "letzten"}
_WDAY = re.compile(r"^\W*(?:den\s+|am\s+)?(?P<d>montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)\b", _I)
_pending: dict[str, dict[str, Any]] = {}
_undo: dict[str, tuple[float, Callable[[], str]]] = {}
_made: dict[str, list[dict[str, Any]]] = {}        # die zuletzt per Sprache eingetragenen Termine je Person
_lock = threading.Lock()


# ── Termine finden ──────────────────────────────────────────────────────────

def _now() -> datetime:
    from app.services import time_parse_de as T
    return T.now_local()


def _day_of(ev: dict[str, Any]) -> date:
    at = overlap.local(ev)
    return at.date() if at else date.fromisoformat(extras.start_of(ev)[:10])


def _title(ev: dict[str, Any]) -> str:
    return " ".join(str(ev.get("summary") or "Termin").split())


def spoken(ev: dict[str, Any], today: date) -> str:
    """„am Freitag, 8.1. um 10:00 Uhr“"""
    names = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
    day, at = _day_of(ev), overlap.local(ev)
    word = {0: "heute", 1: "morgen", 2: "übermorgen"}.get((day - today).days) or f"am {names[day.weekday()]}, {day.day}.{day.month}."
    return f"{word} um {at:%H:%M} Uhr" if at else f"{word} (ganztägig)"


def _when(text: str, today: date) -> tuple[date | None, tuple[int, int] | None, str]:
    """(Tag, Uhrzeit, Rest ohne die Zeitangaben)"""
    from app.services import date_de, time_parse_de as T
    plain = date_de.plain(text, today)
    day = None
    if hit := date_de.find(plain, today):
        day, plain = hit[0], f"{plain[:hit[2][0]]} {plain[hit[2][1]:]}"
    seen = T.parse_when(plain)
    if day is None and seen.day_offset is not None and T._find_days(plain, today.weekday())[0]:     # „um 20 Uhr“ allein nennt keinen Tag
        day = today + timedelta(days=seen.day_offset)
    probe = T.parse_when(f"übermorgen {plain}") if day is None or hit else seen
    clock = (probe.at.hour, probe.at.minute) if probe.at is not None and not probe.unsupported else None
    return day, clock, " ".join(T.strip_time_expressions(plain).split())


def _words(term: str) -> list[str]:
    out = []
    for w in re.findall(r"[\wäöüß]{2,}", term.lower()):
        w = re.sub(r"(?<=\w{3})termins?$", "", w)
        if w not in _SMALL:
            out.append(w)
    return out


def search(term: str, now: datetime) -> tuple[list[dict[str, Any]] | None, bool]:
    """(passende kommende Termine, wurde überhaupt etwas Bestimmtes genannt). None: Kalender antwortet nicht."""
    from importlib import import_module
    same = import_module("app.skills.061_calendar_ask")._same
    today = now.date()
    day, clock, rest = _when(term, today)
    words = _words(rest)
    if not words and day is None and clock is None:
        return [], False
    found = overlap.between(day or today, day or today + timedelta(days=365))
    if found is None:
        return None, True
    out, series = [], set()
    for ev in found:
        start, end = overlap.local(ev), overlap.local(ev, "end")
        if day and _day_of(ev) != day or end and end < now or clock and (not start or (start.hour, start.minute) != clock):
            continue
        tokens = re.findall(r"[\wäöüß]+", _title(ev).lower())
        if not all(any(same(w, t) for t in tokens) for w in words) or not words and not start:
            continue
        uid = ev.get("uid")
        if uid and uid in series:
            continue                    # von einer Serie zählt der nächste Termin
        series.add(uid)
        out.append(ev)
    return out, True


def _may(ev: dict[str, Any]) -> bool:
    from . import events
    try:
        return bool(ev.get("uid")) and bool(events._need(ev["_entity_id"], events.DELETE | events.CREATE))
    except events.CalendarError:
        return False


# ── Ausführen ───────────────────────────────────────────────────────────────

def _ref(ev: dict[str, Any]) -> dict[str, Any]:
    return {"entity_id": ev["_entity_id"], "uid": ev["uid"], "recurrence_id": str(ev.get("recurrence_id") or ""), "old_start": extras.start_of(ev), "scope": "one"}


def _form(ev: dict[str, Any]) -> dict[str, Any]:
    timed = overlap.local(ev) is not None
    end = extras.start_of(ev, "end")
    if not timed and end:
        end = (date.fromisoformat(end[:10]) - timedelta(days=1)).isoformat()
    return {"title": _title(ev), "all_day": not timed, "start": extras.start_of(ev), "end": end,
            "location": ev.get("location") or "", "description": ev.get("description") or ""}


def _push() -> None:
    from . import events
    threading.Thread(target=events.push_now, daemon=True).start()


# „den Termin, den du gerade erstellt hast“ · „den eben eingetragenen Termin“ · „den Termin von eben“
_DONE_W = r"(?:erstellt|eingetragen|angelegt|hinzugefügt|gemacht|gespeichert|eingefügt|notiert)"
_JUST = r"(?:gerade\s+eben|gerade|eben|soeben|grad|vorhin|zuletzt|jetzt|neu|frisch)"
_FROM_ME = re.compile(rf",?\s*\b(?:den|der|die|das|was|welchen)\s+(?:du|ich|wir)\s+(?:(?!\bund\b)[\wäöüß]+\s+){{0,4}}?{_DONE_W}(?:\s+(?:hast|habe|hab|haben))?\b"
                      rf"|\b(?:{_JUST}\s+)?{_DONE_W}en\b|\bvon\s+(?:gerade\s+eben|gerade|eben|vorhin)\b|\b{_JUST}\b", _I)
_ONE_BEFORE = re.compile(r"\b(?:vorletzte[nr]?|davor|vorherige[nr]?)\b", _I)


def note(person: str | None, entity: str, title: str, start: str, series: bool = False) -> None:
    """Merkt sich einen eingetragenen Termin, damit „lösch den, den du gerade erstellt hast“ ihn findet."""
    with _lock:
        rows = _made.setdefault((person or "").lower(), [])
        rows.append({"at": time.monotonic(), "entity": entity, "title": title, "start": start, "series": series})
        del rows[:-6]


def _track(ev: dict[str, Any], form: dict[str, Any] | None) -> None:
    """Verschoben oder umbenannt: Der Merker zieht mit. Gelöscht (``form`` None): Er verschwindet."""
    with _lock:
        for rows in _made.values():
            for row in list(rows):
                if row["entity"] == ev["_entity_id"] and row["title"] == _title(ev) and extras.stamp(row["start"]) == extras.stamp(extras.start_of(ev)):
                    if form is None:
                        rows.remove(row)
                    else:
                        row.update(title=form["title"], start=form["start"])


def _recent(term: str, person: str | None, now: datetime) -> tuple[dict[str, Any] | None, str, bool]:
    """(gemerkter Termin, Suchwort ohne den Hinweis auf eben, war ein eben eingetragener gemeint)"""
    rest = _FROM_ME.sub(" ", term)
    said = rest != term
    before = bool(_ONE_BEFORE.search(rest))
    rest = " ".join(_ONE_BEFORE.sub(" ", rest).split())
    day, clock, words = _when(rest, now.date())
    if day or clock or _words(words):
        return None, rest, said
    with _lock:
        rows = [r for r in _made.get((person or "").lower(), []) if time.monotonic() - r["at"] <= 86400]
    if before:
        rows = rows[:-1]
    # ohne „gerade erstellt“ ist „diesen Termin“ nur kurz danach eindeutig
    near = bool(rows) and time.monotonic() - rows[-1]["at"] <= (900 if before or re.search(r"\bletzte", rest, _I) else 180)
    return (rows[-1] if rows and (said or near) else None), rest, said


def _on_recent(row: dict[str, Any], todo: dict[str, Any], person: str | None, now: datetime) -> str:
    from . import events
    ev = _later({"_entity_id": row["entity"]}, row)
    if not ev:
        with _lock:
            rows = _made.get((person or "").lower(), [])
            if row in rows:
                rows.remove(row)
        return f"{row['title']} finde ich nicht mehr im Kalender."
    if todo["action"] != "drop":
        return _go(ev, todo, person, now)
    if not _may(ev):
        return f"{_title(ev)} steht in einem Kalender, den ich nur lesen kann. Ändern musst du den Termin dort."
    if not row["series"]:
        return _do_drop(ev, person, now)
    events.delete({**_ref(ev), "scope": "all"}, f"Sprache, {person or '?'}")
    _track(ev, None)
    with _lock:
        _undo.pop((person or "").lower(), None)
    _push()
    return f"Gelöscht: {_title(ev)}, die ganze Serie."


_RECALL = re.compile(r"^benenn\w*\s+(?:(?:bitte|doch|mal)\s+)*(?P<a>.+?)\s+um\s+(?:in|zu|auf)\s+(?P<n>.+)$|^(?P<b>.+?)\s+(?:in|zu|auf)\s+(?P<m>.+?)\s+umbenennen$", _I)
_CALL = re.compile(r"^(?:benenn\w*|nenn\w*)\s+(?P<a>(?:den|diesen)\s+(?:\S+\s+){0,3}?termin(?:\s+von\s+eben)?)\s+(?:(?:bitte|doch|mal|wieder)\s+)*(?:um\s+)?(?:(?:in|zu|auf)\s+)?(?P<n>.+)$"
                   r"|^(?:änder|korrigier|berichtig)\w*\s+(?:(?:bitte|doch|mal)\s+)*(?:den|die)\s+(?:titel|namen?|bezeichnung)(?:\s+(?:vo[nm]|des|für)\s+(?P<b>.+?))?\s+(?:in|auf|zu)\s+(?P<m>.+)$"
                   r"|^(?P<c>(?:der|dieser)\s+(?:\S+\s+){0,3}?termin(?:\s+von\s+eben)?)\s+(?:soll|sollte|muss|müsste)\s+(?:(?:aber|bitte|doch|eigentlich|richtig)\s+)*(?P<o>.+?)\s+(?:heißen|lauten)$", _I)


def _rename(body: str, person: str | None, now: datetime) -> str | None:
    """„Der Termin soll Kim kommt vorbei heißen“, „Benenne den Termin um in …“"""
    from . import events, titles
    m = _RECALL.match(body) if re.search(r"termin|kalender", body, _I) else None
    m = m or _CALL.match(body)
    if not m:
        return None
    got = m.groupdict()
    name = " ".join((got["n"] or got["m"] or got.get("o")).split()).strip(" ,.!?:;-–„“\"'")
    if not _words(_when(name, now.date())[2]) or titles.problem(name):
        return None
    term = got["a"] or got["b"] or got.get("c") or "den Termin"
    row, rest, _ = _recent(term, person, now)
    if row:
        ev = _later({"_entity_id": row["entity"]}, row)
    else:
        hits, _named = search(rest, now)
        if hits and len(hits) > 1:
            return "Da passen mehrere Termine. Sag mir bitte auch den Tag dazu."
        ev = hits[0] if hits else None
    if not ev:
        return "Welchen Termin soll ich umbenennen?"
    if not _may(ev):
        return f"{_title(ev)} steht in einem Kalender, den ich nur lesen kann. Ändern musst du den Termin dort."
    before, form = _form(ev), {**_form(ev), "title": name[:1].upper() + name[1:120]}
    events.update({**_ref(ev), **form}, f"Sprache, {person or '?'}")
    _track(ev, form)

    def back() -> str:
        new = _later(ev, form)
        if not new:
            return "Ich finde den Termin nicht mehr. Schau bitte im Kalender nach."
        events.update({**_ref(new), **before}, f"Sprache, {person or '?'}, zurück")
        _track(new, before)
        _push()
        return f"Okay, der Termin heißt wieder {before['title']}."
    _remember(person, back)
    _push()
    only = " Geändert ist nur dieser eine Termin der Serie." if ev.get("recurrence_id") else ""
    return f"Umbenannt: {form['title']}, {spoken(ev, now.date())}.{only}"


def _remember(person: str | None, fn: Callable[[], str]) -> None:
    with _lock:
        _undo[(person or "").lower()] = (time.monotonic(), fn)


def _later(ev: dict[str, Any], form: dict[str, Any]) -> dict[str, Any] | None:
    """Der eben gespeicherte Termin, frisch aus dem Kalender: Seine Kennung kann neu sein."""
    first = date.fromisoformat(form["start"][:10])
    want = extras.stamp(form["start"])
    return next((x for x in overlap.between(first, first) or [] if x["_entity_id"] == ev["_entity_id"] and _title(x) == form["title"]
                 and extras.stamp(extras.start_of(x)) == want), None)


def _shift(ev: dict[str, Any], day: date, clock: tuple[int, int] | None) -> dict[str, Any]:
    form = _form(ev)
    start, end = overlap.local(ev), overlap.local(ev, "end")
    if start is None and clock is None:
        first, last = date.fromisoformat(form["start"][:10]), date.fromisoformat((form["end"] or form["start"])[:10])
        return {**form, "start": day.isoformat(), "end": (day + (last - first)).isoformat()}
    length = (end - start) if start and end else timedelta(hours=1)
    h, m = clock or (start.hour, start.minute)
    begin = datetime(day.year, day.month, day.day, h, m)
    return {**form, "all_day": False, "start": begin.isoformat(), "end": (begin + length).isoformat()}


def _do_move(ev: dict[str, Any], form: dict[str, Any], person: str | None, now: datetime) -> str:
    from . import events
    if not form["all_day"] and events._local(form["start"]) <= now or form["start"][:10] < now.date().isoformat():
        return "Dieser Zeitpunkt ist schon vorbei. Der Termin bleibt, wie er ist."
    if extras.stamp(form["start"]) == extras.stamp(extras.start_of(ev)):
        return f"{_title(ev)} steht schon {spoken(ev, now.date())}."
    res = events.update({**_ref(ev), **form}, f"Sprache, {person or '?'}")
    before = _form(ev)
    _track(ev, form)

    def back() -> str:
        new = _later(ev, form)
        if not new:
            return "Ich finde den verschobenen Termin nicht mehr. Schau bitte im Kalender nach."
        events.update({**_ref(new), **before}, f"Sprache, {person or '?'}, zurück")
        _track(new, before)
        _push()
        return f"Okay, {_title(ev)} ist wieder {spoken(ev, now.date())}."
    _remember(person, back)
    _push()
    new = {"summary": form["title"], "start": {"date": form["start"]} if form["all_day"] else {"dateTime": form["start"]}}
    only = " Verschoben ist nur dieser eine Termin der Serie." if ev.get("recurrence_id") else ""
    return " ".join(x for x in (f"Verschoben: {_title(ev)} ist jetzt {spoken(new, now.date())}.{only}", overlap.sentence(res.get("conflicts") or [])) if x)


def _do_drop(ev: dict[str, Any], person: str | None, now: datetime) -> str:
    from . import events
    row = extras.lookup(ev, ev["_entity_id"])
    keep = {"remind": row["remind"], "people": row["people"]} if row else {}
    events.delete(_ref(ev), f"Sprache, {person or '?'}")
    _track(ev, None)

    def back() -> str:
        events.create({**_form(ev), "entity_id": ev["_entity_id"], **keep}, f"Sprache, {person or '?'}, zurück")
        _push()
        return f"Okay, {_title(ev)} steht wieder im Kalender, {spoken(ev, now.date())}."
    _remember(person, back)
    _push()
    return f"Gelöscht: {_title(ev)}, {spoken(ev, now.date())}."


def created(person: str | None, entity: str, title: str, start: str, series: bool = False) -> str:
    """Merkt sich einen per Sprache eingetragenen Termin für „doch nicht“ und hängt eine mitgenannte Erinnerung an."""
    from .service import CalendarWriteService
    note(person, entity, title, start, series)
    with _lock:
        at, minutes, who = _carry.pop((person or "").lower(), (0.0, 0, []))
    said = ""
    if minutes and time.monotonic() - at <= TTL_S:
        extras.save(entity, title, start, remind=minutes, people=who, repeats=series)
        said = f"Ich erinnere {_you(who, person)} {how_long(minutes)}."
    elif person and (own := CalendarWriteService().write_entity_for_person(person)) and own != entity:
        extras.save(entity, title, start, remind=None, people=[person], repeats=series)      # steht im gemeinsamen Kalender, gehört aber dieser Person

    def back() -> str:
        from . import events
        ev = _later({"_entity_id": entity}, {"start": start, "title": title})
        if not ev or not ev.get("uid"):
            return "Ich finde den Termin nicht mehr im Kalender."
        events.delete({**_ref(ev), "scope": "all" if series else "one"}, f"Sprache, {person or '?'}, zurück")
        _track(ev, None)
        _push()
        return f"Okay, {title} steht nicht mehr im Kalender."
    _remember(person, back)
    return said


def undo(person: str | None) -> str | None:
    from .events import CalendarError
    with _lock:
        at, fn = _undo.pop((person or "").lower(), (0.0, None))
    if not fn or time.monotonic() - at > 180:
        return None
    try:
        return fn()
    except CalendarError as exc:
        return str(exc)


# ── Gespräch ────────────────────────────────────────────────────────────────

def _wait(person: str | None, **what: Any) -> None:
    with _lock:
        _pending[(person or "").lower()] = {"at": time.monotonic(), **what}


def _target(ev: dict[str, Any], text: str, now: datetime) -> dict[str, Any] | None:
    """Neue Zeit aus „auf Freitag um 10“, „eine Stunde später“. None: keine Zeit erkannt."""
    from app.services import time_parse_de as T
    start, day0 = overlap.local(ev), _day_of(ev)
    if m := _LATER.search(text):
        unit, back = m["u"].lower(), bool(re.search(r"früher|vorne?|eher", m["w"], _I))
        n = float(m["n"]) if m["n"].isdigit() else T.number_from_word(m["n"].lower())
        n = 0.5 if "halbe" in m["n"].lower() else n
        if n is None:
            return None
        if unit.startswith(("tag", "woche")):
            return _shift(ev, day0 + timedelta(days=int(n) * (7 if unit.startswith("woche") else 1) * (-1 if back else 1)), None)
        if start is None:
            return None
        minutes = 15 * n if unit.startswith("viertel") else n * (60 if unit.startswith("stunde") else 1)
        at = start + timedelta(minutes=-minutes if back else minutes)
        return _shift(ev, at.date(), (at.hour, at.minute))
    said = re.sub(r"^\W*(?:auf|nach)\s+(?:den\s+)?", "", text.strip(), flags=_I)
    if re.fullmatch(r"\d{1,2}(?:[:.]\d{2})?(?:\s*uhr)?", said, _I):
        said = f"um {said}"
    fixed = None
    if (m := re.match(r"^(?:am\s+|den\s+)?(?P<d>[1-9]|[12]\d|3[01])\.(?=\s*(?:$|um\b|ab\b))", said, _I)):       # „auf den 19.“: im Monat des Termins
        try:
            fixed = day0.replace(day=int(m["d"]))
        except ValueError:
            return None
        said = said[m.end():]
    elif m := re.match(r"^(?:in\s+)?(?:die\s+)?nächste\s+woche(?=\s*(?:$|um\b))", said, _I):
        fixed, said = now.date() + timedelta(days=7 - now.weekday() + day0.weekday()), said[m.end():]
    day, clock, rest = _when(said, now.date())
    if _words(rest):
        return None                     # etwas nicht verstanden: lieber nachfragen als am falschen Tag eintragen
    day = fixed or day
    if day is None and clock is None:
        return None
    if (m := _WDAY.match(said)) and day:        # „auf Freitag“ meint die Woche des Termins, nicht unbedingt die laufende
        same_week = day0 - timedelta(days=day0.weekday()) + timedelta(days=T._WEEKDAYS.index(m["d"].lower()))
        day = same_week if same_week >= now.date() else day
    return _shift(ev, day or day0, clock)


def _choose(hits: list[dict[str, Any]], now: datetime, person: str | None, todo: dict[str, Any]) -> str:
    _wait(person, step="pick", hits=hits[:6], **todo)
    more = f" und {len(hits) - 4} weitere" if len(hits) > 4 else ""
    return "Welchen meinst du: " + "; ".join(f"{_title(e)} {spoken(e, now.date())}" for e in hits[:4]) + more + "?"


def _go(ev: dict[str, Any], todo: dict[str, Any], person: str | None, now: datetime) -> str:
    title, day = _title(ev), spoken(ev, now.date())
    if todo["action"] == "remind":
        remind, who = todo["minutes"], todo["people"]
        extras.save(ev["_entity_id"], title, extras.start_of(ev), remind=remind, people=who, uid=str(ev.get("uid") or ""))
        _push()
        return f"Mache ich. Ich erinnere {_you(who, person)} {how_long(remind)} an {title}, {day}."
    if not _may(ev):
        return f"{title} steht in einem Kalender, den ich nur lesen kann. Ändern musst du den Termin dort."
    if todo["action"] == "drop":
        _wait(person, step="confirm", ev=ev)
        series = " Es geht nur um diesen einen Termin der Serie." if ev.get("recurrence_id") else ""
        off = " Beim Gegenüber absagen musst du selbst." if todo.get("cancel") else ""
        return f"Soll ich {title} {day} aus dem Kalender löschen?{series}{off}"
    form = _target(ev, todo["to"], now) if todo.get("to") else None
    if not form:
        _wait(person, step="when", ev=ev)
        return f"Auf wann soll ich {title} {day} verschieben?"
    if todo.get("unsure"):
        _wait(person, step="confirm", ev=ev, form=form)
        new = {"start": {"date": form["start"]} if form["all_day"] else {"dateTime": form["start"]}}
        return f"Soll ich {title} von {re.sub('^am ', '', day)} auf {re.sub('^am ', '', spoken(new, now.date()))} verschieben?"
    return _do_move(ev, form, person, now)


def _start(term: str, todo: dict[str, Any], person: str | None, now: datetime, sure: bool) -> str | None:
    row, term, just = _recent(term, person, now)
    if row and (sure or just):
        return _on_recent(row, todo, person, now)
    hits, named = search(term, now)
    if hits is None:
        return "Der Kalender antwortet gerade nicht. Es wurde nichts geändert." if sure else None
    if not named:
        if just and sure:
            return "Ich habe in der letzten Zeit keinen Termin für dich eingetragen. Welchen meinst du?"
        return "Welchen Termin meinst du?" if sure else None
    if not hits:
        name = " ".join(w for w in _when(term, now.date())[2].split() if w.lower() not in _SMALL)
        if len(name.split()) > 5:
            return "Diesen Termin finde ich nicht im Kalender. Sag mir bitte den Titel oder den Tag." if sure else None
        return (f"{name[:1].upper() + name[1:]} finde ich nicht im Kalender." if name else "Da steht kein Termin mit Uhrzeit im Kalender.") if sure else None
    if todo["action"] == "move" and not _words(_when(term, now.date())[2]):
        todo["unsure"] = True           # „den Termin morgen“: erst sagen, welcher das ist
    return _go(hits[0], todo, person, now) if len(hits) == 1 else _choose(hits, now, person, todo)


def _answer(open_: dict[str, Any], text: str, person: str | None, now: datetime) -> str | None:
    from app.services import robot_speech
    no = re.match(r"^\W*(?:nein|nee|ne|nö|stopp|abbrechen|lass|egal|vergiss|doch\s+nicht|keinen?)\b", text, _I)
    if no:
        return "Okay, ich lasse den Termin, wie er ist."
    if open_["step"] == "confirm" and open_.get("form"):
        return _do_move(open_["ev"], open_["form"], person, now) if robot_speech.is_yes(text) else None
    if open_["step"] == "confirm":
        if robot_speech.is_yes(text) or re.match(r"^\W*(?:ja|jo|bitte|ok(?:ay)?)?\W*(?:bitte\s+)?(?:lösch\w*|weg\s+damit|streich\w*)(?:\s+(?:ihn|den|das|es|bitte|termin))*\W*$", text, _I):
            return _do_drop(open_["ev"], person, now)
        return None
    if len(text.split()) > 9:
        return None
    if open_["step"] == "when":
        form = _target(open_["ev"], text, now)
        return _do_move(open_["ev"], form, person, now) if form else None
    hits = open_["hits"]
    pick = None
    if m := re.search(r"\b(?:den|der|die|das)?\s*(erste|zweite|dritte|vierte|letzte)[rsn]?\b", text, _I):
        i = {"erste": 0, "zweite": 1, "dritte": 2, "vierte": 3, "letzte": len(hits) - 1}[m[1].lower()]
        pick = hits[i] if i < len(hits) else None
    else:
        day, clock, rest = _when(text, now.date())
        words = [w for w in _words(rest) if w not in ("meine", "ich")]
        match = [e for e in hits if (day is None or _day_of(e) == day) and (clock is None or (s := overlap.local(e)) and (s.hour, s.minute) == clock)
                 and all(w in _title(e).lower() for w in words)]
        pick = match[0] if len(match) == 1 and (day or clock or words) else None
    return _go(pick, {k: open_[k] for k in ("action", "to", "minutes", "cancel", "unsure", "people") if k in open_}, person, now) if pick else None


def minutes_of(span: str) -> int | None:
    """„eine Stunde“, „zwei Tage“, „am Abend“, „kurz“ → Minuten vorher."""
    from app.services import time_parse_de as T
    span = span.strip()
    if not span or re.fullmatch(r"(?:rechtzeitig|kurz|noch)", span, _I):
        return 30 if span.lower() == "kurz" else 60
    if d := re.fullmatch(r"(?:am\s+)?(?:tag|abend)|(?P<n>\d{1,2}|\w+)\s+(?P<u>tage?|wochen?)", span, _I):
        n = 1 if not d["n"] else int(d["n"]) if d["n"].isdigit() else int(T.number_from_word(d["n"].lower()) or 0)
        minutes = n * 1440 * (7 if (d["u"] or "").lower().startswith("woche") else 1)
    else:
        minutes = round((T.parse_duration_seconds(span) or 0) / 60)
    return minutes if 0 < minutes <= extras.MAX_REMIND else None


def people_for(word: str, person: str | None) -> list[str] | None:
    """„mich“ → die Person, „uns“ → alle (leer), „Lina“ → Lina. None: niemand aus dem Haushalt."""
    word = word.lower()
    if word == "uns":
        return []
    if word == "mich":
        return [person] if person else []
    return next(([n] for n in extras.people_names() if n.split()[0].lower() == word), None)


def how_long(remind: int) -> str:
    from app.services.time_parse_de import format_duration_de
    if not remind:
        return "zum Beginn"
    word = {60: "eine Stunde", 1440: "einen Tag", 10080: "eine Woche"}.get(remind) or (f"{remind // 1440} Tage" if remind % 1440 == 0 else "") or format_duration_de(remind * 60)
    return f"{word} vorher"


def _you(people: list[str], person: str | None) -> str:
    return "euch" if not people and person else "dich" if not people or people == [person] else people[0].split()[0]


_carry: dict[str, tuple[float, int, list[str]]] = {}


def carry(person: str | None, minutes: int | None, people: list[str]) -> None:
    """Erinnerung für den Termin, der gleich eingetragen wird, auch wenn Erika erst noch nach der Uhrzeit fragt."""
    with _lock:
        if minutes is None:
            _carry.pop((person or "").lower(), None)
        else:
            _carry[(person or "").lower()] = (time.monotonic(), minutes, people)


def carried(person: str | None) -> int:
    with _lock:
        at, minutes, _ = _carry.get((person or "").lower(), (0.0, 0, []))
    return minutes if time.monotonic() - at <= TTL_S else 0


def _remind(text: str, person: str | None, now: datetime) -> str | None:
    m = _REMIND.match(text)
    if not m or re.search(r"\b(?:schlafen|essen|abfahrt|losfahren|sonnen\w*)\b", m["x"], _I):
        return None
    who, minutes = people_for(m["who"], person), minutes_of(m["n"] or "")
    if who is None or not minutes:
        return None
    hits, named = search(m["x"], now)
    if not hits or not named:
        return None
    first = hits[0]
    if (overlap.local(first) or datetime.combine(_day_of(first), datetime.min.time(), tzinfo=now.tzinfo)) - timedelta(minutes=minutes) <= now:
        return f"{_title(first)} ist schon {spoken(first, now.date())}, so früh kann ich nicht mehr erinnern."
    return _go(first, {"action": "remind", "minutes": minutes, "people": who}, person, now) if len(hits) == 1 else _choose(hits, now, person, {"action": "remind", "minutes": minutes, "people": who})


def handle(text: str, person: str | None) -> str | None:
    from .events import CalendarError
    text, now = " ".join((text or "").split()), _now()
    with _lock:
        open_ = _pending.pop((person or "").lower(), None)
    try:
        if open_ and time.monotonic() - open_["at"] <= TTL_S and (said := _answer(open_, text, person, now)):
            return said
        if len(text) > 160:
            return None
        body = re.sub(r"(?<!\d)\.+$", "", _LEAD.sub("", text, count=1).rstrip(" !?"))     # der Punkt in „am 18.2.“ gehört zum Datum
        if re.match(r"erinner", body, _I):
            return _remind(body, person, now)
        if not text.rstrip().endswith("?") and (said := _rename(body, person, now)):
            return said
        if _NOT.search(text) or re.match(r"^\W*(?:wer|was|wann|wo|wie|warum|hast|hat|habe|haben)\b", text, _I):
            return None
        sure = bool(re.search(r"\w*termin\w*\b|\bkalender\b", text, _I))
        whole = re.search(r"\b(?:alle|sämtliche|ganze\s+serie|jeden|jede)\b", body, _I)
        body = " ".join(_CAL.sub(" ", body).split())
        if m := _MOVE.match(body):
            if whole:
                return "Mehrere Termine auf einmal ändere ich per Sprache nicht. Auf dem Display und in der App geht eine Serie im Kalender." if sure else None
            rest = m["a"] or m["b"] or m["c"]
            t = re.match(r"^(?P<x>.*?)\s*(?P<t>\b(?:auf|nach)\s+.+)$", rest, _I) if not _LATER.search(rest) else None
            if late := _LATER.search(rest):
                term, to = f"{rest[:late.start()]} {rest[late.end():]}", late[0]
            elif t:
                term, to = t["x"], t["t"]
            elif u := re.match(r"^(?P<x>.*?)\s+(?P<t>um\s+.+)$", rest, _I):
                term, to = u["x"], u["t"]
            else:
                term, to = rest, ""
            return _start(term, {"action": "move", "to": to}, person, now, sure or bool(to and re.match(r"(?:verschieb|verleg)", body, _I))) if to or sure or re.match(r"(?:verschieb|verleg)", body, _I) or m["b"] else None
        m, off = _DROP.match(body), _OFF.match(text)
        if m or off and sure:
            if whole:
                return "Mehrere Termine auf einmal lösche ich per Sprache nicht. Auf dem Display und in der App geht eine Serie im Kalender." if sure else None
            term = next(g for g in m.groups() if g) if m else off["x"]
            cancel = bool(m and re.search(r"\bsag\w*\b.*\bab$|absagen$|stornier", body, _I))
            return _start(term, {"action": "drop", "cancel": cancel}, person, now, sure)
    except CalendarError as exc:
        return str(exc)
    return None
