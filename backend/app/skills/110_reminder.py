"""Erinnerungen anlegen/auflisten/löschen.

Auch „In einer halben Stunde muss ich los, sag mir Bescheid“: Gemma versprach das, ohne etwas anzulegen."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_TELL = re.compile(r"[\s,.]*(?:und\s+)?\b(?:(?:kannst|könntest)\s+du\s+(?:mir|uns)\s+(?:dann\s+|bitte\s+)*bescheid\s+(?:sagen|geben)|(?:sag|gib)e?\s+(?:mir|uns)\s+(?:(?:dann|bitte|mal|da)\s+)*bescheid|erinner\w*\s+(?:mich|uns)(?:\s+(?:dann|bitte|daran))*)\b\W*", _I)
_MUST = re.compile(r"\b(?:muss|müssen|soll|sollen|will|wollen)\s+(?:ich|wir)\b(?P<a>.*)$|\b(?:ich|wir)\s+(?:muss|müssen|soll|sollen|will|wollen)\b(?P<b>.*)$", _I)
_COND = re.compile(r"\b(?:wenn|sobald|falls|nicht)\b|\?\s*$", _I)


# „Sag mir um acht Bescheid, dann muss ich los“
_TELL_AT = re.compile(r"^\W*(?:erika\W+)?(?:sag|gib)e?\s+(?:mir|uns)\s+(?:bitte\s+)?(?P<t>(?:um|in|gegen|morgen|heute)\b.{1,30}?)\s+bescheid\W+(?:(?:dann|da|weil|denn)\s+)?(?P<r>.*\b(?:muss|müssen|will|wollen|soll|sollen)\b.*)$", _I)


def tell_me(text: str) -> str | None:
    """„In 30 Minuten muss ich los, sag mir Bescheid“ → „Erinnere mich in 30 Minuten an: Losgehen“"""
    from app.services import time_parse_de as T
    text = " ".join((text or "").split())
    if m := _TELL_AT.match(text):
        text = f"{m['t']} muss ich {re.sub(r'(?i)^.*?(?:muss|müssen|will|wollen|soll|sollen) (?:ich |wir )?|^(?:ich|wir) | (?:muss|müssen|will|soll)$', '', m['r'].strip(' .!'))}, sag mir Bescheid"
    if not _TELL.search(text) or _COND.search(text):
        return None
    rest = _TELL.sub(" ", text).strip(" ,.!")
    m = _MUST.search(rest)
    if not m:
        return None
    what = re.sub(r"\s{2,}", " ", T.strip_time_expressions(m["a"] or m["b"])).strip(" ,.!")
    when = " ".join(rest[:m.start()].split()) or rest
    if m["b"]:
        when = rest
    if not what:
        return None
    what = "Losgehen" if re.fullmatch(r"los(?:fahren|gehen)?|weg|gehen", what, _I) else what[:1].upper() + what[1:]
    return f"Erinnere mich {when[:1].lower() + when[1:]} an {what}" if not m["b"] else None


_WASTE = re.compile(r"\b(?:erinner\w*)\s+(?:mich|uns)\b.*\b(?:\w*müll|\w*tonnen?|müllabfuhr)\W*$", _I)


def _waste(text: str) -> str | None:
    """„Erinnere mich an den Müll“: Mit Abfuhrkalender macht Erika das schon von selbst."""
    from app.services import equipment
    cfg = equipment.config()
    push = (cfg.get("waste") or {}).get("push_notifications") or {}
    if not _WASTE.search(text) or not equipment.waste(cfg) or not push.get("enabled") or re.search(r"\bnicht\b|\d|\b(?:morgen|heute|montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)\b", re.sub(r"\bjede\w*\s+\w+", "", text), _I):
        return None
    return f"Das mache ich schon: Am Abend vor jeder Abholung melde ich mich um {push.get('notify_time') or '18:00'} Uhr."


def _handle(ctx: SkillContext):
    if said := _waste(" ".join((ctx.message or "").split())):
        return said, None
    return ctx.core._try_reminder_command(tell_me(ctx.captured) or ctx.captured, ctx.person_name), None


SKILL = Skill(name="reminder", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
