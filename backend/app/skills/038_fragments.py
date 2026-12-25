"""Bruchstücke und Nebengeräusche: „nur 3 %“, „das war der Fernseher“.

Auf „nur 3 %“ stellte ein Modell einen Timer über drei Minuten, ein anderes sprach vom Handyakku. Nach einem
Lichtbefehl ist die Zahl eindeutig, darum kümmert sich vorher ``034_light_followup``."""
from __future__ import annotations

import random
import re
from importlib import import_module

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_PERCENT = re.compile(r"^\W*(?:(?:nur|auf|bitte|etwa|jetzt|und|dann|noch)\s+)*(?P<n>\d{1,3})\s*(?:%|prozent)(?:\s+bitte)?\W*$", _I)
_NOISE = re.compile(r"\b(?:das|es)\s+(?:war|waren|ist|sind|kam|kommt)\b.*\b(?:fernseher|radio|hintergrund|andere\w*\s+(?:stimmen?|leute)|film|video|handy|besuch)\b", _I)
_NOT_ME = re.compile(r"\b(?:nicht|nur|gar\s+nicht)\b.*\b(?:ich|dich|dir|mir|wir|du)\b|\b(?:nur|bloß)\s+(?:der|das|im)\b|\bim\s+hintergrund\b", _I)
_CUT = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?P<v>zeige?|sage?|erzähle?|gib|nenne?|suche?|spiele?)\s+(?:mir|uns)(?:\s+(?:bitte|mal|noch|noch\s?mal))*\W*$", _I)
_CUT_ASK = {"zeig": "Was soll ich dir zeigen?", "sag": "Was soll ich dir sagen?", "erzähl": "Wovon soll ich dir erzählen?", "gib": "Was genau möchtest du haben?",
            "nenn": "Was soll ich dir nennen?", "such": "Was soll ich dir suchen?", "spiel": "Was soll ich dir spielen?"}
_NOISE_OK = ("Alles klar, dann ignoriere ich das.", "Okay, dann war das nicht für mich.", "Verstehe, kein Problem. Ich höre wieder auf dich.")


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if len(text) > 110 or text.endswith("?"):
        return None, None
    if _NOISE.search(text) and _NOT_ME.search(text) and not re.search(r"\b(?:gut|schön|toll|laut|kaputt|spannend|langweilig|teuer|defekt)\w*\b", text, _I):
        return random.choice(_NOISE_OK), None
    if m := _CUT.match(text):
        return _CUT_ASK[m["v"].lower().removesuffix("e")], None
    if (m := _PERCENT.match(text)) and "?" not in import_module("app.skills.004_never_mind").last_reply(ctx.person_name):
        return f"Was soll auf {m['n']} Prozent? Sag zum Beispiel: Licht im Flur auf {m['n']} Prozent.", None
    return None, None


SKILL = Skill(name="fragments", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
