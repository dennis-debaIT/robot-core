"""„Sei ein bisschen frecher“, „Sprich norddeutsch“ (Erika Plus)."""
from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    from app.modules.plus import character
    try:
        return character.command(ctx.message), None
    except Exception as exc:  # noqa: BLE001 — dann antwortet der normale Weg
        ctx.core.audit.log_warn(source="plus.character", message=f"{type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="character", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
