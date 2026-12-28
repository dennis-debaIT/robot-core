"""„Wo gehen meine Daten hin?“, „Hörst du immer mit?“

Das Modell behauptete, Gespräche dienten der Verbesserung. Hier zählt, was wirklich eingestellt ist."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_DATA = re.compile(r"\b(?:wo|wohin)\b.*\b(?:meine|unsere|die)\s+(?:daten|gespräche|texte)\b|\bwas\s+(?:passiert|machst\s+du)\s+mit\s+(?:meinen|unseren|den)\s+(?:daten|gesprächen)\b"
                   r"|\b(?:speicherst|verschickst|sendest|teilst)\s+du\b.*\b(?:daten|gespräche|was\s+(?:ich|wir))\b|\bwer\s+(?:kann|liest|hört)\b.*\b(?:unsere|meine)\s+(?:daten|gespräche)\b", _I)
_LISTEN = re.compile(r"\bhörst\s+du\b.*\b(?:immer|ständig|dauernd|die\s+ganze\s+zeit|heimlich)\b|\b(?:hörst|belauschst)\s+du\s+(?:mich|uns)\s+(?:ab)?\b(?=.*\bab\b|\W*$)(?!\W*\?*$)", _I)


def where() -> str:
    """Wer die Gesprächstexte bekommt, in der Reihenfolge der Einstellungen."""
    from app.brain import home_llm, local_llm, shared_llm
    if local_llm.local_only():
        return "Alles wird auf diesem Gerät verarbeitet, kein Gesprächstext verlässt das Haus."
    if home_llm.load().get("enabled"):
        return "Was ich nicht selbst beantworten kann, geht an das Sprachmodell auf eurem eigenen Rechner. Nur wenn der aus ist, geht der Text an einen Anbieter im Internet."
    if shared_llm.load()["use"] == "zuerst":
        return "Was ich nicht selbst beantworten kann, geht über den Sync-Server an das Sprachmodell des Betreibers, ersatzweise an einen Anbieter im Internet."
    return "Was ich nicht selbst beantworten kann, geht als Text an ein Sprachmodell bei einem Anbieter im Internet."


def pictures() -> str:
    """Nur wenn wirklich Kamerabilder hinausgehen."""
    from app.modules.cameras import pictures as P, vision
    from app.brain import home_llm
    from app.services import equipment
    cfg = equipment.config()
    n = len(vision.shared(cfg)) if not home_llm.load().get("enabled") and vision.wanted(cfg) and P.wanted(cfg) else 0
    return f" Auch Bilder von {'einer Kamera' if n == 1 else f'{n} Kameras'} sieht sich das Modell des Betreibers an, so ist es im Admin-Bereich erlaubt." if n else ""


def _handle(ctx: SkillContext):
    text = ctx.message or ""
    if _LISTEN.search(text):
        from app.services.integration_config_service import IntegrationConfigService
        cfg = IntegrationConfigService().get_config() or {}
        att = cfg.get("attention") or {}
        if att.get("wake_word_enabled", True):
            return (f"Am Display wartet das Mikrofon auf das Wort „{str(att.get('wake_word') or 'Erika').capitalize()}“, die Spracherkennung dafür macht der Browser. "
                    "Ich reagiere erst nach diesem Wort. Ausschalten kannst du das im Admin."), None
        return "Nein, das Aktivierungswort ist ausgeschaltet. Ich höre nur zu, wenn du das Mikrofon startest.", None
    if _DATA.search(text):
        return f"Unser Gesprächsverlauf liegt auf meinem Gerät hier im Haus. {where()}{pictures()}", None
    return None, None


SKILL = Skill(name="privacy", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
