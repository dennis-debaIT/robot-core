"""„Gib mir das Morgenbriefing“, „Wie wird mein Montag?“, „Kann ich morgen ausschlafen?“, „Mit wem treffe ich mich morgen?“

Das Sprachmodell erfand darauf einen Zahnarzttermin und ein Treffen (26.12.2026). Der Überblick kommt jetzt immer aus den Daten."""
from __future__ import annotations

import importlib
import re
from datetime import date, datetime, timedelta
from typing import Any

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_WD = r"montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag"
_D = rf"(?:heute|morgen|übermorgen|(?:am\s+)?(?:{_WD}))"
_ASK = re.compile(rf"\b(?:(?:morgen|tages|abend)?-?briefing|(?:tages|morgen)(?:überblick|übersicht|vorschau|bericht|programm)|lagebericht)\b"
                  rf"|\b(?:überblick|übersicht)\s+(?:über|für|zu)\s+(?:(?:den|meinen|unseren|heutigen|morgigen)\s+)*(?:tag|heute|morgen|übermorgen|{_WD})\b"
                  rf"|\bwie\s+(?:sieht|wird)\s+(?:(?:mein|unser|der)\s+)?(?:(?:heutige|morgige)\s+)?(?:tag\s+(?:(?:heute|morgen|übermorgen|am\s+(?:{_WD}))\s*)?(?:aus)?|(?<=mein )(?:{_WD})(?:\s+aus)?|(?<=unser )(?:{_WD})(?:\s+aus)?)\W*$"
                  rf"|\bwas\s+(?:muss|sollte)\s+ich\s+(?:über\s+|für\s+)?{_D}\s+wissen\b"
                  rf"|\bbereite?\s+mich\s+(?:bitte\s+)?auf\s+(?:den\s+(?:morgigen\s+)?)?(?:heute|morgen|übermorgen|tag|{_WD})\s+vor\b|\berzähl\w*\s+(?:mir\s+)?(?:von|über|was\s+über)\s+(?:mein\w*|unser\w*)\s+(?:tag|{_WD})\b"
                  rf"|\bwas\s+erwartet\s+(?:mich|uns)\s+{_D}\W*$", _I)
_NOT = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:schalt|stell)\w*\b|\b(?:wann|nicht|kein\w*|ein\s*schalt\w*|aus\s*schalt\w*|abschalt\w*|deaktivier\w*|aktivier\w*|einstell\w*|was\s+ist\s+(?:ein|das)|gestern|woche|erinner\w*|jeden|täglich|um\s+\d+)\b", _I)

# Fragen, die allein der Kalender beantwortet
_SLEEP = re.compile(rf"\bkann\s+ich\s+{_D}\s+(?:mal\s+|lange\s+)?(?:ausschlafen|länger\s+schlafen|lange\s+schlafen)\b|\bmuss\s+ich\s+{_D}\s+(?:früh|zeitig)\s+(?:raus|aufstehen|los)\b", _I)
_MEET = re.compile(rf"\b(?:mit\s+wem|wen)\s+(?:treffe\s+ich(?:\s+mich)?|treffen\s+wir(?:\s+uns)?|bin\s+ich|sind\s+wir)\s+(?:mich\s+|uns\s+)?{_D}(?:\s+verabredet)?\W*$|\btreffe\s+ich\s+(?:mich\s+)?{_D}\s+(?:jemanden|mit\s+jemandem)\b", _I)
_LOAD = re.compile(rf"\b(?:werde|habe?)\s+ich\s+{_D}\s+(?:viel|sehr\s+viel|wieder\s+viel)\s+(?:stress|zu\s+tun|vor|los)\b|\b(?:ist|wird)\s+{_D}\s+(?:ein\s+)?(?:\w+\s+)?(?:voll\w*|stressig\w*|ruhig\w*|entspannt\w*|frei\w*|anstrengend\w*)(?:\s+tag)?\W*$"
                   rf"|\b(?:habe?\s+ich|haben\s+wir)\s+{_D}\s+(?:frei|zeit)\W*$|\bwas\s+ist\s+{_D}\s+(?:alles\s+|so\s+|bei\s+(?:mir|uns)\s+)*los\W*$", _I)
_FIRST = re.compile(rf"\b(?:mein|unser)\s+erster\s+termin\s+{_D}\W*$|\bwann\s+(?:habe?\s+ich|haben\s+wir)\s+{_D}\s+(?:den\s+ersten|meinen\s+ersten)\s+termin\b", _I)


# „Wie war mein Tag gestern?“ — das Modell erfand Besprechungen und Autofahrten
_PAST = re.compile(r"\bwie\s+war\s+(?:(?:mein|unser)\s+(?:gestriger\s+)?tag(?:\s+gestern)?|gestern\s+(?:mein|unser)\s+tag|(?:mein|unser)\s+gestern)\W*$|\bwas\s+(?:habe\s+ich|haben\s+wir)\s+gestern\s+(?:alles\s+|so\s+)*(?:gemacht|erlebt|getan)\W*$", _I)


def _yesterday(now: datetime) -> str:
    day, ask = now.date() - timedelta(days=1), "Wie der Tag für dich war, weiß ich nicht. Erzähl gern."
    rows = None if _cal()._none_there() else _cal().fetch(day, day)
    if rows:
        return f"Gestern stand im Kalender: {_listed(rows, now.date())} {ask}"
    return f"{'Gestern stand nichts im Kalender. ' if rows is not None else ''}{ask}"


def _cal() -> Any:
    return importlib.import_module("app.skills.061_calendar_ask")


def _label(day: date, today: date) -> str:
    near = {0: "Heute", 1: "Morgen", 2: "Übermorgen"}.get((day - today).days)
    return near or f"Am {_cal()._DAYS[day.weekday()]}, dem {day.day}.{day.month}.,"


def _rows(day: date, now: datetime) -> list[dict[str, Any]] | None:
    rows = _cal().fetch(day, day)
    return None if rows is None else [r for r in rows if not r["end"] or r["end"] > now.replace(tzinfo=None)]


def _listed(rows: list[dict[str, Any]], today: date) -> str:
    return _cal().spoken(rows, today, one_day=True)


def _from_calendar(text: str, day: date, now: datetime) -> str | None:
    sleep, meet, first = _SLEEP.search(text), _MEET.search(text), _FIRST.search(text)
    if not (sleep or meet or first or _LOAD.search(text)):
        return None
    if said := _cal()._none_there():
        return said
    rows, name = _rows(day, now), _label(day, now.date())
    if rows is None:
        return "Der Kalender antwortet gerade nicht vollständig. Versuch es gleich noch einmal."
    timed = [r for r in rows if r["time"] and r["day"] == day]
    if sleep or first:
        if not timed:
            return f"{name} steht nichts mit Uhrzeit im Kalender." + (" Von den Terminen her kannst du ausschlafen." if sleep else "")
        entry = f"{name} steht als Erstes im Kalender: {_listed(timed[:1], now.date())}"
        return entry if first else f"{'Von den Terminen her kannst du ausschlafen.' if timed[0]['time'] >= '10:00' else 'Eher früh aufstehen.'} {entry}"
    if not rows:
        return f"{name} steht nichts im Kalender."
    if meet:
        from app.brain.reply_guard import _MEETING_KNOWN
        names = {n.lower() for n in _cal()._people()}
        people = [r for r in rows if _MEETING_KNOWN.search(r["title"]) or re.search(r"\bmit\b", r["title"], _I) or names & set(re.findall(r"[\wäöüß]+", r["title"].lower()))]
        if not people:
            return f"{name} steht keine Verabredung im Kalender, nur: {_listed(rows, now.date())}"
        rows = people
    count = f"{len(rows)} Einträge" if len(rows) > 1 else "nur ein Eintrag" if not meet else "ein Eintrag"
    return f"{name} {'stehen' if len(rows) > 1 else 'steht'} {count} im Kalender: {_listed(rows, now.date())}"


def _facts_for(day: date, now: datetime) -> list[str]:
    """Wetter und Kalender für einen Tag nach morgen."""
    from app.modules.weather.context import _day
    from app.modules.weather.router import get_weather_display
    out, name = [], _label(day, now.date())
    data = get_weather_display()
    days = (data.get("forecast_days") or []) if isinstance(data, dict) and not data.get("error") and data.get("enabled") is not False else []
    for d in days:
        # „Montag, 28. Dez“
        if f", {day.day:02d}." in str((d or {}).get("date") or "") and str(d.get("label") or "") == _cal()._DAYS[day.weekday()] and (line := _day(d, "")):
            out.append(f"Wetter {name[:1].lower()}{name[1:].rstrip(',')}{line}.")
    if not _cal()._none_there() and (rows := _rows(day, now)) is not None:
        out.append(f"{name} steht {'im Kalender: ' + _listed(rows, now.date()) if rows else 'nichts im Kalender.'}")
    return out


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if len(text.split()) > 14:
        return None, None
    from app.services import household_plans, summary_service
    from app.services.situation_service import now_local
    now, name = now_local(), (ctx.person_name or "").strip()
    today = now.date()
    if _PAST.search(text) and "gest" in text.lower():
        return _yesterday(now), None
    # „Morgen“ in „Guten Morgen“ meint keinen Tag
    day = household_plans.single_day(re.sub(r"\b(?:guten\s+morgen|heute\s+(?:morgen|früh))\b", "heute" if "heute" in text.lower() else " ", text, flags=_I), today)
    if day and (said := _from_calendar(text, day, now)):
        return said, None
    if not _ASK.search(text) or _NOT.search(text):
        return None, None
    # Abends ist der Tag gelaufen, dann zählt morgen
    if re.search(r"\bmorgigen?\b", text, _I) or day is None and now.hour >= 18 and not re.search(r"\bheut\w*\b", text, _I):
        day = today + timedelta(days=1)
    day = day or today
    ahead = (day - today).days
    facts = (summary_service.collect(name, summary_service._BRIEFING_TYPES) if ahead == 0 else summary_service.tomorrow_facts() if ahead == 1 else _facts_for(day, now))
    hello = "Guten Morgen" if now.hour < 11 else "Guten Tag" if now.hour < 18 else "Guten Abend"
    hello += f" {name}." if name else "."
    return f"{hello} " + (" ".join(facts) if facts else f"{_label(day, today)} habe ich keine Angaben zu Wetter oder Terminen."), None


SKILL = Skill(name="day_briefing", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
