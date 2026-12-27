"""Datum und Ordnungszahlen so, wie man sie sagt.

„24.12.“ wurde „vierundzwanzigster zwölf“ gelesen, „am 18. November“ „am achtzehnter November“ und „in der 2. Bundesliga“ „in der zweite Bundesliga“."""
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


def spoken(text: str) -> str:
    text = _RANGE.sub(lambda m: f"{m['a']} bis ", text)          # „15:00–15:30“, „24.12.–6.1.“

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
