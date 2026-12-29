"""Datum, Uhrzeit und Ordnungszahlen so, wie man sie sagt.

„24.12.“ wurde „vierundzwanzigster zwölf“ gelesen, „am 18. November“ „am achtzehnter November“ und „in der 2. Bundesliga“ „in der zweite Bundesliga“.
„Seit 12:45 Uhr“ las die Online-Stimme als „seit zwölf Stunden und fünfundvierzig Minuten Uhr“ (29.12.2026)."""
from __future__ import annotations

import re

_I = re.IGNORECASE
_STEMS = ("", "erst", "zweit", "dritt", "viert", "fünft", "sechst", "siebt", "acht", "neunt", "zehnt", "elft", "zwölft", "dreizehnt", "vierzehnt", "fünfzehnt",
          "sechzehnt", "siebzehnt", "achtzehnt", "neunzehnt", "zwanzigst", "einundzwanzigst", "zweiundzwanzigst", "dreiundzwanzigst", "vierundzwanzigst",
          "fünfundzwanzigst", "sechsundzwanzigst", "siebenundzwanzigst", "achtundzwanzigst", "neunundzwanzigst", "dreißigst", "einunddreißigst")
MONTHS = r"(?:Januar|Februar|März|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember)"
_DAY = r"(?:(?:Montag|Dienstag|Mittwoch|Donnerstag|Freitag|Samstag|Sonntag|Sonnabend)\w*|(?:Mo|Di|Mi|Do|Fr|Sa|So)\.?)"
# davor kann schon ein Datum der gleichen Aufzählung stehen: „am 24. und 25. Dezember“, „vom 1. bis 3. Mai“
_LIST = rf"(?:\d{{1,2}}\.\s*(?:\d{{1,2}}\.?\s*|{MONTHS}\s+)?(?:\d{{4}}\s*)?(?:,|und|oder|bis|–|-)\s*(?:zum\s+)?)*$"
_TO_N = re.compile(rf"\b(?:am|im|zum|vom|beim|dem|den|des|bis|ab|seit|nach|vor|für|auf|gegen|einem|einen|jeden|jedem|diesem|diesen|(?:in|mit|aus|nach|von|seit|zu|auf|an|bei)\s+(?:der|einer|dieser|unserer))"
                   rf"\s+(?:(?:nächsten|kommenden|letzten)\s+)?(?:{_DAY},?\s+(?:de[mn]\s+)?)?{_LIST}", _I)
_TO_E = re.compile(rf"\b(?:der|die|das|eine|diese|dieser|unsere)\s+{_LIST}", _I)


def ending(before: str) -> str:
    """Die Endung richtet sich nach dem Wort davor: am …ten, der …te, sonst …ter."""
    return "en" if _TO_N.search(before) else "e" if _TO_E.search(before) else "er"


def ordinal(n: int, end: str) -> str:
    return _STEMS[n] + end if 0 < n < len(_STEMS) else f"{n}st{end}"


_NUMERIC = re.compile(r"(?<![\d.,:/])(?P<d>0?[1-9]|[12]\d|3[01])\.(?P<m>0?[1-9]|1[0-2])(?:(?P<dot>\.)\s?(?P<y>(?:19|20)\d\d)?|(?P<bare>))(?!\d|[,:]\d)(?!\s*(?:Uhr|Grad|°|%|€|Euro|k[mWg]|Liter|Prozent))")
_NAMED = re.compile(rf"(?<![\d.,])(?P<d>\d{{1,2}})\.\s*(?P<m>{MONTHS})\b", _I)
_RANGE = re.compile(rf"(?<=\d)(?P<a>\.|\.\s*{MONTHS}|\s*Uhr|(?<=:\d\d))\s*[–—-]\s*(?=\d{{1,2}}(?:\.|:\d\d))", _I)
_BARE_OK = re.compile(rf"(?:\b(?:am|vom|bis|zum|ab|seit|der|den|dem|für)|{_DAY},?)\s+$", _I)


_ONES = ("null", "ein", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun", "zehn", "elf", "zwölf", "dreizehn", "vierzehn", "fünfzehn", "sechzehn",
         "siebzehn", "achtzehn", "neunzehn")
_TENS = ("", "", "zwanzig", "dreißig", "vierzig", "fünfzig")
_HM = r"(?:[01]?\d|2[0-4])[:.][0-5]\d"
_CLOCK = re.compile(r"(?<![\d.,:/])(?P<h>[01]?\d|2[0-4])(?P<sep>[:.])(?P<m>[0-5]\d)(?::(?P<s>[0-5]\d))?(?P<uhr>\s*Uhr\b)?(?![\d:]|[.,]\d)", _I)
_AT = re.compile(rf"\b(?:um|ab|bis|von|seit|gegen|vor|nach|zwischen|kurz|heute|morgen|gestern|früh|abends?|mittags?|nachts?)\s+$|{_HM}\s*bis\s*$", _I)
_LASTS = re.compile(rf"\s*(?:Stunden?|Std|Minuten?|min|h|Sekunden?|gewonnen|verloren|Sieg|Niederlage|Toren?)\b", _I)
_THEN = re.compile(rf"\s*bis\s*{_HM}(?!\d)|(?:\s*(?:und|oder|,)\s*(?:um\s+)?{_HM})+\s*Uhr\b", _I)


def _word(n: int) -> str:
    if n < 20:
        return _ONES[n]
    ten, one = divmod(n, 10)
    return f"{_ONES[one]}und{_TENS[ten]}" if one else _TENS[ten]


def clock(text: str) -> str:
    """„12:45 Uhr“ → „zwölf Uhr fünfundvierzig“. Ohne „Uhr“ nur, wenn der Satz eine Uhrzeit erwarten lässt: „28:24“ kann ein Spielstand sein."""
    def said(m: re.Match) -> str:
        before, after = text[:m.start()], text[m.end():]
        if not m["uhr"] and not _THEN.match(after) and (m["sep"] == "." or not _AT.search(before) or _LASTS.match(after)):
            return m[0]
        minute = int(m["m"])
        out = f"{_word(int(m['h']))} Uhr"
        if minute:
            out += " eins" if minute == 1 else f" {_word(minute)}"
        if m["s"] and int(m["s"]):
            out += f" und {'eine Sekunde' if int(m['s']) == 1 else _word(int(m['s'])) + ' Sekunden'}"
        return out
    return _CLOCK.sub(said, text)


def spoken(text: str) -> str:
    text = _RANGE.sub(lambda m: f"{m['a']} bis ", text)          # „15:00–15:30“, „24.12.–6.1.“
    text = clock(text)

    def numeric(m: re.Match) -> str:
        before, after = text[:m.start()], text[m.end():]
        if not m["dot"] and not _BARE_OK.search(before) or re.search(r"\b(?:version|kapitel|punkt|stand\s+v)\s+$", before, _I):
            return m[0]                                          # „24.5“ ohne Zusammenhang ist eine Zahl
        end = ending(before)
        low = "en" if end == "en" else "e" if end == "e" else "er"
        said = f"{ordinal(int(m['d']), end)} {ordinal(int(m['m']), low).capitalize()}"
        if m["y"]:
            return f"{said} {m['y']}"
        rest = after.lstrip()
        if not rest or not rest[0].isalnum():
            return said
        return said + (", " if rest[0].isupper() else "" if after[:1].isspace() else " ")
    text = re.sub(r",\s{2,}", ", ", _NUMERIC.sub(numeric, text))
    return _NAMED.sub(lambda m: f"{ordinal(int(m['d']), ending(text[:m.start()]))} {m['m']}" if 0 < int(m["d"]) < 32 else m[0], text)
