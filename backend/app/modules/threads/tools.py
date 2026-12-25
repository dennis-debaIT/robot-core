"""Werkzeuge: offenen Faden merken bzw. erledigen/verschieben/abbestellen."""
from __future__ import annotations

import re
from typing import Any

from app.brain.tools import Tool, ToolContext

from . import service as ts, worth


def _num(v: Any) -> float | None:
    try:
        return float(str(v).replace(",", ".").strip())
    except (TypeError, ValueError):
        return None


def _remember(args: dict[str, Any], ctx: ToolContext) -> str:
    person = ctx.person_name
    if not person:
        return "FEHLER: Ich weiß nicht, wer spricht — offene Fäden gehören immer zu einer Person."
    if not ts.person_enabled(person):
        return "HINWEIS: Die Person hat Nachfragen ausgeschaltet. Nichts gemerkt."
    text = str(args.get("text") or "").strip()
    if not text:
        return "FEHLER: text fehlt."
    kind = str(args.get("art") or "vorhaben").strip().lower()
    asked_for = re.search(r"\b(?:frag\w*\b.*\b(?:mich|nach|mal)|nachfrag\w*|erkundig\w*)\b", ctx.user_message or "", re.I)
    if not asked_for and (why := worth.reason_against(text, args.get("frage"), kind)):
        return f"HINWEIS: Nicht gemerkt ({why}). Nicht erwähnen, antworte einfach normal."
    r = ts.create(person, text, question=args.get("frage"), kind=kind, days=_num(args.get("in_tagen")),
                  ask_on=args.get("nachfragen_am"))
    at = r["ask_at"].astimezone(ts._tz())
    if not r["created"]:
        return f"HINWEIS: Das ist schon gemerkt (nachfragen ab {at:%d.%m.}). Nicht erwähnen."
    return (f"OK: Gemerkt, Erika fragt ab {at:%d.%m.} nach. Erwähne das höchstens in einem kurzen Halbsatz, "
            "außer die Person hat ausdrücklich darum gebeten.")


def _change(args: dict[str, Any], ctx: ToolContext) -> str:
    person = ctx.person_name
    if not person:
        return "FEHLER: Ich weiß nicht, wer spricht."
    action = str(args.get("aktion") or "").strip().lower()
    if action in ("alle_aus", "nachfragen_aus"):
        ts.set_person_enabled(person, False)
        return "OK: Erika fragt bei dieser Person nicht mehr von selbst nach."
    if action in ("alle_an", "nachfragen_an"):
        ts.set_person_enabled(person, True)
        return "OK: Nachfragen sind wieder an."
    hits = ts.find(person, str(args.get("was") or ""))
    if not hits:
        return "FEHLER: Kein offener Faden passt dazu."
    if len(hits) > 1 and str(args.get("was") or "").strip().lower() not in ("alle", "alles"):
        return "FEHLER: Mehrere passen — welcher? " + "; ".join(f"#{t['id']} {t['text']}" for t in hits[:6])
    done = []
    for t in hits:
        if action == "verschieben":
            ts.postpone(t["id"], _num(args.get("tage")) or 3)
        elif action == "nicht_mehr_fragen":
            ts.close(t["id"], "dropped")
        else:
            ts.close(t["id"], "done")
        done.append(t["text"])
    word = {"verschieben": "verschoben", "nicht_mehr_fragen": "wird nicht mehr nachgefragt"}.get(action, "erledigt")
    ts._audit("info", f"Faden {word} ({person}): {', '.join(done)[:160]}")
    return f"OK: {word}: " + ", ".join(f"„{d}“" for d in done)


def _topic(args: dict[str, Any], ctx: ToolContext) -> str:
    from . import topics as tp
    person = ctx.person_name
    if not person:
        return "FEHLER: Ich weiß nicht, wer spricht — Themen gehören immer zu einer Person."
    action = str(args.get("aktion") or "verfolgen").strip().lower()
    if action == "liste":
        mine = tp.list_for(person)
        return ("DATEN: Verfolgte Themen: " + "; ".join(f"#{t['id']} {t['topic']}" for t in mine)) if mine \
            else "DATEN: Die Person verfolgt gerade kein Thema."
    if action == "abbestellen":
        gone = tp.unfollow(person, args.get("thema") or "")
        return ("OK: Abbestellt: " + ", ".join(gone)) if gone else "FEHLER: Kein verfolgtes Thema passt dazu."
    r = tp.follow(person, str(args.get("thema") or ""))
    if not r["ok"]:
        return "FEHLER: " + r["error"]
    if not r["created"]:
        return "HINWEIS: Das Thema wird schon verfolgt."
    return ("OK: Erika schaut ab heute einmal am Abend in die Nachrichten und meldet sich in der App, wenn es "
            "etwas Neues dazu gibt. Sag das kurz so.")


def tools(config: dict[str, Any]) -> list[Tool]:
    if not ts.enabled(config):
        return []
    return [
        Tool(
            name="faden_merken", label="Offene Fäden merken",
            description=("Merkt sich etwas, das bei der sprechenden Person noch offen ist, damit Erika später von "
                         "selbst nachfragt: ein Vorhaben ('ich muss noch die Reifen wechseln'), ein bevorstehendes "
                         "Ereignis ('morgen habe ich das Vorstellungsgespräch'), Befinden ('mir geht's heute nicht "
                         "gut'). Nur für wirklich Persönliches und Offenes, nicht für Smalltalk, nicht für "
                         "Erinnerungen zu einer Uhrzeit und nicht für Bedingungen (erinnern_wenn). Still nutzen: "
                         "gegenüber der Person nie von 'Fäden' sprechen."),
            parameters={"properties": {
                "text": {"type": "string", "description": "Kurz, was offen ist, z. B. 'Reifen wechseln'"},
                "frage": {"type": "string", "description": "Die spätere Nachfrage, natürlich und kurz, in Du-Form, z. B. 'Hast du die Reifen inzwischen gewechselt?'"},
                "art": {"type": "string", "enum": list(ts.KINDS)},
                "nachfragen_am": {"type": "string", "description": "Bei Terminen: Datum JJJJ-MM-TT, an dem Erika ab 18 Uhr fragt — der Tag des Termins, wenn er bis 17 Uhr vorbei ist, sonst der Tag danach"},
                "in_tagen": {"type": "number", "description": "Ohne Datum: in wie vielen Tagen nachfragen (Vorhaben ~7, Befinden 1)"},
            }},
            required=("text", "frage"), run=_remember,
        ),
        Tool(
            name="faden_aendern", label="Offene Fäden erledigen",
            description=("Ändert einen offenen Faden der sprechenden Person: erledigt ('hab die Reifen gewechselt'), "
                         "verschieben ('frag mich nächste Woche nochmal'), nicht_mehr_fragen ('frag mich dazu nicht "
                         "mehr'); nachfragen_aus/nachfragen_an schaltet alle Nachfragen der Person ab bzw. an. Nur für "
                         "Fäden, die im Kontext unter 'Offene Fäden' stehen; das Wort 'Faden' nie zur Person sagen."),
            parameters={"properties": {
                "was": {"type": "string", "description": "Nummer (#12) oder Text des Fadens, oder 'alle'"},
                "aktion": {"type": "string", "enum": ["erledigt", "verschieben", "nicht_mehr_fragen",
                                                      "nachfragen_aus", "nachfragen_an"]},
                "tage": {"type": "number", "description": "Bei verschieben: in wie vielen Tagen"},
            }},
            required=("aktion",), run=_change,
        ),
        Tool(
            name="thema_verfolgen", label="Themen verfolgen",
            description=("Für 'halte mich zu … auf dem Laufenden', 'sag mir, wenn es Neues zu … gibt': Erika "
                         "schaut einmal am Abend in die Nachrichten und schickt der sprechenden Person neue "
                         "Meldungen zum Thema in die App. Auch abbestellen ('ich brauche nichts mehr zu …') "
                         "und auflisten ('welche Themen verfolgst du für mich?')."),
            parameters={"properties": {
                "thema": {"type": "string", "description": "Kurz und suchbar, z. B. 'Darmstadt 98', 'Bahnstreik', 'Bitcoin'"},
                "aktion": {"type": "string", "enum": ["verfolgen", "abbestellen", "liste"]},
            }},
            required=("aktion",), run=_topic,
        ),
    ]
