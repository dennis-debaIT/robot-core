"""Erkennt offene Fäden aus den Gesprächen einer Person (Sprachmodell).

Läuft höchstens alle ``EVERY_HOURS`` Stunden je Person und nur, wenn es neue
Nachrichten gibt — als Sicherheitsnetz zu ``faden_merken``, das das Modell im
Gespräch selbst aufruft. Neue Fäden werden gegen die offenen abgeglichen
(keine Doppelten); was laut Gespräch erledigt ist, wird geschlossen.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from . import service as ts, worth

EVERY_HOURS = 6
MAX_MESSAGES = 80
MAX_NEW = 3

_SYSTEM = (
    "Du liest Gespräche zwischen einer Person und Erika, einer Haushalts-Assistentin, und findet "
    "'offene Fäden': Dinge, nach denen eine aufmerksame Freundin später nachfragen würde. Das sind "
    "Vorhaben der Person ('ich muss noch die Reifen wechseln'), bevorstehende persönliche Ereignisse "
    "('morgen habe ich das Vorstellungsgespräch') und ihr Befinden ('mir geht es nicht gut'). "
    "Nicht: Smalltalk, Fragen an Erika, Wissensfragen, Wetter, Erinnerungen zu einer Uhrzeit, Radio und Fernsehen, "
    "alles, was Erika oder ein Roboter erledigen soll (saugen, wischen, Licht, Musik). "
    "Meistens gibt es nichts, dann ist die Liste leer. Antworte nur mit JSON."
)


def _state(conn: Any, key: str, default: Any = None) -> Any:
    from app.database.db import read_state
    return read_state(conn, key, default)


def _parse(text: str) -> dict[str, Any] | None:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def extract_for(person: str, *, force: bool = False) -> dict[str, int] | None:
    """Gibt {"neu": n, "erledigt": m} zurück, None wenn nichts zu tun war."""
    if not ts.enabled() or not ts.person_enabled(person):
        return None
    from app.database.db import write_state
    now = datetime.now(timezone.utc)
    run_key, seen_key = f"threads_extract_run:{ts._norm(person)}", f"threads_extract_seen:{ts._norm(person)}"
    with ts._conn() as conn:
        last_run = _state(conn, run_key)
        if not force and last_run and now - datetime.fromisoformat(last_run) < timedelta(hours=EVERY_HOURS):
            return None
        seen = _state(conn, seen_key) or (now - timedelta(days=1)).isoformat()
        rows = conn.execute(
            "SELECT role, message, created_at FROM conversation_messages WHERE lower(person_name)=lower(?)"
            " AND created_at > ? AND role IN ('user','assistant') ORDER BY created_at ASC LIMIT ?",
            (person, seen, MAX_MESSAGES)).fetchall()
        last_seen = rows[-1]["created_at"] if rows else None
    open_threads = ts.open_for(person)
    rows = worth.tells(rows, waiting=bool(open_threads))
    if not rows:                       # nur Aufträge und Fragen: dafür braucht es kein Sprachmodell
        with ts._conn() as conn:
            write_state(conn, run_key, now.isoformat())
            if last_seen:
                write_state(conn, seen_key, last_seen)
        return None
    local = now.astimezone(ts._tz())
    weekdays = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
    transcript = "\n".join(
        f"{'Person' if r['role'] == 'user' else 'Erika'} ({datetime.fromisoformat(r['created_at']).astimezone(ts._tz()):%d.%m. %H:%M}): "
        f"{' '.join(str(r['message']).split())[:300]}" for r in rows)
    known = "\n".join(f"#{t['id']} {t['text']}" for t in open_threads) or "(keine)"
    prompt = (
        f"Heute ist {weekdays[local.weekday()]}, {local:%d.%m.%Y}, {local:%H:%M} Uhr. Person: {person}.\n\n"
        f"Bereits gemerkte offene Fäden:\n{known}\n\nGespräche seit dem letzten Mal:\n{transcript}\n\n"
        "Gib JSON zurück: {\"neu\": [{\"text\": \"kurz, was offen ist\", \"art\": \"vorhaben|termin|befinden\", "
        "\"nachfragen_am\": \"JJJJ-MM-TT\" (nur bei Terminen: Erika fragt ab 18 Uhr an diesem Tag — der Tag des "
        "Termins, wenn er bis 17 Uhr vorbei ist, sonst der Tag danach; 'morgen' bezieht sich auf den Tag der Nachricht), "
        "\"in_tagen\": Zahl (sonst: wann nachfragen; Vorhaben ~7, Befinden 1), "
        "\"frage\": \"natürliche, kurze Nachfrage in Du-Form\"}], \"erledigt\": [Nummern der gemerkten Fäden, "
        f"die laut Gespräch erledigt sind]}}. Höchstens {MAX_NEW} neue, keine, die schon gemerkt sind."
    )
    from app.brain.llm_client import LLMRouter
    try:
        result = LLMRouter().generate(
            {"messages": [{"role": "system", "content": _SYSTEM}, {"role": "user", "content": prompt}],
             "llm_max_tokens": 500, "temperature": 0.2, "llm_task": "extract"},
            timeout_seconds=25)
    except Exception as exc:  # noqa: BLE001
        ts._audit("warn", f"Faden-Erkennung für {person} fehlgeschlagen: {type(exc).__name__}: {exc}")
        return None
    if result.get("used_fallback") or result.get("provider") == "mock":
        ts._audit("warn", f"Faden-Erkennung für {person}: Sprachmodell nicht erreichbar")
        return None
    data = _parse(result.get("reply") or "")
    if data is None:
        ts._audit("warn", f"Faden-Erkennung für {person}: Antwort nicht lesbar",
                  reply=str(result.get("reply") or "")[:300])
        return None
    new = 0
    for item in (data.get("neu") or [])[:MAX_NEW]:
        if not isinstance(item, dict) or not str(item.get("text") or "").strip():
            continue
        try:
            days = float(item.get("in_tagen")) if item.get("in_tagen") is not None else None
        except (TypeError, ValueError):
            days = None
        kind = str(item.get("art") or "vorhaben").lower()
        if why := worth.reason_against(str(item["text"]), item.get("frage"), kind):
            ts._audit("info", f"Nicht gemerkt ({why}): {str(item['text'])[:120]}")
            continue
        r = ts.create(person, str(item["text"]), question=worth.good_question(item.get("frage"), str(item["text"]), kind),
                      kind=kind, days=days, source="auto",
                      ask_on=item.get("nachfragen_am"))
        new += int(r["created"])
    ids = {t["id"] for t in open_threads}
    closed = 0
    for tid in data.get("erledigt") or []:
        try:
            tid = int(str(tid).lstrip("#"))
        except (TypeError, ValueError):
            continue
        if tid in ids and ts.close(tid, "done"):
            closed += 1
    with ts._conn() as conn:
        write_state(conn, run_key, now.isoformat())
        write_state(conn, seen_key, last_seen)
    if new or closed:
        ts._audit("info", f"Faden-Erkennung {person}: {new} neu, {closed} erledigt")
    return {"neu": new, "erledigt": closed}


def extract_all() -> None:
    from app.database.db import get_connection
    with get_connection() as conn:
        people = [r["name"] for r in conn.execute("SELECT name FROM persons").fetchall()]
    for person in people:
        try:
            extract_for(person)
        except Exception as exc:  # noqa: BLE001
            ts._audit("error", f"Faden-Erkennung {person}: {type(exc).__name__}: {exc}")
