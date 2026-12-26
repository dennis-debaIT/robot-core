"""Fragen nach Dingen, die zu Erika Plus gehören: ehrliche Absage statt halber Werte.

Steht vor allen Daten-Antworten, damit keine davon versehentlich antwortet. Was gesperrt ist: app/services/premium.py."""
from __future__ import annotations

import random
import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_PLUS = re.compile(r"\berika[\s-]*(?:plus|premium)\b|\b(?:die|der|deine[rn]?)\s+(?:premium|plus)[\s-]?(?:version|funktionen|variante)\b", _I)
_PRICE = re.compile(r"\b(?:kostet|kosten|preis|teuer|bezahl\w*)\b", _I)
_HAVE = re.compile(r"\b(?:habe|haben|hab|ist|läuft|besitz\w*)\b(?!.*\b(?:was|unterschied|kann|kannst)\b)", _I)
_GET = re.compile(r"\b(?:bekomm\w*|krieg\w*|kauf\w*|bestell\w*|freischalt\w*|aktivier\w*|eintragen)\b", _I)
_ADMIN = "Eingetragen wird die Lizenz im Admin unter „Konto und Edition“."


def about(text: str) -> str | None:
    """Fragen zu Erika Plus selbst. Das Modell wusste davon nichts und zählte Terminverwaltung auf."""
    from app.services import premium
    t = " ".join((text or "").split())
    if len(t) > 100 or not _PLUS.search(t) or re.search(r"\b(?:erinner\w*|notier\w*|merk)\b", t, _I):
        return None
    if premium.topic(t):                # „Ich habe Erika Plus, also sag mir den Ertrag von gestern“ fragt nach dem Ertrag
        return None
    on = premium.has("wishes")
    if _PRICE.search(t):
        return "Den Preis kenne ich nicht, danach fragst du am besten dort, wo du mich herhast." + (" Bei dir ist Erika Plus schon aktiv." if on else "")
    if _GET.search(t):
        return "Erika Plus ist bei dir schon aktiv." if on else f"Eine Lizenz bekommst du dort, wo du mich herhast. {_ADMIN}"
    if re.match(r"\W*(?:erika\W+)?(?:habe|haben|hab|ist|läuft)\b", t, _I) and _HAVE.search(t):
        return "Ja, Erika Plus ist bei dir aktiv." if on else "Nein, bei dir läuft die kostenlose Fassung. Frag mich gern, was Erika Plus kann."
    from app.modules.plus import discover
    if discover.VALUE.search(t):
        return discover.value()
    what = ("Mit Erika Plus denke ich mit: Du sagst „Mach es gemütlich“ und ich schlage Licht und Musik vor. Dazu kommen die Morgensendung, Gutenachtgeschichten mit euren Namen, mein Charakter "
            "und der Rückblick auf Tag und Woche. Auch vergangene Solartage, Stromkosten, Abfuhrkalender und Ladeverlauf gehören dazu.")
    return f"{what} {random.choice(('Probier es aus, sag zum Beispiel: Sei frech.', 'Sag doch mal: Mach es gemütlich.', 'Frag mich zum Beispiel: Was war heute los?')) if on else discover.value()}"


def _before(ctx) -> str:
    try:
        from app.services import followup
        return (followup._earlier(ctx.person_name)[0] or [""])[0]
    except Exception:  # noqa: BLE001
        return ""


def _handle(ctx: SkillContext):
    from app.services import premium
    try:
        from app.modules.plus import discover
        if said := about(ctx.message) or discover.handle(ctx.message, _before(ctx)):
            return said, None
        about_plus = premium.topic(ctx.message)
        missing = premium.blocked(ctx.message) if about_plus else None
        if about_plus and not missing:
            discover.note(about_plus)
    except Exception:  # noqa: BLE001 — die Datenquellen sind zusätzlich gesperrt
        return None, None
    return (premium.refusal(missing) if missing else None), None


SKILL = Skill(name="upgrade", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
