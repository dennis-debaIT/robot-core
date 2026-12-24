"""Fahrzeug-Befehle: Laden starten/stoppen, Klimaanlage ('lade das Auto')."""
from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    reply = ctx.core._try_vehicle_command(ctx.captured, ctx.person_name)
    if not reply:
        return None, None
    from app.services import equipment
    return equipment.car_grammar(reply, equipment.car_names(equipment.config())), None


SKILL = Skill(name="vehicle_command", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
