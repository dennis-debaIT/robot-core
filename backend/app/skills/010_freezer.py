"""„Wir haben zwei Kilo Hack eingefroren“, „Was ist noch in der TK?“ (modules/kitchen/freezer_talk.py)."""
from app.modules.kitchen import freezer_talk
from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    return freezer_talk.talk(ctx.message or "", ctx.person_name), None


SKILL = Skill(name="freezer", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
