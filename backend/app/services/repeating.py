"""Wiederholungen: „jeden Montag um 19 Uhr“, „täglich um 8“, „alle zwei Wochen“, „am 1. jedes Monats“.

Regel als kurzer Text in ``reminders.repeat_rule``: ``d<n>`` alle n Tage, ``w<n>:<Wochentage>`` alle n Wochen
(0 = Montag), ``m1:<Tag>`` monatlich. Fällig wird immer nur der nächste Termin; ist er durch, legt ``advance``
den folgenden an. So bleiben App, Display und Sync unverändert."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

_I = re.IGNORECASE
_DAYS = ("montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag")
_NAMES = tuple(d.capitalize() for d in _DAYS)
_D = "|".join(_DAYS) + "|sonnabend"
_N = {"zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "zweiten": 2, "zweite": 2, "dritten": 3, "dritte": 3, "vierten": 4, "vierte": 4, "2.": 2, "3.": 3, "4.": 4}
_PART = r"(?P<part>morgen|vormittag|mittag|nachmittag|abend|nacht)"
_WORK = re.compile(r"\b(?:(?:immer\s+)?(?:werktags|wochentags|unter\s+der\s+woche)|(?:an\s+)?jede[nms]?\s+(?:werktag|wochentag)|(?:von\s+)?montags?\s+bis\s+freitags?)\b", _I)
_WEEKLY = re.compile(rf"\b(?:immer\s+|an\s+|am\s+)*(?:alle\s+(?P<n>zwei|drei|vier|\d)\s+wochen\s+(?:am\s+|immer\s+|jeweils\s+)*|jede[nrms]?\s+(?P<o>zweite[nr]?|dritte[nr]?|vierte[nr]?|[234]\.)?\s*)(?P<days>(?:{_D})s?(?:\s*(?:,|und)\s*(?:jeden\s+|am\s+)?(?:{_D})s?)*)(?:{_PART})?\b", _I)
_DAYS_S = re.compile(rf"\b(?:immer\s+)?(?P<days>(?:{_D})s(?:\s*(?:,|und)\s*(?:{_D})s)*)(?:\s+(?P<part>morgens|mittags|nachmittags|abends))?\b|\bimmer\s+(?:am\s+)?(?P<d2>{_D})(?:{_PART.replace('part', 'part2')})?\b", _I)
_DAILY = re.compile(rf"\bimmer(?=\s+um\b)|\b(?:täglich|jede[ns]?\s+(?P<o>zweiten|dritten|vierten|[234]\.)?\s*(?:tag|{_PART})|alle\s+(?P<n>zwei|drei|vier|fünf|sechs|sieben|\d{{1,2}})\s+tage)\b", _I)
_WEEKS = re.compile(r"\b(?:wöchentlich|jede\s+(?P<o>zweite|dritte|vierte|[234]\.)?\s*woche|alle\s+(?P<n>zwei|drei|vier|\d)\s+wochen)\b", _I)
_MONTH = re.compile(r"\b(?:(?:immer\s+)?am\s+(?P<a>\d{1,2}|ersten|fünfzehnten|letzten)\.?\s+(?:(?:tag\s+)?(?:jede[ns]|im|des)\s+monats?|eines\s+jeden\s+monats)|(?:monatlich|jeden\s+monat)(?:\s+(?:immer\s+)?am\s+(?P<b>\d{1,2}|ersten|fünfzehnten|letzten)\.?)?)", _I)


def _count(word: str | None) -> int:
    return 1 if not word else int(word) if word.isdigit() else _N.get(word.lower(), 1)


def _day_numbers(text: str) -> list[int]:
    return sorted({(5 if d.lower() == "sonnabend" else _DAYS.index(d.lower())) for d in re.findall(_D, text, _I)})


def parse(text: str) -> tuple[str, str] | None:
    """(Regel, Satz ohne die Wiederholung; die Tageszeit bleibt als „abends“ stehen) oder None."""
    t = " ".join((text or "").split())

    def rest(m: re.Match[str], part: str | None = None) -> str:
        word = {"morgen": "morgens", "vormittag": "vormittags", "mittag": "mittags", "nachmittag": "nachmittags", "abend": "abends", "nacht": "nachts"}.get((part or "").lower(), part or "")
        return " ".join(f"{t[:m.start()]} {word} {t[m.end():]}".split())
    if m := _WORK.search(t):
        return "w1:0,1,2,3,4", rest(m)
    if m := _WEEKLY.search(t):
        return f"w{_count(m['n'] or m['o'])}:{','.join(map(str, _day_numbers(m['days'])))}", rest(m, m["part"])
    if m := _MONTH.search(t):
        day = (m["a"] or m["b"] or "").lower()
        number = {"ersten": 1, "fünfzehnten": 15, "letzten": 31, "": 0}.get(day) if not day.isdigit() else int(day)
        return (f"m1:{number}", rest(m)) if number is not None and number <= 31 else None
    if m := _DAYS_S.search(t):
        return f"w1:{','.join(map(str, _day_numbers(m['days'] or m['d2'])))}", rest(m, m["part"] or m["part2"])
    if m := _DAILY.search(t):
        return f"d{_count(m['n'] or m['o'])}", rest(m, m["part"])
    if m := _WEEKS.search(t):
        return f"w{_count(m['n'] or m['o'])}:", rest(m)
    return None


def first(rule: str, hour: int, minute: int, now: datetime) -> tuple[str, datetime]:
    """(vollständige Regel, erster Zeitpunkt nach jetzt). Fehlende Angaben („jede Woche“) gelten ab heute."""
    if rule.endswith(":"):
        rule += str(now.weekday())
    if rule == "m1:0":
        rule = f"m1:{now.day}"
    for ahead in range(0, 400):
        d = now.date() + timedelta(days=ahead)
        at = datetime(d.year, d.month, d.day, hour, minute, tzinfo=now.tzinfo)
        if at > now and _fits(rule, d):
            return rule, at
    raise ValueError(rule)


def _fits(rule: str, d: Any) -> bool:
    kind, _, arg = rule.partition(":")
    if kind.startswith("w"):
        return d.weekday() in {int(x) for x in arg.split(",")}
    if kind.startswith("m"):
        last = ((d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)).day
        return d.day == min(int(arg), last)
    return True


def following(rule: str, last: datetime, now: datetime) -> datetime:
    """Nächster Zeitpunkt nach ``last``, der noch in der Zukunft liegt (Ortszeit, die Uhrzeit bleibt bei der Zeitumstellung)."""
    kind, _, _ = rule.partition(":")
    step = int(kind[1:] or 1)
    base, d = last.date(), last.date()
    monday = base - timedelta(days=base.weekday())
    for _ in range(20000):
        d += timedelta(days=1)
        if kind.startswith("d") and (d - base).days % step or kind.startswith("w") and ((d - monday).days // 7) % step or not _fits(rule, d):
            continue
        at = datetime(d.year, d.month, d.day, last.hour, last.minute, tzinfo=last.tzinfo)
        if at > now:
            return at
    raise ValueError(rule)


def spoken(rule: str) -> str:
    kind, _, arg = rule.partition(":")
    step = int(kind[1:] or 1)
    if kind.startswith("m"):
        return "jeden Monat am letzten Tag" if arg == "31" else f"jeden Monat am {arg}."
    if kind.startswith("d"):
        return "jeden Tag" if step == 1 else f"alle {step} Tage"
    if arg == "0,1,2,3,4" and step == 1:
        return "an jedem Werktag"
    names = [_NAMES[int(x)] for x in arg.split(",")]
    listed = " und ".join(x for x in (", ".join(names[:-1]), names[-1]) if x)
    return f"jeden {listed}" if step == 1 else f"alle {step} Wochen am {listed}"


def advance(conn: Any, now: datetime | None = None) -> int:
    """Für jede ausgelöste Wiederholung den nächsten Termin anlegen. Eine noch offene ältere derselben Reihe verschwindet dafür."""
    from app.services.time_parse_de import now_local
    here = now or now_local()
    rows = conn.execute("SELECT * FROM reminders WHERE notified=1 AND repeat_rule IS NOT NULL AND repeat_rule<>''").fetchall()
    for r in rows:
        conn.execute("UPDATE reminders SET repeat_rule=NULL WHERE id=?", (r["id"],))
        try:
            at = following(r["repeat_rule"], datetime.fromisoformat(r["fire_at"]).astimezone(here.tzinfo), here)
        except (ValueError, TypeError):
            continue
        if r["light_command"] is None:
            conn.execute("UPDATE reminders SET dismissed=1 WHERE id<? AND notified=1 AND dismissed=0 AND text=? AND coalesce(person_name,'')=coalesce(?,'') AND light_command IS NULL", (r["id"], r["text"], r["person_name"]))
        conn.execute("INSERT INTO reminders(text, fire_at, person_name, light_command, repeat_rule, notified, dismissed, created_at) VALUES (?,?,?,?,?,0,0,?)",
                     (r["text"], at.astimezone(timezone.utc).isoformat(), r["person_name"], r["light_command"], r["repeat_rule"], datetime.now(timezone.utc).isoformat()))
    return len(rows)
