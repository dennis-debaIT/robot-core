"""Themen verfolgen (Stufe 3c): „Halte mich zu Darmstadt 98 auf dem Laufenden.“

Eine Person kann bis zu ``MAX_PER_PERSON`` Themen verfolgen. Einmal am Tag
(abends, ``FROM_HOUR``–``UNTIL_HOUR``) schaut Erika in die News-Feeds dieser
Erika; gibt es eine neue Meldung zum Thema, bekommt die Person sie kurz in
ihren App-Chat — Schlagzeile, ein, zwei Sätze, Quelle — plus Push nur an ihre
Handys. Keine Meldung = keine Nachricht. Jede Meldung höchstens einmal.

Gespeichert in ``system_state`` (``followed_topics``), damit kein neues
Tabellenschema nötig ist — es sind wenige Einträge.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

STATE_KEY = "followed_topics"
MAX_PER_PERSON = 5
FROM_HOUR, UNTIL_HOUR = 17, 21
FRESH_H = 36
KEEP_SEEN = 40
_STOP = {"der", "die", "das", "und", "von", "zum", "zur", "den", "dem", "des", "ein", "eine", "uber", "ueber",
         "zu", "im", "in", "am", "an", "auf", "mit", "news", "neuigkeiten", "neues", "thema", "laufenden"}


def _fold(text: Any) -> str:
    t = unicodedata.normalize("NFKD", str(text or "").lower().replace("ß", "ss"))
    return "".join(c for c in t if not unicodedata.combining(c))


def topic_words(topic: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", _fold(topic))
    return [w for w in words if w not in _STOP and (len(w) >= 3 or w.isdigit())]


def matches(item: dict[str, Any], words: list[str]) -> bool:
    """Alle Suchwörter kommen als ganzes Wort in Schlagzeile/Teaser vor — Endungen
    wie Plural/Genitiv erlaubt, aber „Wetter“ ≠ „wettert“, „Bahn“ ≠ „Bahnverkehr“."""
    if not words:
        return False
    text = _fold(f"{item.get('title') or ''} {item.get('description') or ''}")
    return all(re.search(rf"\b{re.escape(w)}(?:s|es|n|en|e|er|ern)?\b", text) for w in words)


def _load() -> dict[str, Any]:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        data = read_state(conn, STATE_KEY, {}) or {}
    data.setdefault("items", [])
    data.setdefault("next_id", 1)
    return data


def _save(data: dict[str, Any]) -> None:
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, STATE_KEY, data)


def _same_person(a: str, b: str) -> bool:
    return _fold(a).strip() == _fold(b).strip()


def list_for(person: str) -> list[dict[str, Any]]:
    return [t for t in _load()["items"] if _same_person(t["person"], person)]


def follow(person: str, topic: str) -> dict[str, Any]:
    """{"ok", "created", "item"|"error"}"""
    topic = " ".join(str(topic or "").split())[:80]
    if not person or not topic_words(topic):
        return {"ok": False, "error": "Thema fehlt oder ist zu allgemein."}
    data = _load()
    mine = [t for t in data["items"] if _same_person(t["person"], person)]
    for t in mine:
        if topic_words(t["topic"]) == topic_words(topic):
            return {"ok": True, "created": False, "item": t}
    if len(mine) >= MAX_PER_PERSON:
        return {"ok": False, "error": f"Höchstens {MAX_PER_PERSON} Themen — erst eines abbestellen: "
                                      + ", ".join(t["topic"] for t in mine)}
    item = {"id": data["next_id"], "person": person, "topic": topic,
            "created_at": datetime.now(timezone.utc).isoformat(), "last_day": None, "seen": []}
    data["next_id"] += 1
    data["items"].append(item)
    _save(data)
    return {"ok": True, "created": True, "item": item}


def unfollow(person: str, what: str | int) -> list[str]:
    """Nach Nummer, Text oder 'alle'. Gibt die entfernten Themen zurück."""
    data = _load()
    key = str(what or "").strip().lstrip("#")
    words = topic_words(key)
    removed, keep = [], []
    for t in data["items"]:
        mine = _same_person(t["person"], person)
        hit = mine and (key.lower() in ("alle", "alles") or (key.isdigit() and int(key) == t["id"])
                        or (words and set(words) <= set(topic_words(t["topic"]))))
        (removed if hit else keep).append(t)
    if removed:
        data["items"] = keep
        _save(data)
    return [t["topic"] for t in removed]


def _local_now(now: datetime) -> datetime:
    from . import service as ts
    return now.astimezone(ts._tz())


def _sentences(text: str, n: int = 2, limit: int = 320) -> str:
    text = " ".join(str(text or "").split())
    parts = re.split(r"(?<=[.!?])\s+(?=[A-ZÄÖÜ0-9„\"])", text)
    out = " ".join(parts[:n]).strip()
    return out if len(out) <= limit else out[:limit].rsplit(" ", 1)[0] + " …"


def message_for(topic: str, item: dict[str, Any]) -> str:
    title = " ".join(str(item.get("title") or "").split())
    teaser = _sentences(item.get("description") or "")
    if teaser and _fold(teaser).startswith(_fold(title)[:40]):
        teaser = ""
    src = item.get("source") or "News"
    return f"Neues zu „{topic}“: {title}." + (f" {teaser}" if teaser else "") + f" (Quelle: {src})"


def _default_items() -> list[dict[str, Any]]:
    from app.modules.news.router import get_news
    return list((get_news() or {}).get("items") or [])


def tick(now: datetime | None = None, fetch: Callable[[], list[dict[str, Any]]] | None = None,
         deliver: Callable[[str, str, str], None] | None = None) -> int:
    """Abends einmal pro Thema und Tag: neue passende Meldung → in den Chat der Person."""
    now = now or datetime.now(timezone.utc)
    local = _local_now(now)
    if not FROM_HOUR <= local.hour < UNTIL_HOUR:
        return 0
    data = _load()
    today = local.date().isoformat()
    due = [t for t in data["items"] if t.get("last_day") != today]
    if not due:
        return 0
    from . import service as ts
    try:
        news = (fetch or _default_items)()
    except Exception:  # noqa: BLE001 — Feeds weg: morgen wieder
        return 0
    fresh = []
    for it in news:
        try:
            pub = datetime.fromisoformat(str(it.get("pub_date") or ""))
            pub = pub if pub.tzinfo else pub.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if now - timedelta(hours=FRESH_H) <= pub <= now + timedelta(minutes=10):
            fresh.append((pub, it))
    fresh.sort(key=lambda p: p[0], reverse=True)
    sent = 0
    for t in due:
        t["last_day"] = today          # auch ohne Treffer: höchstens ein Blick pro Tag
        if not ts.person_enabled(t["person"]):
            continue
        words = topic_words(t["topic"])
        hit = next((it for _, it in fresh if (it.get("link") or it.get("title")) not in t["seen"]
                    and matches(it, words)), None)
        if not hit:
            continue
        t["seen"] = (t["seen"] + [hit.get("link") or hit.get("title")])[-KEEP_SEEN:]
        (deliver or _deliver)(t["person"], t["topic"], message_for(t["topic"], hit))
        sent += 1
    _save(data)
    return sent


def _deliver(person: str, topic: str, text: str) -> None:
    from app.database.db import get_connection
    from . import service as ts
    with get_connection() as conn:
        conn.execute("INSERT INTO conversation_messages(role, person_name, message, created_at) VALUES (?,?,?,?)",
                     ("assistant", person, text, datetime.now(timezone.utc).isoformat()))
    try:
        from app.services.push_service import send_notification
        send_notification(f"Neues zu {topic}", text, channel="reminders", data={"open": "chat"}, person=person)
    except Exception as exc:  # noqa: BLE001
        ts._audit("warn", f"Push für Thema fehlgeschlagen: {type(exc).__name__}: {exc}")
    ts._audit("info", f"Thema „{topic}“ an {person}: {text[:120]}")
