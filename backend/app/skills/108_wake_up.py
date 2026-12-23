"""„Ich muss morgen früh raus“ → Erika bietet an, zu wecken, und stellt den Wecker auch wirklich."""
from __future__ import annotations

import re
from importlib import import_module

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_EARLY = re.compile(r"\b(?:ich|wir)\s+(?:muss|müssen|soll|sollte)\b.*\b(?:raus|aufstehen|hoch)\b\W*$|\bmorgen\b.*\b(?:früh|um\s+\w+)\b.*\b(?:muss|müssen)\s+(?:ich|wir)\b.*\b(?:raus|aufstehen|hoch)\b\W*$", _I)
_TOMORROW = re.compile(r"\bmorgen\b|\bfrüh\b", _I)
ASK = "Um wie viel Uhr soll ich dich wecken?"
_OFFER = re.compile(r"^Soll ich dich morgen um (\d\d:\d\d) Uhr wecken\?$")


def _handle(ctx: SkillContext):
    from app.services import robot_speech, time_parse_de
    text = ctx.message or ""
    if _EARLY.search(text) and _TOMORROW.search(text) and not re.search(r"\b(?:nicht|kein\w*|müll|hund)\b|\?", text, _I):
        when = time_parse_de.parse_when(text if re.search(r"\bmorgen\b", text, _I) else f"morgen {text}")
        if when.at is not None and when.has_time and not when.unsupported:
            return f"Soll ich dich morgen um {when.at:%H:%M} Uhr wecken?", None
        return ASK, None
    if len(text.split()) > 6:
        return None, None
    said = import_module("app.skills.004_never_mind").last_reply(ctx.person_name).strip()
    if said == ASK and re.search(r"\d|halb|viertel|\b(?:ein|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|elf)\b", text, _I):
        clock = text if re.search(r"\bum\b", text, _I) else f"um {text}"
        return ctx.core._set_alarm_at_clock(f"morgen früh {clock}"), None
    if (m := _OFFER.match(said)) and robot_speech.is_yes(text):
        return ctx.core._set_alarm_at_clock(f"morgen um {m.group(1)} Uhr"), None
    return None, None


SKILL = Skill(name="wake_up", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
