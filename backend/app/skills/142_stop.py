"""„Stopp“, „Erika, halt“, wenn gerade nichts läuft, das man anhalten könnte.

Timer, Radio und Roboter sind vorher dran. Hier bleibt nur: still sein, statt das Modell zu fragen."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_STOP = re.compile(r"^\W*(?:erika\W+)?(?:(?:bitte|jetzt)\W+)*(?:stopp?|halt|ruhe|schluss|sei\s+(?:bitte\s+|mal\s+)?(?:still|ruhig|leise)|hör\s+auf)(?:\W+(?:bitte|jetzt|erika))*\W*$", re.IGNORECASE)


def _handle(ctx: SkillContext):
    return ("Okay." if _STOP.match(ctx.message or "") else None), None


SKILL = Skill(name="stop", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
