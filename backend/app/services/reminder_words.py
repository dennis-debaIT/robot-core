"""Erinnerungen: Formulierungen vereinheitlichen und Einträge der richtigen Person zuordnen.

„Setz eine Erinnerung für morgen 9 Uhr: Arzt anrufen“, „Kannst du mich morgen um 9 an den Arzt erinnern?“ und
„Sag mir um 17 Uhr Bescheid, dass das Spiel anfängt“ werden zu „Erinnere mich … an …“."""
from __future__ import annotations

import re
from typing import Any

_I = re.IGNORECASE
_LEAD = r"^\W*(?:erika\W+)?(?:(?:bitte|hey|hallo|ok(?:ay)?|und|dann|ach)\W+)*"
_SOFT = r"(?:(?:bitte|mal|doch|auch|noch|dann|mir|uns|gern|gerne)\s+)*"
_MARK = re.compile(r"\b(?:daran\s*,?\s*(?:dass\s+)?|dass\s+|ans\s+|an\s+)(?=\S)", _I)
_ASK = re.compile(_LEAD + rf"(?:kannst|könntest|würdest|magst)\s+du\s+{_SOFT}(?P<who>\S+)\s+(?P<x>.+?)\s+erinnern\W*$", _I)
_WILL = re.compile(_LEAD + r"(?:erinnerst)\s+du\s+(?P<who>\S+)\s+(?P<x>.+?)\W*$", _I)
_WANT = re.compile(_LEAD + r"(?:ich|wir)\s+(?:möchte\w*|will|wollen|würde\w*|muss|müssen)\s+(?P<x>.+?)\s+erinnert\s+werden\W*$", _I)
_NOUN = re.compile(_LEAD + rf"(?:(?:setz|erstell|leg|mach|stell|speicher|trag|richte?)\w*\s+{_SOFT})?(?:(?:eine|die|ne)\s+)?(?:neue\s+)?erinnerung\s*[:,]?\s*(?P<x>.+?)(?:\s+(?:an|ein))?\W*$", _I)
_TELL = re.compile(_LEAD + rf"(?:sag|gib)\w*\s+(?:mir|uns)\s+{_SOFT}(?P<x>(?:um|in|gegen|morgen|übermorgen|heute|am)\b.{{1,40}}?)\s+bescheid\b\s*,?\s*(?:dass\s+(?P<y>.+?))?\W*$", _I)
_PLAIN = re.compile(_LEAD + r"erinner(?:e|t|n)?\s+(?P<who>\S+)\s+(?P<x>.+?)\W*$", _I)
_LINK = re.compile(r"\b(?:wenn|sobald|falls|bevor|nachdem|nicht)\b|\bvor\s+(?:dem|der|meine\w*|unsere\w*)\b", _I)


def tidy(topic: str) -> str:
    """„ich Mama anrufen muss“ → „Mama anrufen“"""
    t = " ".join((topic or "").split()).strip(" ,.!?:;")
    if re.fullmatch(r"(?:ich|wir)\s+los\s?(?:muss|müssen)", t, _I):
        return "losgehen"
    if m := re.fullmatch(r"(?:ich|wir)\s+(?P<x>.+?)\s+(?:muss|müssen|soll|sollen|sollte|sollten|will|wollen|wollte|wollten|darf)", t, _I):
        return m["x"]
    return "" if re.fullmatch(r"(?:noch\s*mal|wieder|erneut|bitte)", t, _I) else t


def topic_of(rest: str) -> str:
    """Woran erinnert werden soll, ohne Zeitangaben."""
    from app.services import date_de, repeating, time_parse_de as T
    from app.services.time_parse_de import now_local
    if hit := date_de.find(rest, now_local().date()):
        rest = f"{rest[:hit[2][0]]} {rest[hit[2][1]:]}"
    if hit := repeating.parse(rest):
        rest = hit[1]
    m = _MARK.search(rest)
    t = T.strip_time_expressions(rest[m.end():] if m else rest)
    t = re.sub(r"^\W*(?:(?:für|um|am|im|in|ab|zum|zur|bitte|mit\s+dem\s+(?:text|titel))\s+)*[:,\-–\s]*", "", t, flags=_I)
    t = re.sub(r"\s+(?:um|am|für|in|ab|bitte)\W*$", "", t, flags=_I)
    return tidy(t)


def _person(word: str, names: list[str]) -> str | None:
    w = word.strip(" ,.").lower()
    return next((n for n in names if n.lower() == w or n.lower().split()[0] == w), None)


def canonical(text: str, names: list[str]) -> tuple[str | None, str] | None:
    """(andere Person oder None, „Erinnere mich <Zeit> an <Thema>“). None, wenn es keine Bitte um eine Erinnerung ist."""
    from app.services import time_parse_de as T
    t = " ".join((text or "").split())
    if len(t) > 200 or re.search(r"\b(?:lösch\w*|welche|zeig\w*|verschieb\w*|änder\w*|stopp\w*|abbrech\w*)\b", t, _I):
        return None
    other = None
    if m := _TELL.match(t):
        x = f"{m['x']} an {tidy(m['y'])}" if m["y"] else m["x"]
    elif m := _WANT.match(t):
        x = m["x"]
    elif m := _ASK.match(t) or _WILL.match(t) or _PLAIN.match(t):
        who = m["who"].strip(" ,").lower()
        x = m["x"]
        if who not in ("mich", "uns"):
            other = _person(who, names)
            if not other:
                return None
        if re.match(_LEAD + r"erinnerst", t, _I) and not _timed(x):
            return None                     # „Erinnerst du mich an deinen Vorschlag?“
    elif (m := _NOUN.match(t)) and _timed(m["x"]):
        x = m["x"]
    else:
        return None
    if _LINK.search(x):
        return None
    x = re.sub(r"^(?:(?:bitte|mal|doch|auch|noch|dann)\s+)+", "", x, flags=_I)
    if not _MARK.search(x):
        topic = topic_of(x)
        if topic and topic in x and not T.parse_when(topic).found:
            x = f"{' '.join(x.replace(topic, ' ').split()).strip(' ,:;')} an {topic}"
    return other, f"Erinnere mich {x}"


def _timed(text: str) -> bool:
    from app.services import date_de, repeating, time_parse_de as T
    now = T.now_local()
    return bool(T.parse_when(text).found or T.parse_duration_seconds(text) or date_de.plain(text, now.date()) != " ".join(text.split())
                or date_de.find(text, now.date()) or repeating.parse(text))


_DAYTIME = r"(?:morgens|vormittags|mittags|nachmittags|abends)"
_NUM = r"(?:\d{1,2}(?:[:.]\d{2})?|ein|eins|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|elf|zwölf)"
_CLOCK = rf"(?:{_DAYTIME}\s+)?(?:um\s+)?(?:halb\s+)?{_NUM}(?:\s+uhr(?:\s+\d{{2}})?)?(?:\s+{_DAYTIME})?"
_TWO = re.compile(rf"\b(?P<a>{_CLOCK}(?:\s*,\s*{_CLOCK})*)\s+und\s+(?P<b>{_CLOCK})(?=\W|$)", _I)
_WD = r"(?:montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)"
_TWO_DAYS = re.compile(rf"\bam\s+(?P<a>{_WD}(?:\s*,\s*(?:am\s+)?{_WD})*)\s+und\s+(?:am\s+)?(?P<b>{_WD})\b", _I)


def two_days(text: str) -> list[str] | None:
    """„am Montag und am Mittwoch um 8“ → zwei Sätze."""
    from app.services import repeating
    m = _TWO_DAYS.search(text)
    if not m or repeating.parse(text):
        return None
    return [f"{text[:m.start()]}am {d}{text[m.end():]}" for d in re.findall(_WD, m.group(0), _I)]


def only_time(text: str) -> bool:
    """Besteht der Satz nur aus einer Zeitangabe („am Freitag um 9“, „halb acht“)? Alles andere ist keine Antwort auf „Wann?“."""
    from app.services import date_de, time_parse_de as T
    today = T.now_local().date()
    t = date_de.plain(text, today)
    if hit := date_de.find(t, today):
        t = f"{t[:hit[2][0]]} {t[hit[2][1]:]}"
    t = T.strip_time_expressions(re.sub(r"^\s*(?=\d{1,2}\s*$)", "um ", t))
    t = re.sub(rf"\b(?:um|am|im|in|von|bis|ab|gegen|für|bitte|lieber|dann|den|der|gerne?|so|uhr|ganztägig|ganzen|tag|minuten?|stunden?|{_WD}s?|{_DAYTIME}|{_NUM}|halb|viertel|dreiviertel|vor|nach)\b", " ", t, flags=_I)
    return not re.search(r"[a-zäöüß\d]", t, _I)


def two_clocks(text: str) -> list[str] | None:
    """„um 8 und um 20 Uhr“ → zwei Sätze. „morgens um 8 und abends um 8“ meint jeden Tag."""
    from app.services import repeating
    m = _TWO.search(text)
    if not m or not re.search(r"\bum\b|\buhr\b", m.group(0), _I):
        return None
    out = []
    late = [int(n) >= 13 for n in re.findall(r"\b\d{1,2}(?=\b(?!\s*[:.]\d))", m.group(0))]
    daily = "" if repeating.parse(text) or not re.search(_DAYTIME, m["a"], _I) or not re.search(_DAYTIME, m["b"], _I) else "jeden Tag "
    for part in (*re.split(r"\s*,\s*", m["a"]), m["b"]):
        clock = part if re.search(r"\bum\b", part, _I) else re.sub(rf"(?=(?:halb\s+)?{_NUM}\b)", "um ", part, count=1, flags=_I)
        hour = re.search(r"\d{1,2}", clock)
        if any(late) and hour and int(hour[0]) < 12 and not re.search(_DAYTIME, clock, _I):
            clock += " morgens"             # „um 8 und um 20 Uhr“
        out.append(f"{text[:m.start()]}{daily}{clock}{text[m.end():]}")
    return out


def same_person(a: str | None, b: str | None) -> bool:
    """„Tobias Baum“ (Konto der App) und „Tobias“ sind dieselbe Person."""
    from app.services.person_resolve import resolve_person_name
    return (resolve_person_name(a) or "").strip().lower() == (resolve_person_name(b) or "").strip().lower()


def open_rows(person: str | None, lights: bool = False, fired: bool = False) -> list[dict[str, Any]]:
    """Offene Erinnerungen, die diese Person angehen: eigene und die ohne Namen. Ohne bekannte Person alle, aber mit Namen dran."""
    from app.database.db import get_connection
    with get_connection() as conn:
        rows = [dict(r) for r in conn.execute(
            f"SELECT * FROM reminders WHERE dismissed=0 {'' if fired else 'AND notified=0'} {'' if lights else 'AND light_command IS NULL'} ORDER BY fire_at").fetchall()]
    return [r for r in rows if not person or not (r["person_name"] or "").strip() or same_person(r["person_name"], person)]


def matching(rows: list[dict[str, Any]], term: str) -> list[dict[str, Any]]:
    """Einträge, in denen jedes Wort des Suchbegriffs vorkommt („den Arzt“ findet „Arzttermin“)."""
    words = [w for w in re.findall(r"[\wäöüß]{2,}", (term or "").lower()) if w not in ("den", "die", "das", "der", "dem", "mein", "meine", "meinen", "meinem", "unsere", "unseren", "an", "zu", "mich", "uns", "zum", "zur")]
    return [r for r in rows if words and all(w in (r["text"] or "").lower() for w in words)]


def late_note(fire_at: str) -> str:
    """„ (war für 14:00 Uhr)“, wenn Erika zur vorgesehenen Zeit aus war."""
    from datetime import datetime, timedelta
    from app.services.time_parse_de import now_local
    try:
        now = now_local()
        at = datetime.fromisoformat(str(fire_at).replace("Z", "+00:00")).astimezone(now.tzinfo)
    except ValueError:
        return ""
    if now - at < timedelta(minutes=10):
        return ""
    return f" (war für {at:%H:%M} Uhr)" if at.date() == now.date() else f" (war für den {at.day}.{at.month}. um {at:%H:%M} Uhr)"


def move(conn: Any, row: dict[str, Any], fire_at: str) -> None:
    """Neue Zeit setzen. Kennt die App den Eintrag schon, gibt es einen neuen: Der Abgleich überträgt sonst nur „erledigt“."""
    from datetime import datetime, timezone
    full = conn.execute("SELECT * FROM reminders WHERE id=?", (row["id"],)).fetchone()
    if not full or not ("sync_server_id" in full.keys() and full["sync_server_id"]):
        conn.execute("UPDATE reminders SET fire_at=? WHERE id=?", (fire_at, row["id"]))
        return
    conn.execute("INSERT INTO reminders(text, fire_at, person_name, repeat_rule, light_command, quiet, notified, dismissed, created_at) VALUES (?,?,?,?,?,?,0,0,?)",
                 (full["text"], fire_at, full["person_name"], full["repeat_rule"], full["light_command"], full["quiet"], datetime.now(timezone.utc).isoformat()))
    conn.execute("UPDATE reminders SET dismissed=1 WHERE id=?", (row["id"],))
