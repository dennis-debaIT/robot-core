"""Einkaufsliste vorlesen und Dinge streichen („streich die Milch von der Liste“).

Ohne diesen Skill setzte das Sprachmodell die Milch auf die Liste, statt sie zu streichen."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_LIST = r"(?:einkaufsliste|einkaufszettel|liste|zettel)"
_READ = re.compile(rf"\bwas\s+(?:steht|ist|haben\s+wir|hab\w*\s+ich|brauch\w*\s+(?:wir|ich))\b.*\b{_LIST}\b|\b(?:lies|lese|sag|zeig|nenn)\w*\b.*\b(?:einkaufsliste|einkaufszettel)\b"
                   r"|\bwas\s+(?:muss|müssen|soll|sollen)\s+(?:ich|wir)\s+(?:noch\s+|alles\s+|heute\s+)*(?:ein)?kaufen\b"
                   rf"|\bist\s+(?:noch\s+)?(?:was|etwas)\s+auf\s+der\s+{_LIST}\b", _I)
_REMOVE = re.compile(rf"\b(?:streich\w*|lösch\w*|entfern\w*|nimm|nehm\w*)\s+(?:(?:bitte|mal|doch|wieder)\s+)*(?P<x>.+?)\s+(?:wieder\s+)?(?:von|aus|vom)\s+(?:der\s+|dem\s+)?{_LIST}\b"
                     rf"|\b(?P<y>[\wäöüß -]+?)\s+(?:kann|können|soll|sollen|muss)\s+(?:wieder\s+)?(?:von|aus|vom)\s+(?:der\s+|dem\s+)?{_LIST}\b", _I)
_OTHER = re.compile(r"\b(?:to-?do|aufgaben|wunsch|gäste|noti[zt])\w*", _I)
_ART = re.compile(r"^(?:die|der|das|den|dem|ein\w*|unser\w*|noch|bitte)\s+", _I)


def items_to_remove(text: str) -> list[str]:
    m = _REMOVE.search(text)
    if not m or _OTHER.search(text) or re.search(r"\b(?:nicht|keinesfalls)\b", text, _I):
        return []
    parts = re.split(r",\s*|\s+und\s+", (m["x"] or m["y"]).strip())
    out = []
    for p in parts:
        while (q := _ART.sub("", p.strip())) != p:
            p = q
        if p and p.lower() not in ("alles", "alle", "es", "sie", "ihn", "das"):
            out.append(p[:1].upper() + p[1:])
    return out


# „streich die Milch“, wenn gerade von der Liste die Rede war
_SHORT = re.compile(r"^\W*(?:(?:und|bitte|dann|ok|okay)\W+)*(?:streich|lösch|entfern|nimm)\w*\s+(?!alle\b)(?P<x>[\wäöüß -]{2,40}?)(?:\s+(?:wieder|bitte|runter|weg|raus|davon))*\W*$", _I)


# „Was steht alles drauf?“
_WHAT_ON = re.compile(r"^\W*(?:und\s+)?was\s+(?:steht|ist|haben\s+wir)\s+(?:(?:da|denn|jetzt|alles|noch|schon)\s+)*(?:drauf|darauf)\W*$", _I)


def _about_list(ctx: SkillContext) -> bool:
    from importlib import import_module
    return bool(re.search(r"einkaufsliste", import_module("app.skills.004_never_mind").last_reply(ctx.person_name), _I))


def _short_remove(ctx: SkillContext) -> list[str]:
    m = _SHORT.match(ctx.message or "")
    if not m or _OTHER.search(ctx.message) or re.search(r"\b(?:timer|wecker|erinnerung\w*|termin\w*|licht\w*|auftrag)\b", m["x"], _I):
        return []
    return items_to_remove(f"streich {m['x']} von der Liste") if _about_list(ctx) else []


# „Eier hab ich schon“ — nur, wenn sie noch offen auf der Liste stehen
_HAVE = re.compile(r"^\W*(?:(?:ach|oh|und|die|den|das)\W+)*(?P<x>[\wäöüß-]+(?:\s+[\wäöüß-]+)?)\s+(?:hab|habe|haben)\s+(?:ich|wir)\s+(?:(?:doch|ja|auch)\s+)*(?:schon|noch|bereits|gekauft|besorgt|geholt)"
                   r"(?:\s+(?:gekauft|besorgt|geholt|da|zu\s*hause|genug))*\W*$", _I)


def _have(text: str) -> list[str]:
    from app.services.sync_service import list_items
    m = _HAVE.match(text or "")
    key = _ART.sub("", m["x"]).strip().casefold() if m else ""
    return [str(i["text"]).strip() for i in (list_items() or []) if not i.get("checked") and str(i.get("text") or "").strip().casefold() == key] if key else []


def _handle(ctx: SkillContext):
    text = ctx.message
    remove = items_to_remove(text) or _short_remove(ctx) or _have(text)
    if not remove and not (_READ.search(text) and not _OTHER.search(text)) and not (_WHAT_ON.match(text or "") and _about_list(ctx)):
        return None, None
    from app.services.sync_service import delete_item, list_items
    items = [i for i in list_items() or [] if str(i.get("text") or "").strip()]
    if not remove:
        ctx.core._set_shopping_display_intent()
        names = [str(i["text"]).strip() for i in items if not i.get("checked")]
        if not names:
            return "Die Einkaufsliste ist leer.", None
        listed = names[0] if len(names) == 1 else ", ".join(names[:12][:-1]) + f" und {names[:12][-1]}"
        more = f" Dazu noch {len(names) - 12} weitere." if len(names) > 12 else ""
        return f"Auf der Einkaufsliste {'steht' if len(names) == 1 else 'stehen'}: {listed}.{more}", None
    gone, missing = [], []
    for name in remove:
        key = name.casefold()
        hits = [i for i in items if str(i["text"]).strip().casefold() == key] or \
               [i for i in items if re.search(rf"\b{re.escape(key)}\b", str(i["text"]).casefold())]
        for i in hits:
            delete_item(i["id"])
            items.remove(i)
        (gone if hits else missing).append(name)
    parts = []
    if gone:
        ctx.core._set_shopping_display_intent()
        parts.append(f"Von der Einkaufsliste gestrichen: {', '.join(gone)}.")
    if missing:
        parts.append(f"{' und '.join(missing)} {'steht' if len(missing) == 1 else 'stehen'} gar nicht auf der Einkaufsliste.")
    return " ".join(parts), None


SKILL = Skill(name="shopping_list", reason="shopping_command", can_handle=lambda ctx: True, handle=_handle)
