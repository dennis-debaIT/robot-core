"""„Wie lange hat der Weihnachtsmarkt noch auf?“ — nachsehen statt raten.

Erika nannte aus dem Kopf den 24. Dezember, der Markt lief bis zum 27. (26.12.2026). Auf „er hatte aber noch auf“
gab sie nur nach, und „Suche im Internet danach“ suchte wörtlich nach diesem Satz."""
from __future__ import annotations

import re

from app.services.lookup_offer import _HOME, _words

_I = re.IGNORECASE
_EVENT = re.compile(r"\b(?:\w*markt|\w*messe|\w*ausstellung|\w*fest|\w*festival|kirmes|dom|zirkus|\w*eisbahn|\w*schlussverkauf|\w*tage)\b", _I)
_SHOP = re.compile(r"\b(?:super|bau|getränke|bio|droger?ie|elektro|garten|bäder|super)\w*markt\b|\bmarktkauf\b", _I)
_ASK = re.compile(r"\b(?:wie\s+lange|bis\s+wann|bis\s+zu\s+welchem\s+(?:datum|tag)|wann\s+(?:endet|schließt|ist\s+\w+\s+.*\bletzte\w*\s+tag))\b", _I)
_OPEN = re.compile(r"\b(?:auf|offen|geöffnet)\b\W*(?:$|\?|heute|noch|bis)|\bschließt\b", _I)
_RUNS = re.compile(r"\b(?:geht|läuft|dauert|gibt\s+es|endet|ist|findet)\b", _I)
_US = re.compile(r"\b(?:ich|wir|du|ihr|mein\w*|unser\w*|dein\w*|auto|fahrt|fahren|waschmaschine|trockner|spülmaschine|backofen|ofen|tür\w*|tor|garage\w*|ferien)\b", _I)
_NOISE = {"lange", "bis", "welchem", "datum", "tag", "endet", "schließt", "geht", "läuft", "dauert", "findet", "statt", "offen", "letzte", "letzter", "wirklich"}
_DAY = re.compile(r"\b(?:heute|morgen|übermorgen|(?:mon|diens|donners|frei|sams|sonn)tag|mittwoch|wochenende|heiligabend|silvester|neujahr)\b", _I)
_THAT = re.compile(r"^\W*(?:(?:dann|bitte|ja|nein|erika|ok|okay|kannst|könntest|du|mal|doch)\W+)*(?:such|suche|suchen|schau|schaue|guck|gucke|google|googel|recherchier|recherchiere)\b(?:\W+(?:du|bitte|mal|doch|das|es|dann|nochmal|noch|einmal|im|internet|netz|web|online|danach|dazu|darüber|nach|dafür|suchen|schauen|gucken))*\W*$", _I)
_WEB = re.compile(r"\b(?:internet|netz|web|online|goog\w*|recherch\w*|danach|dazu|darüber)\b", _I)
_STILL = re.compile(r"^\W*(?:(?:nein|doch|aber|nee|hm+|quatsch)\W+)*(?:er|sie|es|der|die|das)\s+(?:hat|hatte|ist|war|läuft|geht|haben|hatten)\s+(?:(?:aber|doch|heute|gestern|vorhin|eben|noch|immer|wohl|auch|morgen)\s+)*(?:auf|offen|geöffnet|da)\W*$"
                    r"|^\W*(?:(?:nein|aber|nee)\W+)*(?:das\s+)?(?:stimmt\s+(?:aber\s+|so\s+|doch\s+)*nicht|ist\s+(?:aber\s+)?falsch|glaube?\s+ich\s+nicht)\W*$", _I)


def open_query(text: str) -> str | None:
    """Suchanfrage zu einer Frage nach dem letzten Tag oder nach den Zeiten, sonst None."""
    t = " ".join((text or "").split())
    if len(t) > 120 or not _ASK.search(t) or _US.search(t) or _HOME.search(t):
        return None
    event = bool(_EVENT.search(t)) and not _SHOP.search(t)
    if not (event and (_RUNS.search(t) or _OPEN.search(t)) or _OPEN.search(t)):
        return None
    words = [w for w in _words(t) if w.lower() not in _NOISE and w != "Öffnungszeiten" and not _DAY.fullmatch(w)]
    if not words or not any(w[:1].isupper() for w in words):
        return None
    day = _DAY.search(t)
    if event and not (day and re.search(r"\bwie\s+lange\b|\bbis\s+wann\b", t, _I) and not re.search(r"\bnoch\b|\bdatum\b", t, _I)):
        from app.services.situation_service import now_local
        return f"{' '.join(words[:6])} {now_local().year} Dauer bis Öffnungszeiten"
    return f"{' '.join(words[:6])} Öffnungszeiten{' ' + day.group(0) if day else ''}"


def wanted(text: str) -> bool:
    """Bezieht sich der Satz auf die Frage davor? („Suche im Internet danach“, „er hatte aber noch auf“)"""
    return bool(_THAT.match(text) and _WEB.search(text) or _STILL.match(text))


def from_before(text: str, said: list[str]) -> str | None:
    """Suchanfrage aus den letzten Sätzen der Person, neueste zuerst."""
    before = [s for s in said if s.strip() != text.strip() and not wanted(s)][:3]
    if hit := next((q for s in before if (q := open_query(s))), None):
        return hit
    if _STILL.match(text):
        return None            # Widerspruch zu etwas anderem: nicht von allein suchen
    for s in before:
        if _HOME.search(s):
            return None
        if any(w[:1].isupper() for w in _words(s)):
            return " ".join(s.split()).strip(" ?!.")[:90]
    return None


_SPAN = re.compile(r"(?P<a>\d{1,2})\.\s*(?P<am>[A-Z][a-zä]+)?\s*(?:20\d\d\s*)?(?:bis(?:\s+(?:zum|einschließlich))?|-|–)\s*(?P<b>\d{1,2})\.\s*(?P<bm>Januar|Februar|März|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember)")
_MONTHS = ("januar", "februar", "märz", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "dezember")


def hint(query: str, text: str) -> str:
    """Zusatz für das Sprachmodell bei Fragen nach dem letzten Tag: nur dieses Jahr zählt, den Vergleich mit heute rechnet Code."""
    if "Dauer bis" not in query:
        return ""
    from datetime import date
    from app.services.situation_service import now_local
    today = now_local().date()
    known = ""
    if str(today.year) in text:
        for m in _SPAN.finditer(text):
            near = re.findall(r"20\d\d", text[max(0, m.start() - 60):m.end() + 8])
            if near and str(today.year) not in near:
                continue
            try:
                end = date(today.year, _MONTHS.index(m["bm"].lower()) + 1, int(m["b"]))
            except ValueError:
                continue
            left = (end - today).days
            known = f"Der letzte Tag ist der {end.day}. {m['bm']} {end.year}, das ist {'heute' if not left else 'morgen' if left == 1 else f'in {left} Tagen' if left > 0 else 'schon vorbei'}. Sag genau das. "
            break
    return (f" Heute ist der {today.day}.{today.month}.{today.year}. {known}Angaben zu anderen Jahren als {today.year} gelten nicht, nenne sie nicht als Antwort. "
            f"{'' if known else f'Steht der letzte Tag für {today.year} nicht dort, sag, dass du ihn nicht sicher gefunden hast, und rate nicht.'}")
