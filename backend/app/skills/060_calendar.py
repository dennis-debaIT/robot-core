"""Kalendertermin per Sprache/Text anlegen."""
import re

from app.skills.base import Skill, SkillContext

# „Ich habe am Dienstag um 15 Uhr einen Termin beim Friseur“ ist eine Mitteilung, keine Frage nach dem Kalender
_TOLD = re.compile(r"^\W*(?:erika\W+)?(?:ich\s+habe?|wir\s+haben)\s+(?P<when>.*?\b(?:um\s+)?(?:halb\s+\w+|\d{1,2}(?:[:.]\d{2})?\s*uhr(?:\s+\d{1,2})?))\s+(?:einen?\s+)?(?P<what>(?:\w*termin|treffen|besprechung|verabredung)\b.*?)\W*$", re.IGNORECASE)


def _offer(ctx: SkillContext) -> str | None:
    text = " ".join((ctx.captured or "").split())
    m = _TOLD.match(text)
    if not m or text.endswith("?") or re.search(r"\b(?:kein\w*|nicht|gehabt|abgesagt|verschoben|gestern)\b", text, re.IGNORECASE):
        return None
    from app.brain import command_tool
    from app.modules.calendar.service import CalendarWriteService
    if not CalendarWriteService().resolve_entity(ctx.person_name):
        return None
    what = re.sub(r"^termin\s+(?:bei(?:m|\s+der|\s+dem)?|mit|zum|zur)\s+", "", m["what"], flags=re.IGNORECASE)
    what = what[:1].upper() + what[1:]
    command_tool.remember(ctx.person_name, f"Trag {m['when']} {what} in den Kalender ein")
    return f"Soll ich dir das in den Kalender eintragen: {m['when']} {what}?"


def _handle(ctx: SkillContext):
    return ctx.core._try_calendar_command(ctx.captured, ctx.person_name) or _offer(ctx), None


SKILL = Skill(name="calendar", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
