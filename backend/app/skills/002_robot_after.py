"""„Wenn Willi fertig ist, schick ihn danach in den Flur“ — früh, damit „danach“ den Satz nicht zerteilt."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_HINT = re.compile(r"\b(?:wenn|sobald|nachdem|falls|danach|anschließend|hinterher|im\s+anschluss|als\s+nächstes)\b", re.IGNORECASE)
_OTHER = re.compile(r"\b(?:bescheid|meld\w*|erinner\w*|benachrichtig\w*|sag|licht\w*|lampe\w*|radio|musik|timer|mäh\w*)\b", re.IGNORECASE)


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if not _HINT.search(text) or _OTHER.search(text) or len(text) > 200:
        return None, None
    from app.modules.watches import robot_after
    from app.services import equipment
    try:
        cfg = equipment.config()
        if not (cfg.get("watches") or {}).get("enabled", True) or not (vacuums := equipment.robots(cfg)):
            return None, None
        if not robot_after.parse(text, vacuums, ctx.core, (cfg.get("robots") or {}).get("vacuum_configs") or {}):
            return None, None
    except Exception:  # noqa: BLE001 — ohne Home Assistant antwortet der normale Weg
        return None, None
    ctx.core._robot_choice.pop((ctx.person_name or "").lower(), None)       # ein neuer Auftrag beantwortet keine alte Rückfrage
    return ctx.core._try_robot_command(text, ctx.person_name), None


SKILL = Skill(name="robot_after", reason="robot_command", can_handle=lambda ctx: True, handle=_handle)
