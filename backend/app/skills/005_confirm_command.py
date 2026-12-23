"""„Ja“ auf Erikas Rückfrage „Meinst du: …?“ → den vorgeschlagenen Befehl ausführen.
„Nein, doch nicht“ direkt nach dem Losschicken holt den Saugroboter zurück."""
from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    from app.brain import command_tool
    if undone := ctx.core.undo_robot_start(ctx.message, ctx.person_name):
        return undone, None
    command = command_tool.take(ctx.person_name, ctx.message)
    if not command:
        return None, None
    reply, _reason, extra = ctx.core._dispatch_skills(
        SkillContext(message=command, captured=command, person_name=ctx.person_name, core=ctx.core, client_id=ctx.client_id))
    return reply or "Das hat leider nicht geklappt.", extra


SKILL = Skill(name="confirm_command", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
