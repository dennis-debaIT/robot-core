"""„Wie ist der Akku von Willi?“ — bisher kam der Akku vom Auto."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_ASK = re.compile(r"\b(?:akku\w*|batterie\w*|ladestand|geladen|aufgeladen)\b", _I)
_ROBOT = re.compile(r"\b(?:\w*roboter\w*|\w*staubsauger\w*|\w*sauger|\w*mäher)\b", _I)
_NOT = re.compile(r"\b(?:wechsel\w*|austausch\w*|kaufen|erinner\w*|temperatur\w*|warum|wieso|auto|wagen|wann|lange|störung\w*|fehler\w*)\b", _I)


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if not _ASK.search(text) or _NOT.search(text) or len(text.split()) > 10:
        return None, None
    from app.services import equipment
    try:
        cfg = equipment.config()
        robots = equipment.robots(cfg) + equipment.robots(cfg, "lawn_mower")
    except Exception:  # noqa: BLE001 — ohne Home Assistant antwortet der normale Weg
        return None, None
    rows = ctx.core._robots_named(text, robots)
    if not rows and _ROBOT.search(text):
        kind = "lawn_mower" if re.search(r"mäher|mähroboter", text, _I) else "vacuum" if re.search(r"saug", text, _I) else ""
        rows = [r for r in robots if not kind or r.get("domain") == kind]
    if not rows:
        return None, None
    out = []
    for r in rows:
        try:
            level = round(float(r.get("battery")))
        except (TypeError, ValueError):
            level = None
        out.append(f"{r['name']} hat {level} Prozent Akku" + (" und steht in der Station." if str(r.get("base_state")) == "docked" else ".") if level is not None
                   else f"{r['name']} macht Winterschlaf und meldet mir solange keinen Akkustand." if r.get("winter") else f"{r['name']} meldet mir gerade keinen Akkustand.")
    return " ".join(out), None


SKILL = Skill(name="robot_battery", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
