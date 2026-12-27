"""Erinnerungen verwalten und die Formulierungen, die sonst falsch oder gar nicht ankamen.

27.12.2026: „gestern um 8“ wurde heute Abend, „am letzten Freitag im Monat“ einmalig, „um 8 und um 20 Uhr“ ging nur mit
Sprachmodell. „Woran sollst du mich erinnern?“ und „Verschieb die Erinnerung“ kannte Erika nicht."""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta, timezone
from importlib import import_module

from app.services import reminder_words as W
from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_OFTEN = re.compile(r"\b(?:alle|jede)\s+(?:\S+\s+)?(?:minuten?|halbe\s+stunde|viertelstunde)\b", _I)
_BARE = re.compile(r"^\W*(?:erika\W+)?(?:(?:kannst|könntest)\s+du\s+)?(?:(?:mach|stell|setz|erstell|leg)\w*\s+)?(?:(?:mir|uns|bitte|mal)\s+)*(?:eine\s+)?(?:neue\s+)?erinnerung(?:\s+(?:machen|stellen|erstellen|anlegen|an))?\W*$", _I)
_WHEN_ASK, _WEEKEND_ASK = "Wann soll ich dich erinnern?", "Am Samstag oder am Sonntag, und um wie viel Uhr?"
_SENTENCE = "Gern. Sag mir in einem Satz, wann und woran, zum Beispiel: Erinnere mich am Samstag um 9 an den Müll."
_WEEK_ASK = "An welchem Tag nächste Woche, und um wie viel Uhr?"
_WEEK = re.compile(rf"\bnächste\s+woche\b(?!\s+(?:am\s+)?{W._WD})", _I)
_open: dict[str, tuple[float, str, str | None, str]] = {}
_lock = threading.Lock()
_TRIGGER = re.compile(r"\berinner|\bbescheid\b|\bworan\b", _I)
_LIST = re.compile(r"^\W*(?:erika\W+)?(?:woran\s+(?:soll|sollst|muss|musst|wirst|erinnerst)\s+(?:du|ich|wir)\b.*|(?:welche|was\s+für)\s+(?:offene[n]?\s+)?erinnerungen\b.*|(?:hab\w*|haben)\s+(?:ich|wir)\s+(?:(?:noch|offene|heute|morgen|eigentlich)\s+)*erinnerungen\b.*"
                   r"|(?:zeig|lies|nenn|sag)\w*\s+(?:mir\s+|uns\s+)?(?:(?:bitte|mal|alle|meine|die|unsere)\s+)*erinnerungen\b(?:\s+vor)?|(?:gibt\s+es|sind)\s+(?:noch\s+)?(?:offene\s+)?erinnerungen\b.*|meine\s+erinnerungen)\W*$", _I)
_WHEN = re.compile(r"^\W*(?:erika\W+)?wann\s+(?:erinnerst\s+du\s+(?:mich|uns)|(?:werde|werden)\s+(?:ich|wir))\s+(?:denn\s+|noch\s+mal\s+|wieder\s+)*(?:ans?|daran,?(?:\s+dass)?)\s+(?P<x>.+?)(?:\s+erinnert)?\W*$", _I)
_MOVE = re.compile(r"\b(?:verschieb|verleg|änder|stell|leg)\w*\s+(?:bitte\s+)?(?:die|meine|den)\s+(?:erinnerung)\b\s*(?:(?:an|für|zum|zur|mit)\s+(?P<x>.+?)\s+)?(?P<t>(?:auf|um|nach|zu)\s+.+?)(?:\s+um)?\W*$", _I)
_DROP = re.compile(r"^\W*(?:erika\W+)?(?:(?:du\s+)?(?:brauchst|musst|sollst)\s+(?:du\s+)?(?:mich|uns)\s+nicht\s+(?:mehr\s+)?(?:(?:ans?|daran,?(?:\s+dass)?)\s+(?P<a>.+?)\s+)?(?:zu\s+)?erinnern|erinner\w*\s+(?:mich|uns)\s+(?:bitte\s+)?nicht\s+(?:mehr|länger)\s+(?:ans?|daran,?(?:\s+dass)?)\s+(?P<b>.+?))\W*$", _I)
_AGAIN = re.compile(r"^\W*(?:erika\W+)?erinner\w*\s+(?:mich|uns)\s+(?:bitte\s+)?(?P<t>.+?)\s+(?:noch\s*mal|wieder|erneut)\W*$|^\W*(?:erika\W+)?erinner\w*\s+(?:mich|uns)\s+(?:bitte\s+)?(?:noch\s*mal|wieder|erneut)\s+(?P<u>.+?)\W*$", _I)


def _often(row: dict) -> str:
    from app.services import repeating, time_parse_de as T
    at = datetime.fromisoformat(row["fire_at"].replace("Z", "+00:00")).astimezone(T.now_local().tzinfo)
    if not row["repeat_rule"]:
        return T.describe_when(at)
    return repeating.spoken(row["repeat_rule"]) + ("" if row["repeat_rule"].startswith("h") else f" um {at:%H:%M} Uhr")


def _move(term: str, new: str, person: str | None) -> str | None:
    """„Verschieb die Erinnerung an den Arzt auf 10 Uhr“. Ohne neuen Tag bleibt der Tag."""
    from app.database.db import get_connection
    from app.services import date_de, repeating, time_parse_de as T
    rows = W.open_rows(person)
    hits = W.matching(rows, term) if term else rows
    if not hits:
        return f"Ich habe keine Erinnerung zu „{term}“ gefunden." if term else "Du hast keine aktiven Erinnerungen."
    if len(hits) > 1:
        return "Welche meinst du: " + " oder ".join(f"{r['text']} {_often(r)}" for r in hits[:4]) + "?"
    row, now = hits[0], T.now_local()
    old = datetime.fromisoformat(row["fire_at"].replace("Z", "+00:00")).astimezone(now.tzinfo)
    if (m := _SHIFT.match(new.strip())) and not row["repeat_rule"]:
        n = float(m["n"]) if m["n"].isdigit() else 0.5 if "halbe" in m["n"].lower() else T.number_from_word(m["n"].lower())
        if n:
            u = m["u"].lower()
            at = old + timedelta(minutes=n * (15 if u.startswith("viertel") else 1 if u.startswith("min") else 60 if u.startswith("st") else 1440 if u.startswith("tag") else 10080))
            with get_connection() as conn:
                W.move(conn, row, at.astimezone(timezone.utc).isoformat())
            return f"Okay, ich erinnere dich {_often({**dict(row), 'fire_at': at.isoformat()})} an: {row['text']}."
    said = date_de.plain(re.sub(r"^(?:auf|nach|zu)\s+", "", new, flags=_I), now.date())
    if date_de.past(said):
        return "Das liegt schon in der Vergangenheit. Auf wann soll ich sie verschieben?"
    if hit := date_de.find(said, now.date()):
        day, said = hit[0], f"{said[:hit[2][0]]} {said[hit[2][1]:]}".strip()
    else:
        when = T.parse_when(said)
        day = now.date() + timedelta(days=when.day_offset) if re.search(r"\b(?:heute|(?:über)?morgen|\w*tag|mittwoch|sonnabend|tagen)\b", said, _I) and when.day_offset is not None else None
    if said and not re.search(r"\bum\b", said, _I):
        said = re.sub(r"(?=\b(?:halb|viertel|dreiviertel|\d{1,2}|eins|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|elf|zwölf)\b)", "um ", said, count=1)
    clock = import_module("app.skills.109_every").clock(re.sub(r"\b(?:am\s+)?(?:heute\b|(?:(?:mon|diens|donners|frei|sams|sonn)tag|mittwoch|sonnabend)(?:(?P<p>vormittag|mittag|nachmittag|abend|nacht)|(?P<m>morgen))?\b)",
                                                                lambda m: f" {m['p']}s " if m["p"] else " morgens " if m["m"] else " ", said, flags=_I))
    if not clock and not day:
        return "Auf wann soll ich sie verschieben?"
    hour, minute = clock or (old.hour, old.minute)
    if row["repeat_rule"]:
        if day or row["repeat_rule"].startswith("h"):
            return "Bei einer wiederkehrenden Erinnerung kann ich nur die Uhrzeit ändern. Für andere Tage lösch sie bitte und leg sie neu an."
        _, at = repeating.first(row["repeat_rule"], hour, minute, now)
    else:
        day = day or old.date()
        at = datetime(day.year, day.month, day.day, hour, minute, tzinfo=now.tzinfo)
    if at <= now:
        return "Dieser Zeitpunkt ist schon vorbei."
    with get_connection() as conn:
        W.move(conn, row, at.astimezone(timezone.utc).isoformat())
    return f"Okay, ich erinnere dich {_often({**row, 'fire_at': at.isoformat()})} an: {row['text']}."


def _again(when: str, person: str | None, core) -> str | None:
    """„Erinnere mich in 10 Minuten nochmal“: woran, steht in der letzten Erinnerung."""
    from app.services import time_parse_de as T
    since = datetime.now(timezone.utc) - timedelta(hours=2)
    from app.database.db import get_connection
    with get_connection() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM reminders WHERE notified=1 AND light_command IS NULL ORDER BY fire_at DESC LIMIT 10").fetchall()]
    row = next((r for r in rows if since <= datetime.fromisoformat(r["fire_at"].replace("Z", "+00:00")).astimezone(timezone.utc)
                and (not (r["person_name"] or "").strip() or person and W.same_person(r["person_name"], person))), None)
    if not row or T.strip_time_expressions(when).strip(" ,.in"):
        return None
    said = core._try_reminder_command(f"Erinnere mich {when} an {row['text']}", person)
    if said and said.startswith("Ich erinnere"):
        with get_connection() as conn:
            conn.execute("UPDATE reminders SET dismissed=1 WHERE id=?", (row["id"],))
    return said


def _add(text: str, person: str | None, core) -> str | None:
    from app.services import date_de, time_parse_de as T
    E = import_module("app.skills.109_every")
    today = T.now_local().date()
    if _OFTEN.search(text):
        return "So oft kann ich dich nicht erinnern, höchstens jede Stunde. Sag zum Beispiel: Erinnere mich stündlich ans Lüften. Für ein einzelnes Mal geht auch ein Timer."
    if both := W.two_clocks(text) or W.two_days(text):
        said = [_add(t, person, core) for t in both]
        return " ".join(s for s in said if s) if all(said) else None
    head = text[:m.start()] if (m := W._MARK.search(text)) else text
    if date_de.past(head):
        return "Das liegt schon in der Vergangenheit. Für wann soll ich dich erinnern?"
    text = date_de.plain(date_de.roughly(text, today), today)
    said = E.every(text, person) or E.dated(text, person) or core._try_reminder_command(text, person)
    if not said and T.parse_when(text).reason == "Uhrzeit heute schon vorbei":
        return "Diese Uhrzeit ist heute schon vorbei. Um wie viel Uhr soll ich dich erinnern?"
    return said


_ALL_OF_US = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?erinner\w*\s+(?:bitte\s+)?(?:uns\s+(?:alle|beide)|alle)\b", _I)
_THEIRS = re.compile(r"\b(?:welche|was\s+für|zeig\w*|hat|gibt\s+es)\b.*\berinnerungen\b|\bworan\b.*\berinner\w*", _I)


def _for_all(text: str, core) -> str | None:
    """„Erinnere uns alle um 18 Uhr ans Essen“: ohne Namen gilt sie für jeden im Haus."""
    if not (m := _ALL_OF_US.match(text)):
        return None
    said = _add(f"Erinnere mich{text[m.end():]}", None, core)
    return re.sub(r"(?<=rinnere )dich\b", "euch", said) if said else None


_WHAT_FOR = re.compile(r"^\W*(?:und\s+)?(?:ans?|daran,?\s+dass|zum|zur)\s+(?P<x>[^?]{2,60}?)\W*$", _I)
_SHIFT = re.compile(r"^um\s+(?P<n>\d{1,3}|[a-zäöüß]+(?:\s+halbe)?)\s+(?P<u>minuten?|stunden?|tage?|wochen?|viertelstunde)(?:\s+(?:später|nach\s+hinten))?$", _I)


def _name_it(text: str, person: str | None) -> str | None:
    """„Erinnere mich in 10 Minuten.“ – „An den Kuchen.“ trägt den Grund nach."""
    m = _WHAT_FOR.match(text)
    if not m or not re.match(r"^Ich erinnere dich (?:in|um|morgen|heute)\b[^:]*\.$", import_module("app.skills.004_never_mind").last_reply(person).strip()):
        return None
    from app.database.db import get_connection
    bare = [r for r in W.open_rows(person) if re.fullmatch(r"\W*erinnerung\W*", r["text"] or "", _I)]
    if not bare:
        return None
    row = max(bare, key=lambda r: r["id"])
    what = re.sub(r"^(?:den|die|das|der|dem)\s+", "", m["x"], flags=_I)
    what = what[:1].upper() + what[1:]
    with get_connection() as conn:
        conn.execute("UPDATE reminders SET text = ? WHERE id = ?", (what, row["id"]))
    return f"Okay, ich erinnere dich {_often(row)} an: {what}."


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if said := _name_it(text, ctx.person_name):
        return said, None
    person, core = ctx.person_name, ctx.core
    if said := _for_all(text, core):
        return said, None
    if _THEIRS.search(text) and (other := next((n for n in core._person_names() if re.search(rf"\b{re.escape(n)}s?\b", text, _I) and not (person and W.same_person(n, person))), None)):
        return f"Die Erinnerungen von {other} nenne ich nur {other} selbst.", None
    with _lock:
        since, asked, who, week = _open.pop((person or "").lower(), (0.0, "", None, ""))
    if asked and time.monotonic() - since < 120 and len(text.split()) <= 8 and "?" not in text:
        if re.fullmatch(r"\W*(?:nein|egal|vergiss\s+es|lass\s+(?:es|mal)|gar\s+nicht|abbrechen|doch\s+nicht)\W*", text, _I):
            return "Okay, keine Erinnerung.", None
        if W.only_time(text):
            return _order(f"Erinnere mich {week}{text.strip(' .!') if not re.fullmatch(r'[0-9: ]+', text) else 'um ' + text} an {asked}", who, person, core), None
    if not _TRIGGER.search(text) or len(text) > 200:
        return None, None
    if _BARE.match(text):
        return _SENTENCE, None
    if _LIST.match(text):
        said = core._try_reminder_command("Welche Erinnerungen habe ich?", person)
        from app.modules.calendar import talk
        if events := talk.reminders_spoken(person):
            said = f"An diese Termine erinnere ich dich: {events}." if str(said or "").startswith("Du hast keine") else f"{said} Dazu an diese Termine: {events}."
        return said, None
    if m := _WHEN.match(text):
        hits = W.matching(W.open_rows(person), m["x"])
        return ("Ich erinnere dich " + " und ".join(f"{_often(r)} an: {r['text']}" for r in hits[:3]) + "." if hits
                else f"Eine Erinnerung zu „{m['x']}“ habe ich nicht."), None
    if m := _DROP.match(text):
        term = m["a"] or m["b"]
        return core._cancel_reminders(f"Lösche die Erinnerung an {term}" if term else "Lösche die Erinnerung", person), None
    if m := _MOVE.search(text):
        return _move(m["x"] or "", m["t"], person), None
    if (m := _AGAIN.match(text)) and (said := _again(m["t"] or m["u"], person, core)):
        return said, None
    plan = W.canonical(text, core._person_names())
    if not plan:
        return None, None
    other, order = plan
    if other and person and W.same_person(other, person):
        other = None
    from app.services import date_de, time_parse_de as T
    if other and not re.search(r"\b(?:an|ans|dass)\b", order, _I):
        return None, None
    weekend = re.search(r"\b(?:am|dieses|nächstes|kommendes)\s+wochenende\b", order, _I) and not re.search(r"\bimmer\b|\bjedes\b", order, _I)
    week = _WEEK.search(order) and not re.search(rf"\b{W._WD}", order, _I)
    if weekend or week or not W._timed(order):
        if not W._MARK.search(order):
            return None, None
        topic = W.topic_of(re.sub(r"\b(?:am|dieses|nächstes|kommendes)\s+wochenende\b|\bnächste\s+woche\b", " ", order[len("Erinnere mich "):], flags=_I))
        if week:
            return _ask(_WEEK_ASK, topic, other, person), None
        return _ask(_WEEKEND_ASK if weekend else _WHEN_ASK, topic, other, person), None
    if not W._MARK.search(order) and W._NOUN.match(text) and not T.parse_duration_seconds(order) and T.parse_when(order).at is None:
        return _SENTENCE, None
    if not other and order.rstrip(" .!?").lower() == re.sub(r"^\W*erika\W+", "", text, flags=_I).rstrip(" .!?").lower() and not W.two_clocks(order) and not date_de.past(order) \
            and not W.two_days(order) and not _OFTEN.search(order) and date_de.roughly(order, T.now_local().date()) == order and date_de.plain(order, T.now_local().date()) == order and T.parse_when(order).reason != "Uhrzeit heute schon vorbei":
        return None, None                   # der übliche Weg kann das schon
    return _order(order, other, person, core), None


def _ask(question: str, topic: str, other: str | None, person: str | None) -> str | None:
    if not topic:
        return None
    with _lock:
        _open[(person or "").lower()] = (time.monotonic(), topic, other, "nächste Woche " if question == _WEEK_ASK else "")
    return question.replace("ich dich", f"ich {other}") if other else question


def _order(order: str, other: str | None, person: str | None, core) -> str | None:
    said = _add(order, other or person, core)
    if said and (said.startswith(("Das liegt schon", "Diese Uhrzeit ist heute")) or other and said.endswith("?")):
        return _ask(said, W.topic_of(order[len("Erinnere mich "):]), other, person)
    if said and other:
        said = said.replace("rinnere dich", f"rinnere {other}")
    return said


SKILL = Skill(name="reminders", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
