"""Eindeutige Aufträge im Gesprächston sofort erledigen, ohne Sprachmodell.

„Wir brauchen noch Milch und Eier“, „ach und Butter auch“, „schreib dir auf, dass …“,
„ja bitte“ auf „Soll ich das Licht anmachen?“, „um 7“ auf „Um wie viel Uhr …?“,
„sag Bescheid, wenn der Dacia voll ist“. Läuft über dieselben Werkzeuge wie beim
Sprachmodell (gleiche Schalter im Admin, gleiches Protokoll). Was sich nicht sicher
auslesen lässt, geht weiter ans Sprachmodell.
"""
from __future__ import annotations

import re
from typing import Any

from app.brain import tool_select as ts
from app.skills.base import Skill, SkillContext

_ARTICLE = re.compile(r"^(?:noch\s+|auch\s+|wieder\s+|bitte\s+|mal\s+|etwas\s+)*(?:(?:ein|eine|einen|neue[ns]?|den|die|das)\s+)?", re.IGNORECASE)
_TRAIL = re.compile(r"(?:\s+(?:auch|bitte|noch|mal|wieder|dringend|heute|morgen|dann|für\s+\w+))+$", re.IGNORECASE)
_ROOM = re.compile(r"\b(?:im|in\s+der|in\s+dem|am|auf\s+der)\s+([A-ZÄÖÜa-zäöüß-]{3,})", re.IGNORECASE)
_REMIND_WHAT = re.compile(r"\b(?:an|daran,?\s*dass|dass)\s+(?P<x>.+?)(?:\s+(?:zu\s+)?erinner\w*)?\W*$", re.IGNORECASE)
_ASK_TIME = "Um wie viel Uhr soll ich dich erinnern?"


def _turns(person: str | None, current: str) -> list[dict[str, str]]:
    """Die letzten Sätze der Person und von Erika aus den vergangenen 10 Minuten (alt → neu)."""
    from datetime import datetime, timedelta, timezone

    from app.database.db import get_connection
    since = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    with get_connection() as conn:
        rows = conn.execute("SELECT role, message FROM conversation_messages WHERE created_at >= ?"
                            " AND lower(coalesce(person_name,''))=lower(?) ORDER BY id DESC LIMIT 6",
                            (since, person or "")).fetchall()
    out = [{"role": r["role"], "content": r["message"]} for r in reversed(rows)]
    if out and out[-1]["role"] == "user" and out[-1]["content"].strip() == current.strip():
        out.pop()
    return out


def _articles(text: str) -> list[str] | None:
    if re.search(r"\bwas hier genannt wird\b", text, re.IGNORECASE):
        return None                            # Nachfrage „setz das auch drauf“: die Zutaten liest das Modell heraus
    items = []
    for raw in re.split(r"\s*,\s*|\s+und\s+", text.strip(" .!")):
        item = _TRAIL.sub("", _ARTICLE.sub("", raw.strip())).strip(" .!")
        if not item:
            continue
        # Nebensatz oder Tätigkeit → kein Artikel
        if len(item.split()) > 4 or re.search(r"\b(?:zu|um|weil|dass|wenn|für|damit|wir|ich|du|es|das|dies|sie|ihn|ihm|dir|mir|alles|etwas|was)\b", item, re.IGNORECASE):
            return None
        items.append(item)
    return items or None


def arguments(tool: str, text: str, history: list[dict[str, str]]) -> dict[str, Any] | None:
    said, before = ts._last(history, "assistant"), ts._last(history, "user")
    if tool == "einkaufsliste_hinzufuegen":
        m = re.match(r"^\W*(?:ach\s+|erika\W+)?(?:wir|ich)\s+brauch\w*\s+(.+)$", text, re.IGNORECASE)
        m = m or re.match(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:setz|pack|schreib|tu|nimm)\w*\s+(?:bitte\s+|mal\s+|noch\s+)*(.+?)\s+"
                          r"(?:mit\s+|bitte\s+)?auf\s+(?:die|unsere)\s+(?:einkaufs)?liste\b", text, re.IGNORECASE)
        body = m.group(1) if m else re.sub(r"^\W*(?:ach\s+)?(?:und\s+)?", "", text) if ts._MORE.match(text) else None
        items = _articles(body) if body else None
        return {"artikel": items} if items else None
    if tool == "notiz_speichern":
        m = re.search(r"\b(?:dass|auf|:)\s*,?\s*(?:dass\s+)?(?P<x>\S.{3,})$", text, re.IGNORECASE)
        if not m:
            return None
        body = re.sub(r"^\W*dass\s+", "", m.group("x"), flags=re.IGNORECASE).strip(" .")
        body = body[:1].upper() + body[1:]
        words = [w for w in body.split() if w.lower() not in ("der", "die", "das", "ein", "eine", "dem", "den")]
        return {"titel": " ".join(words[:3]).strip(",.:"), "inhalt": body + "."}
    if tool == "erinnerung_setzen":
        from app.services import time_parse_de as tp
        full = text if ts.TRIGGERS["erinnerung_setzen"].search(text) else before
        what = _REMIND_WHAT.search(re.sub(r"\bkannst du\b|\bbitte\b", "", full, flags=re.IGNORECASE))
        when = tp.parse_when(full if full == text else f"{full.rstrip(' ?.!')} {text}")
        if not what or when.unsupported or when.at is None or when.at <= tp.now_local():
            return None
        topic = tp.strip_time_expressions(what.group("x")).strip(" ,.!?")
        topic = re.sub(r"^(?:den|die|das|der|dem)\s+", "", topic, flags=re.IGNORECASE)
        return {"text": topic[:1].upper() + topic[1:], "zeitpunkt": when.at.strftime("%Y-%m-%dT%H:%M")} if topic else None
    if tool == "licht_schalten":
        question = (re.findall(r"[^.!?]*\?", said) or [""])[-1]
        room = _ROOM.search(question)
        if not ts._YES.match(text) or not room:
            return None
        args: dict[str, Any] = {"lichter": [room.group(1)], "aktion": "aus" if re.search(r"\baus", question) else "an"}
        pct = re.search(r"(\d{1,3})\s*(?:%|prozent)", question, re.IGNORECASE)
        if pct:
            args["helligkeit_prozent"] = max(1, min(100, int(pct.group(1))))
        elif re.search(r"dimm", question, re.IGNORECASE):
            args["helligkeit_prozent"] = 30
        return args
    if tool == "erinnern_wenn":
        m = re.search(r"\b(?:wenn|sobald)\s+(?:der|die|das|mein|meine|unser|unsere)?\s*(?P<g>[\wäöüß-]+(?:\s+[\wäöüß-]+)?)\s+"
                      r"(?P<s>(?:voll|fertig)\w*)\b", text, re.IGNORECASE)
        if not m:
            return None
        name = re.sub(r"\s+(?:wieder|ganz|komplett|dann)$", "", m.group("g"), flags=re.IGNORECASE)
        if m.group("s").lower().startswith("voll"):
            return {"text": f"{name} ist voll geladen", "bedingung": "zustand", "geraet": f"{name} Akku", "vergleich": "über", "wert": "99"}
        return {"text": f"{name} ist fertig", "bedingung": "geraet_fertig", "geraet": name}
    return None


def _power(text: str) -> str | None:
    """„Wie viel Strom haben wir letzte Woche verbraucht?“ — rechnen kann Erika besser als ein Modell."""
    from app.brain.compact_prompt import _power_history
    # Das Werkzeug hängt eine Summenzeile an: die nehmen (aus genauen Werten), sonst die Tage addieren —
    # nie beides, das zählt doppelt.
    rows = _power_history(text)
    days = [r for r in rows if re.match(r"\s*(?:Mo|Di|Mi|Do|Fr|Sa|So)\w*\s+\d", r)]
    rows = [r for r in rows if re.match(r"\s*(?:Summe|Gesamt|Zusammen|Strom vom)", r, re.IGNORECASE)][:1] or days
    gap = re.search(r"nur für (\d+) von (\d+) Tagen", rows[0]) if rows else None
    listed = [r for r in _power_history(text) if re.search(r"\d{2}\.\d{2}\.\d{4}", r)]
    if not gap and len(listed) > 1 and 0 < (have := sum("kWh" in r for r in listed)) < len(listed):
        gap = {1: have, 2: len(listed)}         # „14.12.2026: keine Daten“ in der Woche

    def total(label: str) -> float | None:
        vals = [re.search(label + r"\s+([\d.]*\d(?:,\d+)?)\s*kWh", r) for r in rows]
        found = [float(m.group(1).replace(".", "").replace(",", ".")) for m in vals if m]
        return sum(found) if found else None
    used, grid, pv = total("Verbrauch"), total("Netzbezug"), total("PV")
    if used is None and pv is None:
        return "Für diesen Zeitraum habe ich keine Stromdaten." if any("keine Aufzeichnungen" in r for r in _power_history(text)) else None
    de = lambda x: f"{x:.1f}".replace(".", ",").removesuffix(",0")  # noqa: E731
    low = text.lower()
    when = "Vorgestern" if "vorgestern" in low else "Gestern" if "gestern" in low else "Diesen Monat" if re.search(r"diese\w* monat", low) \
        else "Letzten Monat" if "monat" in low else "Diese Woche" if re.search(r"diese\w* woche", low) else "Letzte Woche"
    note = f" Daten habe ich nur für {gap[1]} von {gap[2]} Tagen." if gap else ""
    if pv is not None and re.search(r"solar|\bpv|photovoltaik|\bsonne", low) and "verbrauch" not in low:
        return f"{when} hat die Solaranlage {de(pv)} Kilowattstunden geliefert.{note}"
    if used is None:
        return f"Euren Verbrauch kenne ich nicht, dafür ist kein Stromzähler eingerichtet. {when} hat die Solaranlage {de(pv)} Kilowattstunden geliefert.{note}"
    out = f"{when} habt ihr {de(used)} Kilowattstunden verbraucht"
    if grid is not None:
        out += f", davon {de(grid)} aus dem Netz"
    return out + "." + (f" Die Solaranlage hat {de(pv)} Kilowattstunden geliefert." if pv is not None else "") + note


def _handle(ctx: SkillContext):
    from app.brain import tools as T
    text = (ctx.message or "").strip()
    history = _turns(ctx.person_name, text)
    if ts.TRIGGERS["erinnerung_setzen"].search(text) and ctx.core._REMIND_ME.search(text) and not ts._WATCH.search(text) \
            and not ts._CLOCK.search(text) and _REMIND_WHAT.search(text) and "nicht" not in text.lower():
        from app.services import time_parse_de as tp
        when = tp.parse_when(text)
        if when.day_offset is not None and when.at is None and not when.unsupported:
            return _ASK_TIME, None             # „morgen früh“: sonst rät das Modell eine Uhrzeit
    if ts._DARK.search(text) and "dunkel" in text.lower() and "?" not in text and (room := _ROOM.search(text)):
        return f"Soll ich das Licht im {room.group(1)} anmachen?" if re.search(r"\bim\s+" + re.escape(room.group(1)), text, re.IGNORECASE) \
            else f"Soll ich das Licht in der {room.group(1)} anmachen?", None
    if ts._POWER.search(text) and (answer := _power(text)):
        return answer, None
    name = ts.strong(text, history)
    if not name:
        return None, None
    tool = next((t for t in T.active_tools() if t.name == name), None)
    args = arguments(name, text, history) if tool else None
    if not args:
        return None, None
    call = {"type": "function", "function": {"name": name, "arguments": args}}
    result = T.execute(call, T.ToolContext(person_name=ctx.person_name, core=ctx.core, user_message=text), [tool])
    if not result.startswith("OK"):
        return None, None                      # Fehler oder Hinweis: das Modell erklärt es
    return T.confirm_reply(None, [(call, result)]), None


SKILL = Skill(name="quick_action", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
