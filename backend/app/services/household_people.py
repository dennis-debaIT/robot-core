"""Wer im Haus wohnt, ist kein Thema fürs Internet.

„Wer ist Christin?“ suchte Erika im Netz und nannte eine Schlagersängerin. Namen aus dem Haushalt
beantwortet sie aus dem, was sie selbst weiß, und schickt sie an keine Suchmaschine.
"""
from __future__ import annotations

import re

_LIKES = ("preference", "favorite_food", "favorite_drink", "favorite_color", "interest", "hobby")


def named(text: str, names: list[str] | None = None) -> list[str]:
    """Personen aus dem Haushalt, die im Satz vorkommen. „Christin Stark“ ist jemand anderes."""
    if names is None:
        from app.integrations.robot_core import RobotCore
        names = RobotCore._person_names()
    return [n for n in names if len(n) >= 3
            and re.search(rf"\b(?i:{re.escape(n)})s?\b(?!\s+[A-ZÄÖÜ][a-zäöüß]+\W*$)", text or "")]


def likes(name: str) -> list[str]:
    from app.conversation.house_words import clean_facts
    from app.profile.service import PersonProfileService
    try:
        facts = clean_facts((PersonProfileService().get_person(name) or {}).get("facts") or [])
        return [str(f["value"]) for f in facts if f.get("trait_type") in _LIKES][:5]
    except Exception:  # noqa: BLE001 — dann eben ohne Vorlieben
        return []


def prompt_line(text: str, speaker: str | None) -> str:
    """Zeile fürs Sprachmodell zu den genannten Personen (ohne die sprechende)."""
    people = [n for n in named(text) if n.lower() != (speaker or "").lower()]
    if not people:
        return ""
    out = []
    for name in people[:3]:
        known = likes(name)
        out.append(f"{name} wohnt mit im Haus" + (f" und mag: {', '.join(known)}" if known else ", Vorlieben kennst du nicht"))
    return "PERSONEN: " + ". ".join(out) + ". Mehr weißt du nicht, auch nicht, wie es ihnen gerade geht oder wo sie sind; rate kein Alter und keine Verwandtschaft. "\
        "Bei Geschenken nenne trotzdem gleich zwei konkrete Ideen."
