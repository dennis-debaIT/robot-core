"""„Mach es gemütlich“, „Wir schauen einen Film“ und das Ja dazu (Erika Plus)."""
from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    from app.modules.plus import wishes
    try:
        return wishes.handle(ctx.message, ctx.person_name, ctx.core, ctx.client_id), None
    except Exception as exc:  # noqa: BLE001 — dann antwortet der normale Weg
        ctx.core.audit.log_warn(source="plus.wishes", message=f"{type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="wishes", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
