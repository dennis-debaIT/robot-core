"""Vorrat an Formulierungen für Meldungen, die immer dasselbe sagen („Der Saugroboter ist fertig …“).

Früher formulierte das Sprachmodell jede einzelne Meldung neu und sollte dabei „hörbar anders“ klingen als die
letzten fünf. Bei einem Satz ohne neue Angaben gehen ihm die normalen Wendungen aus, heraus kam „ist mit seinem
Dienst gesellt“ oder „wie im Vorbeigehen erwähnt wurde“. Jetzt schreibt es auf einen Schlag mehrere Fassungen,
liest sie in einer zweiten Anfrage Korrektur, und die nächsten Meldungen kommen ohne Anfrage aus dem Vorrat.
"""
from __future__ import annotations

import hashlib
import random
import re
from typing import Any

PREFIX = "phrase_stock:"
ASK_FOR = 10
MAX_LEN = 150
RETRY_S = 1800.0
_failed: dict[str, float] = {}

_TIME_WORDS = re.compile(
    r"\b(heute|gestern|morgen|morgens|mittags?|nachmittags?|abends?|nachts?|vormittags?|feierabend|wochenende|weihnacht\w*|"
    r"montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)\b", re.IGNORECASE)

_WRITE = (
    "Du bist Erika, die Assistentin einer Familie: freundlich, locker, mit etwas trockenem Humor. "
    "Du schreibst kurze Meldungen fürs Handy. Jede Meldung ist ein einziger Satz, den man sofort versteht, in "
    "einwandfreiem Alltagsdeutsch mit üblichen Redewendungen. Lieber schlicht als gekünstelt."
)
_CHECK = (
    "Du bist eine strenge deutsche Lektorin. Du prüfst einzelne Sätze auf Grammatik, falsche Wörter, schiefe "
    "Redewendungen, Widersprüche und hinzuerfundene Angaben."
)


def _sig(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def _lines(reply: str) -> list[str]:
    out = []
    for raw in (reply or "").splitlines():
        m = re.match(r"^\s*(?:\d{1,2}[.):]|[-•*])\s*(.+)$", raw)
        if m:
            out.append(re.sub(r"\s+", " ", m.group(1).replace("**", "")).strip().strip('"„“”').strip())
    return out


def usable(text: str, meaning: str, name: str) -> bool:
    """Prüfungen, für die es kein Sprachmodell braucht."""
    from app.services import narration
    if not 12 <= len(text) <= MAX_LEN or text[-1] not in ".!" or re.search(r"[.!?]\s+\S", text) or "?" in text:
        return False
    if name and name.lower() in meaning.lower() and name not in text:
        return False
    if narration.invented_numbers(text, meaning) or narration._ECHO.search(text):
        return False
    known = {w.lower() for w in _TIME_WORDS.findall(meaning)}
    return all(w.lower() in known for w in _TIME_WORDS.findall(text))


def _ask(system: str, user: str, max_tokens: int, temperature: float) -> str:
    from app.brain.llm_client import LLMRouter
    res = LLMRouter().generate({"messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                                "llm_max_tokens": max_tokens, "temperature": temperature, "llm_task": "narration"},
                               timeout_seconds=20)
    if res.get("used_fallback") or res.get("provider") == "mock":
        return ""
    return str(res.get("reply") or "")


def write(meaning: str, name: str = "", kind: str = "", rules: str = "", extra: str = "") -> list[str]:
    """Neue Fassungen schreiben und gegenlesen lassen. Leer, wenn nichts Brauchbares dabei ist."""
    from app.services import narration
    device = f"Gerät: {name}{f' ({kind})' if kind else ''}\n" if name else ""
    reply = _ask(f"{_WRITE}\n{extra}".strip(), (
        f"{device}Aussage: {meaning}\n\n"
        f"Schreibe {ASK_FOR} verschiedene Fassungen dieser Aussage, nummeriert, eine je Zeile. Manche schlicht, manche mit "
        f"einem Augenzwinkern. {rules}"
        + (f"Der Name „{name}“ kommt in jeder Fassung genau so vor. " if name else "")
        + "Jede Fassung enthält alles, was in der Aussage steht, und nichts darüber hinaus: keine Uhrzeit, kein Wochentag, keine Fragen, "
          "keine Ratschläge, keine erfundenen Ereignisse."), 700, 0.7)
    found: list[str] = []
    for line in _lines(reply):
        if usable(line, meaning, name) and not any(narration._norm(line) == narration._norm(o) for o in found):
            found.append(line)
    if not found:
        return []
    # Zweimal, in anderer Reihenfolge: ein Durchgang ließ noch „Sicherheitsgründe halber“ durch
    return _proofread(_proofread(found, meaning)[::-1], meaning)


def _proofread(found: list[str], meaning: str) -> list[str]:
    if not found:
        return []
    verdict = _ask(_CHECK, (
        f"Alle Sätze sollen dasselbe sagen wie: {meaning}\n\n"
        + "\n".join(f"{i}. {t}" for i, t in enumerate(found, 1))
        + "\n\nWelche Sätze sind einwandfreies, natürliches Deutsch und sagen dasselbe (ein kleiner Scherz ist erlaubt)? "
          "Im Zweifel weglassen. Antworte nur mit den Nummern, durch Komma getrennt, oder mit 0."), 60, 0.0)
    good = {int(n) for n in re.findall(r"\d+", verdict)}
    return [t for i, t in enumerate(found, 1) if i in good]


# Die häufigste Meldung überhaupt, von Hand geschrieben: gilt auch ohne Sprachmodell
_DONE_AND_BACK = [
    "{name} ist fertig und rollt zurück zur Ladestation.",
    "Fertig! {name} macht sich auf den Heimweg zur Ladestation.",
    "{name} hat alles geschafft und fährt jetzt zurück an die Ladestation.",
    "Der Boden ist gemacht, {name} fährt zurück zur Ladestation.",
    "{name} meldet sich ab und steuert die Ladestation an.",
    "Runde beendet: {name} ist auf dem Rückweg zur Ladestation.",
    "{name} hat genug Krümel gesehen und fährt zurück zur Ladestation.",
    "Das wäre erledigt. {name} rollt zur Ladestation zurück.",
    "{name} ist durch und holt sich an der Ladestation neuen Strom.",
    "Alles erledigt, {name} hat sich die Ladestation jetzt verdient.",
]


def by_hand(meaning: str, name: str, kind: str) -> list[str]:
    """Fertige Fassungen, wenn die Regel genau „Saugroboter fertig, fährt zur Station“ sagt."""
    m = meaning.lower()
    if kind != "Saugroboter" or not name or "?" in m or len(m) > len(name) + 60:
        return []
    if not re.search(r"\bfertig\b", m) or not re.search(r"(?:lade|basis)?station\b|\bbasis\b", m):
        return []
    return [t.format(name=name) for t in _DONE_AND_BACK]


def take(key: str, meaning: str, name: str = "", kind: str = "", rules: str = "") -> str | None:
    """Nächste Fassung aus dem Vorrat; None → der Aufrufer nimmt seinen festen Text."""
    import time
    from app.brain import no_llm
    from app.database.db import get_connection, read_state, write_state
    from app.modules.plus import character
    meaning = " ".join((meaning or "").split())
    if not meaning:
        return None
    ready = by_hand(meaning, name, kind)
    model = not no_llm.active()
    if not model and not ready:
        return None
    extra = (character.prompt_line(meaning) or "") if model else ""
    sig = _sig(meaning, name, kind, extra)
    with get_connection() as conn:
        saved: Any = read_state(conn, PREFIX + key, {}) or {}
    stock = list(saved.get("left") or []) if saved.get("sig") == sig else []
    if not stock:
        if model and time.monotonic() >= _failed.get(key, 0.0):
            try:
                stock = write(meaning, name, kind, rules, extra)
            except Exception:  # noqa: BLE001 — Modell nicht erreichbar
                stock = []
            if not stock:
                _failed[key] = time.monotonic() + RETRY_S
        stock = list(dict.fromkeys(stock + ready))
        if not stock:
            return None
        random.shuffle(stock)
        if len(stock) > 1 and stock[-1] == saved.get("last"):
            stock.insert(0, stock.pop())
    text = stock.pop()
    with get_connection() as conn:
        write_state(conn, PREFIX + key, {"sig": sig, "left": stock, "last": text})
    return text
