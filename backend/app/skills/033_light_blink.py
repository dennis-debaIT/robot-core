"""„Lass die Stehlampe blinken“ sofort. Mit Bedingung oder Uhrzeit übernimmt ``001_routines``."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_ORDER = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest|würdest)\s+du\s+(?:bitte\s+|mal\s+)*)?(?:lass\w*|mach\w*|schalt\w*|blink\w*)\b|\b(?:soll\w*|lassen)\b", _I)
_NOT = re.compile(r"\b(?:nicht|kein\w*|wenn|falls|sobald|warum|wieso|blinker|uhr|jeden|täglich|immer)\b|\bin\s+\S+\s+(?:minute|stunde)", _I)


def _handle(ctx: SkillContext):
    from app.modules.lights import blink
    text = blink.words(" ".join((ctx.message or "").split()))
    if not blink.wanted(text) or not _ORDER.search(text) or _NOT.search(text) or len(text.split()) > 16:
        return None, None
    lamps, problem = blink.find(text)
    if problem:
        unsure = problem.startswith("Welche") and not re.search(r"licht|lampe|leuchte", text, _I)
        return (None if unsure else problem), None
    ok = blink.run([x["entity_id"] for x in lamps], blink.count(text))
    return (f"{blink.names(lamps)} blinkt jetzt." if len(lamps) == 1 else f"{blink.names(lamps)} blinken jetzt.") if ok else f"{blink.names(lamps)} konnte ich nicht schalten.", None


SKILL = Skill(name="light_blink", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
