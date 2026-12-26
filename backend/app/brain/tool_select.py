"""Welche Werkzeuge passen zu einem Satz?

Mit allen 15 Werkzeugen (≈ 2.500 Tokens) behauptet ein 9B-Modell oft nur, etwas getan
zu haben; mit den ein bis vier passenden ruft es sie zuverlässig auf (Messung 22.12.2026).
Außerdem Grundlage für ``reply_guard``: Eine behauptete Aktion wird nur nachgeholt, wenn
die Person sie auch wollte.
"""
from __future__ import annotations

import re
from typing import Any

from app.services.robot_speech import POLITE_YES

LOOKUP = "nachschlagen"
READ_ONLY = frozenset({LOOKUP, "verlauf_abfragen", "strombilanz"})

_T = {
    "einkaufsliste_hinzufuegen": r"einkauf|\bbrauch\w*|\bkauf\w*|besorg|\bliste\b|\bfehl(?:t|en)\b|\bleer\b|\bist alle\b|mitbring",
    "erinnerung_setzen": r"erinner|denk\w* (?:bitte )?(?:dran|daran)|vergess|\bweck\w*",
    "timer_setzen": r"timer|eieruhr|stoppuhr|countdown|wecker|\bin \d+ (?:minuten|stunden?)\b",
    "notiz_speichern": r"noti(?:z|er)|\bschreib\w*|aufschreib|\bmerk\w*|festhalt",
    "termin_eintragen": r"termin|kalender|\btrag\w*\b.*\bein\b|eintrag|verabred",
    "licht_schalten": r"licht|lampe|dunkel|\bhell(?:er)?\b|beleucht|dimm",
    "hausaufgabe_erledigt": r"hausaufgabe|gesaugt|geputzt|gewischt|sortiert|aufgeräumt|weggebracht|rausgebracht|ausgeräumt|abgewaschen",
    "verlauf_abfragen": r"gestern|vorgestern|letzte\w*|heute nacht|zuletzt|verlauf|\bwar es\b|wie lange|durchschnitt",
    "strombilanz": r"strom|energie|\bpv\b|solar|kwh|kilowatt|verbrauch|einspeis",
    # Vorhaben und Erledigtes merkt sich Erika ohnehin selbst (threads/extract liest die Gespräche
    # nach) — hier nur der ausdrückliche Wunsch, sonst kostet jeder Satz eine zweite Runde.
    "faden_merken": r"\bfrag\w* mich\b|\bhak\w* nach\b|nachfragen",
    "faden_aendern": r"frag\w* .*nicht|nicht mehr (?:nach)?fragen",
    "thema_verfolgen": r"auf dem laufenden|verfolg|neuigkeiten|gibt es neues",
    "erinnern_wenn": r"bescheid|\bsobald\b|meld\w* dich|erinner\w*.*\bwenn\b",
    "waechter_loeschen": r"nicht mehr (?:bescheid|melden|warnen)|wächter|keine meldung",
}
TRIGGERS = {k: re.compile(v, re.IGNORECASE) for k, v in _T.items()}

# „die Treppe müsste mal gesaugt werden“ ist noch nicht erledigt (gab sonst einen Punkt)
_NOT_DONE = re.compile(r"\b(?:muss|müss\w*|soll\w*|könnt\w*|gehört|noch nicht|nicht mehr|wird|werden|helf\w*|hilf\w*|kannst|würdest)\b", re.IGNORECASE)

# „ja bitte“, „gern“, „mach das“ — nimmt Erikas letztes Angebot an
_YES = re.compile(r"^\W*(?:ja|jo|jep|gern|gerne|ok|okay|klar|bitte|mach|natürlich|unbedingt|auf jeden fall|super)\b"
                  r"(?:[\s,]+(?:ja|bitte|gern|gerne|mach|tu|das|es|mal|klar|doch|danke|sehr))*\W*$|" + POLITE_YES, re.IGNORECASE)


# „um 7“, „ach und Butter auch“, „doch lieber 15“ — setzt den vorigen Satz fort
_MORE = re.compile(r"^\W*(?:ach|und|auch|oder|um|am|ab|für|doch|nein|lieber|eher|nur|noch|\d)\b", re.IGNORECASE)


_TAKE_OFF = re.compile(r"\b(?:streich|lösch|entfern|nimm|nehm)\w*\b.*\b(?:von|vom|aus|runter|weg)\b", re.IGNORECASE)


# „Ich brauche ein Rezept“ ist nichts zum Einkaufen
_ABSTRACT = re.compile(r"\b(?:rezept\w*|anleitung\w*|vorschl[aä]g\w*|empfehlung\w*|meinung\w*|erklärung\w*|übersetzung\w*|inspiration|motivation|ablenkung|unterhaltung|"
                       r"gesellschaft|namen?|adresse|nummer|arzt|urlaub|schlaf|trost|umarmung)\b", re.IGNORECASE)


def _last(messages: list[dict[str, Any]], role: str) -> str:
    return next((str(m.get("content") or "") for m in reversed(messages or []) if m.get("role") == role), "")


_TELLS = re.compile(r"^\W*(?:ich|wir)\b(?!.*\b(?:brauch\w*|fehl\w*|leer|alle|muss|müssen|soll\w*)\b).*\b(?:kaufe?n?|gekauft|hole?n?|geholt)\b", re.IGNORECASE)


def wanted(message: str, history: list[dict[str, Any]] | None = None) -> set[str]:
    """Werkzeugnamen, die zum Satz passen. Kurze Antworten („um 7“, „ja bitte“, „ach und Butter
    auch“) werden mit dem Schritt davor zusammen gelesen."""
    history = history or []
    text = message or ""
    hits = {n for n, rx in TRIGGERS.items() if rx.search(text)}
    if _NOT_DONE.search(text) or text.rstrip().endswith("?"):
        hits.discard("hausaufgabe_erledigt")
    if re.search(r"\bwas\s+(?:alles\s+)?brauch\w*\b|\bbrauch\w*\s+(?:ich|wir|man)\b.*\?", text, re.IGNORECASE):
        hits.discard("einkaufsliste_hinzufuegen")      # „was brauche ich dafür?“ ist eine Frage
    if _ABSTRACT.search(text) and "liste" not in text.lower():
        hits.discard("einkaufsliste_hinzufuegen")
    if _TELLS.search(text) and "liste" not in text.lower():
        hits.discard("einkaufsliste_hinzufuegen")      # „ich esse einen und kaufe zwei neue“ erzählt nur
    if _TAKE_OFF.search(text):
        hits.discard("einkaufsliste_hinzufuegen")      # „streich die Milch“ setzte sie auf die Liste
    if hits - {"faden_merken", "verlauf_abfragen"}:
        return hits
    if _YES.match(text):
        text = _last(history, "assistant")
    elif len(text.split()) <= 6 and _MORE.match(text) and not text.rstrip().endswith("?"):
        text = _last(history, "user")
    else:
        return hits
    more = {n for n, rx in TRIGGERS.items() if rx.search(text)}
    if _ABSTRACT.search(text) and "liste" not in text.lower():
        more.discard("einkaufsliste_hinzufuegen")      # „… ein Rezept für Rotkohl“ — „für sechs Personen“
    return hits | more


_BUY = re.compile(r"^\W*(?:ach\s+|erika\W+)?(?:wir|ich)\s+brauch\w*\s+(?:noch\s+|wieder\s+|auch\s+|mal\s+)*(?P<x>\w.*)$"
                  r"|\bauf\s+die\s+(?:einkaufs)?liste\b", re.IGNORECASE)
_NOT_BUY = re.compile(_ABSTRACT.pattern + r"|\b(?:witz\w*|tipps?|idee\w*|rat|antwort\w*|info\w*|wetter|zeit|hilfe|ruhe|pause|urlaub|geld|dich|euch|nicht\w*|kein\w*|licht|schlaf|mehr|termin|länger|\d+\s*(?:min|stund|tag)\w*)\b|\?", re.IGNORECASE)
_NOTE = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:schreib|notier|merk)\w*\s+(?:(?:dir|mir|uns|bitte|mal)\s+)*(?:auf\b|:|,?\s*dass\b)", re.IGNORECASE)
_WATCH = re.compile(r"\b(?:bescheid|meld\w*\s+dich|erinner\w*)\b.*\b(?:wenn|sobald)\b|\b(?:wenn|sobald)\b.*\b(?:bescheid|meld\w*\s+dich)\b", re.IGNORECASE)
_DARK = re.compile(r"\b(?:dunkel|finster)\b.*\b(?:hier|im|in der)\b|\bzu\s+(?:dunkel|hell)\b", re.IGNORECASE)
_POWER = re.compile(r"\bwie\s*viel\w*\b.*\b(?:strom|energie|kwh|solar\w*|pv\S*|sonne)\b.*\b(?:letzte\w*|diese\w*|gestern|vorgestern|woche|monat)\b", re.IGNORECASE)
_CLOCK = re.compile(r"\bum\s+(?:halb\s+|viertel\s+\w+\s+)?\w+|\b\d{1,2}:\d{2}\b|\bin\s+\w+\s+(?:minuten?|stunden?)\b", re.IGNORECASE)


# Sätze ohne Fragezeichen kommen aus der Spracherkennung oft vor: „brauche ich morgen einen Schirm“
_ASKS = re.compile(r"\?\s*$|^\W*(?:erika\W+)?(?:(?:und|oder|aber|ja|also)\s+)?(?:wie\w*|was|wer|wen|wem|wo\w*|wann|warum|welch\w*|gibt|ist|sind|war|hat|hast|habe|haben|kann|kannst|"
                   r"brauch\w*|muss|müssen|soll\w*|darf|steht|stehen|kommt|läuft|wird|werden|geht|lohnt|regnet|scheint|lädt|reicht|zeig\w*|sag\w*|nenn\w*|lies|such\w*|find\w*|schau\w*|erzähl\w*)\b"
                   r"|\b(?:wissen|nachsehen|nachschauen|sag\s+mir)\b", re.IGNORECASE)


def asks(message: str) -> bool:
    """Will die Person etwas wissen (oder erzählt sie nur)?"""
    return bool(_ASKS.search(message or ""))


def strong(message: str, history: list[dict[str, Any]] | None = None) -> str | None:
    """Eindeutiger Auftrag → dieses Werkzeug wird verlangt. Spart die Runde, in der das Modell
    die Aktion nur behauptet, und halbiert die Zeit bis zur Antwort."""
    text, history = message or "", history or []
    said, before = _last(history, "assistant"), _last(history, "user")
    if _WATCH.search(text) and " nicht" not in text.lower():
        return "erinnern_wenn"
    if _NOTE.search(text):
        return "notiz_speichern"
    if _BUY.search(text) and not _NOT_BUY.search(text) and not _TAKE_OFF.search(text):
        return "einkaufsliste_hinzufuegen"
    if _POWER.search(text):
        return "strombilanz"
    if TRIGGERS["erinnerung_setzen"].search(text) and re.search(r"\b(?:mich|uns)\b", text, re.IGNORECASE) and _CLOCK.search(text):
        return "erinnerung_setzen"
    if _DARK.search(text) and "?" not in text:
        return "licht_schalten"
    short = len(text.split()) <= 6 and _MORE.match(text) and "?" not in text
    if short and re.search(r"einkaufsliste", said, re.IGNORECASE) and (re.search(r"\bauch\b", text, re.IGNORECASE) or len(text.split()) <= 3):
        return "einkaufsliste_hinzufuegen"
    if len(text.split()) <= 6 and _CLOCK.search(text) and "?" not in text and "?" in said and re.search(r"erinner", said, re.IGNORECASE):
        return "erinnerung_setzen"          # „Wann soll ich dich erinnern?“ — „morgen um 10“
    if short and _CLOCK.search(text) and re.search(r"erinner", f"{said} {before}", re.IGNORECASE):
        return "erinnerung_setzen"
    if _YES.match(text) and "?" in said:
        offers = {n for n, rx in TRIGGERS.items() if rx.search(re.findall(r"[^.!?]*\?", said)[-1])} - READ_ONLY - {"faden_merken", "faden_aendern"}
        if len(offers) == 1:
            return next(iter(offers))
    # Auftrag ans Haus, den kein Skill verstanden hat: gleich übersetzen lassen. Freiwillig schlug Groq
    # lieber die Lichter nach oder bot es nur an, und auf „ja bitte“ geschah nichts.
    from app.brain import command_tool
    if not {n for n, rx in TRIGGERS.items() if rx.search(text)} - READ_ONLY and command_tool.relevant(text):
        return command_tool.NAME
    return None


def select(tools: list[dict[str, Any]], message: str, history: list[dict[str, Any]] | None = None
           ) -> list[dict[str, Any]]:
    """Schemas: nachschlagen immer, dazu die passenden; unbekannte (neue Module) bleiben dabei."""
    from app.brain import command_tool
    names = wanted(message, history)
    # „Er hat mein Auto kaputt gefahren“: Akkustand und Standort haben da nichts verloren
    if asks(message) or names & READ_ONLY or _YES.match(message or "") or command_tool.relevant(message):
        names.add(LOOKUP)
    if not command_tool.relevant(message):
        tools = [t for t in tools if (t.get("function") or {}).get("name") != command_tool.NAME]
    return [t for t in tools if (n := (t.get("function") or {}).get("name")) in names or n not in TRIGGERS and n != LOOKUP]
