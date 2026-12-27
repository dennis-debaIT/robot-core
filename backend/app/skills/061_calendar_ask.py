"""„Was sind meine Termine im Januar?“, „Was steht in den nächsten 7 Tagen an?“, „Mehr nicht?“, „Wann ist der Zahnarzt?“

Die Kalendervorlage lud immer nur sieben Tage und nannte bei jedem unbekannten Zeitraum heute und morgen (25.12.2026)."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any

from app.services import date_de
from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_DAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
_MONTHS = tuple(m.capitalize() for m in date_de.MONTHS)
_M = "|".join(date_de.MONTHS)
_NUM = {"ein": 1, "eine": 1, "einem": 1, "einer": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "zehn": 10, "vierzehn": 14, "dreißig": 30, "paar": 3}
_N = r"(\d{1,2}|" + "|".join(_NUM) + ")"
_ABOUT = re.compile(r"\btermin\w*\b|\b(?:steht|stehen|liegt|liegen)\b.*\ban\b|\ban(?:steht|stehen)\b|\bkalender\b|\b(?:hab\w*|haben)\s+(?:ich|wir)\b.*\b(?:vor|geplant)\b|\bwas\s+(?:ist|passiert|kommt|haben\s+wir|habe?\s+ich|war)\b.*\b(?:los|geplant|vor|alles|an)\b", _I)
_NOT = re.compile(r"\b(?:trag\w*|erstell\w*|leg\w*|lösch\w*|entfern\w*|verschieb\w*|änder\w*|eintrag\w*|neue[nr]?\s+termin|erinner\w*|wetter|regnet|müll\w*|tonne\w*|abfuhr|spiel\w*|bundesliga|geburtstag\w*|fernseh\w*|kino|preis\w*|nicht\s+vergessen|"
                  r"frei|zeit|feiertag\w*|kosten|strom|stadt|welt|internet|abhol\w*|friseurtermin\s+machen)\b", _I)
_MORE = re.compile(r"^\W*(?:und\s+)?(?:mehr\s+nicht|sonst\s+(?:nichts|noch\s+(?:was|etwas))|(?:ist|war)\s+das\s+(?:schon\s+)?alles|noch\s+(?:mehr|was|etwas|weitere)|gibt\s+es\s+noch\s+mehr|(?:und\s+)?danach|und\s+dann|weiter|was\s+noch|nichts\s+weiter|und\s+sonst|mehr)(?:\s+(?:termine?|nichts|noch|so|denn))*\W*$", _I)
_AND = re.compile(r"^\W*(?:und\s+)?(?:im|in|am|für|nächste\w*|kommende\w*|diese\w*|ende|anfang|mitte|vom|übernächste\w*)\b.{2,40}$", _I)
_NEXT = re.compile(r"\b(?:wann\s+(?:ist|habe?\s+(?:ich|wir))|was\s+ist|welche[rs]?\s+ist|wie\s+lautet|mein|unser)\b.*\bnächste[rsn]?\s+termin\b", _I)
_WHEN = re.compile(r"^\W*(?:erika\W+)?(?:weißt\s+du\s*,?\s*)?wann\s+(?:(?:ist|sind|hab\w*|hat|muss|müssen|geht|gehen|haben|kommt|kommen|fahren|fahre|beginnt|startet)\s+)(?:(?:ich|wir|der|die|das|den|dem|mein\w*|unser\w*|noch\s+mal|nochmal|eigentlich|denn|wieder|zum|zur|zu|beim|bei|nächste\w*|es|los)\s+)*(?P<x>[\wäöüß-]{3,}(?:\s+[\wäöüß-]{2,}){0,3}?)(?:\s+(?:termin|an|dran|los|statt|wieder))*\W*$", _I)
_STOP = {"termin", "termine", "urlaub", "ferien", "zeit", "essen", "feierabend", "frei", "heute", "morgen", "geburtstag", "sonne", "müll", "auto", "voll", "fertig", "schluss", "nächste", "nächster", "geladen",
         "spiel", "spielt", "wetter", "zuletzt", "dunkel", "hell", "aufstehen", "wach"}


_PLAYS = re.compile(r"^\W*(?:erika\W+)?wann\s+(?:spielt|spielen)\s+(?:(?:der|die|das|denn|eigentlich|wieder)\s+)*(?P<x>[\wäöüß.-]{2,}(?:\s+[\wäöüß.-]{2,}){0,3}?)(?:\s+(?:wieder|das\s+nächste\s+mal|als\s+nächstes|nächstes\s+mal))?\W*$", _I)


def _without_names(text: str) -> str:
    """„Wann hat Jonas Musikschule?“ → „Wann hat Musikschule?“"""
    if not (m := re.match(r"^(\W*(?:erika\W+)?wann\s+(?:hat|haben|muss|geht|ist)\s+)(?P<n>[\wäöüß-]+)\s+(?=\S)", text, _I)):
        return text
    try:
        from app.modules.calendar.extras import people_names
        known = {n.split()[0].lower() for n in people_names() if n.strip()}
    except Exception:  # noqa: BLE001
        return text
    return m[1] + text[m.end():] if m["n"].lower() in known else text


def _num(word: str) -> int:
    return int(word) if word.isdigit() else _NUM[word.lower()]


def _month_span(year: int, month: int) -> tuple[date, date]:
    first = date(year, month, 1)
    return first, date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)


def period(text: str, today: date) -> tuple[str, date, date] | None:
    """(Überschrift, erster, letzter Tag). None, wenn kein Zeitraum genannt ist oder die Vorlage ihn schon kann (heute, morgen, Wochentag)."""
    t = " ".join(text.split())
    monday = today - timedelta(days=today.weekday())
    if hit := date_de.find(t, today):
        first, last, _ = hit
        return (f"Am {first.day}. {_MONTHS[first.month - 1]}" if first == last else f"Vom {first.day}.{first.month}. bis {last.day}.{last.month}.", first, last)
    if m := re.search(rf"\b(?:(?P<part>anfang|mitte|ende)\s+|im\s+|in\s+|für\s+(?:den\s+)?|(?:nächste[nr]?|kommende[nr]?|diese[nm]?)\s+)?(?P<m>{_M})\b(?:\s+(?P<y>20\d\d))?", t, _I):
        month = date_de.MONTHS.index(m["m"].lower()) + 1
        year = int(m["y"]) if m["y"] else today.year + (month < today.month)
        first, last = _month_span(year, month)
        name, part = _MONTHS[month - 1], (m["part"] or "").lower()
        if part:
            first, last = {"anfang": (first, first + timedelta(days=9)), "mitte": (first + timedelta(days=9), first + timedelta(days=19)), "ende": (first + timedelta(days=19), last)}[part]
        return f"{part.capitalize()} {name}" if part else f"Im {name}", max(first, today), last
    if re.search(r"\bnächste[nms]*\s+monat\b", t, _I):
        first, last = _month_span(today.year + today.month // 12, today.month % 12 + 1)
        return "Nächsten Monat", first, last
    if re.search(r"\b(?:diese[nms]*\s+monat|bis\s+(?:zum\s+)?(?:ende\s+des\s+monats|monatsende))\b", t, _I):
        return "Diesen Monat noch", today, _month_span(today.year, today.month)[1]
    if re.search(r"\bzwischen\s+den\s+(?:jahren|feiertagen)\b", t, _I):
        return "Zwischen den Jahren", max(today, date(today.year, 12, 27)), date(today.year, 12, 31)
    if m := re.search(rf"\bnächste[nr]?\s+{_N}?\s*(?P<u>tagen?|wochen|monaten?)\b|\bkommenden\s+{_N}?\s*(?P<u2>tagen?|wochen|monaten?)\b", t, _I):
        unit = (m["u"] or m["u2"]).lower()
        said = m[1] or m[3]
        n = _num(said) if said else {"t": 7, "w": 4, "m": 3}[unit[0]]
        days = min(366, n * {"t": 1, "w": 7, "m": 30}[unit[0]])
        return f"In den nächsten {said or ''} {unit.capitalize()}".replace("  ", " "), today, today + timedelta(days=days)
    if m := re.search(rf"\bin\s+{_N}\s+wochen?\b", t, _I):
        first = monday + timedelta(days=7 * _num(m[1]))
        return f"In der Woche ab {first.day}.{first.month}.", first, first + timedelta(days=6)
    if re.search(r"\bübernächste\w*\s+woche\b", t, _I):
        return "Übernächste Woche", monday + timedelta(days=14), monday + timedelta(days=20)
    if re.search(r"\bdiese\w*\s+woche\b", t, _I):
        return "Diese Woche noch", today, monday + timedelta(days=6)
    if re.search(r"\bletzte\w*\s+woche\b", t, _I):
        return "Letzte Woche", monday - timedelta(days=7), monday - timedelta(days=1)
    if m := re.search(rf"\b(?:letzte[nr]?|vergangene[nr]?)\s+({'|'.join(_DAYS)})\b", t, _I):
        back = (today.weekday() - [d.lower() for d in _DAYS].index(m[1].lower())) % 7 or 7
        return f"Letzten {m[1].capitalize()}", today - timedelta(days=back), today - timedelta(days=back)
    if re.search(r"\b(?:nächstes|kommendes|neues|neuen)\s+jahr\b", t, _I):
        return f"Anfang {today.year + 1}", date(today.year + 1, 1, 1), date(today.year + 1, 3, 31)
    if re.search(r"\b(?:demnächst|bald|in\s+nächster\s+zeit|die\s+nächste\s+zeit)\b", t, _I):
        return "In den nächsten zwei Wochen", today, today + timedelta(days=14)
    return None


def fetch(first: date, last: date) -> list[dict[str, Any]] | None:
    """Termine, die in den Zeitraum hineinreichen, nach Beginn sortiert. None: Home Assistant antwortet nicht vollständig."""
    import urllib.parse
    from app.search.providers.homeassistant import HomeAssistantProvider
    from app.services import equipment
    ha = HomeAssistantProvider()
    chosen = [c for c in ((equipment.config().get("calendar") or {}).get("selected_calendars") or []) if c] or None
    out, seen = [], set()
    for cal in ha._filter_calendars(ha.list_calendars(), chosen, None):
        query = urllib.parse.urlencode({"start": f"{first.isoformat()}T00:00:00", "end": f"{(last + timedelta(days=1)).isoformat()}T00:00:00"})
        rows = ha._get(f"/calendars/{cal.get('entity_id')}?{query}")
        if not isinstance(rows, list):
            return None
        for ev in rows:
            s, e, title = ev.get("start") or {}, ev.get("end") or {}, " ".join(str(ev.get("summary") or "").split())
            try:
                if s.get("dateTime"):
                    at, until = datetime.fromisoformat(s["dateTime"][:19]), datetime.fromisoformat(str(e.get("dateTime") or s["dateTime"])[:19])
                    row = {"day": at.date(), "to": until.date() if until.time() != datetime.min.time() else max(at.date(), until.date() - timedelta(days=1)), "time": f"{at:%H:%M}", "until": f"{until:%H:%M}" if until.date() == at.date() else "", "end": until}
                else:
                    day = date.fromisoformat(str(s["date"])[:10])
                    row = {"day": day, "to": max(day, date.fromisoformat(str(e.get("date") or s["date"])[:10]) - timedelta(days=1)), "time": "", "until": "", "end": None}
            except (KeyError, TypeError, ValueError):
                continue
            key = (title.lower(), row["day"], row["time"])
            if title and key not in seen and row["to"] >= first and row["day"] <= last:
                seen.add(key)
                out.append({**row, "ev": {**ev, "_entity_id": cal.get("entity_id")}, "title": title, "where": str(ev.get("location") or "").strip()})
    return sorted(out, key=lambda r: (r["day"], r["time"]))


def _day(d: date, today: date) -> str:
    near = {0: "heute", 1: "morgen", 2: "übermorgen", -1: "gestern"}.get((d - today).days)
    return near or (f"{_DAYS[d.weekday()]}, {d.day}.{d.month}.")


def spoken(rows: list[dict[str, Any]], today: date, limit: int = 7, one_day: bool = False) -> str:
    """„heute Erster Weihnachtstag; dienstags um 19:00 Uhr Training“ — was sich wöchentlich wiederholt, nur einmal."""
    from app.services.summary_service import spoken_title
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault((r["title"].lower(), r["time"]), []).append(r)
    parts, regular = [], []
    for (_, clock), same in groups.items():
        r, title = same[0], spoken_title(same[0]["title"])
        at = f" um {clock} Uhr" if clock else ""
        days = {x["day"].weekday() for x in same}
        if len(same) >= 3 and len(days) == 1:
            regular.append(f"{_DAYS[days.pop()].lower()}s{at} {title}")
        elif one_day:
            parts.append(f"{f'{clock} Uhr ' if clock else ''}{title}")
        elif r["to"] > r["day"] and not clock:
            parts.append(f"{r['day'].day}.{r['day'].month}. bis {r['to'].day}.{r['to'].month}. {title}")
        elif len(same) > 1:
            parts.append(f"{' und '.join(_day(x['day'], today) for x in same[:3])}{at} {title}")
        else:
            parts.append(f"{_day(r['day'], today)}{at} {title}")
    more = f". Dazu noch {len(parts) - limit} weitere" if len(parts) > limit else ""
    weekly = f"{'. Regelmäßig: ' if parts else ''}{'; '.join(regular[:4])}" if regular else ""      # Serien zum Schluss, sonst gehen einzelne Termine unter
    return "; ".join(parts[:limit]) + more + weekly + "."


def _card(core: Any, rows: list[dict[str, Any]], title: str) -> None:
    items = [{"group": f"{_DAYS[r['day'].weekday()]}, {r['day']:%d.%m.}", "when": (f"{r['time']}–{r['until']}" if r["until"] else r["time"]) or ("ganztägig" if r["to"] == r["day"] else f"bis {r['to']:%d.%m.}"),
              "title": r["title"], "icon": "event", **({"detail": r["where"]} if r["where"] else {})} for r in rows[:30]]
    if items:
        core._set_reply_card({"type": "list", "title": title, "items": items})


def _none_there() -> str | None:
    from app.search.providers.homeassistant import HomeAssistantProvider
    from app.services import equipment
    if HomeAssistantProvider().list_calendars():
        return None
    return {"weg": "Home Assistant antwortet gerade nicht, deshalb komme ich nicht an den Kalender.",
            "fehlt": "Ein Kalender ist noch nicht verbunden. Das geht im Admin unter Verbindung."}.get(equipment.home_assistant(), "Einen Kalender habe ich nicht gefunden. Einrichten kannst du ihn in Home Assistant.")


def _previous(person: str | None) -> str:
    """Letzte Äußerung der Person, wenn es dabei um Termine ging."""
    from datetime import timezone
    from app.database.db import get_connection
    from app.search.providers.homeassistant import HomeAssistantProvider
    since = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    with get_connection() as conn:
        rows = conn.execute("SELECT message FROM conversation_messages WHERE role='user' AND lower(coalesce(person_name,''))=lower(?) AND created_at>=? ORDER BY id DESC LIMIT 3", (person or "", since)).fetchall()
    for r in rows:
        text = str(r["message"])
        if _ABOUT.search(text) and not _NOT.search(text) or HomeAssistantProvider().can_handle(text):
            return text
        if not (_MORE.match(text) or _AND.match(text)):
            return ""
    return ""


def _shown_until(text: str, today: date) -> date:
    if p := period(text, today):
        return p[2]
    if re.search(r"\bnächste\w*\s+woche\b", text, _I):
        return today + timedelta(days=13 - today.weekday())
    if re.search(r"\bwoche|\bwochenende\b", text, _I):
        return today + timedelta(days=6 - today.weekday())
    return today + timedelta(days=1)


def _people() -> list[str]:
    from app.integrations.robot_core import RobotCore
    return RobotCore._person_names()


def _same(word: str, title: str) -> bool:
    """„Zahnarzt“ ~ „Zahnarzttermin“, „Handwerker“ ~ „Handwerkern“, aber „Kerstin“ nicht ~ „Kersti“"""
    return title.startswith(word) or len(title) >= 5 and word.startswith(title) and word[len(title):] in (("n", "en", "e", "s") if title[-1] in "rl" else ("en", "e", "s"))


def find(term: str, today: date) -> list[dict[str, Any]]:
    words = [w.lower() for w in re.findall(r"[\wäöüß]{3,}", term) if w.lower() not in _STOP]
    if len(words) == 1 and words[0] in {n.lower() for n in _people()}:
        return []                               # „Wann kommt Mia?“ fragt nicht nach einem Termin
    if not words:
        return []
    return [r for r in fetch(today, today + timedelta(days=365)) or [] if all(any(_same(w, t) for t in re.findall(r"[\wäöüß]+", r["title"].lower())) for w in words)]


_FREE = re.compile(r"^\W*(?:erika\W+)?(?:hab\w*|haben|bin|sind|ist)\s+(?:ich|wir)?\b.*\b(?:zeit|frei|was\s+vor|etwas\s+vor|schon\s+was)\W*$", _I)
_PARTS = {"morgens": ("05:00", "11:00"), "vormittags": ("08:00", "12:00"), "mittags": ("11:30", "14:30"), "nachmittags": ("12:00", "18:00"), "abends": ("17:00", "23:59"), "nachts": ("22:00", "23:59")}


def free(text: str, now: datetime) -> str | None:
    """„Habe ich am Dienstag um 15 Uhr Zeit?“, „Sind wir am Freitagabend frei?“"""
    from app.services import time_parse_de as T
    if not _FREE.match(text) or re.search(r"\b(?:schul|arbeits|urlaub)\w*\b", text, _I):
        return None
    plain = date_de.plain(text, now.date())
    if hit := date_de.find(plain, now.date()):
        day, plain = hit[0], f"{plain[:hit[2][0]]} {plain[hit[2][1]:]}"
        when = T.parse_when(f"übermorgen {plain}")
        if hit[0] != hit[1]:
            return None
    else:
        when = T.parse_when(plain)
        if when.unsupported or when.day_offset is None:
            return None
        day = now.date() + timedelta(days=when.day_offset)
    if when.unsupported:
        return None
    if said := _none_there():
        return said
    rows = fetch(day, day)
    if rows is None:
        return "Der Kalender antwortet gerade nicht vollständig. Versuch es gleich noch einmal."
    name = _day(day, now.date())
    name = name if name in ("heute", "morgen", "übermorgen") else f"am {name.rstrip('.')}."
    span = None
    if when.at is not None:
        start = datetime.combine(day, when.at.time().replace(tzinfo=None))
        span = (f"{start:%H:%M}", f"{start + timedelta(hours=1):%H:%M}" if start.hour < 23 else "23:59")
        name += f" um {start:%H:%M} Uhr"
    elif when.daypart:
        span = _PARTS[when.daypart]
        name += {"morgens": " früh", "vormittags": " vormittag", "mittags": " mittag", "nachmittags": " nachmittag", "abends": " abend", "nachts": " nacht"}[when.daypart]
    rows = [r for r in rows if not span or not r["time"] or r["time"] < span[1] and (r["until"] or f"{min(23, int(r['time'][:2]) + 1):02d}{r['time'][2:]}") > span[0]]
    if not rows:
        return f"Ja, {name} steht nichts im Kalender."
    timed = [r for r in rows if r["time"]]
    return f"{'Da steht schon etwas im Kalender' if timed else 'Mit Uhrzeit steht nichts drin, nur ganztägig'}: {spoken(rows, now.date(), one_day=True)}"


_LASTS = re.compile(r"^\W*(?:erika\W+)?(?:und\s+)?wie\s+lange\s+(?:dauert|geht)\s+(?:denn\s+)?(?:der|die|das|mein\w*|unser\w*)\s+(?P<x>[\wäöüß -]{4,40}?)(?:\s+(?:heute|morgen|noch|eigentlich))*\W*$", _I)
_WHO_HAS = re.compile(r"^\W*(?:erika\W+)?wer\s+hat\s+(?P<d>.+?)\s+(?:(?:einen|irgendwelche|alles)\s+)*(?:termine?|etwas\s+vor|was\s+vor)\W*$", _I)


def lasts(term: str, today: date) -> str | None:
    rows = find(term, today)
    if not rows:
        return None
    r = rows[0]
    said = spoken([r], today).rstrip(".")
    if not r["time"]:
        return f"{said[:1].upper()}{said[1:]}. Das ist ganztägig eingetragen."
    if not r["until"] or r["until"] == r["time"]:
        return f"{said[:1].upper()}{said[1:]}. Ein Ende ist nicht eingetragen."
    a, b = (int(x[:2]) * 60 + int(x[3:]) for x in (r["time"], r["until"]))
    hours, minutes = divmod(b - a, 60)
    span = " und ".join(x for x in (f"{hours} Stunde{'n' if hours != 1 else ''}" if hours else "", f"{minutes} Minuten" if minutes else "") if x)
    return f"{span}: {said} bis {r['until']} Uhr."


def who_has(when: str, now: datetime) -> str | None:
    """„Wer hat am Freitag Termine?“ Wem ein Termin gehört, steht nur manchmal im Titel, deshalb wird alles genannt."""
    from app.services import time_parse_de as T
    day = T.parse_when(when)
    if day.unsupported or day.day_offset is None:
        return None
    if said := _none_there():
        return said
    d = now.date() + timedelta(days=day.day_offset)
    rows = fetch(d, d)
    name = _day(d, now.date())
    name = name if day.day_offset in (0, 1, 2) else f"am {_DAYS[d.weekday()]}"
    if rows is None:
        return "Der Kalender antwortet gerade nicht vollständig. Versuch es gleich noch einmal."
    return f"{name[:1].upper()}{name[1:]}: {spoken(rows, now.date(), one_day=True)}" if rows else f"{name[:1].upper()}{name[1:]} steht nichts im Kalender."


def answer(ctx: SkillContext) -> str | None:
    from app.services.time_parse_de import now_local
    text, now = " ".join((ctx.message or "").split()), now_local()
    today = now.date()
    if len(text) > 120:
        return None
    if _MORE.match(text):
        if not (before := _previous(ctx.person_name)):
            return None
        upcoming = _NEXT.search(before)
        first = today if upcoming else max(today, _shown_until(before, today)) + timedelta(days=1)
        last = first + timedelta(days=14 if upcoming else 30)
        rows = fetch(first, last)
        if rows is None:
            return "Der Kalender antwortet gerade nicht vollständig."
        if upcoming:                    # nach „Wann ist mein nächster Termin?“: der ist schon genannt
            rows = [r for r in rows if r["time"] and (r["day"], r["time"]) > (today, f"{now:%H:%M}")][1:]
        rows = [r for r in rows if r["day"] >= first]
        _card(ctx.core, rows, "Weitere Termine")
        return f"Danach stehen noch an: {spoken(rows, today)}" if rows else f"Nein, bis zum {last.day}.{last.month}. steht sonst nichts im Kalender."
    if _NEXT.search(text):
        if said := _none_there():
            return said
        rows = [r for r in fetch(today, today + timedelta(days=120)) or [] if (r["end"] or datetime.combine(r["to"], datetime.max.time())) > now.replace(tzinfo=None) and (r["day"], r["time"]) >= (today, f"{now:%H:%M}" if r["time"] else "")]
        timed = [r for r in rows if r["time"]]
        pick = timed[:1] or rows[:1]
        if not pick:
            return "In den nächsten Monaten ist kein Termin eingetragen."
        _card(ctx.core, pick, "Nächster Termin")
        return f"Dein nächster Termin: {spoken(pick, today)}"
    if said := free(text, now):
        return said
    if m := _LASTS.match(text):
        return lasts(m["x"], today)
    if (m := _WHO_HAS.match(text)) and (said := who_has(m["d"], now)):
        return said
    if m := re.match(r"^\W*(?:erika\W+)?wann\s+(?:ist|hab\w*\s+(?:ich|wir))\s+(?:der|die|das|den|mein\w*|unser\w*)\s+nächste[rsn]?\s+(?P<x>[\wäöüß-]{4,40}?)(?P<t>termin)?\W*$", text, _I):
        if (rows := [] if _NOT.search(text) or m["x"].lower() in _STOP else find(m["x"], today)):
            _card(ctx.core, rows[:6], "Termine")
            said = spoken(rows[:1], today)
            return said[:1].upper() + said[1:]
        if m["t"] and not _NOT.search(text):
            return _none_there() or f"Einen {m['x'][:1].upper() + m['x'][1:]}termin finde ich nicht im Kalender."
    if (m := _PLAYS.match(text)) and (rows := find(m["x"], today)):         # der eigene Verein steht im Kalender, nicht in der Liga
        _card(ctx.core, rows[:6], "Termine")
        said = spoken(rows[:3], today)
        return said[:1].upper() + said[1:]
    if m := _WHEN.match(_without_names(text)):
        rows = [] if _NOT.search(text) else find(m["x"], today)
        if not rows:
            return None
        _card(ctx.core, rows[:6], "Termine")
        said = spoken(rows[:4], today)
        return said[:1].upper() + said[1:]
    follow = bool(_AND.match(text)) and not _ABOUT.search(text) and bool(_previous(ctx.person_name))
    if _NOT.search(text) or not (_ABOUT.search(text) or follow):
        return None
    when = period(text, today)
    if when is None:
        if not re.search(r"\b(?:termine|kalender)\b", text, _I) or re.search(rf"\b(?:heute|morgen|übermorgen|gestern|woche|wochenende|{'|'.join(_DAYS)})\b", text, _I) or not re.search(r"\?|\b(?:welche|was|zeig|lies|nenn|sag)\w*\b", text, _I):
            return None
        when = ("In den nächsten zwei Wochen", today, today + timedelta(days=14))
    if said := _none_there():
        return said
    label, first, last = when
    rows = fetch(first, last)
    if rows is None:
        return "Der Kalender antwortet gerade nicht vollständig. Versuch es gleich noch einmal."
    if last >= today:
        rows = [r for r in rows if not r["end"] or r["end"] > now.replace(tzinfo=None)]
    if not rows:
        return f"{label} {'war' if last < today else 'ist'} nichts im Kalender eingetragen."
    _card(ctx.core, rows, f"Termine {label[:1].lower()}{label[1:]}")
    return f"{label}: {spoken(rows, today, one_day=first == last)}"


def _handle(ctx: SkillContext):
    try:
        return answer(ctx), None
    except Exception as exc:  # noqa: BLE001 — dann die einfache Kalendervorlage
        from app.audit.service import AuditService
        AuditService().log_warn(source="skills.calendar_ask", message=f"{type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="calendar_ask", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
