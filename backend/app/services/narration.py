"""Gemeinsame LLM-Formulierung für Erikas proaktive Ansagen
(Insights, Benachrichtigungsregeln, Termin-Erinnerungen).

Warum es das gibt: Die Ansagen klangen trotz "nicht wiederholen"-Hinweis fast
immer gleich (z.B. jede Spritmeldung "…über dem Wochentief, aber unter der
Höchstmarke", Roboter-Meldungen im Wechsel zweier identischer Sätze). Gründe:
niedrige Temperatur (~0.5), immer gleicher Prompt-Aufbau, nur 3 Negativ-
beispiele und keine Kontrolle des Ergebnisses. Termin-Ansagen kannten zudem
weder Uhrzeit noch Abstand zum Termin und haben daher Unsinn erfunden.

generate() bringt deshalb mit:
- etwas höhere Temperatur (0.7) nur für diese kurzen Ansagen (Chat bleibt unverändert);
  0.8–0.95 war im Test zu viel (Kunstwörter wie 'Geschirrpfer')
- einen zufällig gewählten Blickwinkel/Satzbau pro Ansage
- Zeitkontext (Wochentag, Tageszeit, Uhrzeit), damit Aussagen passen
- bis zu 5 frühere Formulierungen als Negativbeispiele
- eine Ähnlichkeitsprüfung mit einem zweiten Versuch, falls das Ergebnis
  einer früheren Ansage zu sehr gleicht

Die Verlaufsspeicherung bleibt beim Aufrufer (recent()/record() bzw. eigene
Verbindung), weil z.B. NotificationService.check_rules() bereits eine offene
Schreib-Transaktion hält.
"""
from __future__ import annotations

import random
import re
from datetime import datetime
from difflib import SequenceMatcher
from typing import Any

HISTORY_PREFIX = "insight_recent_messages:"   # bestehender Schlüssel — Verlauf bleibt erhalten
HISTORY_KEEP = 8
AVOID_COUNT = 5
SIMILARITY_LIMIT = 0.72

# Blickwinkel/Satzbau — eines davon wird pro Ansage zufällig vorgegeben.
ANGLES = [
    "Beginne direkt mit der wichtigsten Information, ganz knapp.",
    "Formuliere es als beiläufige Bemerkung, wie nebenbei gesagt.",
    "Beginne mit einer kurzen, passenden Einleitung (z.B. 'Kurzer Hinweis:', 'Übrigens', 'Gut zu wissen:') — aber nicht immer dieselbe.",
    "Formuliere es als freundliche Frage oder Anregung an die Familie.",
    "Halte es trocken und nüchtern, mit höchstens einem Hauch Ironie.",
    "Beziehe dich, wenn es natürlich passt, auf die Tageszeit oder den Wochentag.",
    "Stelle die Folge für die Familie in den Vordergrund (was heißt das jetzt für uns?).",
    "Nutze einen ungewöhnlichen, aber passenden Satzanfang — nicht mit dem Gerätenamen oder 'Mit …' beginnen.",
    "Formuliere es als kurzen, praktischen Tipp.",
    "Sag es locker und umgangssprachlich, wie ein Mitbewohner.",
]

# Für Gerätemeldungen (Roboter fertig, Fehler …) nur neutrale Blickwinkel:
# "als Frage/Anregung", "als Tipp", "Folge für die Familie" und "Bezug zum
# Wochentag" erzeugten erfundene Inhalte ("Hat jemand einen Platz an der
# Ladestation frei?", "Weg freihalten", "vor dem Wochenende" an einem Montag).
STATUS_ANGLES = [
    ANGLES[0],
    ANGLES[1],
    "Beginne mit einer kurzen Einleitung wie 'Kurzer Hinweis:', 'Übrigens' oder 'Gut zu wissen:' — aber nicht immer dieselbe.",
    ANGLES[4],
    ANGLES[9],
]

_WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]


def _daypart(hour: int) -> str:
    if hour < 5:
        return "Nacht"
    if hour < 10:
        return "Morgen"
    if hour < 12:
        return "Vormittag"
    if hour < 14:
        return "Mittag"
    if hour < 18:
        return "Nachmittag"
    if hour < 22:
        return "Abend"
    return "später Abend"


def time_context(now: datetime | None = None) -> str:
    now = now or datetime.now().astimezone()
    # Wochentag und Tageszeit getrennt nennen — "Freitag (Morgen)" hat das
    # Modell sonst gern zu Kunstwörtern wie "Freitagnormorgen" verschmolzen.
    return (f"Zeitpunkt: {_WEEKDAYS[now.weekday()]}, {now.strftime('%d.%m.')}, "
            f"{now.strftime('%H:%M')} Uhr — Tageszeit: {_daypart(now.hour)}. "
            "(Nur zur Einordnung: Datum, Wochentag und Uhrzeit nicht in die Ansage schreiben.)")


def _norm(text: str) -> str:
    return re.sub(r"[^a-zäöüß ]", "", re.sub(r"\d+([.,]\d+)?", "#", (text or "").lower())).strip()


def too_similar(text: str, previous: list[str]) -> bool:
    """Gleicht die Formulierung (Zahlen ignoriert) einer früheren zu sehr?"""
    a = _norm(text)
    if not a:
        return False
    head = a.split()[:3]
    for p in previous:
        b = _norm(p)
        if not b:
            continue
        if len(head) == 3 and b.split()[:3] == head:
            return True
        # Wortähnlichkeit nur bei richtigen Sätzen — bei Kurztexten ist die Quote wenig aussagekräftig
        if len(a.split()) >= 6 and SequenceMatcher(None, a, b).ratio() >= SIMILARITY_LIMIT:
            return True
    return False


def recent(key: str, conn: Any = None, limit: int = AVOID_COUNT) -> list[str]:
    from app.database.db import get_connection, read_state
    if conn is None:
        with get_connection() as c:
            history = read_state(c, HISTORY_PREFIX + key, [])
    else:
        history = read_state(conn, HISTORY_PREFIX + key, [])
    return list(history)[-limit:] if isinstance(history, list) else []


def record(key: str, message: str, conn: Any = None, keep: int = HISTORY_KEEP) -> None:
    if not message:
        return
    from app.database.db import get_connection, read_state, write_state

    def _do(c: Any) -> None:
        history = read_state(c, HISTORY_PREFIX + key, [])
        history = list(history) if isinstance(history, list) else []
        history.append(message)
        write_state(c, HISTORY_PREFIX + key, history[-keep:])

    if conn is None:
        with get_connection() as c:
            _do(c)
    else:
        _do(conn)


def _clean(text: str) -> str:
    text = (text or "").strip().strip('"„“”\'').strip()
    return re.sub(r"\s+", " ", text)


_UNITS = {"zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "neun": 9}
_TEENS = {"zehn": 10, "elf": 11, "zwölf": 12, "dreizehn": 13, "vierzehn": 14, "fünfzehn": 15, "sechzehn": 16,
          "siebzehn": 17, "achtzehn": 18, "neunzehn": 19}
_TENS = {"zwanzig": 20, "dreißig": 30, "vierzig": 40, "fünfzig": 50, "sechzig": 60, "siebzig": 70,
         "achtzig": 80, "neunzig": 90}
_NUM_WORD = re.compile(
    r"\b(?:(?P<u>ein|" + "|".join(_UNITS) + r")und(?P<t1>" + "|".join(_TENS) + r")|(?P<t2>" + "|".join(_TENS)
    + r")|(?P<teen>" + "|".join(_TEENS) + r")|(?P<unit>" + "|".join(_UNITS) + r"))\b", re.IGNORECASE)


def _numbers(text: str) -> list[int]:
    """Ziffern und ausgeschriebene Zahlen bis 99 („zweiundachtzig“ → 82). „ein/eine“ zählt
    nicht (Artikel)."""
    found = [int(n) for n in re.findall(r"\d+", text or "")]
    for m in _NUM_WORD.finditer(text or ""):
        if m.group("t1"):
            unit = 1 if m.group("u").lower() == "ein" else _UNITS[m.group("u").lower()]
            found.append(unit + _TENS[m.group("t1").lower()])
        elif m.group("t2"):
            found.append(_TENS[m.group("t2").lower()])
        elif m.group("teen"):
            found.append(_TEENS[m.group("teen").lower()])
        else:
            found.append(_UNITS[m.group("unit").lower()])
    return found


def invented_numbers(text: str, source: str) -> bool:
    """True, wenn die Ansage eine Zahl enthält, die in den Angaben nicht steht —
    auch ausgeschrieben („in zweiundachtzig Minuten“ bei 29 Minuten)."""
    allowed = set(_numbers(source))          # „07:00“ erlaubt „7“ und „sieben“
    return any(n not in allowed for n in _numbers(text))


_DAY_WORDS = {
    "morgens": range(4, 11), "vormittags": range(8, 13), "mittags": range(11, 15), "nachmittags": range(12, 18),
    "abends": range(17, 24), "nachts": (22, 23, 0, 1, 2, 3, 4, 5),
}
_DAY_WORD = re.compile(r"\b(" + "|".join(_DAY_WORDS) + r")\b", re.IGNORECASE)


def recites_date(text: str, prompt: str) -> bool:
    """„… am Dienstag, den 22.12., um 02:50 Uhr“: Das Datum von heute hat in einer Ansage nichts verloren."""
    return any(d not in (prompt or "") for d in re.findall(r"\b\d{1,2}\.\s?(?:\d{1,2}\.|[A-ZJ][a-zä]+)", text or ""))


def wrong_daytime(text: str, facts: str, now: datetime | None = None) -> bool:
    """„nachmittags um 23:59 Uhr“: Tageszeit passt weder zur genannten Uhrzeit noch zu jetzt."""
    hour = (now or datetime.now().astimezone()).hour
    for m in _DAY_WORD.finditer(text or ""):
        word = m.group(1).lower()
        if word in (facts or "").lower():
            continue
        clock = re.search(r"\b(\d{1,2}):\d{2}\b", text)
        if (int(clock.group(1)) if clock else hour) not in _DAY_WORDS[word]:
            return True
    return False


def generate(
    system: str,
    prompt: str,
    avoid: list[str] | None = None,
    temperature: float = 0.7,
    max_tokens: int = 80,
    timeout_seconds: int = 8,
    with_time: bool = True,
    angle: str | None = None,
) -> str | None:
    """Formuliert eine Ansage. None bei Fehler/leerer Antwort — der Aufrufer
    fällt dann auf seinen festen Text zurück."""
    from app.brain import no_llm
    if no_llm.active():
        return None                     # kein Sprachmodell eingerichtet: fester Text, ohne Fehler im Protokoll
    from app.brain.llm_client import LLMRouter

    avoid = [a for a in (avoid or []) if a][-AVOID_COUNT:]
    angle = angle or random.choice(ANGLES)
    parts = []
    if with_time:
        parts.append(time_context())
    parts.append(prompt)
    parts.append(f"Stil dieses Mal: {angle}")
    from app.modules.plus import character
    if "DEIN CHARAKTER" not in system and (own := character.prompt_line(prompt)):
        system = f"{system}\n{own}"
    parts.append(
        "Regeln: korrektes, natürliches Deutsch mit echten Wörtern; Zahlen, Uhrzeiten und Minuten "
        "exakt wie angegeben übernehmen; keine Ratschläge, Ursachen oder Handlungen erfinden, die "
        "nicht aus den Angaben folgen."
    )
    facts = "\n\n".join(parts)   # nur die Angaben — Zahlen aus alten Ansagen zählen nicht
    if avoid:
        parts.append(
            "So wurde es zuletzt formuliert — weder diese Sätze noch ihren Aufbau oder Satzanfang "
            "wiederverwenden, sondern hörbar anders klingen:\n" + "\n".join(f"- {a}" for a in avoid)
        )
    user = "\n\n".join(parts)

    def _ask(extra: str = "") -> str:
        result = LLMRouter().generate(
            {
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user + extra},
                ],
                "llm_max_tokens": max_tokens,
                "temperature": temperature,
                "llm_task": "narration",
            },
            timeout_seconds=timeout_seconds,
        )
        if result.get("used_fallback") or result.get("provider") == "mock":
            return ""
        return _clean(result.get("reply") or "")

    try:
        text = _ask()
    except Exception:
        return None
    if text and (invented_numbers(text, facts) or wrong_daytime(text, facts) or recites_date(text, prompt)):
        # Zahl, die in den Angaben nicht vorkommt („eine halbe Stunde“ ist ok, „35 Minuten“
        # bei 1 Std. 42 nicht) — einmal neu, sonst fester Text
        try:
            text = _ask("\n\nÜbernimm Zahlen exakt aus den Angaben, füge keine eigenen hinzu und nenne weder Datum noch Tageszeit.")
        except Exception:
            text = ""
        if text and (invented_numbers(text, facts) or wrong_daytime(text, facts) or recites_date(text, prompt)):
            return None
    if text and avoid and too_similar(text, avoid):
        try:
            retry = _ask(
                f"\n\nDein Entwurf war zu nah an einer früheren Ansage: {text}\n"
                "Schreib es komplett anders — anderer Satzanfang, anderer Satzbau."
            )
        except Exception:
            retry = ""
        text = retry or text   # lieber eine ähnliche Ansage als gar keine
    # Schlusskontrolle für jede Fassung (auch die nach „zu ähnlich“): erfundene Zahlen
    # oder nachgeplapperte Anweisungen → fester Text des Aufrufers
    if text and (invented_numbers(text, facts) or _ECHO.search(text)):
        return None
    return text or None


# Anweisungs-Wörter, die in einer Ansage nichts verloren haben („Nichts hinzuerfinden; der Termin …“)
_ECHO = re.compile(r"hinzu(?:zu)?erfinden|\bmarkdown\b|anführungszeichen|\bangaben\b|\bstil dieses|\bcharakter\b|im vorbeigehen",
                   re.IGNORECASE)
