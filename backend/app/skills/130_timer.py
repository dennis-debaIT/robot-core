"""Timer setzen/auflisten/umbenennen/abbrechen/quittieren."""
from __future__ import annotations

import re
from importlib import import_module

from app.skills.base import Skill, SkillContext


# „Wie lange läuft der noch?“, „wie lange noch?“ gleich nach dem Stellen: das Modell schätzte „etwa 8 Minuten“
_BARE = re.compile(r"^\W*(?:und\s+)?wie\s+lange\s+(?:(?:läuft|geht|dauert|braucht)\s+(?:der|er|das|es|die|sie)\s+)?(?:denn\s+)?noch\W*$|^\W*(?:und\s+)?wie\s*viel\s+(?:zeit|minuten)\s+(?:ist|bleibt|bleiben|habe?\s+ich|sind)\s+(?:(?:es|denn|da|jetzt)\s+)*(?:noch|übrig)(?:\s+übrig)?\W*$", re.IGNORECASE)


_LONGER = re.compile(r"^\W*(?:(?:und|bitte|gib\s+(?:ihm|mir)|mach|stell)\s+)*(?:noch\s+(?:mal\s+)?)?(?P<d>.{2,30}?\b(?:sekunden?|minuten?|stunden?|min))\s+(?:länger|dazu|mehr|drauf|obendrauf|extra)\W*$", re.IGNORECASE)
_TWO = re.compile(r"\s*(?:,|\bund\b)\s*(?=(?:(?:noch\s+)?einen?\s+)?\w*-?timer\b|(?:noch\s+)?einen?\s+(?:weiteren?\s+|zweiten\s+)?(?:für|auf|von|über)\b)", re.IGNORECASE)
_SEVERAL = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:stell\w*|mach\w*|starte?)\s+(?:mir\s+|bitte\s+)*(?:zwei|drei|vier|[234])\s+timer\b\s*[,:]?\s*(?P<x>.+?)\W*$", re.IGNORECASE)
_UNTIL = re.compile(r"\btimer\b\s+bis\s+(?P<t>.+?)\W*$", re.IGNORECASE)
_NAMED = re.compile(r"\b(?P<n>[A-ZÄÖÜa-zäöüß]{3,}?)-?timer\b(?=.*\d|.*\b(?:minuten?|stunden?)\b)", re.IGNORECASE)
_EMPTY = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest)\s+du\s+)?(?:(?:stell|mach|setz|start)\w*\s+)?(?:(?:mir|uns|bitte|mal)\s+)*(?:einen\s+)?timer(?:\s+(?P<l>für\s+(?:(?:den|die|das|meine[n]?)\s+)?(?!\d)[\wäöüß-]{3,}))?(?:\s+(?:stellen|starten))?\W*$", re.IGNORECASE)
ASK = "Wie lange soll der Timer laufen?"
_ASKED = re.compile(r"Wie lange soll der Timer (?:(?P<l>für .+?) )?laufen\?")
_PAUSE = re.compile(r"\b(?:halt\w*\b.*\btimer\b.*\ban|pausier\w*\b.*\btimer|timer\b.*\b(?:pausieren|anhalten|pause))\b", re.IGNORECASE)


def longer(duration: str) -> str | None:
    """„noch fünf Minuten länger“ verlängert den zuletzt gestellten Timer, statt einen zweiten zu stellen."""
    from app.api.routers.timer import cancel_timer_by_id, set_timer
    from app.services import time_parse_de as T
    old, more = import_module("app.skills.004_never_mind")._newest_timer(), T.parse_duration_seconds(duration)
    if not old or not more:
        return None
    seconds, label = int(old["remaining_seconds"]) + more, str(old.get("label") or "Timer")
    if not 0 < seconds <= 86400 or not set_timer({"duration_seconds": seconds, "label": label}).get("ok"):
        return None
    cancel_timer_by_id(old["id"])
    return f"Okay, noch {T.format_duration_de(seconds)}."


def several(text: str, core) -> str | None:
    """„Stell zwei Timer, einen auf 5 und einen auf 10 Minuten“ stellte nur den zweiten."""
    m = _SEVERAL.match(text)
    if not m:
        return None
    parts = [p.strip(" ,") for p in re.split(r"\s*,\s*|\s+und\s+(?=(?:einen|für|auf|den|\d))", m["x"], flags=re.IGNORECASE) if p.strip(" ,")]
    unit = re.search(r"\b(?:sekunden?|minuten?|min|stunden?)\b", parts[-1], re.IGNORECASE)
    said = []
    for p in parts:
        p = re.sub(r"^(?:(?:den\s+)?(?:einen|anderen|ersten|zweiten|dritten|einer|auf|für|über)\s+)+", "", p, flags=re.IGNORECASE)
        if unit and not re.search(r"\b(?:sekunden?|minuten?|min|stunden?)\b", p, re.IGNORECASE):
            p = re.sub(r"^([\wäöüß]+)", rf"\1 {unit[0]}", p, count=1)
        if not core._parse_duration_seconds(p.lower()):
            return None
        said.append(p)
    return " ".join(re.sub(r"\s*Ich melde mich.*$", "", core._try_timer_command(f"Timer {p}") or "") for p in said) if len(said) > 1 else None


def _until(clock: str, core) -> str | None:
    from app.services import time_parse_de as T
    when = T.parse_when(clock if re.search(r"\bum\b|uhr|halb|viertel", clock, re.IGNORECASE) else f"um {clock}")
    left = int((when.at - T.now_local()).total_seconds()) if when.at is not None and not when.unsupported else 0
    if not 0 < left <= 86400:
        return None
    from app.api.routers.timer import set_timer
    set_timer({"duration_seconds": left, "label": f"bis {when.at:%H:%M} Uhr"})
    return f"Timer bis {when.at:%H:%M} Uhr gestellt."


def _handle(ctx: SkillContext):
    text = ctx.captured
    if said := several(text or "", ctx.core):
        return said, None
    if (m := _UNTIL.search(text or "")) and not re.search(r"\?|\blösch|\bstopp", text) and (said := _until(m["t"], ctx.core)):
        return said, None
    if (m := _EMPTY.match(text or "")) and not ctx.core._parse_duration_seconds(text.lower()):
        return ASK.replace("Timer ", f"Timer {m['l']} ") if m["l"] else ASK, None
    if len((text or "").split()) <= 4 and (m := _ASKED.fullmatch(import_module("app.skills.004_never_mind").last_reply(ctx.person_name).strip())):
        said = text if ctx.core._parse_duration_seconds(text.lower()) else f"{text.strip(' .!')} Minuten"
        if ctx.core._parse_duration_seconds(said.lower()):
            return ctx.core._try_timer_command(f"Timer {said} {m['l'] or ''}".strip()), None
    if re.search(r"\btimer\b", text or "", re.IGNORECASE) and re.match(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:stell|mach|setz|start|timer)", text, re.IGNORECASE) and (ctx.core._parse_duration_seconds(text.lower()) or 0) > 86400:
        return "Ein Timer geht höchstens 24 Stunden. Für später sag zum Beispiel: Erinnere mich übermorgen um 9 an den Teig.", None
    if (m := _NAMED.search(text or "")) and re.match(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:stell|mach|setz|start|\w+timer)", text, re.IGNORECASE) and m["n"].lower() not in ("den", "die", "der", "ein", "einen", "zwei", "drei") \
            and (seconds := ctx.core._parse_duration_seconds(text.lower())) and 0 < seconds <= 86400 and not re.search(r"\b(?:länger|kürzer|mehr|weniger|um|den|meinen)\b", text, re.IGNORECASE):
        name = m["n"][:1].upper() + m["n"][1:]
        return ctx.core._try_timer_command(f"Timer {ctx.core._format_duration(seconds)} für {name}"), None
    if (m := _LONGER.match(text or "")) and re.search(r"timer|wecker|\bnoch\b", import_module("app.skills.004_never_mind").last_reply(ctx.person_name), re.IGNORECASE):
        if said := longer(m["d"]):
            return said, None
    if _PAUSE.search(text or ""):
        return "Anhalten kann ich einen Timer nicht, nur stoppen oder verlängern.", None
    # „und noch einen auf 5“
    if (m := re.match(r"^\W*(?:und\s+)?(?:stell\w*\s+)?noch\s+einen?\s+(?:timer\s+)?(?:auf|für|von|über)\s+(?P<d>[\wäöüß]+)(?P<u>\s+(?:sekunden?|minuten?|stunden?|min))?(?P<l>\s+für\s+(?:(?:den|die|das)\s+)?[\wäöüß-]{3,})?\W*$", text or "", re.IGNORECASE)) \
            and re.search(r"timer|minute|stunde", import_module("app.skills.004_never_mind").last_reply(ctx.person_name), re.IGNORECASE):
        return ctx.core._try_timer_command(f"Stell einen Timer auf {m['d']}{m['u'] or ' Minuten'}{m['l'] or ''}"), None
    parts = _TWO.split(text or "")
    if 2 <= len(parts) <= 4 and all(ctx.core._parse_duration_seconds(p.lower()) for p in parts):
        said = [ctx.core._try_timer_command(p if re.search(r"timer", p, re.IGNORECASE) else f"Timer {p}") for p in parts]
        return " ".join(re.sub(r"\s*Ich melde mich.*$", "", s) for s in said if s) or None, None
    if _BARE.match(text or "") and re.search(r"\btimer\b|^Okay, noch \d", import_module("app.skills.004_never_mind").last_reply(ctx.person_name), re.IGNORECASE):
        text = "Timer Status"
    if said := ctx.core._try_timer_command(text):
        return said, None
    if re.match(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:stopp?|beende|lösch|brich)\w*\b", text or "", re.IGNORECASE) and re.search(r"\b[\wäöüß-]*timer\b", text, re.IGNORECASE):
        from app.api.routers.timer import get_timer_status
        words = [w for w in re.findall(r"[\wäöüß]{3,}", text.lower()) if w not in ("stopp", "stop", "stoppe", "beende", "lösche", "lösch", "brich", "den", "die", "das", "für", "timer", "bitte", "erika")]
        rows = [t for t in get_timer_status().get("timers") or [] if not t.get("finished")]
        hit = [t for t in rows if any(w in str(t.get("label") or "").lower() for w in words)]
        if len(hit) == 1:                      # „Stopp den Tee Timer“, getrennt geschrieben
            from app.api.routers.timer import cancel_timer_by_id
            cancel_timer_by_id(hit[0]["id"])
            return f"Timer „{hit[0].get('label')}“ gestoppt.", None
        return ("Den Timer finde ich nicht. Es laufen: " + ", ".join(str(t.get("label")) for t in rows[:5]) + "." if rows else "Es läuft gerade kein Timer."), None
    return None, None


SKILL = Skill(name="timer", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
