"""„Wo ist der Beleg für die Kaffeemaschine?“, „Wie lange haben wir noch Garantie auf den Trockner?“ (Erika Plus, modules/plus/receipts.py)."""
from app.modules.plus import receipts
from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    return receipts.talk(ctx.message or ""), None


SKILL = Skill(name="receipts", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
