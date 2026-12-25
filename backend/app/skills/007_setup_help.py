"""„Wie richte ich eine Kamera ein?“, „Ich habe jetzt eine Solaranlage“ — das Modell erklärte Hersteller-Apps,
statt zu sagen, wo es bei Erika steht."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_HOW = re.compile(r"\bwie\s+(?:verbinde|koppel\w*)\s+ich\b|\bwie\s+(?:richte|verbinde|binde|schließe|füge|trage|melde|koppel\w*|kann\s+ich|bekomme\s+ich|kriege\s+ich)\b.*(?:\bein\b|\ban\b|\bhinzu\b|\beinrichten\b|\bverbinden\b|\beinbinden\b|\bhinzufügen\b|\bverbinde\b|\bkoppel\w*|\bmit\s+dir\b)", _I)
_NEW = re.compile(r"^\W*(?:erika\W+)?(?:(?:ich|wir)\s+hab(?:e|en)?\s+(?:jetzt|nun|seit\s+\w+|neuerdings)|(?:jetzt|seit\s+\w+)\s+hab(?:e|en)?\s+(?:ich|wir))\s+(?:auch\s+)?(?:ein(?:e|en)?|unsere?n?|mehrere)\s+(?:neue[nrs]?\s+)?[\wäöüß-]+\W*$", _I)
# (Wort, Name im Satz, Bereich im Admin, Geschlecht für „ihn/sie/es“)
_THINGS = (
    (r"kameras?\b|\w*kamera\b", "die Kamera", "Kameras"), (r"\w*klingel\b", "die Klingel", ""),
    (r"\w*mäher\b|mähroboter\b", "den Mähroboter", "Roboter"), (r"\w*sauger\b|saugroboter\b|wischroboter\b", "den Saugroboter", "Roboter"),
    (r"solaranlage\b|pv(?:-?anlage)?\b|photovoltaik\w*|balkonkraftwerk\b", "die Solaranlage", "Energie"), (r"\w*speicher\b|hausakku\b|hausbatterie\b", "den Speicher", "Energie"),
    (r"stromzähler\b", "den Stromzähler", "Energie"), (r"(?:e-?)?autos?\b|wagen\b|elektroauto\b|fahrzeug\b", "das Auto", "Fahrzeuge und Tanken"), (r"wallbox\b", "die Wallbox", "Fahrzeuge und Tanken"),
    (r"licht(?:er)?\b|lampen?\b|steckdosen?\b", "die Lampe", "Lichter"), (r"(?:3d-?\s?)drucker\b", "den 3D-Drucker", "3D-Drucker"), (r"müllkalender\b|abfuhrkalender\b|abfallkalender\b|müllabfuhr\b", "den Abfuhrkalender", "Abfall"),
    (r"kalender\b", "den Kalender", "Kalender"))
_OWN = {"3D-Drucker"}                       # wird direkt verbunden, nicht über Home Assistant


def answer(text: str) -> str | None:
    t = " ".join((text or "").split())
    how, new = _HOW.search(t), _NEW.search(t)
    if len(t) > 120 or not (how or new):
        return None
    hit = next(((name, tab) for rx, name, tab in _THINGS if re.search(rf"\b(?:{rx})", t, _I)), None)
    if not hit or how and re.search(r"\b(?:termin\w*|foto\w*|timer|handy|bluetooth|schalt\w*|eintrag\w*)\b", t, _I):
        return None
    name, tab = hit
    head = "Schön! " if new and not how else ""
    if not tab:
        return f"{head}Verbinde {name} mit Home Assistant. Dann bemerke ich das Klingeln von selbst."
    if tab in _OWN:
        return f"{head}Das geht im Admin unter {tab}."
    return f"{head}Verbinde {name} zuerst mit Home Assistant. Danach wählst du {'sie' if name.startswith('die') else 'es' if name.startswith('das') else 'ihn'} im Admin unter „{tab}“ aus."


SKILL = Skill(name="setup_help", reason="core_direct_answer", can_handle=lambda ctx: True, handle=lambda ctx: (answer(ctx.message), None))
