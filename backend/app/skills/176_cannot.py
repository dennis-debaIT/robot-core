"""Aufträge, die Erika nicht ausführen kann: ehrliche Absage, für jedes Sprachmodell gleich.

Das Ersatzmodell bei Groq antwortete auf „Mach das Fenster zu“ mal „Fenster geschlossen.“, mal „Fenster ist jetzt zu.“
(26.12.2026). Läuft als Letztes: Was ein anderer Skill oder eine eigene Szene kann, kommt hier nicht an."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_LEAD = r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest|würdest)\s+du\s+)?(?:(?:bitte|mal|mir|uns|doch|jetzt)\s+)*"
_NOT = re.compile(r"\b(?:erinner\w*|wenn|sobald|falls|wie|warum|wann|wo|liste|notiz\w*|termin|kalender|timer|gedicht|geschichte|text|entwurf|licht\w*|lampe\w*|radio|musik|aufschreiben|formulier\w*|nicht)\b", _I)
CASES: tuple[tuple[re.Pattern[str], list[str]], ...] = (
    (re.compile(_LEAD + r"(?:reservier\w*|buch(?:e|en)?|bestell\w*)\b(?=.*\b(?:tisch|restaurant|hotel\w*|zimmer|flug|flüge|zug\w*|ticket\w*|karten|taxi|pizza|essen|sushi|burger|döner|blumen|paket|bei\s+\w+)\b)", _I),
     ["Bestellen und buchen kann ich leider nicht.", "Dafür habe ich keinen Zugang, das musst du bitte selbst buchen oder bestellen."]),
    (re.compile(_LEAD + r"(?:überweis\w*|bezahl\w*|zahl(?:e|en)?)\b.*(?:\b\d|\beuro\b|€|\brechnung\w*|\bmiete\b)", _I),
     ["Geld überweisen oder bezahlen kann ich nicht.", "Mit deinem Konto habe ich nichts zu tun, das kann ich nicht."]),
    (re.compile(_LEAD + r"(?:schick|schreib|send)\w*\s+(?:(?:bitte|mal|eine|ne)\s+)*(?:\w+\s+){0,3}?(?:nachricht|sms|whats\s?app|e-?mail|mail)\b", _I),
     ["Nachrichten verschicken kann ich nur an Personen, die bei mir eingerichtet sind.", "An diese Person kann ich keine Nachricht schicken, sie ist bei mir nicht eingerichtet."]),
    (re.compile(_LEAD + r"(?:lies|lese|zeig|öffne|check)\w*\b.*\b(?:e-?mails?|mails?|whats\s?app\w*|sms)\b", _I),
     ["Auf deine E-Mails und Nachrichten habe ich keinen Zugriff.", "Deine Mails und Chats kann ich nicht lesen."]),
    (re.compile(_LEAD + r"(?:mach|schließ|öffne|fahr|lass|zieh|dreh|kipp)\w*\b.*\b(?P<x>fenster|haustür|wohnungstür|tür|garage\w*|garagentor|tor|rolll?[aä]den|rollos?|jalousien?|vorhänge?|markise)\b(?!.*\b(?:foto|bild)\b)"
                r"|^\W*(?:erika\W+)?(?:kannst|könntest|würdest)\s+du\b.*\b(?:fenster|\w*tür|garage\w*|tor|rolll?[aä]den|rollos?|jalousien?|vorhänge?|markise)\b.*\b(?:öffnen|schließen|zumachen|aufmachen|(?:runter|hoch)(?:fahren|machen|lassen)|aufschließen|abschließen)\b", _I),
     ["Fenster, Türen und Rollläden kann ich nicht bewegen.", "Das kann ich leider nicht, Fenster, Türen und Rollläden steuere ich nicht."]),
    (re.compile(_LEAD + r"(?:mach|stell|schalt|dreh)\w*\b.*\b(?P<x>fernseher|tv|beamer|soundbar)\b", _I),
     ["Den Fernseher kann ich nicht steuern.", "Auf den Fernseher habe ich leider keinen Zugriff."]),
)


def _own_command(text: str) -> bool:
    """Eigene Szene mit passendem Namen („Fernseher an“)? Dann nicht absagen."""
    from app.brain import command_tool
    low = text.lower()
    return any(w in low for s in command_tool._house()[1] for w in re.findall(r"[a-zäöüß]{5,}", str(s).lower()))


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if len(text) > 140 or _NOT.search(text):
        return None, None
    options = next((o for rx, o in CASES if rx.search(text)), None)
    if not options or _own_command(text):
        return None, None
    from app.brain import command_tool, no_llm
    command_tool.note_unknown(text, ctx.person_name)
    return no_llm.pick(f"kann_nicht:{options[0][:12]}", options), None


SKILL = Skill(name="cannot", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
