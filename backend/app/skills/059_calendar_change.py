"""Termine verschieben oder löschen kann Erika per Sprache nicht — das Sprachmodell versprach es trotzdem
(„Sobald du mir die Uhrzeit nennst, kümmere ich mich darum“)."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_LEAD = r"^\W*(?:erika\W+)?(?:(?:bitte|kannst\s+du|könntest\s+du|mal)\s+)*"
_MOVE = re.compile(_LEAD + r"(?:verschieb\w*|verleg\w*)\s+.+\b(?:auf|um|nach)\b", _I)
_MOVE_ASK = re.compile(r"^\W*(?:kannst|könntest)\s+du\b.*\b(?:termin\w*)\b.*\b(?:verschieben|verlegen|ändern|löschen|absagen|streichen)\b", _I)
_DROP = re.compile(_LEAD + r"(?:lösch\w*|streich\w*|entfern\w*|sag\w*|änder\w*)\s+.*\btermin\w*\b", _I)
_OUT = re.compile(_LEAD + r"(?:lösch\w*|streich\w*|entfern\w*|nimm)\s+.+\baus\s+(?:dem|meinem|unserem)\s+(?:\w*kalender)\b"
                  r"|^\W*(?:der|die|das|mein\w*|unser\w*)\s+\w*(?:termin|besprechung|training)\b.*\b(?:fällt\s+aus|ist\s+abgesagt|wurde\s+(?:abgesagt|verschoben))\W*$", _I)
_NOT = re.compile(r"\b(?:wecker|timer|erinnerung\w*|licht\w*|liste|einkauf\w*|noti[zt]\w*|auftrag|aufträge|erzähl\w*|schrank|sofa|tisch|fliesen|kabel)\b", _I)


def _handle(ctx: SkillContext):
    t = ctx.message or ""
    if _NOT.search(t) or not (_MOVE.search(t) or _MOVE_ASK.search(t) or _DROP.search(t) or _OUT.search(t)):
        return None, None
    if re.search(r"\bsag\w*\s+(?:mir|uns)\b", t, _I):
        return None, None               # „Sag mir den nächsten Termin“
    return "Per Sprache kann ich Termine nur eintragen, nicht ändern oder löschen. Tippe ihn dafür auf dem Display oder in der App im Kalender an.", None


SKILL = Skill(name="calendar_change", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
