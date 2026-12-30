"""„Nein, doch nicht“ und „mach 7 draus“ direkt nach einer Aktion.

Das Sprachmodell sagte „dann streiche ich den Käse wieder“, auf der Liste stand er weiter."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from importlib import import_module

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
WITHIN = timedelta(minutes=3)
_UNDO = re.compile(r"^\W*(?:(?:ach|oh|nein|nee|ne|nö|halt|stopp|moment|quatsch|sorry|erika)\b\W*)*(?:doch\s+(?:lieber\s+)?nicht\b|vergiss\s+(?:es|das)\b|lass\s+(?:es|das|mal|gut)\b"
                   r"|das\s+war\s+falsch\b|(?:mach|nimm)\s+(?:das|es|den|die)?\s*(?:wieder\s+)?(?:rückgängig|weg|runter)\b"
                   r"|(?:streich|lösch)\w*\s+(?:das|es|den|die)?\s*(?:wieder)?\W*$|brauch\w*\s+(?:ich|wir)\s+doch\s+nicht\b|doch\s+kein\w*\s+(?:wecker|timer|erinnerung)\b)", _I)
_OTHER = re.compile(r"^\W*(?:(?:ach|nein|nee|ne|halt|doch|lieber|besser|eher|mach|mache|stell|bitte|erika)\b\W*)*(?:auf\s+)?(?P<n>\d+|[a-zäöü]+)\s*(?P<u>sekunden?|minuten?|min|stunden?)?\s*(?:draus|daraus)?\W*$", _I)
_HINT = re.compile(r"\b(?:nein|nee|doch|lieber|besser|eher|draus|daraus)\b", _I)


def last_reply(person: str | None) -> str:
    """Erikas letzter Satz an die Person, wenn er höchstens drei Minuten alt ist."""
    from app.database.db import get_connection
    with get_connection() as conn:
        row = conn.execute("SELECT role, message FROM conversation_messages WHERE lower(coalesce(person_name,''))=lower(?) AND created_at>=? "
                           "ORDER BY id DESC LIMIT 1", (person or "", (datetime.now(timezone.utc) - WITHIN).isoformat())).fetchone()
    return str(row["message"]) if row and row["role"] == "assistant" else ""


def _newest_timer() -> dict | None:
    from app.api.routers.timer import get_timer_status
    timers = [t for t in get_timer_status().get("timers") or [] if not t.get("finished")]
    return max(timers, key=lambda t: t["id"]) if timers else None


def _drop_reminder(person: str | None, light: bool) -> bool:
    from app.database.db import get_connection
    since = (datetime.now(timezone.utc) - WITHIN).isoformat()
    with get_connection() as conn:
        row = conn.execute(f"SELECT id FROM reminders WHERE notified=0 AND dismissed=0 AND created_at>=? AND light_command IS {'NOT ' if light else ''}NULL "
                           "AND lower(coalesce(person_name,''))=lower(?) ORDER BY id DESC LIMIT 1", (since, person or "")).fetchone()
        if row:
            conn.execute("UPDATE reminders SET dismissed=1 WHERE id=?", (row["id"],))
    return bool(row)


def undo(said: str, person: str | None) -> str | None:
    if m := re.match(r"Auf die Einkaufsliste gesetzt: (.+)\.$", said.strip()):
        from app.services.sync_service import delete_item, list_items
        gone = []
        items = list_items() or []
        for name in m.group(1).split(", "):
            hits = [i for i in items if str(i.get("text") or "").strip().casefold() == name.strip().casefold()]
            if hits:
                delete_item(hits[-1]["id"])
                gone.append(name.strip())
        return f"Okay, {' und '.join(gone)} {'steht' if len(gone) == 1 else 'stehen'} nicht mehr auf der Liste." if gone else None
    if re.match(r"(?:Licht(?:er gesetzt:)? .+|Alle Lichter .+)\.$", said.strip()):
        from app.services import light_memory
        return light_memory.restore()           # „Licht Flur auf 100%.“ — „doch nicht“
    if re.match(r"(?:Timer|Wecker)\b.*\b(?:gestellt|läuft)\b", said):
        from app.api.routers.timer import cancel_timer_by_id
        if not (t := _newest_timer()):
            return None
        cancel_timer_by_id(t["id"])
        return "Okay, der Wecker ist wieder aus." if said.startswith("Wecker") else "Okay, der Timer ist wieder aus."
    if re.match(r"(?:Erinnerung\b.*angelegt|Ich erinnere dich)", said):
        return "Okay, die Erinnerung ist wieder gelöscht." if _drop_reminder(person, False) else None
    if re.match(r"Okay, (?:ich führe den Lichtbefehl|.*schalte ich ebenfalls)", said):
        return "Okay, dann bleibt das Licht, wie es ist." if _drop_reminder(person, True) else None
    if m := re.match(r"Eingetragen(?: für [\wäöü]+)?: .+ für .+, (?:je )?\d+ Punkte?\.", said.strip()):
        return import_module("app.skills.155_chores").take_back(said.strip()) if m else None
    if re.match(r"Okay, sobald .+ fertig ist, fährt", said):
        from app.modules.watches import robot_after
        return "Okay, der Auftrag für danach ist gestrichen." if robot_after.take_back(person) else None
    if re.match(r"Termin\b.*eingetragen|Verschoben: |Gelöscht: ", said):
        from app.modules.calendar import change
        return change.undo(person)
    return None


def change_timer(text: str, said: str, core) -> str | None:
    """„mach 7 draus“, „nein, 10 Minuten“ nach „Timer für Eier auf 5 Minuten gestellt“."""
    before = re.match(r"Timer\b.*?\b(?:auf|über)\s+\S+\s+(?P<u>Sekunden?|Minuten?|Stunden?)\b", said)
    m = _OTHER.match(text)
    if not before or not m or not (_HINT.search(text) or m["u"]):
        return None
    from app.services.time_parse_de import number_from_word
    n = float(m["n"]) if m["n"].isdigit() else number_from_word(m["n"].lower())
    unit = (m["u"] or before["u"]).lower()
    seconds = int((n or 0) * (3600 if unit.startswith("stund") else 1 if unit.startswith("sek") else 60))
    old = _newest_timer()
    if not 0 < seconds <= 86400 or not old:
        return None
    from app.api.routers.timer import cancel_timer_by_id, set_timer
    named = not re.match(r"^\d|^Timer \d", str(old.get("label") or "")) and "Minute" not in str(old.get("label"))
    label = old["label"] if named else core._format_duration(seconds)
    if not set_timer({"duration_seconds": seconds, "label": label}).get("ok"):
        return None
    cancel_timer_by_id(old["id"])
    return f"Timer{f' für {label}' if named else ''} auf {core._format_duration(seconds)} gestellt."


_NEW_TIME = re.compile(r"\b(?:draus|daraus|doch|lieber|besser|verschieb\w*|änder\w*|verleg\w*)\b", _I)


def change_time(text: str, said: str, person: str | None, core) -> str | None:
    """„doch lieber um 8“ nach dem Wecker, „nein, in zwei Stunden“ nach einer Erinnerung. Vorher blieb der alte stehen."""
    from app.services import time_parse_de as tp
    alarm = re.match(r"Wecker\b.*\bgestellt", said)
    if not alarm and not re.match(r"(?:Erinnerung\b.*angelegt|Ich erinnere dich)", said):
        return None
    if (m := re.match(r"^\W*(?:(?:ach|nein|doch|lieber|bitte)\W+)*(?:mach|nimm|stell)\w*\s+(?:(?:da|lieber|doch|bitte)\s+)*(?P<n>[a-zäöü]+|\d{1,2})(?:\s+uhr)?\s+dr?aus\W*$", text, _I)):
        text = f"lieber um {m['n']}"          # „Mach sieben draus“
    when, seconds = tp.parse_when(text), tp.parse_duration_seconds(text)
    if when.unsupported or when.at is None and not seconds:
        return None
    if alarm:
        rest = " ".join(_HINT.sub(" ", re.sub(r"[.!,]", " ", text)).split())
        return core._move_timer(f"verschieb den Wecker {rest}") if when.at is not None else None
    from app.database.db import get_connection
    with get_connection() as conn:
        row = conn.execute("SELECT id, text, fire_at FROM reminders WHERE notified=0 AND dismissed=0 AND light_command IS NULL AND created_at>=? "
                           "AND lower(coalesce(person_name,''))=lower(?) ORDER BY id DESC LIMIT 1",
                           ((datetime.now(timezone.utc) - WITHIN).isoformat(), person or "")).fetchone()
        if not row:
            return None
        now = tp.now_local()
        at = now + timedelta(seconds=seconds) if when.at is None else when.at
        if when.at is not None and not re.search(r"\b(?:heute|(?:über)?morgen|\w+tag|mittwoch|sonnabend|\d{1,2}\.\s*\d)", text, _I):        # nur die Uhrzeit geändert → Tag bleibt
            old = datetime.fromisoformat(row["fire_at"]).astimezone(now.tzinfo)
            # „um 11“ am anderen Tag ist 11 Uhr, nicht die nächste passende Uhrzeit von jetzt aus
            if old.date() != now.date():
                at = tp.parse_when(text, old.replace(hour=0, minute=0, second=0, microsecond=0)).at or at.replace(year=old.year, month=old.month, day=old.day)
        if at <= now:
            return None
        from app.services import reminder_words
        reminder_words.move(conn, dict(row), at.astimezone(timezone.utc).isoformat())
    return f"Okay, ich erinnere dich {tp.describe_when(at)} an: {row['text']}."


def _handle(ctx: SkillContext):
    text = ctx.message or ""
    if len(text.split()) <= 10 and re.search(r"\d", text) and _NEW_TIME.search(text) and "?" not in text \
            and (new := re.match(r"Termin '(.+?)' wurde für \w+, (\d+\.\d+)\.", last_reply(ctx.person_name))):
        from app.modules.calendar import change          # „Doch lieber um 16 Uhr“ direkt nach dem Eintragen
        when = " ".join(_HINT.sub(" ", re.sub(r"[.!,]+(?=\s|$)", " ", re.sub(r"^.*?(?=\b(?:auf|um|nach|am)\b)", "", text, flags=_I))).split())
        when = re.sub(r"^\W*(?:mach|stell|änder)\w*\s+", "", when, flags=_I)      # „Mach daraus 15 Uhr“
        if re.match(r"\W*(?:erika\W+)?(?:verschieb|verleg)", text, _I) or not when:
            return None, None
        return change.handle(f"Verschieb {new[1]} am {new[2]}. auf {re.sub(r'^(?:auf|um|nach)\s+', '', when, flags=_I)}", ctx.person_name), None
    if len(text.split()) > 12 or text.rstrip().endswith("?"):
        return None, None
    if len(text.split()) <= 7 and _HINT.search(text) and (moved := change_time(text, last_reply(ctx.person_name), ctx.person_name, ctx.core)):
        return moved, None
    is_undo = _UNDO.search(text)
    if not is_undo and not _OTHER.match(text):
        return None, None
    said = last_reply(ctx.person_name)
    done = (undo(said, ctx.person_name) if is_undo else change_timer(text, said, ctx.core)) if said else None
    if not done and re.match(r"^\W*(?:(?:ach|egal|nein|erika)\W+)*vergiss\s+(?:es|das)(?:\s+(?:wieder|einfach))?\W*$", text, _I):
        return "Okay, schon vergessen.", None
    return done, None


SKILL = Skill(name="never_mind", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
