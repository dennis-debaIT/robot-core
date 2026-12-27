"""„Welche Aufträge laufen?“ und „Lösche den Auftrag vom Auto“, ohne Sprachmodell."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_LIST = re.compile(r"^\W*(?:erika\W+)?(?:(?:welche|was\s+für)\s+(?:\w+\s+)?aufträge\b|(?:zeig|nenn|sag)\w*\s+(?:mir\s+|uns\s+)?(?:bitte\s+)?(?:die|meine|alle|deine)?\s*aufträge\b"
                   r"|(?:hast\s+du|gibt\s+es|laufen)\s+(?:\w+\s+){0,2}(?:aufträge|einen\s+auftrag)\b|was\s+hast\s+du\s+(?:dir\s+)?(?:alles\s+)?(?:vorgemerkt|vorgenommen)\b)", _I)
_DROP = re.compile(r"^\W*(?:erika\W+)?(?P<yes>ja\W+)?(?:bitte\s+)?(?:(?:lösch\w*|entfern\w*|streich\w*|storniere?|vergiss|beende)\s+(?:bitte\s+)?(?P<a>.*?\bauftr[aä]ge?\b.*)|(?P<b>.*?\bauftr[aä]ge?\b.*?)\s+(?:löschen|entfernen|streichen|stornieren))\W*$", _I)
_FILLER = {"den", "die", "das", "der", "dem", "vom", "von", "mit", "für", "zum", "zur", "auftrag", "aufträge", "auftrage", "bitte", "wieder", "alle", "alles", "meine", "meinen", "mein", "unsere", "beim", "bei", "über", "löschen", "laufenden"}


def _line(w: dict) -> str:
    from app.modules.watches.service import describe
    return f"„{w['text']}“, wenn {describe(w['kind'], w['params'])}"


def answer(text: str) -> str | None:
    from app.modules.watches import service as ws
    from app.services import equipment
    asked, drop = _LIST.search(text), _DROP.match(text)
    if not asked and not drop or len(text) > 120 or re.search(r"\b(?:einkauf\w*|kalender|termin\w*|arbeit|kunde\w*)\b", text, _I):
        return None
    jobs = ws.active()
    if not jobs:
        return "Gerade läuft kein Auftrag."
    said = "; ".join(_line(w) for w in jobs[:4]) + (f" und {len(jobs) - 4} weitere" if len(jobs) > 4 else "")
    if asked:
        return f"Es {'läuft ein Auftrag' if len(jobs) == 1 else f'laufen {len(jobs)} Aufträge'}: {said}."
    what = drop["a"] or drop["b"] or ""
    words = [w for w in re.findall(r"[\wäöüß]+", what.lower()) if w not in _FILLER and len(w) > 2]
    mine = [w for w in jobs if w["kind"] != "presence"]              # Anwesenheitsregeln haben eigene Befehle
    if not words:
        if len(mine) > 1 and re.search(r"\b(?:alle|aufträge)\b", what, _I):
            if not drop["yes"]:
                return f"Das sind {len(mine)} Aufträge. Wenn ich sie wirklich alle löschen soll, sag: Ja, alle Aufträge löschen."
            for w in mine:
                ws.cancel_id(w["id"])
            return f"Okay, {len(mine)} Aufträge sind gelöscht."
        hit = mine
    else:
        cars = " ".join(equipment.car_names(equipment.config())).lower()
        hit = [w for w in mine if any(x in ws._norm(_line(w)) for x in words) or {"auto", "wagen"} & set(words) and cars and any(c in ws._norm(_line(w)) for c in cars.split())]
    if not hit:
        return f"Dazu finde ich keinen Auftrag. Es läuft: {said}."
    if len(hit) > 1:
        return f"Welchen meinst du? {'; '.join(_line(w) for w in hit[:4])}."
    ws.cancel_id(hit[0]["id"])
    return f"Okay, der Auftrag „{hit[0]['text']}“ ist gelöscht."


def _handle(ctx: SkillContext):
    try:
        return answer(" ".join((ctx.message or "").split())), None
    except Exception as exc:  # noqa: BLE001
        ctx.core.audit.log_warn(source="watches", message=f"Aufträge nicht lesbar: {type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="tasks", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
