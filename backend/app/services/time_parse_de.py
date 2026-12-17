"""Deutsche Dauer- und Zeitangaben aus Sprachbefehlen (Whisper-Transkripte).

Ein gemeinsamer Parser für alle lokalen Sprach-Skills (Timer, Erinnerungen,
zeitgesteuertes Licht, Kalender), damit nicht jeder Skill eigene, auseinander-
laufende Regexe pflegt.

Öffentliche API
---------------
- ``number_from_word(word)``      Zahlwort/Ziffern → Zahl (0–99, „hundert“,
                                  halbe, viertel, dreiviertel, anderthalb, Xeinhalb)
- ``parse_duration_seconds(text)`` erste Dauer im Text in Sekunden (oder None);
                                  zusammengesetzte Angaben werden addiert
                                  („1 Stunde 20“, „eine Stunde und 20 Minuten“)
- ``format_duration_de(seconds)`` sprechbare Dauer („1 Stunde und 30 Minuten“)
- ``parse_when(text, now=None)``  Tag + Tageszeit + Uhrzeit → ``When``
- ``describe_when(at, now=None)`` „um 07:30 Uhr“, „morgen um …“, „am Freitag um …“
- ``now_local()``                 jetzt, lokale Zeitzone (zentrale Uhr der Sprach-Skills)
- ``strip_time_expressions(text)`` entfernt erkannte Zeit-/Dauer-/Tagesangaben
                                  (für Erinnerungstexte, Lichtbefehle)

Regeln für Uhrzeiten (``parse_when``)
-------------------------------------
- Eindeutig (24h) ist eine Stunde 0 oder 13–24, eine Ziffernangabe mit führender
  Null („07:30“) und „Mitternacht“. Stunden 1–12 sind mehrdeutig (Zifferblatt).
- Eine Tageszeit legt mehrdeutige Stunden fest: früh/morgens/vormittags → so wie
  gesagt; mittags → 11/12 so, 1–10 +12; nachmittags/abends → +12; nachts →
  1–5 so, 12 → 0, sonst +12. „12 Uhr abends“ ist unklar.
- Ohne Tag und ohne Tageszeit: nächstes Vorkommen in der Zukunft, also innerhalb
  der nächsten 12 Stunden („um 7“ um 18:00 → heute 19:00, um 22:00 → morgen 07:00).
  „12“ bedeutet ohne Tageszeit immer 12:00 Uhr mittags.
- Eindeutige Uhrzeit ohne Tag, die heute schon vorbei ist → morgen.
- „heute“ + Uhrzeit, die heute nicht mehr kommt → unklar (``unsupported``).
- An einem anderen Tag (morgen, übermorgen, Wochentag, „in 3 Tagen“) ohne
  Tageszeit: 1–5 → nachmittags (+12), 6–12 → wie gesagt („morgen um 3“ → 15:00,
  „morgen um halb acht“ → 07:30).
- Wochentage: „am Freitag“/„Freitag“ = nächster Freitag, heute nur wenn die Uhrzeit
  heute noch kommt (sonst in 7 Tagen); „nächsten/kommenden Freitag“ = nächster
  Freitag nach heute (1–7 Tage); „übernächsten Freitag“ = 7 Tage später.
- Vage oder nicht auflösbare Angaben setzen ``unsupported`` (Aufrufer übergibt
  dann an das Sprachmodell): „kurz nach/vor“, „gegen Abend“, Wochenende, nächste
  Woche, Kalenderdaten („am 24.12.“, Monatsnamen), Wiederholungen („jeden Tag“,
  „täglich“, „montags“), ungültige Uhrzeiten („25:10“), mehrere verschiedene
  Uhrzeiten oder Tage im selben Satz.
- Zeitzone: ``situation_service.local_tz()`` (TZ, Standard Europe/Berlin) — wie
  die Werkzeuge in ``brain/tools.py``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

# ───────────────────────────────────────────────────────────── Zahlwörter

_UNIT_WORDS = {
    "null": 0, "ein": 1, "eine": 1, "einer": 1, "einem": 1, "einen": 1, "eins": 1,
    "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "neun": 9,
}
_TEEN_WORDS = {
    "zehn": 10, "elf": 11, "zwölf": 12, "dreizehn": 13, "vierzehn": 14, "fünfzehn": 15,
    "sechzehn": 16, "siebzehn": 17, "achtzehn": 18, "neunzehn": 19,
}
_TENS_WORDS = {
    "zwanzig": 20, "dreißig": 30, "dreissig": 30, "vierzig": 40, "fünfzig": 50,
    "sechzig": 60, "siebzig": 70, "achtzig": 80, "neunzig": 90,
}
_COMPOUND_RE = re.compile(r"(ein|zwei|drei|vier|fünf|sechs|sieben|acht|neun)und([a-zß]+)")


def number_from_word(word: str) -> float | None:
    """Zahlwort oder Ziffern → Zahl. None wenn es keine Zahl ist.

    Unterstützt 0–99 („fünfundzwanzig“), „hundert“, Dezimalzahlen („1,5“),
    „halbe“, „viertel“, „dreiviertel“, „anderthalb“, „eineinhalb“, „zweieinhalb“.
    """
    w = re.sub(r"\s+", " ", (word or "").strip().lower())
    if not w:
        return None
    if re.fullmatch(r"\d+(?:[.,]\d+)?", w):
        return float(w.replace(",", "."))
    w = re.sub(r"^eine[rnm]?\s+(?=halb|viertel|dreiviertel)", "", w)
    if re.fullmatch(r"halbe[nr]?", w):
        return 0.5
    if re.fullmatch(r"dreiviertel", w):
        return 0.75
    if re.fullmatch(r"viertel", w):
        return 0.25
    if w == "anderthalb":
        return 1.5
    m = re.fullmatch(r"([a-zäöüß]+?)einhalb", w)
    if m and m.group(1) in _UNIT_WORDS:
        return _UNIT_WORDS[m.group(1)] + 0.5
    if w in ("hundert", "einhundert"):
        return 100.0
    if w in _UNIT_WORDS:
        return float(_UNIT_WORDS[w])
    if w in _TEEN_WORDS:
        return float(_TEEN_WORDS[w])
    if w in _TENS_WORDS:
        return float(_TENS_WORDS[w])
    m = _COMPOUND_RE.fullmatch(w)
    if m and m.group(2) in _TENS_WORDS:
        return float(_UNIT_WORDS[m.group(1)] + _TENS_WORDS[m.group(2)])
    return None


def _int_from_word(word: str | None) -> int | None:
    n = number_from_word(word or "")
    if n is None or n != int(n):
        return None
    return int(n)


# ───────────────────────────────────────────────────────────── Dauern

_NUM = r"\d+(?:[.,]\d+)?|(?:eine[rnm]?\s+)?(?:halbe[nr]?|dreiviertel|viertel)|[a-zäöüß]+"
_UNIT = (r"viertelstunden?|dreiviertelstunden?|stunden?|std\.?|h(?:our)?|minuten?|min\.?"
         r"|sekunden?|sek\.?|s(?:ec)?")
_DURATION_RE = re.compile(
    rf"(?:\b(\d+(?:[.,]\d+)?)\s*|\b((?:eine[rnm]?\s+)?(?:halbe[nr]?|dreiviertel|viertel)|[a-zäöüß]+)\s*)"
    rf"(?<![a-zäöüß])({_UNIT})(?![a-zäöüß])",
    re.IGNORECASE,
)
# „Viertelstunde“, „eine Dreiviertelstunde“ (Zahlwort ist Teil des Einheitenworts)
_QUARTER_HOUR_RE = re.compile(r"\b(?:(?:in\s+)?eine[rnm]?\s+)?(drei)?viertelstunde\b", re.IGNORECASE)
_CHAIN_RE = re.compile(
    rf"\s*,?\s*(?:und\s+)?({_NUM})(?:\s*({_UNIT})(?![a-zäöüß]))?",
    re.IGNORECASE,
)
_NOT_AFTER_BARE = re.compile(r"\s*(?:uhr|[.,:]\d|prozent|%|grad|euro)", re.IGNORECASE)


def _unit_seconds(unit: str) -> int:
    u = unit.lower()
    if u.startswith("dreiviertelstunde"):
        return 2700
    if u.startswith("viertelstunde"):
        return 900
    if u.startswith(("st", "h")):   # "stunde"/"std" beginnen auch mit "s"
        return 3600
    if u.startswith("m"):
        return 60
    return 1


def _find_durations(text: str) -> list[tuple[int, int, int]]:
    """Alle Dauern als (start, end, Sekunden). Ketten wie „1 Stunde 20“ bilden einen Eintrag."""
    found: list[tuple[int, int, int]] = []
    for m in _QUARTER_HOUR_RE.finditer(text):
        found.append((m.start(), m.end(), 2700 if m.group(1) else 900))
    pos = 0
    while True:
        m = _DURATION_RE.search(text, pos)
        if not m:
            break
        pos = m.end()
        if any(s <= m.start() < e for s, e, _ in found):
            continue
        unit = m.group(3)
        if unit.lower().startswith(("viertelstunde", "dreiviertelstunde")):
            amount = number_from_word(m.group(1) or m.group(2) or "")
            if amount is None:
                continue
        else:
            amount = number_from_word(m.group(1) or m.group(2) or "")
            if amount is None:
                # "in einer halben Stunde": Regex hat evtl. ein Nicht-Zahlwort davor erwischt
                continue
        unit_s = _unit_seconds(unit)
        total = amount * unit_s
        end = m.end()
        # Kette: kleinere Einheit, explizit oder implizit („1 Stunde 20“ → Minuten)
        while unit_s > 1:
            c = _CHAIN_RE.match(text, end)
            if not c:
                break
            n = number_from_word(c.group(1))
            if n is None or n != int(n):
                break
            if c.group(2):
                next_s = _unit_seconds(c.group(2))
                if next_s >= unit_s:
                    break
            else:
                next_s = 60 if unit_s == 3600 else 1
                if n >= 60 or _NOT_AFTER_BARE.match(text, c.end()):
                    break
            total += n * next_s
            unit_s = next_s
            end = c.end()
        found.append((m.start(), end, int(round(total))))
        pos = end
    found.sort()
    return found


def parse_duration_seconds(text: str) -> int | None:
    """Erste erkennbare Dauer („in einer halben Stunde“, „1 Stunde 20“) in Sekunden."""
    durations = _find_durations(text or "")
    return durations[0][2] if durations else None


def format_duration_de(seconds: int) -> str:
    """Dauer sprechbar mit korrekter Einzahl: "1 Minute", "1 Stunde und 30 Minuten"."""
    seconds = int(round(seconds))
    if seconds <= 0:
        return "0 Sekunden"
    h = seconds // 3600
    m = (seconds % 3600) // 60
    s = seconds % 60
    parts = []
    if h:
        parts.append(f"{h} Stunde{'n' if h != 1 else ''}")
    if m:
        parts.append(f"{m} Minute{'n' if m != 1 else ''}")
    if s and not h:
        parts.append(f"{s} Sekunde{'n' if s != 1 else ''}")
    return " und ".join(parts) if len(parts) <= 2 else ", ".join(parts[:-1]) + " und " + parts[-1]


# ───────────────────────────────────────────────────────────── Uhrzeiten

_HOUR_WORDS = sorted(
    ["null", "ein", "eins", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun",
     "zehn", "elf", "zwölf", "dreizehn", "vierzehn", "fünfzehn", "sechzehn", "siebzehn",
     "achtzehn", "neunzehn", "zwanzig", "einundzwanzig", "zweiundzwanzig", "dreiundzwanzig",
     "vierundzwanzig"],
    key=len, reverse=True,
)
_H = r"(\d{1,2}|" + "|".join(_HOUR_WORDS) + r")"
# Stunde nach „um“ ohne „Uhr“: kein „ein“ („um ein Brot …“)
_H_BARE = r"(\d{1,2}|" + "|".join(w for w in _HOUR_WORDS if w != "ein") + r")"
_MINW = r"(\d{1,2}|[a-zäöüß]+)"
_NO_UNIT_AFTER = (r"(?!\s*(?:[.,:]\d|minute|stunde|sekunde|min\b|std\b|h\b|tage?n?\b|wochen?\b"
                  r"|prozent|%|grad|°|euro|€|cent|stufen?\b|mal\b|jahre?n?\b|kilo|km\b|meter|uhr\b))")

_REL_HALB_RE = re.compile(
    rf"\b(?:{_MINW}\s+(?:minuten\s+)?(vor|nach)\s+)?halb\s+{_H}\b", re.IGNORECASE)
_REL_QUARTER_RE = re.compile(rf"\b(dreiviertel|viertel)\s+(?:(vor|nach)\s+)?{_H}\b", re.IGNORECASE)
_REL_MIN_RE = re.compile(rf"\b{_MINW}\s+(?:minuten\s+)?(vor|nach)\s+{_H}\b(?!\s*[.:]\d)", re.IGNORECASE)
_HHMM_UHR_RE = re.compile(r"\b(\d{1,2})\s*[:.]\s*(\d{2})\s*uhr\b", re.IGNORECASE)
_HHMM_COLON_RE = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_UM_HH_DOT_MM_RE = re.compile(r"\b(?:um|gegen|ab)\s+(\d{1,2})\.(\d{2})\b(?!\.?\d)", re.IGNORECASE)
_H_UHR_RE = re.compile(rf"\b{_H}\s*uhr\b", re.IGNORECASE)
_UHR_MIN_RE = re.compile(rf"\s+{_MINW}\b" + _NO_UNIT_AFTER, re.IGNORECASE)
_UM_H_RE = re.compile(rf"\b(?:um|gegen|ab)\s+{_H_BARE}\b" + _NO_UNIT_AFTER, re.IGNORECASE)
_MIDNIGHT_RE = re.compile(r"\b(?:um\s+)?mitternacht\b", re.IGNORECASE)

# ───────────────────────────────────────────────────────────── Tage / Tageszeiten

_WEEKDAYS = ["montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag"]
_WEEKDAY_LABEL = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
_DAYPART_SUFFIX = r"(morgen|vormittag|mittag|nachmittag|abend|nacht)"
_WEEKDAY_RE = re.compile(
    r"\b(?:(übernächste[nmr]?|nächste[nmr]?|kommende[nmr]?|diese[nmr]?)\s+)?"
    r"(montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)" + _DAYPART_SUFFIX + r"?\b",
    re.IGNORECASE,
)
# „morgen“ = übermorgen/morgen (Tag); „am/heute/guten/jeden Morgen“ = Tageszeit
_DAY_WORD_RE = re.compile(r"\b(übermorgen|morgen|heute)\b", re.IGNORECASE)
_IN_DAYS_RE = re.compile(r"\bin\s+(\d{1,2}|[a-zäöüß]+)\s+tag(?:en)?\b", re.IGNORECASE)
_DAYPART_RE = re.compile(
    r"\b(?:(?:am|in\s+der|heute|morgen|übermorgen|zu)\s+)?"
    r"(früh|morgens|vormittags?|mittags?|nachmittags?|abends?|nachts?|nacht)\b",
    re.IGNORECASE,
)
_MORNING_NOUN_RE = re.compile(r"\b(am|heute|guten|diesen|jeden)\s+morgen\b", re.IGNORECASE)
_DAYPART_NORMAL = {
    "früh": "morgens", "morgens": "morgens", "morgen": "morgens",
    "vormittag": "vormittags", "vormittags": "vormittags",
    "mittag": "mittags", "mittags": "mittags",
    "nachmittag": "nachmittags", "nachmittags": "nachmittags",
    "abend": "abends", "abends": "abends",
    "nacht": "nachts", "nachts": "nachts",
}

_UNSUPPORTED_RE = re.compile(
    r"\bkurz\s+(?:vor|nach)\b|\bgegen\s+(?:abend|mittag|morgen|nachmittag)\b"
    r"|\bwochenende\b|\b(?:nächste[nr]?|kommende[nr]?|übernächste[nr]?|diese[nr]?)\s+woche\b"
    r"|\bin\s+(?:einer|\w+)\s+wochen?\b|\bende\s+der\s+woche\b"
    r"|\b(?:jede[nmrs]?|alle)\s+(?:tag|woche|stunde|morgen|abend|montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag|\d+)"
    r"|\b(?:täglich|wöchentlich|stündlich|werktags|immer\s+wenn)\b"
    r"|\b(?:montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)s\b"
    r"|\bam\s+\d{1,2}\.(?!\d{2}\s*uhr)|\b(?:0?[1-9]|[12]\d|3[01])\.\s*(?:0?[1-9]|1[0-2])\.(?:\d{2,4})?(?!\d)"
    r"|\b(?:januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember)\b",
    re.IGNORECASE,
)


@dataclass
class When:
    """Ergebnis von ``parse_when``.

    ``at``           aufgelöster Zeitpunkt (lokale Zeitzone) — nur wenn eine Uhrzeit erkannt wurde
    ``day_offset``   Tage ab heute, wenn ein Tag genannt wurde (heute=0, morgen=1, …)
    ``daypart``      morgens/vormittags/mittags/nachmittags/abends/nachts
    ``unsupported``  etwas Zeitliches ist da, das der Parser nicht sicher auflöst → Sprachmodell
    ``spans``        Fundstellen (start, end) im Text, für ``strip_time_expressions``
    """
    at: datetime | None = None
    day_offset: int | None = None
    daypart: str | None = None
    hour: int | None = None
    minute: int | None = None
    unsupported: bool = False
    reason: str = ""
    spans: list[tuple[int, int]] = field(default_factory=list)

    @property
    def has_time(self) -> bool:
        return self.at is not None

    @property
    def found(self) -> bool:
        return bool(self.spans) or self.unsupported


def now_local(now: datetime | None = None) -> datetime:
    """Jetzt (bzw. ``now``) in der lokalen Zeitzone. Zentrale Uhr der Skills (in Tests ersetzbar)."""
    if now is not None:
        if now.tzinfo is None:
            return now.replace(tzinfo=_local_tz())
        return now.astimezone(_local_tz())
    return datetime.now(_local_tz())


def _local_tz() -> Any:
    from app.services.situation_service import local_tz
    return local_tz()


@dataclass
class _Clock:
    hour: int        # 0–23 (eindeutig) bzw. 1–12 (mehrdeutig)
    minute: int
    ambiguous: bool
    span: tuple[int, int]


def _hour_value(token: str) -> tuple[int, bool] | None:
    """Stunde + ob sie explizit 24h ist."""
    h = _int_from_word(token)
    if h is None or not 0 <= h <= 24:
        return None
    if h == 24:
        return 0, True
    explicit = h == 0 or h >= 13 or (token.isdigit() and len(token) == 2 and token.startswith("0"))
    return h, explicit


def _dial(hour_word: str, delta_minutes: int, span: tuple[int, int]) -> _Clock | None:
    """Relative Angabe zu einer Zifferblatt-Stunde: „halb acht“ = acht − 30 min."""
    hv = _hour_value(hour_word)
    if hv is None:
        return None
    h, explicit = hv
    total = (h * 60 + delta_minutes) % (24 * 60)
    hour, minute = divmod(total, 60)
    if explicit:
        return _Clock(hour, minute, False, span)
    hour12 = hour % 12 or 12
    return _Clock(hour12, minute, True, span)


def _find_clocks(text: str) -> tuple[list[_Clock], bool]:
    """Alle Uhrzeiten im Text. Zweiter Wert: ungültige Uhrzeit gesehen (z.B. 25:10)."""
    clocks: list[_Clock] = []
    invalid = False

    def taken(s: int, e: int) -> bool:
        return any(not (e <= c.span[0] or s >= c.span[1]) for c in clocks)

    for m in _MIDNIGHT_RE.finditer(text):
        clocks.append(_Clock(0, 0, False, m.span()))
    for m in _REL_HALB_RE.finditer(text):
        if taken(*m.span()):
            continue
        offset = -30
        if m.group(1):
            n = _int_from_word(m.group(1))
            if n is None or not 1 <= n <= 29:
                # „… nach halb acht“ ohne Minutenzahl: nur „halb acht“ nehmen
                sub = re.search(rf"halb\s+{_H}\b", m.group(0), re.IGNORECASE)
                c = _dial(sub.group(1), -30, (m.start() + sub.start(), m.end())) if sub else None
                if c:
                    clocks.append(c)
                continue
            offset += n if m.group(2).lower() == "nach" else -n
        c = _dial(m.group(3), offset, m.span())
        if c:
            clocks.append(c)
    for m in _REL_QUARTER_RE.finditer(text):
        if taken(*m.span()):
            continue
        kind, rel = m.group(1).lower(), (m.group(2) or "").lower()
        if kind == "dreiviertel":
            offset = -15 if not rel else (45 if rel == "nach" else -45)
        else:
            offset = {"nach": 15, "vor": -15}.get(rel, -45)   # „viertel acht“ = 7:15
        c = _dial(m.group(3), offset, m.span())
        if c:
            clocks.append(c)
    for m in _REL_MIN_RE.finditer(text):
        if taken(*m.span()):
            continue
        n = _int_from_word(m.group(1))
        if n is None or not 1 <= n <= 29:
            continue
        c = _dial(m.group(3), n if m.group(2).lower() == "nach" else -n, m.span())
        if c:
            clocks.append(c)
    for rx in (_HHMM_UHR_RE, _HHMM_COLON_RE, _UM_HH_DOT_MM_RE):
        for m in rx.finditer(text):
            if taken(*m.span()):
                continue
            hv = _hour_value(m.group(1))
            minute = int(m.group(2))
            if hv is None or minute > 59:
                invalid = True
                clocks.append(_Clock(0, 0, False, m.span()))   # Platzhalter, damit nichts doppelt greift
                clocks[-1].hour = -1
                continue
            h, explicit = hv
            clocks.append(_Clock(h, minute, not explicit, m.span()))
    for m in _H_UHR_RE.finditer(text):
        if taken(*m.span()):
            continue
        hv = _hour_value(m.group(1))
        if hv is None:
            invalid = True
            continue
        h, explicit = hv
        minute, end = 0, m.end()
        mm = _UHR_MIN_RE.match(text, m.end())
        if mm:
            tok = mm.group(1)
            n = _int_from_word(tok)
            # Minuten als Wort nur ab 10 („acht Uhr dreißig“), damit „um 8 Uhr ein Brot“
            # nicht 8:01 wird; Ziffern zweistellig („15 Uhr 30“, „15 Uhr 05“)
            ok = n is not None and n <= 59 and (len(tok) == 2 if tok.isdigit() else n >= 10)
            if ok:
                minute, end = n, mm.end()
        clocks.append(_Clock(h, minute, not explicit, (m.start(), end)))
    for m in _UM_H_RE.finditer(text):
        if taken(*m.span()):
            continue
        hv = _hour_value(m.group(1))
        if hv is None:
            continue   # „um 50 Euro“ o.ä. ist keine Uhrzeit
        h, explicit = hv
        clocks.append(_Clock(h, 0, not explicit, m.span()))
    clocks = [c for c in clocks if c.hour >= 0]
    clocks.sort(key=lambda c: c.span[0])
    return clocks, invalid


def _find_days(text: str, today_wd: int) -> tuple[list[tuple[int, int, int, bool, str | None]], bool]:
    """(start, end, offset, weekday_plain, daypart) je Tagesangabe; zweiter Wert: unklar."""
    days: list[tuple[int, int, int, bool, str | None]] = []
    bad = False
    for m in _WEEKDAY_RE.finditer(text):
        wd = _WEEKDAYS.index(m.group(2).lower())
        diff = (wd - today_wd) % 7
        prefix = (m.group(1) or "").lower()
        plain = False
        if prefix.startswith("übernächst"):
            offset = (diff or 7) + 7
        elif prefix.startswith(("nächst", "kommend")):
            offset = diff or 7
        else:
            offset, plain = diff, True
        part = _DAYPART_NORMAL.get((m.group(3) or "").lower())
        days.append((m.start(), m.end(), offset, plain, part))
    noun_morning = {m.end() - len("morgen") for m in _MORNING_NOUN_RE.finditer(text)}
    for m in _DAY_WORD_RE.finditer(text):
        if m.start() in noun_morning:
            continue
        if any(s <= m.start() < e for s, e, *_ in days):
            continue
        offset = {"heute": 0, "morgen": 1, "übermorgen": 2}[m.group(1).lower()]
        days.append((m.start(), m.end(), offset, False, None))
    for m in _IN_DAYS_RE.finditer(text):
        n = _int_from_word(m.group(1))
        if n is None:
            continue
        if not 1 <= n <= 60:
            bad = True
            continue
        days.append((m.start(), m.end(), n, False, None))
    days.sort()
    return days, bad


def _find_dayparts(text: str, day_spans: list[tuple[int, int]]) -> list[tuple[int, int, str]]:
    parts: list[tuple[int, int, str]] = []
    for m in _MORNING_NOUN_RE.finditer(text):
        if m.group(1).lower() in ("guten",):
            continue
        parts.append((m.start(), m.end(), "morgens"))
    for m in _DAYPART_RE.finditer(text):
        word = m.group(1).lower()
        if any(s <= m.start(1) < e for s, e, _ in parts):
            continue
        if any(s <= m.start(1) < e for s, e in day_spans):
            continue
        if word == "früh" and re.search(r"\bzu\s+$", text[:m.start(1)], re.IGNORECASE):
            continue   # „zu früh“
        # Präfix „heute/morgen“ gehört zum Tag, nicht zur Tageszeit
        start = m.start(1) if re.match(r"(?:heute|morgen|übermorgen)\b", m.group(0), re.IGNORECASE) else m.start()
        parts.append((start, m.end(), _DAYPART_NORMAL[word]))
    parts.sort()
    return parts


def _apply_daypart(hour: int, daypart: str) -> int | None:
    """Mehrdeutige Stunde 1–12 + Tageszeit → 0–23 (None = unklar)."""
    if daypart in ("morgens", "vormittags"):
        return hour if hour != 12 else 12
    if daypart == "mittags":
        return hour if hour >= 11 else hour + 12
    if daypart == "nachmittags":
        return 12 if hour == 12 else hour + 12
    if daypart == "abends":
        return None if hour == 12 else hour + 12
    if daypart == "nachts":
        if hour == 12:
            return 0
        return hour if hour <= 5 else hour + 12
    return hour


def parse_when(text: str, now: datetime | None = None) -> When:
    """Tag, Tageszeit und Uhrzeit aus einem deutschen Satz (Regeln: Moduldocstring)."""
    text = text or ""
    now_l = now_local(now)
    res = When()

    if _UNSUPPORTED_RE.search(text):
        res.unsupported, res.reason = True, "vage/Datum/Wiederholung"

    clocks, invalid = _find_clocks(text)
    days, bad_days = _find_days(text, now_l.weekday())
    dayparts = _find_dayparts(text, [(s, e) for s, e, *_ in days])

    res.spans = sorted([c.span for c in clocks] + [(s, e) for s, e, *_ in days] + [(s, e) for s, e, _ in dayparts])
    if invalid or bad_days:
        res.unsupported, res.reason = True, "ungültige Zeitangabe"
    distinct_clocks = {(c.hour, c.minute, c.ambiguous) for c in clocks}
    if len(distinct_clocks) > 1:
        res.unsupported, res.reason = True, "mehrere Uhrzeiten"
    if len({(d[2], d[3]) for d in days}) > 1:
        res.unsupported, res.reason = True, "mehrere Tage"
    part_values = {p for *_, p in dayparts} | {d[4] for d in days if d[4]}
    if len(part_values) > 1:
        res.unsupported, res.reason = True, "mehrere Tageszeiten"
    if res.unsupported:
        return res

    day = days[0] if days else None
    res.day_offset = day[2] if day else None
    res.daypart = next(iter(part_values), None)
    if not clocks:
        return res

    clock = clocks[0]
    hour, minute = clock.hour, clock.minute
    if clock.ambiguous and res.daypart:
        mapped = _apply_daypart(hour, res.daypart)
        if mapped is None:
            res.unsupported, res.reason = True, "unklare Tageszeit"
            return res
        hour, ambiguous = mapped, False
    else:
        ambiguous = clock.ambiguous

    today = now_l.replace(second=0, microsecond=0)

    def at(day_offset: int, h: int) -> datetime:
        d = (today + timedelta(days=day_offset)).date()
        return datetime(d.year, d.month, d.day, h, minute, tzinfo=today.tzinfo)

    def candidates(h: int) -> list[int]:
        if not ambiguous:
            return [h]
        return [12] if h == 12 else [h, h + 12]

    target: datetime | None = None
    if day is None or day[2] == 0:
        # ohne Tag, „heute“ oder heutiger Wochentag: nächstes Vorkommen
        options = sorted(at(off, h) for off in (0, 1) for h in candidates(hour))
        target = next((o for o in options if o > now_l), None)
        if day is not None and (target is None or target.date() != now_l.date()):
            if day[3]:   # „am Donnerstag“ an einem Donnerstag, schon vorbei → nächste Woche
                h = hour if not ambiguous else (hour + 12 if 1 <= hour <= 5 else hour)
                target = at(7, h)
            else:
                res.unsupported, res.reason = True, "Uhrzeit heute schon vorbei"
                return res
    else:
        h = hour if not ambiguous else (hour + 12 if 1 <= hour <= 5 else hour)
        target = at(day[2], h)

    res.at, res.hour, res.minute = target, target.hour, target.minute
    res.day_offset = (target.date() - now_l.date()).days
    return res


def describe_when(at: datetime, now: datetime | None = None) -> str:
    """„um 07:30 Uhr“ (heute), „morgen um …“, „übermorgen um …“, „am Freitag um …“, „am 24.12. um …“."""
    now_l = now_local(now)
    local = at.astimezone(now_l.tzinfo)
    delta = (local.date() - now_l.date()).days
    clock = f"um {local:%H:%M} Uhr"
    if delta == 0:
        return clock
    if delta == 1:
        return f"morgen {clock}"
    if delta == 2:
        return f"übermorgen {clock}"
    if 0 < delta < 7:
        return f"am {_WEEKDAY_LABEL[local.weekday()]} {clock}"
    return f"am {_WEEKDAY_LABEL[local.weekday()]}, {local:%d.%m.} {clock}"


_PREFIX_RE = re.compile(
    r"(?:\b(?:um|gegen|ab|am|im|in|für|nach|von|bis|nächste[nmr]?|kommende[nmr]?|diese[nmr]?"
    r"|übernächste[nmr]?)\s+)+$",
    re.IGNORECASE,
)


def strip_time_expressions(text: str, now: datetime | None = None) -> str:
    """Entfernt erkannte Uhrzeiten, Tage, Tageszeiten und Dauern samt Präposition
    („den Müll morgen um halb acht“ → „den Müll“)."""
    text = text or ""
    when = parse_when(text, now)
    spans = list(when.spans)
    spans += [(s, e) for s, e, _ in _find_durations(text)]
    if not spans:
        return re.sub(r"\s{2,}", " ", text).strip()
    spans.sort()
    merged: list[list[int]] = []
    for s, e in spans:
        if merged and s <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    ranges: list[list[int]] = []
    for s, e in merged:
        p = _PREFIX_RE.search(text[:s])
        start = p.start() if p else s
        u = re.match(r"\s*uhr\b", text[e:], re.IGNORECASE)
        end = e + (u.end() if u else 0)
        if ranges and start <= ranges[-1][1]:
            ranges[-1][1] = max(ranges[-1][1], end)
        else:
            ranges.append([start, end])
    pieces, last = [], 0
    for s, e in ranges:
        pieces.append(text[last:s])
        last = e
    pieces.append(text[last:])
    out = " ".join(pieces)
    out = re.sub(r"\s+([,.!?])", r"\1", out)
    return re.sub(r"\s{2,}", " ", out).strip()
