"""Zeitversetzter Lichtbefehl ('schalte um 20 Uhr das Licht aus', 'bei Sonnenuntergang das Licht an')."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from app.services.light_words import plain
from app.skills.base import Skill, SkillContext


_I = re.IGNORECASE
_SUN = re.compile(r"\b(?:(?P<n>\d{1,3}|[a-zäöüß]+(?:\s+halbe)?)\s+(?P<u>minuten?|stunden?|viertelstunde)\s+(?P<w>vor|nach)\s+(?:dem\s+|der\s+)?|(?:kurz\s+)?(?:bei|zum|zur|mit|ab|nach|vor)\s+(?:dem\s+|der\s+)?)"
                  r"(?P<s>sonnenuntergang|sonnenaufgang|dämmerung|einbruch\s+der\s+dunkelheit)\b"
                  r"|\b(?:wenn|sobald)\s+(?:es\s+(?P<d>dunkel|hell)\s+wird|die\s+sonne\s+(?P<g>unter|auf)geht)\b", _I)
_LAMP = re.compile(r"\b(?:licht\w*|lampen?|beleuchtung|\w+(?:licht|lampe|leuchte))\b", _I)
_ALWAYS = re.compile(r"\b(?:jeden|jede|täglich|immer|abends)\b", _I)


def at_sun(text: str, state: dict | None, now: datetime) -> str | None:
    """„bei Sonnenuntergang“ → „um 16:12 Uhr“. Vorher ging das Licht sofort an. None: keine Sonne im Satz."""
    m = _SUN.search(text)
    if not m or not _LAMP.search(text) or text.rstrip().endswith("?"):
        return None
    if _ALWAYS.search(text):
        return "?Jeden Tag nach der Sonne schalten kann ich noch nicht. Für heute geht es, oder jeden Tag zu einer festen Uhrzeit."
    up = "aufgang" in (m["s"] or "").lower() or (m["d"] or "").lower() == "hell" or (m["g"] or "").lower() == "auf"
    try:
        at = datetime.fromisoformat(str(((state or {}).get("attributes") or {})["next_rising" if up else "next_setting"])).astimezone(now.tzinfo)
    except (KeyError, ValueError, TypeError):
        return "?Wann die Sonne auf- und untergeht, weiß ich gerade nicht. Sag mir bitte eine Uhrzeit."
    if m["n"]:
        from app.services.time_parse_de import number_from_word
        n = 0.5 if "halbe" in m["n"].lower() else float(m["n"]) if m["n"].isdigit() else number_from_word(m["n"].lower())
        if n is None:
            return "?Wie viele Minuten vor oder nach der Sonne meinst du?"
        minutes = n * (15 if m["u"].lower().startswith("viertel") else 60 if m["u"].lower().startswith("stunde") else 1)
        at += timedelta(minutes=-minutes if m["w"].lower() == "vor" else minutes)
    if at <= now:
        at += timedelta(days=1)
    rest = " ".join(re.sub(r"\b(?:heute(?:\s+abend)?|morgen)\b", " ", f"{text[:m.start()]} {text[m.end():]}", flags=_I).replace(" ,", ",").strip(" ,").split())
    return f"{'morgen' if at.date() != now.date() else 'heute'} um {at:%H:%M} Uhr {rest}"


_PLANNED = re.compile(r"^\W*(?:erika\W+)?welche\s+(?:lichter|lampen|lichtbefehle|schaltungen)\s+(?:schalten\s+sich|gehen|sind|werden)(?:\s+(?:heute|noch|morgen|später|automatisch))*(?:\s+(?:geplant|geschaltet|(?:von\s+(?:allein|selbst)\s+)?(?:an|aus|ein)))?\W*$", _I)


def planned(text: str, person: str | None) -> str | None:
    """„Welche Lichter schalten sich heute noch?“ nannte die, die gerade an sind."""
    if not _PLANNED.match(text) or not re.search(r"schalt\w*\s+sich|geplant|geschaltet|\bgehen\b|später|automatisch|von\s+(?:allein|selbst)", text, _I):
        return None
    from app.services import reminder_words
    from app.services.time_parse_de import now_local
    now, out = now_local(), []
    for r in reminder_words.open_rows(person, lights=True):
        if r["light_command"] is None:
            continue
        at = datetime.fromisoformat(r["fire_at"].replace("Z", "+00:00")).astimezone(now.tzinfo)
        day = "" if at.date() == now.date() else "morgen " if (at.date() - now.date()).days == 1 else f"am {at.day}.{at.month}. "
        out.append(f"{day}um {at:%H:%M} Uhr: {r['light_command']}")
    return f"Geplant ist {'; '.join(out[:5])}." if out else "Es ist keine Lichtschaltung geplant."


def _handle(ctx: SkillContext):
    text = ctx.message or ""
    if said := planned(text, ctx.person_name):
        return said, None
    if _SUN.search(text) and _LAMP.search(text):
        from app.search.providers.homeassistant import HomeAssistantProvider
        from app.services.time_parse_de import now_local
        if said := at_sun(text, HomeAssistantProvider().get_state("sun.sun"), now_local()):
            return (said[1:] if said[0] == "?" else ctx.core._try_light_schedule_command(plain(said), ctx.person_name)), None
    return ctx.core._try_light_schedule_command(plain(ctx.captured), ctx.person_name), None


SKILL = Skill(name="light_schedule", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
