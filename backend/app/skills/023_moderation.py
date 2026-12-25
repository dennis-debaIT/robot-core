"""„Mach deine Morgensendung“ (Erika Plus)."""
from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    from app.modules.plus import moderation
    try:
        return moderation.handle(ctx.message, ctx.person_name), None
    except Exception as exc:  # noqa: BLE001 — dann antwortet der normale Weg
        ctx.core.audit.log_warn(source="plus.moderation", message=f"{type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="moderation", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
