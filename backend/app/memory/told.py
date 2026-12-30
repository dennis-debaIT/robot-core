"""„Merk dir, dass ich gern Kaffee mit Hafermilch trinke“: Was jemand über sich selbst sagt, gehört ins Profil.

Bis zum 30.12. wurde daraus eine Notiz, und auf „Was weißt du über mich?“ wusste Erika nichts davon. Klare Vorlieben, Beruf, Größe und
Ähnliches kommen unter das passende Merkmal, alles andere bleibt als eigener Satz stehen (``TRAIT``). Notiz bleibt, was mit einer Zeit,
einer Pflicht oder einem Ort zu tun hat, und alles Geheime."""
from __future__ import annotations

import re
from importlib import import_module
from typing import Any

TRAIT = "personal"
MAX_CHARS = 160
_I = re.IGNORECASE
_SAY = re.compile(r"^\W*(?:erika\W+)?(?:(?:bitte|kannst\s+du|könntest\s+du|du\s+kannst)\s+)*(?:merk\w*\s+(?:dir|bitte\s+dir)|dir\s+(?:bitte\s+)?merken)(?:\s+(?:bitte|mal|doch|auch|noch))*\s*[,:]?\s*(?P<dass>dass\s+)?(?P<x>(?:ich|mein\w*|mir|mich)\s+\S.*)$", _I)
_NOTE = re.compile(r"\b(?:heute|morgen|übermorgen|gestern|gleich|nachher|später|vorhin|gerade|eben|bald|noch|(?:mon|diens|donners|frei|sams|sonn)tag|mittwoch|wochenende|nächste\w*|kommende\w*|letzte\w*|uhr|"
                   r"januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember|muss|müssen|soll\w*|will|wollte|brauche?|gelegt|gestellt|geparkt|parke|liegt|liegen|steht|stehen|hängt|versteckt|"
                   r"bestellt|gekauft|bezahlt|geliehen|verliehen|termin\w*|pin\w*|puk|passw\w*|kennw\w*|\w*code|\w*schlüssel|wlan\w*|login\w*|benutzername\w*|geheim\w*|zugang\w*|iban|konto\w*|\w*kartennummer|zu\s+hause|unterwegs|nicht\s+(?:da|hier))\b|\d{1,2}\.\s*\d", _I)


def parse(text: str) -> str | None:
    """Der gesagte Satz als Hauptsatz („Ich trinke gern Kaffee mit Hafermilch“) oder ``None``, wenn es kein Satz über die Person selbst ist."""
    t = " ".join((text or "").split())
    m = _SAY.match(t)
    if not m or t.endswith("?") or len(m["x"]) > MAX_CHARS or _NOTE.search(m["x"]):
        return None
    said = m["x"].strip(" .!")
    if m["dass"]:
        said = import_module("app.skills.017_tell_person").main_clause(said).strip(" .")
        if said.startswith("Es geht darum"):
            return None
    return said[:1].upper() + said[1:] if len(said.split()) >= 3 else None


def remember(text: str, person: str | None, core: Any) -> str | None:
    """Trägt es ein und sagt, was gemerkt wurde. Ohne gewählte Person bleibt es eine Notiz: Erika wüsste nicht, wer „ich“ ist."""
    if not person or not (said := parse(text)) or not core.profile.get_person(person):
        return None
    from app.brain.decision_engine import CandidateKind
    from app.modules.kitchen import talk
    if answer := talk.tastes(f"{said}.", person):           # „ich vertrage keine Milch“ zählt auch beim Kochen
        core.profile.upsert_fact(person_name=person, trait_type=TRAIT, value=said, source_memory_id=None, confidence=1.0)
        return answer
    known = [c for c in core.decision_engine.analyze_chat(f"{said}.", person).candidates
             if c.kind == CandidateKind.PROFILE and c.subject == person and c.profile_value and not c.category.startswith(("response_", "interest_"))]
    if len(known) == 1:
        c = known[0]
        core.profile.upsert_fact(person_name=person, trait_type=c.category, value=c.profile_value, source_memory_id=None, confidence=c.confidence)
    else:
        core.profile.upsert_fact(person_name=person, trait_type=TRAIT, value=said, source_memory_id=None, confidence=1.0)
    return f"Gemerkt: „{said}.“"


def spoken(facts: list[dict[str, Any]], limit: int = 4) -> str | None:
    """Zuletzt Gesagtes zuerst."""
    own = [f"„{f['value']}.“" for f in sorted(facts, key=lambda f: -int(f.get("id") or 0)) if f.get("trait_type") == TRAIT][:limit]
    if not own:
        return None
    return f"Du hast mir gesagt: {own[0] if len(own) == 1 else ', '.join(own[:-1]) + ' und ' + own[-1]}"


def forget(facts: list[dict[str, Any]], about: str) -> dict[str, Any] | None:
    """Der eine eigene Satz, in dem alle wichtigen Wörter vorkommen."""
    turned = import_module("app.skills.017_tell_person").main_clause(about)      # „ich früh aufstehe“ steht als „Ich stehe früh auf“ da
    about = about if turned.startswith("Es geht darum") else turned
    words = [w.lower()[:max(4, len(w) - 2)] for w in re.findall(r"[\wäöüß]{4,}", about) if w.lower() not in ("dass", "nicht", "eine", "einen", "keine", "mein", "meine")]
    hits = [f for f in facts if f.get("trait_type") == TRAIT and words and all(w in str(f.get("value")).lower() for w in words)]
    return hits[0] if len(hits) == 1 else None
