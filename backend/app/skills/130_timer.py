"""Timer setzen/auflisten/umbenennen/abbrechen/quittieren."""
from __future__ import annotations

import re
from importlib import import_module

from app.skills.base import Skill, SkillContext


# „Wie lange läuft der noch?“, „wie lange noch?“ gleich nach dem Stellen: das Modell schätzte „etwa 8 Minuten“
_BARE = re.compile(r"^\W*(?:und\s+)?wie\s+lange\s+(?:(?:läuft|geht|dauert|braucht)\s+(?:der|er|das|es|die|sie)\s+)?(?:denn\s+)?noch\W*$", re.IGNORECASE)


def _handle(ctx: SkillContext):
    text = ctx.captured
    if _BARE.match(text or "") and re.search(r"\btimer\b", import_module("app.skills.004_never_mind").last_reply(ctx.person_name), re.IGNORECASE):
        text = "Timer Status"
    return ctx.core._try_timer_command(text), None


SKILL = Skill(name="timer", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
