"""„Was können wir heute kochen?“, „Weiter“, „Plane das Essen für die Woche“ (modules/kitchen/talk.py)."""
from app.modules.kitchen import talk
from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    return talk.talk(ctx.message or "", ctx.person_name), None


SKILL = Skill(name="recipes", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
