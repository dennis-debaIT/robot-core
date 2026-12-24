"""„Kannst du leiser sprechen?“, „Mach mal lauter“ ohne laufendes Radio.

Erikas Stimme kommt aus dem Browser oder Display; das Sprachmodell versprach trotzdem, ab jetzt leiser zu sprechen."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_ASK = re.compile(r"^\W*(?:erika\W+)?(?:(?:kannst|könntest|würdest)\s+du\s+|bitte\s+|mach\w*\s+|sprich\s+|red\w*\s+|stell\w*\s+|dich\s+|mal\s+|etwas\s+|ein\s+bisschen\s+|ein\s+wenig\s+|noch\s+)*"
                  r"(?:lauter|leiser|flüster\w*)(?:\s+(?:bitte|sprechen|reden|machen|stellen|werden))*\W*$", re.IGNORECASE)


def _handle(ctx: SkillContext):
    if not _ASK.match(ctx.message or ""):
        return None, None
    return "Meine Lautstärke stellst du direkt an dem Gerät ein, aus dem du mich hörst. Selbst ändern kann ich sie nicht.", None


SKILL = Skill(name="voice_volume", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
