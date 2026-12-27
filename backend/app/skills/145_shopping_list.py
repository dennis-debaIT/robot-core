"""Einkaufsliste vorlesen und Dinge streichen („streich die Milch von der Liste“).

Ohne diesen Skill setzte das Sprachmodell die Milch auf die Liste, statt sie zu streichen."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_LIST = r"(?:einkaufsliste|einkaufszettel|liste|zettel)"
_READ = re.compile(rf"\bwas\s+fehlt\s+(?:(?:noch|alles|uns)\s+)*(?:auf|von)\s+(?:der|unserer|meiner)\s+{_LIST}\b|\bwas\s+(?:steht|ist|haben\s+wir|hab\w*\s+ich|brauch\w*\s+(?:wir|ich))\b.*\b{_LIST}\b|\b(?:lies|lese|sag|zeig|nenn)\w*\b.*\b(?:einkaufsliste|einkaufszettel)\b"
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
    found = items_to_remove(f"streich {m['x']} von der Liste")
    if _about_list(ctx) or not found or not re.match(r"^\W*(?:(?:und|bitte|dann|ok|okay)\W+)*streich", ctx.message, _I):
        return found if _about_list(ctx) else []
    from app.services.sync_service import list_items      # „Streich die Nudeln“ ohne Zusammenhang nur, wenn sie wirklich draufstehen
    there = [str(i.get("text") or "").casefold() for i in list_items() or [] if not i.get("checked")]
    return found if all(any(re.search(rf"\b{re.escape(x.casefold())}\b", t) for t in there) for x in found) else []


# „Eier hab ich schon“ — nur, wenn sie noch offen auf der Liste stehen
_HAVE = re.compile(r"^\W*(?:(?:ach|oh|und|die|den|das)\W+)*(?P<x>[\wäöüß-]+(?:\s+[\wäöüß-]+)?)\s+(?:hab|habe|haben)\s+(?:ich|wir)\s+(?:(?:doch|ja|auch)\s+)*(?:schon|noch|bereits|gekauft|besorgt|geholt)"
                   r"(?:\s+(?:gekauft|besorgt|geholt|da|zu\s*hause|genug))*\W*$", _I)


def _have(text: str) -> list[str]:
    from app.services.sync_service import list_items
    m = _HAVE.match(text or "")
    key = _ART.sub("", m["x"]).strip().casefold() if m else ""
    return [str(i["text"]).strip() for i in (list_items() or []) if not i.get("checked") and str(i.get("text") or "").strip().casefold() == key] if key else []


# „die Äpfel wieder weg“, gleich nachdem es um die Liste ging
_AWAY = re.compile(r"^\W*(?:(?:und|ach|nein|doch)\W+)*(?:die|der|das|den)?\s*(?P<x>[\wäöüß-]{2,30}(?:\s+[\wäöüß-]{2,30})?)\s+(?:(?:doch\s+)?(?:wieder\s+|doch\s+)?(?:weg|runter|raus|streichen)|doch\s+nicht|brauch\w*\s+(?:ich|wir)\s+(?:doch\s+)?nicht(?:\s+mehr)?)\W*$", _I)
_IS_ON = re.compile(rf"^\W*(?:erika\W+)?(?:ist|sind|steht|stehen|haben\s+wir)\s+(?:schon\s+|noch\s+|die\s+|der\s+|das\s+)*(?P<x>[\wäöüß -]{{2,40}}?)\s+(?:(?:schon|noch|auch)\s+)*auf\s+(?:der|unserer|meiner)\s+{_LIST}\b", _I)
_CLEAR = re.compile(rf"^\W*(?:erika\W+)?(?:bitte\s+)?(?:leer\w*|lösch\w*)\s+(?:bitte\s+)?(?:die|den|meine|unsere)\s+(?:ganze\s+|komplette\s+)?{_LIST}\W*$|\b(?:alles|alle\s+(?:sachen|artikel|einträge))\s+(?:von|aus)\s+der\s+{_LIST}\b.*\b(?:lösch\w*|streich\w*|runter|weg|entfern\w*)\b"
                    rf"|^\W*(?:lösch|streich|entfern)\w*\s+(?:bitte\s+)?alles\s+(?:von|aus)\s+der\s+{_LIST}\W*$", _I)
# „Mach aus drei Paprika fünf“
_AMOUNT = re.compile(r"^\W*(?:erika\W+)?mach\w*\s+(?:bitte\s+)?aus\s+(?:den\s+)?(?P<old>\d+|[a-zäöüß]+)\s+(?P<x>[\wäöüß -]{3,30}?)\s+(?:bitte\s+)?(?P<new>\d+|ein\w*|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|zwölf)\W*$", _I)
_NEED = re.compile(r"^\W*was\s+fehlt\s+(?:(?:uns|noch|alles)\s+)*(?:zum|beim|für\s+den|für\s+das)\s+(?:ein)?kauf\w*\W*$|^\W*was\s+(?:brauchen|fehlt)\s+(?:wir|uns)\s+(?:noch|alles|noch\s+alles)(?:\s+(?:ein|zu\s+hause))?\W*$", _I)
_SEND = re.compile(rf"^\W*(?:erika\W+)?(?:bitte\s+)?(?:schick|send|gib)\w*\s+(?:bitte\s+)?(?:(?:die|unsere)\s+)?(?:einkaufsliste|einkaufszettel)\s+an\s+(?P<n>[\wäöüß-]+)\W*$|^\W*(?:erika\W+)?(?:schick|send)\w*\s+(?P<n2>[\wäöüß-]+)\s+(?:bitte\s+)?(?:die|unsere)\s+(?:einkaufsliste|einkaufszettel)\W*$", _I)
_ONLY = re.compile(r"^\W*(?:nein\W+|ach\W+)?(?:doch\s+)?(?:lieber\s+)?nur\s+(?P<n>\d+|ein\w*|zwei|drei|vier|fünf|sechs)\s+(?:(?:packung|flasche|liter|kilo|dose|tüte|stück)\w*\s+)?(?P<x>[\wäöüß-]{3,30})\W*$", _I)
# „Tausch Senf gegen Ketchup“, „Nimm Ketchup statt Senf“
_SWAP = re.compile(rf"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:tausch|ersetz|wechsel)\w*\s+(?:bitte\s+)?(?P<a>[\wäöüß -]{{2,40}}?)\s+(?:gegen|durch|mit)\s+(?P<b>[\wäöüß -]{{2,40}}?)"
                   rf"|(?:nimm|setz|schreib|kauf)\w*\s+(?:lieber\s+)?(?P<b2>[\wäöüß -]{{2,40}}?)\s+(?:statt|anstatt|anstelle\s+von)\s+(?P<a2>[\wäöüß -]{{2,40}}?)"
                   rf"|statt\s+(?P<a3>[\wäöüß-]{{2,30}})\s+(?:doch\s+)?lieber\s+(?P<b3>[\wäöüß -]{{2,40}}?))(?:\s+auf\s+(?:der|die)\s+{_LIST})?(?:\s+(?:bitte|aus))*\W*$", _I)
SURE = "Soll ich wirklich alles von der Einkaufsliste löschen?"


_VAGUE_ITEM = re.compile(rf"^\W*(?:(?:dann|ja|bitte)\W+)*(?:setz|pack|schreib|tu)\w*\s+(?:bitte\s+)?(?:die\s+|alle\s+)?(?:zutaten|sachen|dinge)\s+auf\s+(?:die|unsere)\s+{_LIST}\W*$", _I)


def _more(ctx: SkillContext, text: str) -> str | None:
    if _VAGUE_ITEM.match(text):                    # sonst stand „Zutaten“ auf der Liste
        return "Welche Zutaten meinst du? Sag sie mir einfach der Reihe nach."
    from importlib import import_module
    from app.services.sync_service import delete_item, list_items
    names = lambda: [i for i in list_items() or [] if str(i.get("text") or "").strip() and not i.get("checked")]  # noqa: E731
    said = import_module("app.skills.004_never_mind").last_reply(getattr(ctx, "person_name", None))
    if said.endswith(SURE) and import_module("app.services.robot_speech").is_yes(text):
        rows = names()
        for i in rows:
            delete_item(i["id"])
        ctx.core._set_shopping_display_intent()
        return "Okay, die Einkaufsliste ist jetzt leer."
    if said.endswith(SURE) and re.match(r"^\W*(?:nein|nee|ne|nö|lieber\s+nicht|doch\s+nicht|auf\s+keinen\s+fall|bloß\s+nicht|stopp?|abbrechen)\b", text, _I):
        return "Okay, die Einkaufsliste bleibt, wie sie ist."      # „Nein“ stand sonst selbst auf der Liste
    if _OTHER.search(text):
        return None
    if _CLEAR.search(text) and not text.endswith("?"):
        rows = names()
        return f"Darauf {'steht 1 Eintrag' if len(rows) == 1 else f'stehen {len(rows)} Einträge'}. {SURE}" if rows else "Die Einkaufsliste ist schon leer."
    if m := _SWAP.match(text):
        old, new = (_ART.sub("", (m[f"{k}"] or m[f"{k}2"] or m[f"{k}3"]).strip()) for k in ("a", "b"))
        cap = lambda x: x[:1].upper() + x[1:]  # noqa: E731
        rows = names()
        hit = [i for i in rows if str(i["text"]).strip().casefold() == old.casefold()] or [i for i in rows if re.search(rf"\b{re.escape(old.casefold())}\b", str(i["text"]).casefold())]
        if len(hit) == 1:
            from app.services.sync_service import create_item
            if not any(str(i["text"]).strip().casefold() == new.casefold() for i in rows):
                create_item(cap(new))
            delete_item(hit[0]["id"])
            ctx.core._set_shopping_display_intent()
            return f"Okay, auf der Einkaufsliste steht jetzt {cap(new)} statt {str(hit[0]['text']).strip()}."
        if len(hit) > 1:
            return f"Was davon soll ich tauschen: {', '.join(str(i['text']).strip() for i in hit[:4])}?"
        if re.search(_LIST, f"{text} {said}", _I):           # sonst geht es um etwas anderes, etwa Reifen
            return f"{cap(old)} steht nicht auf der Einkaufsliste."
    if m := _AMOUNT.match(text):
        hit = [i for i in names() if re.search(rf"\b{re.escape(m['x'].casefold())}\b", str(i["text"]).casefold())]
        if len(hit) == 1:
            from app.services.sync_service import create_item
            delete_item(hit[0]["id"])
            new = f"{m['new'][:1].upper()}{m['new'][1:]} {m['x'][:1].upper()}{m['x'][1:]}"
            create_item(new)
            ctx.core._set_shopping_display_intent()
            return f"Okay, auf der Einkaufsliste steht jetzt: {new}."
        return f"{m['x'][:1].upper()}{m['x'][1:]} steht nicht auf der Einkaufsliste." if not hit else None
    if (m := _ONLY.match(text)) and (said.startswith("Auf die Einkaufsliste gesetzt") or re.search(r"einkaufsliste", said, _I)):
        key = m["x"].casefold()
        hit = [i for i in names() if re.search(rf"\b{re.escape(key)}\b", str(i["text"]).casefold())]
        if len(hit) == 1:
            from app.services.sync_service import create_item
            delete_item(hit[0]["id"])
            new = f"{m['n'][:1].upper()}{m['n'][1:]} {m['x'][:1].upper()}{m['x'][1:]}"
            create_item(new)
            return f"Okay, auf der Einkaufsliste steht jetzt: {new}."
    if (m := _IS_ON.search(text) or (re.match(r"^\W*(?:und\s+)?(?:ist|sind|steht|stehen)\s+(?:(?:die|der|das|da|denn|auch|noch|schon)\s+)*(?P<x>[\wäöüß -]{2,40}?)\s+(?:(?:schon|noch|auch)\s+)*(?:drauf|darauf|dabei)\W*$", text, _I) if re.search(r"einkaufsliste", said, _I) else None)) and not re.search(r"\b(?:was|etwas|alles|noch\s+was)\b", m["x"], _I):
        key = _ART.sub("", m["x"]).strip().casefold()
        hit = [str(i["text"]).strip() for i in names() if key and (key in str(i["text"]).casefold() or str(i["text"]).strip().casefold() in key.split())]
        return f"Ja, {', '.join(hit)} steht drauf." if hit else f"Nein, {m['x'].strip()} steht nicht auf der Einkaufsliste."
    if (m := _SEND.match(text)) and (person := next((n for n in ctx.core._person_names() if n.lower() == (m["n"] or m["n2"]).lower()), None)):
        rows = names()
        if not rows:
            return "Die Einkaufsliste ist leer."
        import_module("app.skills.017_tell_person").deliver(person, ctx.person_name, "Einkaufsliste: " + ", ".join(str(i["text"]).strip() for i in rows))
        return f"Ist unterwegs an {person}."
    return None


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if said := _more(ctx, text):
        return said, None
    if _NEED.match(text):
        from app.services.sync_service import list_items as _items
        if not any(not i.get("checked") for i in _items() or []):
            return None, None                   # leere Liste: das Modell plaudert weiter
        text = "Was steht auf der Einkaufsliste?"
    remove = items_to_remove(text) or _short_remove(ctx) or _have(text)
    if not remove and (m := _AWAY.match(text)) and _about_list(ctx) and not re.search(r"\b(?:licht|timer|radio|musik|kamera|termin)\b", m["x"], _I):
        remove = items_to_remove(f"streich {m['x']} von der Liste")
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
