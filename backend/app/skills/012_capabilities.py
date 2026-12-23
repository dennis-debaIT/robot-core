"""„Was kannst du so?“ — Beispiele, die in diesem Haus wirklich funktionieren."""
from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    from app.services import capabilities
    return capabilities.answer(ctx.person_name, ctx.message), None


SKILL = Skill(name="capabilities", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
