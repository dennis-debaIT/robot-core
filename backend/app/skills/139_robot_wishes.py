"""Wünsche, die kein Saugroboter erfüllen kann oder zu denen der Raum fehlt. Vorher kam ein „Alles klar“, und nichts passierte."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_CARPET = re.compile(r"\bnur\s+(?:(?:den|die|das|auf\s+(?:dem|den))\s+)?(?:teppich\w*|fliesen|parkett|laminat|holzboden)\b", _I)
_AFTER = re.compile(r"\bnach\s+dem\s+saugen\b.*\bwischen\b|\berst\s+saugen\b.*\bwischen\b", _I)
_CLEAN = re.compile(r"\b(?:saug|wisch|reinig|putz)\w*\b", _I)


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if len(text) > 100 or text.endswith("?") or not _CLEAN.search(text) or not (_CARPET.search(text) or _AFTER.search(text)):
        return None, None
    from app.services import equipment
    cfg = equipment.config()
    robots = equipment.robots(cfg)
    named = [str(r["name"]) for r in robots if re.search(rf"\b{re.escape(str(r['name']))}\b", text, _I)]
    if not robots or not named and not re.search(r"\b(?:roboter|sauger|saug\w*)\b", text, _I):
        return None, None
    who = named[0] if len(named) == 1 else "der Roboter"
    if _CARPET.search(text):
        return f"Nach dem Bodenbelag kann ich nicht auswählen, nur nach Räumen. Sag mir den Raum, dann schicke ich {'ihn' if who == 'der Roboter' else who} los.", None
    if not named:
        return None, None
    rooms = [str(x.get("name") or "") for c in ((cfg.get("robots") or {}).get("vacuum_configs") or {}).values() for x in (c or {}).get("rooms") or []]
    if any(x and ctx.core._room_in_text(x, text.lower()) for x in rooms):
        return None, None                         # mit Raum ist es ein richtiger Auftrag
    from app.integrations.robot_core import _room_accusative
    example = _room_accusative(next((x for x in rooms if x), "Küche"))
    return f"Das geht, sag mir nur, welche Räume. Zum Beispiel: {who} soll {example} saugen und danach wischen.", None


SKILL = Skill(name="robot_wishes", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
