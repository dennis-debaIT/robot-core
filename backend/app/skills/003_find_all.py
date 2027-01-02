"""„Was hast du alles zur Waschmaschine?“, „Such überall nach dem Klempner“: eine Suche über alle Bereiche (services/find_all.py).

Treffer können aus privaten Dokumenten und Notizen stammen: Der ``reason`` hält sie aus dem Gesprächsgedächtnis heraus."""
from __future__ import annotations

from app.services import find_all
from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    return find_all.talk(ctx.message or "", ctx.person_name), None


SKILL = Skill(name="find_all", reason="document_answer", can_handle=lambda ctx: True, handle=_handle)
