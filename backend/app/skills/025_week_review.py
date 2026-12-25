"""„Wie war unsere Woche?“ (Erika Plus)."""
from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    from app.modules.plus import month_report, week_review
    try:
        if said := month_report.handle(ctx.message):
            return said, None
        return week_review.handle(ctx.message), None
    except Exception as exc:  # noqa: BLE001 — dann antwortet der normale Weg
        ctx.core.audit.log_warn(source="plus.week_review", message=f"{type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="week_review", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
