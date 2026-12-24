"""Einheiten umrechnen: „Was sind 20 Grad in Fahrenheit?“, „Wie viel Zentimeter sind 5 Zoll?“

Gemma nannte „etwa sechzig Grad Fahrenheit“ (richtig: 68). Rechnen ist keine Aufgabe fürs Sprachmodell."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_U = {  # Einheit: (Muster, Art, Faktor zur Grundeinheit, Name)
    "c": (r"grad\s+celsius|celsius|grad(?!\s+fahrenheit)", "t", 0, "Grad Celsius"), "f": (r"(?:grad\s+)?fahrenheit", "t", 0, "Grad Fahrenheit"),
    "zoll": (r"zoll|inch(?:es)?", "l", 0.0254, "Zoll"), "fuß": (r"fuß|fuss|feet|foot", "l", 0.3048, "Fuß"), "cm": (r"zentimetern?|cm", "l", 0.01, "Zentimeter"),
    "mm": (r"millimetern?|mm", "l", 0.001, "Millimeter"), "km": (r"kilometern?|km", "l", 1000, "Kilometer"), "sm": (r"seemeilen?", "l", 1852, "Seemeilen"),
    "mi": (r"meilen?|miles?", "l", 1609.344, "Meilen"), "yd": (r"yards?", "l", 0.9144, "Yards"), "m": (r"metern?|m", "l", 1, "Meter"),
    "kg": (r"kilogramm|kilos?|kg", "g", 1000, "Kilogramm"), "pfund": (r"pfund", "g", 500, "Pfund"), "unze": (r"unzen?", "g", 28.349523, "Unzen"),
    "t": (r"tonnen?", "g", 1e6, "Tonnen"), "g": (r"gramm|g", "g", 1, "Gramm"),
    "ml": (r"millilitern?|ml", "v", 0.001, "Milliliter"), "l": (r"litern?|l", "v", 1, "Liter"),
}
_ANY = "|".join(f"(?P<{{p}}{i}>{u[0]})" for i, u in enumerate(_U.values()))
_NUM = r"(?P<n>-?\d+(?:[.,]\d+)?)"
_LEAD = r"^\W*(?:erika\W+)?(?:(?:und|bitte|mal|rechne|sag\s+mir)\s+)*"
_A = re.compile(_LEAD + r"(?:(?:wie\s*viel\w*|was)\s+(?:sind|ist|entspr\w*)\s+)?" + _NUM + r"\s*(?:" + _ANY.replace("{p}", "a") + r")\s+(?:in|sind\s+wie\s*viel\w*|umgerechnet\s+in)\s+(?:" + _ANY.replace("{p}", "b") + r")\s*(?:um)?\W*$", re.I)
_B = re.compile(_LEAD + r"wie\s*viel\w*\s+(?:" + _ANY.replace("{p}", "b") + r")\s+(?:sind|hat|haben|ist|entsprechen)\s+(?:" + _NUM + r"|(?P<one>ein\w*))\s*(?:" + _ANY.replace("{p}", "a") + r")\W*$", re.I)


def _fmt(x: float) -> str:
    text = f"{x:,.2f}" if abs(x) < 100 else f"{x:,.1f}" if abs(x) < 1000 else f"{x:,.0f}"
    text = text.rstrip("0").rstrip(".") if "." in text else text
    return text.replace(",", "X").replace(".", ",").replace("X", ".")


def answer(text: str) -> str | None:
    q = " ".join((text or "").split())
    m = _A.match(q) or _B.match(q)
    if not m:
        return None
    d, units = m.groupdict(), list(_U.values())
    a, b = (next(units[i] for i in range(len(units)) if d.get(f"{p}{i}")) for p in "ab")
    if a[1] != b[1] or a is b:
        return None
    n = float(d["n"].replace(",", ".")) if d.get("n") else 1.0
    if a[1] == "t":
        out = n * 9 / 5 + 32 if a[3].endswith("Celsius") else (n - 32) * 5 / 9
        out = round(out, 1)
    else:
        out = n * a[2] / b[2]
    if out and abs(out) < 0.01:
        return None
    return f"{_fmt(n)} {a[3]} {'ist' if n == 1 and a[1] == 't' else 'sind'} {_fmt(out)} {b[3]}."


SKILL = Skill(name="convert", reason="core_direct_answer", can_handle=lambda ctx: True, handle=lambda ctx: (answer(ctx.message), None))
