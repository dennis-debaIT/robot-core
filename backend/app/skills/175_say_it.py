"""„Sag mal Donaudampfschifffahrtsgesellschaft“ — einfach nachsprechen, statt einen Vortrag zu halten."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_SAY = re.compile(r"^\W*(?:erika\W+)?(?:sag|sage|sprich)\s+(?:(?:bitte|mal|doch)\s+)+[„\"']?(?P<w>[\wäöüßÄÖÜ-]{4,60})[“\"']?\W*$", re.I)
_NOT = {"etwas", "nichts", "ehrlich", "bescheid", "warum", "wieso", "weshalb", "erika", "schon", "endlich", "irgendwas"}


def _handle(ctx: SkillContext):
    m = _SAY.match(ctx.message or "")
    if not m or m["w"].lower() in _NOT or (ctx.message or "").rstrip().endswith("?"):
        return None, None
    return f"{m['w'][0].upper()}{m['w'][1:]}!", None


SKILL = Skill(name="say_it", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
