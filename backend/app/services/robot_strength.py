"""„… im Turbo Modus“, „leise“, „nass wischen“: Saugstufe und Wassermenge aus einem Auftrag lesen.

Bis 01.01.2027 überhörte Erika das und nahm immer die Stufe aus der Einrichtung."""
from __future__ import annotations

import re

_I = re.IGNORECASE
SUCTION = ("leise", "normal", "stark", "turbo")            # wie am Display, 0 bis 3
WATER = ("", "leicht feucht", "feucht", "nass")            # 0 heißt „kein Wasser“ und wird nie gesagt
_SAY = ("leise", "auf normaler Stufe", "mit starker Saugkraft", "im Turbo-Modus")

_PRE = r"(?:\b(?:im|in|auf|mit|dem|der|einer)\s+)*"
_UNIT = r"(?:modus|mode|stufe|saugstufe|saugkraft|saugleistung|leistung|programm|betrieb|kraft|power)"
_DIRT = r"(?!\s+(?:\w*schmutz\w*|\w*dreck\w*|\w*staub\w*|benutzt))"
_RULES: tuple[tuple[str, int, re.Pattern[str]], ...] = tuple((k, n, re.compile(_PRE + r"\b(?:" + rx + r")\b", _I)) for k, n, rx in (
    ("water", 1, r"(?:nur\s+)?(?:nebelfeucht|(?:leicht|wenig)\s+(?:feucht|nass|trocken)|fast\s+trocken|nicht\s+(?:ganz\s+)?(?:so|zu|allzu)\s+(?:nass|feucht)|(?:nicht\s+(?:so|zu)\s+viel|(?:ganz\s+)?wenig(?:er)?|kaum)\s+wasser)"),
    ("water", 3, r"(?<!\bist )(?<!\bsind )(?<!\bes )(?<!\balles )(?<!\bnoch )(?:(?:sehr|richtig|schön|ganz|ordentlich)\s+)?(?:klatsch|klitsch|pitsch)?(?:nass|nasse[nrm]?\s+" + _UNIT + r")|(?:mit\s+)?(?:viel|mehr)\s+wasser"),
    ("water", 2, r"(?<!\bist )(?<!\bsind )(?<!\bes )(?<!\balles )(?<!\bnoch )feucht"),
    ("suction", 0, r"(?:(?:ganz|sehr|möglichst|schön|etwas|bisschen)\s+)*(?:leise\w*(?:\s+" + _UNIT + r")?|flüster\w*|(?:ruhig|silent|quiet|sanft|niedrig|klein|schwäch|gering|schwach)\w*\s+" + _UNIT
     + r"|sanft|schwach|so\s+leise\s+wie\s+möglich)|nicht\s+(?:ganz\s+)?(?:so|zu|allzu)\s+(?:laut|stark|doll)|ohne\s+(?:viel\s+|großen\s+)?(?:lärm|krach)"),
    ("suction", 3, r"turbo\w*(?:[\s-]+" + _UNIT + r")?|(?:voll|ganz|höchst|maximal|stärkst|größt|max)\w*\.?\s+(?:" + _UNIT + r"|pulle|pumpe|gas|rohr)|vollgas|power[\s-]?" + _UNIT
     + r"|maximum|maximal(?!\s+\w+\s*(?:durch|mal|x|min|stund))|so\s+(?:stark|kräftig|doll)\s+wie\s+(?:möglich|es\s+geht)"),
    ("suction", 2, r"(?:stark|kräftig|hoh)e[nrm]?\s+" + _UNIT + r"|(?:(?:richtig|schön|besonders|extra|etwas)\s+)?(?:stark|stärker|kräftig|kräftiger)" + _DIRT),
    ("suction", 1, r"(?<!\bwie )(?<!\bganz )(?:normal(?:e[nrm]?)?|standard|mittlere[nrm]?)[\s-]*" + _UNIT + r"|(?<!\bwie )(?<!\bganz )(?<!\bals )(?:normal|standard)"),
))
_STEP = re.compile(_PRE + r"\b(?:saug)?stufe\s+(?P<n>[1-4]|eins|zwei|drei|vier)\b", _I)
_NUM = {"eins": 0, "zwei": 1, "drei": 2, "vier": 3}
_DANGLING = re.compile(r"(?:[\s,]+\b(?:und|aber|zwar|dabei|dafür|nur)\b)+(?=\s*[.!?]*$)", _I)


def read(text: str, names: list[str] = ()) -> tuple[int | None, int | None, str]:
    """(Saugstufe 0–3, Wassermenge 1–3, Satz ohne diese Wörter). ``names``: Räume und Roboter, die zufällig so heißen."""
    found: dict[str, int] = {}
    keep: dict[str, str] = {}
    q = text
    for i, n in enumerate(sorted({x for x in names if x}, key=len, reverse=True)):
        if read(n)[:2] != (None, None):
            keep[f"qzname{chr(97 + i % 26)}q"] = n.lower()
            q = re.sub(r"\b" + re.escape(n) + r"\b", f"qzname{chr(97 + i % 26)}q", q, flags=_I)
    q = re.sub(r"\b(nass|feucht)(?=(?:ge)?wisch)", r"\1 ", q, flags=_I)
    if m := _STEP.search(q):
        found["suction"] = int(m["n"]) - 1 if m["n"].isdigit() else _NUM[m["n"].lower()]
        q = _STEP.sub(" ", q)
    for kind, level, rx in _RULES:
        if rx.search(q):
            found.setdefault(kind, level)
            q = rx.sub(" ", q)
    if not found:
        return None, None, text
    for k, v in keep.items():
        q = q.replace(k, v)
    q = re.sub(r"\s+([,.!?])", r"\1", " ".join(q.split()))
    return found.get("suction"), found.get("water"), _DANGLING.sub("", q).strip(" ,")


def words(suction: int | None, water: int | None) -> str:
    """Zum Merken bei einer Rückfrage; ``read`` versteht es wieder."""
    return " ".join(x for x in (SUCTION[suction] if suction is not None else "", WATER[water] if water else "") if x)


def spoken(saug: bool, wisch: bool, suction: int | None = None, water: int | None = None, in_turn: bool = False) -> str:
    """„im Turbo-Modus saugen und nass wischen“."""
    s = (f"{_SAY[suction]} " if suction is not None else "") + "saugen"
    w = (f"{WATER[water]} " if water else "") + "wischen"
    return s if saug and not wisch else w if wisch and not saug else f"erst {s} und dann {w}" if in_turn else f"{s} und {w}"


def fit(name: str, mode: str, can: tuple[bool, bool], suction: int | None, water: int | None) -> tuple[int | None, int | None, str]:
    """Was davon bei diesem Roboter und dieser Reinigungsart geht, und ein Satz zum Rest."""
    note = ""
    if suction is not None and mode == "mopping":
        suction, note = None, " Eine Saugstufe gibt es beim reinen Wischen nicht."
    elif suction is not None and not can[0]:
        suction, note = None, f" Die Saugstufe kann ich bei {name} nicht einstellen, es gilt seine eigene."
    if water and mode == "sweeping":
        water, note = None, note + " Wasser nimmt er beim reinen Saugen nicht."
    elif water and not can[1]:
        water, note = None, note + f" Die Wassermenge kann ich bei {name} nicht einstellen, es gilt seine eigene."
    return suction, water, note
