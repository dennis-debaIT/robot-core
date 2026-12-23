"""Notizen speichern/suchen/löschen/auflisten."""
import re

from app.skills.base import Skill, SkillContext


# „Mach eine Notiz: Reifen wechseln“ → „Notiere Reifen wechseln“
_MAKE = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest)\s+du\s+)?(?:mach|erstell|schreib|leg)\w*\s+(?:(?:mir|bitte|mal)\s+)*(?:eine\s+)?(?:neue\s+)?notiz(?:\s+an)?\s*[:,–-]\s*(?P<x>\S.*)$", re.I)


def _handle(ctx: SkillContext):
    if m := _MAKE.match(ctx.captured or ""):
        return ctx.core._try_note_command(f"Notiere: {m['x']}", ctx.person_name), None
    return ctx.core._try_note_command(ctx.captured, ctx.person_name), None


SKILL = Skill(name="note", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
