"""„Warum ging das Licht im Flur an?“, „Wer hat das Licht ausgemacht?“, „Warum saugt er gerade?“ (Erika Plus)."""
from app.modules.plus import why
from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    return why.handle(ctx.message or ""), None


SKILL = Skill(name="why_switched", reason="core_direct_answer", can_handle=lambda ctx: bool(why.asks(ctx.message or "")), handle=_handle)
