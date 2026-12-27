"""„Mach das Display hell“, „Schalte auf das dunkle Design um“ — wechselt die Darstellung wie im Admin unter Design."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_WHAT = re.compile(r"\b(?:display|design|darstellung|anzeige|oberfläche|bildschirm|dark\s*mode|light\s*mode)\b", _I)
_DO = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest)\s+du\s+)?(?:mach|schalt|stell|wechsel|nimm|zeig|ich\s+(?:möchte|will|hätte)|(?:das\s+)?(?:display|design|bildschirm)\b)", _I)
_LIGHT = re.compile(r"\b(?:hell|helle[snr]?|weiß|weiße[snr]?|ruhig|ruhige[snr]?|clean|light\s*mode|neue[snr]?)\b", _I)
_DARK = re.compile(r"\b(?:dunkel|dunkle[snr]?|schwarz|schwarze[snr]?|standard|alte[snr]?|dark\s*mode)\b", _I)
_NOT = re.compile(r"\b(?:licht\w*|lampe\w*|heller|dunkler|prozent|warum|wieso|wenn|sobald|um\s+\d|uhr|nachts?|abends?|nicht|zu\s+(?:hell|dunkel))\b|%|\?\s*$", _I)


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    light, dark = bool(_LIGHT.search(text)), bool(_DARK.search(text))
    if len(text.split()) > 11 or not _WHAT.search(text) or not _DO.search(text) or _NOT.search(re.sub(r"\?\s*$", "", text) if re.match(r"\W*(?:erika\W+)?(?:kannst|könntest)", text, _I) else text) or light == dark:
        return None, None
    from app.services.theme_service import ThemeService
    svc, want = ThemeService(), "clean" if light else "standard"
    word = "helle" if light else "dunkle"
    if svc.get_style() == want:
        return f"Das {word} Design ist schon eingestellt.", None
    svc.save_style(want)
    return f"Okay, das Display wechselt auf das {word} Design.", None


SKILL = Skill(name="display_look", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
