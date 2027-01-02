"""Gemeinsamer Gesprächsverlauf für die Companion-App (wie ein Chat mit Erika).

Zwei Quellen werden beim Lesen zusammengeführt:

* ``conversation_messages`` – was eine Person gefragt und Erika geantwortet hat
  (Display, Sprache, App — pro Person)
* ``chat_feed`` – Meldungen, mit denen Erika sich *von selbst* meldet
  (Proaktive Hinweise, Ereignis-Meldungen, Benachrichtigungsregeln) — für alle
  im Haushalt, optional mit Knöpfen (z. B. „Laden starten“)

Die Meldungen liegen bewusst in einer eigenen Tabelle: ``conversation_messages``
dient auch als Gesprächsgedächtnis fürs Sprachmodell; dort hinein gehören nur
echte Gesprächsrunden. Damit Erika eine Antwort auf eine frische Meldung
versteht („Ja, mach das“), reicht ``recent_for_prompt()`` die letzten Meldungen
zusätzlich in den Gesprächskontext.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from app.database.db import get_connection

KEEP_DAYS = 30
KEEP_ROWS = 1000
MAX_ACTIONS = 4


def _now() -> datetime:
    return datetime.now(timezone.utc)


def clean_actions(actions: Any) -> list[dict[str, str]]:
    """Nur Knöpfe, die die App sicher ausführen kann: HA-Tasten (button.*),
    die ohnehin über die freigegebenen Fahrzeug-Tasten laufen, und Antworten
    („say“): Der Satz geht so an Erika, als hätte die Person ihn gesagt."""
    out: list[dict[str, str]] = []
    for a in actions or []:
        if not isinstance(a, dict):
            continue
        label = str(a.get("label") or "").strip()[:40]
        entity = str(a.get("entity_id") or "").strip()
        if a.get("type") == "button" and label and entity.startswith("button."):
            out.append({"type": "button", "label": label, "entity_id": entity})
        say = str(a.get("say") or "").strip()[:120]
        if a.get("type") == "say" and label and say:
            out.append({"type": "say", "label": label, "say": say})
        if len(out) >= MAX_ACTIONS:
            break
    return out


def add(conn: Any, message: str, *, title: str = "", kind: str = "notice",
        notification_id: int | None = None, actions: Any = None, person: str | None = None) -> int:
    """Im Aufrufer-Transaktionskontext speichern (NotificationService). Mit ``person`` sieht nur diese Person die Meldung."""
    acts = clean_actions(actions)
    cur = conn.execute(
        "INSERT INTO chat_feed(title, message, kind, actions, notification_id, created_at, person_name) VALUES (?,?,?,?,?,?,?)",
        (title or "", message, kind, json.dumps(acts, ensure_ascii=False) if acts else None,
         notification_id, _now().isoformat(), (person or "").strip() or None),
    )
    # Aufräumen: nicht ewig wachsen lassen
    cutoff = (_now() - timedelta(days=KEEP_DAYS)).isoformat()
    conn.execute("DELETE FROM chat_feed WHERE created_at < ?", (cutoff,))
    conn.execute(
        "DELETE FROM chat_feed WHERE id <= (SELECT id FROM chat_feed ORDER BY id DESC LIMIT 1 OFFSET ?)",
        (KEEP_ROWS,),
    )
    return int(cur.lastrowid)


def _feed_item(row: Any) -> dict[str, Any]:
    try:
        actions = json.loads(row["actions"]) if row["actions"] else []
    except (TypeError, ValueError):
        actions = []
    if row["kind"] == "photo_sent":         # die Person hat ein Foto geschickt
        return {"id": f"f{row['id']}", "role": "user", "kind": "chat", "title": "", "text": row["message"], "created_at": row["created_at"], "actions": []}
    if row["kind"] == "photo_answer":       # Antwort auf eine Frage zu einem Foto oder einer Datei
        return {"id": f"f{row['id']}", "role": "assistant", "kind": "chat", "title": "", "text": row["message"], "created_at": row["created_at"], "actions": []}
    return {
        "id": f"f{row['id']}", "role": "assistant", "kind": "proactive",
        "title": row["title"] or "", "text": row["message"],
        "created_at": row["created_at"], "actions": actions,
    }


def history(person_name: str | None, limit: int = 60, before: str | None = None) -> dict[str, Any]:
    """Verlauf für die App, älteste zuerst. ``before`` (ISO-Zeit) blättert zurück.

    Gespräche nur der eigenen Person (ohne Namen: Gespräche ohne Person);
    Erikas eigene Meldungen sehen alle."""
    limit = max(1, min(int(limit or 60), 200))
    params: list[Any] = []
    where = []
    names: list[str] = []
    if person_name:
        # App-Konto „Tobias Baum“ und Erika-Person „Tobias“: beide Schreibweisen zeigen
        from app.services.person_resolve import resolve_person_name
        names = sorted({person_name.strip().lower(), (resolve_person_name(person_name) or "").strip().lower()} - {""})
        where.append(f"lower(coalesce(person_name, '')) IN ({','.join('?' * len(names))})")
        params.extend(names)
    else:
        where.append("coalesce(person_name, '') = ''")
    if before:
        where.append("created_at < ?")
        params.append(before)
    with get_connection() as conn:
        conv = conn.execute(
            f"SELECT id, role, message, created_at FROM conversation_messages WHERE {' AND '.join(where)} "
            "AND role IN ('user','assistant') ORDER BY id DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
        fparams: list[Any] = []
        fwhere = _for_whom(names)
        fparams.extend(names)
        if before:
            fwhere += " AND created_at < ?"
            fparams.append(before)
        feed = conn.execute(
            f"SELECT * FROM chat_feed WHERE {fwhere} ORDER BY id DESC LIMIT ?", (*fparams, limit),
        ).fetchall()
    items = [
        {"id": f"c{r['id']}", "role": r["role"], "kind": "chat", "title": "",
         "text": r["message"], "created_at": r["created_at"], "actions": []}
        for r in conv
    ] + [_feed_item(r) for r in feed]
    items.sort(key=lambda i: (i["created_at"] or "", i["id"]))
    items = items[-limit:]
    return {"items": items, "has_more": len(conv) >= limit or len(feed) >= limit}


def buttons_for(notification_ids: list[int]) -> dict[int, list[dict[str, str]]]:
    """Antwortknöpfe zu Meldungen in der Glocke am Display."""
    if not notification_ids:
        return {}
    with get_connection() as conn:
        rows = conn.execute(f"SELECT notification_id, actions FROM chat_feed WHERE actions IS NOT NULL AND notification_id IN ({','.join('?' * len(notification_ids))})",
                            notification_ids).fetchall()
    return {r["notification_id"]: [a for a in json.loads(r["actions"]) if a.get("type") == "say"] for r in rows}


def _for_whom(names: list[str]) -> str:
    """Meldungen für alle und die eigenen. Eine persönliche Erinnerung geht die anderen nichts an."""
    own = f" OR lower(person_name) IN ({','.join('?' * len(names))})" if names else ""
    return f"(coalesce(person_name, '') = ''{own})"


def recent_for_prompt(minutes: int = 120, max_items: int = 2, person: str | None = None) -> list[dict[str, str]]:
    """Frische Meldungen (für den Gesprächskontext), älteste zuerst. Der Inhalt fotografierter Briefe gehört nicht dazu."""
    cutoff = (_now() - timedelta(minutes=minutes)).isoformat()
    names = [person.strip().lower()] if person and person.strip() else []
    with get_connection() as conn:
        rows = conn.execute(
            f"SELECT title, message, created_at FROM chat_feed WHERE created_at >= ? AND kind NOT IN ('photo', 'photo_sent', 'photo_answer') AND {_for_whom(names)} ORDER BY id DESC LIMIT ?",
            (cutoff, *names, max_items),
        ).fetchall()
    return [
        {"created_at": r["created_at"],
         "content": f"(Meldung, die ich gerade von mir aus geschickt habe{': ' + r['title'] if r['title'] else ''}) {r['message']}"}
        for r in reversed(rows)
    ]
