"""„Ab wann kann ich Feuerwerk kaufen?“ — das Modell nannte am 27.12.2026 „ab dem 31.“ und offene Läden „am 29. oder 30.“.

Verkauf in Deutschland: 29. bis 31. Dezember, ab dem 28., wenn einer dieser Tage ein Sonntag ist. Zünden: 31. Dezember und 1. Januar."""
from __future__ import annotations

import re
from datetime import date, timedelta

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_WHAT = re.compile(r"\b(?:\w*feuerwerk\w*|böller\w*|silvesterrakete\w*|raketen|knaller|silvesterknaller)\b", _I)
_BUY = re.compile(r"\b(?:kauf\w*|verkauf\w*|gekauft|erhältlich|gibt\s+es|besorgen|holen)\b", _I)
_LIGHT = re.compile(r"\b(?:zünden|anzünden|abbrennen|abfeuern|böllern|knallen|schießen|abschießen|starten|steigen\s+lassen)\b", _I)
_ASK = re.compile(r"\b(?:wann|darf|dürfen|kann|können|erlaubt|schon|welche\w*\s+tag\w*|wie\s+lange)\b", _I)
_NOT = re.compile(r"\b(?:österreich|schweiz|dänemark|niederlande|holland|polen|frankreich|usa|wo|erinner\w*|liste|notier\w*|kostet|kosten|teuer|sehen|anschauen)\b", _I)
_DAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")


def sale_start(year: int) -> date:
    days = [date(year, 12, d) for d in (29, 30, 31)]
    return days[0] - timedelta(days=1) if any(d.weekday() == 6 for d in days) else days[0]


def answer(text: str, today: date) -> str | None:
    if len(text) > 110 or not _WHAT.search(text) or not _ASK.search(text) or _NOT.search(text):
        return None
    if _LIGHT.search(text):
        return "Zünden darf man Silvesterfeuerwerk nur am 31. Dezember und am 1. Januar, und nur ab 18. Manche Orte haben eigene Verbotszonen, das steht bei deiner Gemeinde."
    if not _BUY.search(text):
        return None
    first = sale_start(today.year)
    last = date(today.year, 12, 31)
    tail = " Verkauft wird nur an Erwachsene. Wunderkerzen und Knallerbsen gibt es das ganze Jahr."
    if first <= today < last:
        return f"Schon jetzt, noch bis Silvester. Los ging es am {first.day}. Dezember.{tail}"
    if today == last:
        return f"Heute ist der letzte Tag, danach erst wieder Ende nächsten Jahres.{tail}"
    when = "morgen" if (first - today).days == 1 else f"{_DAYS[first.weekday()]}, dem {first.day}. Dezember"
    return f"Ab {when}, bis einschließlich Silvester.{tail}"


def _handle(ctx: SkillContext):
    from app.services.situation_service import now_local
    return answer(" ".join((ctx.message or "").split()), now_local().date()), None


SKILL = Skill(name="new_year", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
