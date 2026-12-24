"""„Mach das Radio an und das Licht im Flur aus“ — zwei verschiedene Befehle in einem Satz.

Einzeln versteht Erika beide; zusammen suchte sie einen Sender „radio an und das licht“."""
from __future__ import annotations

import re
from dataclasses import replace
from importlib import import_module

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_JOIN = re.compile(r"\s*(?:,\s*)?\b(?:und|sowie)\b\s*(?:(?:dann|danach|bitte|auch|noch)\s+)*", _I)
_LIGHT = re.compile(r"\b(?:licht\w*|lampe\w*)\b(?=.*\b(?:an|aus|ein|heller|dunkler|\d+\s*(?:%|prozent))\b)|\b(?:an|aus)\b.*\b(?:licht\w*|lampe\w*)\b", _I)
# Uhrzeit, Bedingung oder Verneinung gilt für den ganzen Satz → nicht zerlegen
_WHOLE = re.compile(r"\?\s*$|\b(?:wenn|sobald|falls|nachdem|nicht|kein\w*|erinner\w*|bescheid|sag|sage|schreib\w*|notier\w*|merk\w*)\b|\bum\s+(?:halb\s+|viertel\s+)?\w+(?:\s+uhr|:\d\d)|\bin\s+\w+\s+(?:minuten?|stunden?)\b", _I)


def kind(part: str, core) -> str | None:
    from app.brain import command_tool, tool_select
    from app.services import robot_speech
    if _LIGHT.search(part):
        return "licht"
    if re.search(r"\b(?:radio|musik)\b", part, _I) and (p := import_module("app.skills.035_radio").parse(part)) and p[0] in ("play", "stop"):
        return "radio"
    if tool_select._BUY.search(part) and not tool_select._NOT_BUY.search(part):
        return "einkauf"
    if re.search(r"\btimer\b", part, _I) and core._parse_duration_seconds(part.lower()):
        return "timer"
    if robot_speech.wants_cleaning(part):
        rooms = [r.lower() for _, rs in command_tool._house()[0] for r in rs]
        if any(core._room_in_text(r, part.lower()) for r in rooms) and robot_speech.intent(part, rooms, [], False) == "start":
            return "roboter"
    return None


def split(text: str, core) -> tuple[str, str] | None:
    if _WHOLE.search(text or "") or len(text) > 200:
        return None
    for m in _JOIN.finditer(text):
        a, b = text[:m.start()].strip(" ,"), text[m.end():].strip()
        if a and b and (ka := kind(a, core)) and (kb := kind(b, core)) and ka != kb:
            return a, b
    return None


_TALK = re.compile(r"^(?:erzähl|erklär|sag|nenn|lies|sing|wie|was|wer|wo|wann|warum|welch|gib\s+mir|kennst|weißt)\w*\b", _I)


def then_talk(text: str, core) -> tuple[str, str] | None:
    """„Mach das Licht aus und erzähl mir was über Sterne“ → Befehl und Gesprächsteil."""
    if len(text or "") > 200:
        return None
    for m in _JOIN.finditer(text or ""):
        a, b = text[:m.start()].strip(" ,"), text[m.end():].strip()
        if _TALK.match(b) and len(b.split()) >= 3 and not _WHOLE.search(a) and not re.search(r"\bbescheid\b", b, _I) and kind(a, core):
            return a, b
    return None


def _handle(ctx: SkillContext):
    parts = split(ctx.message, ctx.core)
    if not parts:
        return None, None
    replies = [ctx.core._dispatch_skills(replace(ctx, message=p, captured=p))[0] for p in parts]
    if not any(replies):
        return None, None
    return " ".join(r or f"„{p}“ habe ich nicht verstanden." for r, p in zip(replies, parts)), None


SKILL = Skill(name="two_commands", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
