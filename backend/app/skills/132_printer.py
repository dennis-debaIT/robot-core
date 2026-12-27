"""„Pausiere den Druck“, „Druck weitermachen“ — ohne diese Vorlage hielt der Mähroboter an."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_PRINT = re.compile(r"\b(?:3d-?\s?)?(?:druck|drucker|druckauftrag|3d-?druck\w*)\b", _I)
_NOT = re.compile(r"\b(?:reifen\w*|blut\w*|wasser\w*|luft\w*|heizung\w*|unter\s+druck|papier\w*|wenn|sobald|bescheid|erinner\w*|nicht|warum|wieso)\b|\?\s*$", _I)
_PAUSE = re.compile(r"\b(?:pausier\w*|pause|anhalten|stopp?e?n?|unterbrech\w*|unterbrich)\b|\bhalt\w*\b.*\ban\b", _I)
_ON = re.compile(r"\b(?:fortsetzen|fortführen|weiter\s*(?:machen|drucken|laufen)?|setz\w*\b.*\bfort)\b", _I)
_CANCEL = re.compile(r"\b(?:abbrechen|abbruch|beende\w*)\b|\bbrich\b.*\bab\b", _I)


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if not _PRINT.search(text) or _NOT.search(text) or len(text.split()) > 9:
        return None, None
    action = "cancel" if _CANCEL.search(text) else "resume" if _ON.search(text) else "pause" if _PAUSE.search(text) else ""
    if not action:
        return None, None
    from app.services import equipment
    from app.services.printer_service import PrinterService
    cfg = equipment.config()
    if not equipment.printer(cfg):
        return "Ein 3D-Drucker ist bei mir nicht eingerichtet.", None
    if action == "cancel":
        return "Ein abgebrochener Druck ist verloren, deshalb geht das nur am Display bei Drucker. Anhalten kann ich ihn.", None
    own = cfg.get("printer") or {}
    prefix, special = own.get("entity_prefix", "anycubic_kobra_s1"), own.get("entity_overrides") or {}
    svc = PrinterService()
    now = svc.get_state(prefix, special)
    waits = "paus" in str(now.get("state") or "").lower()
    if action == "pause" and waits:
        return "Der Druck macht schon Pause.", None
    if action == "pause" and not now.get("printing"):
        return "Gerade läuft kein Druck.", None
    if action == "resume" and not waits:
        return ("Der Druck läuft schon." if now.get("printing") else "Es gibt keinen angehaltenen Druck."), None
    if not svc.press_button(prefix, action, special):
        return "Der Drucker hat das nicht angenommen. Versuch es bitte am Display.", None
    return ("Okay, der Druck macht Pause." if action == "pause" else "Okay, der Druck geht weiter."), None


SKILL = Skill(name="printer", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
