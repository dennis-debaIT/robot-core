"""„Sag Martina, dass das Essen fertig ist“ / „Schick Lina eine Nachricht: Komm bitte runter“.

Die Nachricht erscheint auf dem Display und als Mitteilung auf dem Handy der Person."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_START = (r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest|würdest)\s+du\s+)?(?:bitte\s+|mal\s+)*"
          r"(?:sag\w*|richt\w*|schick\w*|schreib\w*|send\w*|teil\w*|gib\w*)\s+(?:bitte\s+|mal\s+|doch\s+|der\s+|dem\s+)*")
_REST = (r"(?:\s+(?:bitte|mal|doch))*(?:\s+(?:(?:eine?|ne)\s+(?:kurze\s+)?)?(?:nachricht|mitteilung|push\w*))?"
         r"(?:\s+(?:aus|mit|bescheid))?(?:\s*,?\s+(?P<dass>dass)\s+|\s*[,:]\s*|\s+(?=(?:er|sie|es|ich|wir|das\s+essen|komm\w*|bring\w*|ruf\w*)\s+\S))(?P<text>\S.*)$")
# Endet mit dem Tätigkeitswort: „ich später komme“ → „ich komme später“
_SUBJECT = re.compile(r"^(?P<s>(?:der|die|das|mein\w*|unser\w*)\s+(?-i:[A-ZÄÖÜ])[\wäöüß-]+|ich|wir|er|sie|es|das|[A-ZÄÖÜ][a-zäöüß]+)\s+(?P<mid>.+\s)?(?P<v>[\wäöüß]+)$", _I)
_LOWER_NOUN = re.compile(r"^(?:der|die|das|mein\w*|unser\w*)\s+[a-zäöüß]")
_PREFIX = re.compile(r"^(?P<p>zurück|los|weg|heim|vorbei|rein|raus|runter|hoch|an|ab|auf|aus|ein|mit|vor|nach|her|hin)(?P<v>[a-zäöüß]{3,}(?:e|t|en))$", _I)
_NO_PREFIX = re.compile(r"^(?:antwort|arbeit|einig|abend|heirat|vorder|hinder|herrsch|anker)", _I)


def main_clause(text: str) -> str:
    """Nebensatz nach „dass“ in einen Hauptsatz drehen; klappt es nicht, bleibt „…, dass …“."""
    t = " ".join(text.split()).strip(" .!")
    m = _SUBJECT.match(t)
    if _LOWER_NOUN.match(t):                   # klein getippt: „der schornsteinfeger am 12. kommt“
        head, rest = t.split(" ", 1)
        m = _SUBJECT.match(f"{head} {rest[:1].upper()}{rest[1:]}")
    if not m or "," in t:
        return f"Es geht darum, dass {t}."
    verb, tail = m["v"], ""
    if (p := _PREFIX.match(verb)) and not _NO_PREFIX.match(verb):
        verb, tail = p["v"], " " + p["p"]
    out = f"{m['s']} {verb} {(m['mid'] or '').strip()}".strip() + tail
    return out[0].upper() + out[1:] + ("" if out.endswith(".") else ".")


def parse(text: str, names: list[str], speaker: str | None = None) -> tuple[str, str] | None:
    q = " ".join((text or "").split())
    for name in sorted(names, key=len, reverse=True):
        if name.lower() == (speaker or "").lower():
            continue
        m = re.match(_START + rf"(?:an\s+)?{re.escape(name)}" + _REST, q, _I)
        if not m or q.endswith("?") and not re.match(r"\W*(?:erika\W+)?(?:kannst|könntest|würdest)", q, _I):
            continue
        body = m["text"].strip().rstrip("?")
        if m["dass"]:
            said = main_clause(body)
            if re.match(r"(?:er|sie)\s+soll\b", said, _I):       # „Sag Lina, dass sie den Tisch decken soll“ hieß bei ihr „Sie soll …“
                said = re.sub(r"\b(?:sein|ihr)(e[nmrs]?)?\b", r"dein\1", re.sub(r"^(?:er|sie)\s+soll\b", "Du sollst", said, flags=_I))
            return name, said
        body = body.strip("„“\"' ")
        if re.match(r"(?:er|sie)\s+soll\b", body, _I):                                 # „Sag Max, er soll sein Zimmer aufräumen“
            body = re.sub(r"\b(?:sein|ihr)(e[nmrs]?)?\b", r"dein\1", re.sub(r"^(?:er|sie)\s+soll\b", "Du sollst", body, flags=_I))
        return name, body[:1].upper() + body[1:] + ("" if body[-1:] in ".!?" else ".")
    return None


def deliver(person: str, sender: str | None, text: str) -> None:
    from datetime import datetime, timezone
    from app.database.db import get_connection
    from app.services.notification_service import NotificationService
    quiet = 0 if NotificationService._is_within_announce_window() else 1
    now = datetime.now(timezone.utc).isoformat()
    line = f"Nachricht{f' von {sender}' if sender else ''}: {text}"
    with get_connection() as conn:
        # Wie bei Aufträgen: steht am Display, den Push macht die Benachrichtigung
        conn.execute("INSERT INTO reminders(text, fire_at, person_name, notified, dismissed, created_at, quiet) VALUES (?,?,?,1,0,?,?)",
                     (line[:240], now, person, now, quiet))
    NotificationService().create_manual_notification(text[:400], entity_id="person_message", quiet=True, channel="reminders", person=person,
                                                     title=f"💬 {f'{sender} an ' if sender else 'An '}{person}")


# „Sag allen, dass das Essen fertig ist“, „Mach eine Durchsage: Essen ist fertig“
_EVERYONE = re.compile(_START + r"(?:an\s+)?(?:uns\s+)?(?:allen?|jedem|der\s+(?:ganzen\s+)?familie)(?:\s+anderen)?" + _REST, _I)
_ANNOUNCE = re.compile(r"^\W*(?:erika\W+)?(?:(?:bitte|kannst\s+du)\s+)*(?:mach\w*\s+)?(?:bitte\s+)?(?:eine\s+)?durchsage\s*(?:,?\s*(?P<dass>dass)\s+|\s*[,:]\s*)(?P<text>\S.*)$", _I)


def everyone(text: str) -> str | None:
    q = " ".join((text or "").split())
    m = _EVERYONE.match(q) or _ANNOUNCE.match(q)
    if not m or q.endswith("?"):
        return None
    body = m["text"].strip(" „“\"'")
    return main_clause(body) if m["dass"] else body[:1].upper() + body[1:] + ("" if body[-1:] in ".!?" else ".")


def _handle(ctx: SkillContext):
    if text := everyone(ctx.message):
        others = [n for n in ctx.core._person_names() if n.lower() != (ctx.person_name or "").lower()]
        if not others:
            return None, None
        for name in others:
            deliver(name, ctx.person_name, text)
        listed = others[0] if len(others) == 1 else ", ".join(others[:-1]) + f" und {others[-1]}"
        return f"Ist unterwegs an {listed}: „{text}“", None
    hit = parse(ctx.message, ctx.core._person_names(), ctx.person_name)
    if not hit:
        return None, None
    person, text = hit
    deliver(person, ctx.person_name, text)
    return f"Ist unterwegs an {person}: „{text}“", None


SKILL = Skill(name="tell_person", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
