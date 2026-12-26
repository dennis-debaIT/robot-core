"""Erikas Morgensendung: der Tagesüberblick wie eine kleine Radiomoderation, jeden Tag anders.

Die Angaben kommen aus derselben Quelle wie das normale Morgenbriefing. Das Sprachmodell formuliert nur; fehlt danach eine Uhrzeit,
hängt Erika den Satz an, und steht eine Zahl drin, die niemand genannt hat, gilt die feste Fassung. Der Witz zum Schluss stammt aus
dem festen Vorrat, denn Pointen kann das Modell nicht."""
from __future__ import annotations

import random
import re
from typing import Any

_I = re.IGNORECASE
TYPES = ("weather", "calendar", "reminders", "waste", "vehicles")
KEY = "plus_moderation"

_ASK = re.compile(r"\b(?:morgen(?:sendung|show|moderation|magazin)|radio\s+erika|erika-?radio)\b|\bmoderier\w*\b|\b(?:mach|starte?|bring|gib|leg)\w*\b.*\b(?:deine?|unsere?)\s+(?:sendung|show|moderation)\b", _I)
_NOT = re.compile(r"\b(?:wann|nicht|kein\w*|hör\s+auf|aufhören|stopp\w*|wer|welche\w*)\b", _I)


def wanted(text: str) -> bool:
    t = " ".join((text or "").split())
    return len(t) <= 100 and bool(_ASK.search(t)) and not _NOT.search(t)


def enabled() -> bool:
    from app.services import equipment, premium
    return premium.has("moderation") and bool((equipment.config().get("plus") or {}).get("moderation", True))


# Der Charakter gehört schon in den ersten Satz, auch ohne Sprachmodell ({n} = „ Alex“ oder leer)
_HELLO = {
    "herzlich": ("{part}{n}, wie schön, dass du da bist! Hier kommt dein Tag.", "{part}{n}! Mach es dir gemütlich, ich erzähle dir deinen Tag."),
    "trocken": ("{part}{n}. Hier ist Erika. Die Einschaltquote liegt bei einer Person.", "{part}{n}. Es folgt dein Tag, ganz ohne Trommelwirbel."),
    "frech": ("{part}{n}! Bitte hinsetzen und nicht dazwischenreden, hier ist Erika.", "Na{n}, auch schon da? Dann hör gut zu, ich sag es nur einmal.", "{part}{n}! Hier ist deine Lieblingsmoderatorin, viel Auswahl hast du ja nicht."),
    "norddeutsch": ("Moin{n}! Hier schnackt Erika, denn man to.", "Moin{n}. Setz dich hin, ich vertell dir büschen was."),
}


def _hello(name: str, hour: int) -> str:
    part = "Guten Morgen" if hour < 11 else "Guten Tag" if hour < 18 else "Guten Abend"
    from app.brain.no_llm import pick
    from . import character
    if own := _HELLO.get(character.current()):
        return pick(f"plus:hallo:{character.current()}", [h.format(part=part, n=f" {name}" if name else "") for h in own])
    return pick("plus:hallo", [f"{part}{f' {name}' if name else ''}, hier ist Erika mit deinem Tag!", f"{part}{f' {name}' if name else ''} und willkommen zur kleinsten Sendung der Welt, live aus eurem Haus!",
                          f"{part}{f' {name}' if name else ''}! Einmal kurz zuhören, dann weißt du Bescheid.",
                               f"{part}{f' {name}' if name else ''}! Hier kommt das Wichtigste, frisch auf den Tisch."])


_LINKS = ("Und nun zum nächsten Thema.", "Weiter geht es.", "Außerdem im Programm:", "Und noch etwas.")
_JOKE = ("Zum Schluss der Witz des Tages.", "Und bevor ich abgebe, noch schnell einer zum Schmunzeln.", "Der Rausschmeißer für heute:")


def _plain(hello: str, facts: list[str]) -> str:
    out = [hello]
    for i, fact in enumerate(facts):
        if i and i == len(facts) // 2 and len(facts) > 2:
            out.append(random.choice(_LINKS))
        out.append(fact)
    return " ".join(out)


def _clocks(text: str) -> set[str]:
    return {f"{int(h)}:{m}" for h, m in re.findall(r"\b(\d{1,2}):(\d{2})\b", text or "")} | {f"{int(h)}:00" for h in re.findall(r"\b(\d{1,2})\s+Uhr\b", text or "")}


def complete(text: str, facts: list[str]) -> str:
    """Hängt Angaben an, deren Uhrzeit in der Moderation fehlt."""
    missing = [f for f in facts if _clocks(f) - _clocks(text)]
    return " ".join([text, *missing])


def _own_name(text: str, name: str, facts: list[str] | None = None) -> str:
    """„Aleks“ statt „Alex“: Den Namen schreibt Erika richtig, auch wenn das Modell sich vertippt."""
    from difflib import SequenceMatcher
    if len(name) < 4:
        return text
    given = set(re.findall(r"\w+", " ".join(facts or [])))        # „Marlena“ im Kalender bleibt „Marlena“
    near = lambda w: w != name and w not in given and w[0] == name[0] and SequenceMatcher(None, w.lower(), name.lower()).ratio() >= 0.85  # noqa: E731
    return re.sub(r"\b[A-ZÄÖÜ][a-zäöüß]{2,}\b", lambda m: name if near(m[0]) and m[0] != f"{name}s" else m[0], text)


# „Ich habe heute einen Termin“: Es sind nie Erikas Termine, und sie hat weder Decke noch Kaffee
_MINE = re.compile(r"\b(?:ich\s+habe|habe\s+ich)\b[^.!?]*\btermin|\bmein\w*\s+(?:termin|auto|wagen|decke|kaffee|jacke)\b|\bich\s+(?:trinke|esse|kuschel\w*|friere)\b", _I)


def _spoken(name: str, now: Any, facts: list[str], hello: str) -> str | None:
    from app.services import narration
    from .character import prompt_line
    own = prompt_line()                                       # „lebendig, warm“ übertönte den gewählten Charakter
    manner = "Dein Charakter bestimmt den Ton jedes Satzes" if own else "lebendig, warm und mit einem kleinen Augenzwinkern"
    system = (f"Du bist Erika und moderierst morgens für eine Person zu Hause, wie im Radio: {manner}. Du sprichst Deutsch und per Du. "
              "Termine, Auto und Erinnerungen gehören der Person, sprich sie darauf mit „du“ an. Verwende ausschließlich die Angaben. Erfinde nichts dazu, keine Musik, keine Gäste, keine Staumeldung, keine Termine. " + own)
    prompt = (f"Moderation für {name or 'die Familie'}. Tageszeit: {'Morgen' if now.hour < 11 else 'Tag' if now.hour < 18 else 'Abend'}.\nAngaben:\n" + "\n".join(f"- {f}" for f in facts)
              + f"\nDie Begrüßung ist schon gesprochen: „{hello}“ Mach direkt danach weiter, ohne noch einmal zu grüßen oder dich vorzustellen. Schreib vier bis sechs kurze Sätze zum Vorlesen, möglichst Hauptsätze, ohne „wobei“ und „während“: alle Angaben mit Uhrzeiten und Zahlen genau wie angegeben, dazwischen {'ein bis zwei Bemerkungen in deinem Charakter' if own else 'eine kleine lustige Bemerkung'}, am Ende ein guter Wunsch. Fließtext ohne Überschrift, Liste, Emojis oder Regieanweisung.")
    text = narration.generate(system, prompt, avoid=narration.recent(KEY, limit=2), max_tokens=330, timeout_seconds=20, temperature=0.75, with_time=False,
                              angle="genau in deinem Charakter" if own else random.choice(("schwungvoll", "gemütlich, wie am Frühstückstisch", "mit einem überraschenden Einstieg", "verschmitzt")))
    text = (text or "").replace(hello, "").strip()           # manche Modelle grüßen trotzdem noch einmal
    if len(text) < 60 or re.search(r"[*#\[\]]|\((?:Musik|Jingle)", text) or _MINE.search(text):
        return None
    return f"{hello} {_own_name(text, name, facts)}"


def build(person: str | None, facts: list[str] | None = None, joke: bool = True) -> str:
    from app.services import narration, summary_service
    from app.services.situation_service import now_local
    now, name = now_local(), (person or "").strip()
    if facts is None:
        facts = [re.sub(r"([^:.]+): (\d+)\s?%, Reichweite (\d+) km\.?", r"\1 hat noch \2 Prozent Akku und kommt damit \3 Kilometer weit.", f) for f in summary_service.collect(person, TYPES)]
        from app.services import equipment
        from . import forecast
        try:
            if now.hour < 14 and (line := forecast.morning_line(equipment.config(), now)):
                facts.append(line)
        except Exception:  # noqa: BLE001 — ohne Prognose sendet Erika trotzdem
            pass
    hello = _hello(name, now.hour)
    text = _spoken(name, now, facts, hello) if facts else None
    if text:
        narration.record(KEY, text, keep=3)
        text = complete(text, facts or [])
    else:
        text = _plain(hello, facts or ["Heute liegt nichts Besonderes an, der Tag gehört dir."])
    if joke:
        from importlib import import_module
        text += f" {random.choice(_JOKE)} {random.choice(import_module('app.skills.170_joke').JOKES)}"
    return text


def handle(text: str, person: str | None) -> str | None:
    if not wanted(text):
        return None
    from app.services import premium
    if not premium.has("moderation"):
        return premium.refusal("moderation")
    from . import discover
    discover.note("moderation")
    if re.search(r"\b(?:für|von)\s+morgen\b", text or "", _I):
        from app.services import summary_service
        return build(person, summary_service.tomorrow_facts() or ["Für morgen liegt nichts Besonderes an."])
    return build(person)
