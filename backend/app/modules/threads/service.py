"""Offene Fäden speichern und Nachfragen ausliefern.

Ein Faden gehört immer genau einer Person. Er hat eine Nachfrage (``question``)
und einen Zeitpunkt, ab dem Erika fragen darf (``next_ask_at``). Nach höchstens
``MAX_ASKS`` unbeantworteten Nachfragen schließt er still.

Zustellung (``take_impulse``):
* ``display`` – bei der Begrüßung der erkannten Person; nicht für Befinden
  (heikel, es könnten andere im Raum sein)
* ``app``     – ab ``APP_FROM_HOUR`` Uhr, wenn die Person die Frage bis dahin
  nicht am Display bekommen hat: als Erika-Nachricht in ihren Chat + Push nur
  an ihre Handys
Was überhaupt eine Nachfrage wert ist, entscheidet ``worth.py``. Nach Terminen und Befinden fragt Erika einmal,
nach einem Vorhaben höchstens zweimal.
Grenzen: höchstens ``DAILY_CAP`` Nachfragen pro Person und Tag, mindestens
``GAP_HOURS`` Stunden Abstand, nur im Ansage-Zeitfenster.
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Any, Iterator

KINDS = ("vorhaben", "termin", "befinden", "sonstiges")
DEFAULT_DAYS = {"vorhaben": 7, "termin": 1, "befinden": 1, "sonstiges": 3}
MAX_DAYS = 60
MAX_OPEN = 30            # pro Person
MAX_ASKS = 2
DAILY_CAP = 4
GAP_HOURS = 2
REASK_DAYS = 2
_ASKS_SQL = f"(CASE kind WHEN 'vorhaben' THEN {MAX_ASKS} ELSE 1 END)"
FEELING_DAYS = 4         # danach ist „Geht es dir besser?“ überholt
APP_FROM_HOUR = 19
FOLLOWUP_ANSWER_MIN = 30   # so lange gilt der nächste Satz als Antwort auf die Nachfrage
ASK_ON_HOUR = 18         # mit Datum (nachfragen_am): ab 18 Uhr an diesem Tag
SIMILAR = 0.9   # „Mama anrufen“ ≠ „Papa anrufen“ (0,83)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS threads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_name TEXT NOT NULL,
    text TEXT NOT NULL,
    question TEXT,
    kind TEXT NOT NULL DEFAULT 'vorhaben',
    next_ask_at TEXT NOT NULL,
    asked_count INTEGER NOT NULL DEFAULT 0,
    last_asked_at TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    source TEXT NOT NULL DEFAULT 'tool',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    closed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_threads_person ON threads(person_name, status);
"""


@contextmanager
def _conn() -> Iterator[Any]:
    from app.database.db import get_connection
    with get_connection() as conn:
        for stmt in _SCHEMA.split(";"):
            if stmt.strip():
                conn.execute(stmt)
        yield conn


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _tz() -> Any:
    from app.services.situation_service import local_tz
    return local_tz()


def _local_midnight_utc(now: datetime | None = None) -> str:
    local = (now or _now()).astimezone(_tz())
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).isoformat()


def _norm(s: Any) -> str:
    return " ".join(str(s or "").casefold().split())


def _audit(level: str, message: str, **details: Any) -> None:
    try:
        from app.audit.service import AuditService
        a = AuditService()
        getattr(a, f"log_{level}")(source="threads", message=message, **({"details": details} if details else {}))
    except Exception:  # noqa: BLE001
        pass


def enabled(config: dict[str, Any] | None = None) -> bool:
    if config is None:
        try:
            from app.services.integration_config_service import IntegrationConfigService
            config = IntegrationConfigService().get_config()
        except Exception:  # noqa: BLE001
            return True
    return bool((config.get("threads") or {}).get("enabled", True))


def _optout_key(person: str) -> str:
    return f"threads_off:{_norm(person)}"


def person_enabled(person: str | None) -> bool:
    if not person:
        return False
    from app.database.db import read_state
    with _conn() as conn:
        return not read_state(conn, _optout_key(person), False)


def set_person_enabled(person: str, on: bool) -> None:
    from app.database.db import write_state
    with _conn() as conn:
        write_state(conn, _optout_key(person), not on)
    _audit("info", f"Nachfragen für {person} {'eingeschaltet' if on else 'ausgeschaltet'}")


def _row(r: Any) -> dict[str, Any]:
    return dict(r)


def open_for(person: str) -> list[dict[str, Any]]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM threads WHERE lower(person_name)=lower(?) AND status='open' ORDER BY next_ask_at",
            (person,)).fetchall()
    return [_row(r) for r in rows]


def _similar(a: str, b: str) -> bool:
    a, b = _norm(a), _norm(b)
    if not (a and b):
        return False
    short, long_ = sorted((a, b), key=len)
    return (a == b or (len(short) >= 5 and short in long_)
            or SequenceMatcher(None, a, b).ratio() >= SIMILAR)


_SPLIT = re.compile(r"\s*\|\s*")


def default_question(text: str, kind: str) -> str:
    if kind == "termin":
        return f"Wie ist es gelaufen: {_SPLIT.sub(', ', text)}?"      # „NDR1 NS | Hitquiz“ wird vorgelesen
    if kind == "befinden":
        return "Wie geht es dir inzwischen?"
    return f"Was ist eigentlich aus „{text}“ geworden?"


def parse_ask_on(value: Any) -> datetime | None:
    """'2026-12-21' → 18 Uhr Ortszeit an diesem Tag (UTC); nur heute bis +60 Tage."""
    try:
        day = datetime.strptime(str(value or "").strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
    today = _now().astimezone(_tz()).date()
    if not today <= day <= today + timedelta(days=MAX_DAYS):
        return None
    return datetime(day.year, day.month, day.day, ASK_ON_HOUR, tzinfo=_tz()).astimezone(timezone.utc)


def create(person: str, text: str, question: str | None = None, kind: str = "vorhaben",
           days: float | None = None, source: str = "tool", ask_on: Any = None) -> dict[str, Any]:
    """Legt einen Faden an. Gibt {"id", "created": bool, "ask_at"} zurück —
    created=False, wenn schon ein ähnlicher offener Faden existiert.
    ``ask_on`` (Datum) hat Vorrang vor ``days``."""
    person = " ".join(str(person or "").split())
    text = " ".join(str(text or "").split())[:200]
    if not person or not text:
        raise ValueError("Person und Text nötig")
    kind = kind if kind in KINDS else "sonstiges"
    if days is None:
        days = DEFAULT_DAYS[kind]
    days = max(0.0, min(float(days), MAX_DAYS))
    question = " ".join(str(question or "").split())[:240] or default_question(text, kind)
    now = _now()
    ask_at = parse_ask_on(ask_on) or now + timedelta(days=days)
    current = open_for(person)
    for t in current:
        if _similar(t["text"], text):
            return {"id": t["id"], "created": False, "ask_at": datetime.fromisoformat(t["next_ask_at"])}
    with _conn() as conn:
        if len(current) >= MAX_OPEN:   # ältesten offenen Faden still schließen
            conn.execute("UPDATE threads SET status='expired', closed_at=?, updated_at=? WHERE id=?",
                         (now.isoformat(), now.isoformat(), current[-1]["id"]))
        cur = conn.execute(
            "INSERT INTO threads(person_name, text, question, kind, next_ask_at, source, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (person, text, question, kind, ask_at.isoformat(), source, now.isoformat(), now.isoformat()))
        tid = cur.lastrowid
    _audit("info", f"Faden gemerkt ({source}) für {person}: {text[:120]}")
    return {"id": tid, "created": True, "ask_at": ask_at}


def find(person: str, what: str) -> list[dict[str, Any]]:
    what_n = _norm(what).lstrip("#")
    threads = open_for(person)
    if what_n.isdigit():
        return [t for t in threads if t["id"] == int(what_n)]
    if what_n in ("alle", "alles"):
        return threads
    exact = [t for t in threads if what_n and (what_n in _norm(t["text"]) or _norm(t["text"]) in what_n)]
    return exact or [t for t in threads if _similar(t["text"], what_n)]


def close(thread_id: int, status: str = "done") -> bool:
    now = _now().isoformat()
    with _conn() as conn:
        n = conn.execute("UPDATE threads SET status=?, closed_at=?, updated_at=? WHERE id=? AND status='open'",
                         (status, now, now, thread_id)).rowcount
    return bool(n)


def postpone(thread_id: int, days: float) -> bool:
    now = _now()
    at = now + timedelta(days=max(0.0, min(float(days), MAX_DAYS)))
    with _conn() as conn:
        n = conn.execute("UPDATE threads SET next_ask_at=?, asked_count=0, updated_at=? WHERE id=? AND status='open'",
                         (at.isoformat(), now.isoformat(), thread_id)).rowcount
    return bool(n)


def done_today(person: str) -> list[str]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT text FROM threads WHERE lower(person_name)=lower(?) AND status='done' AND closed_at >= ?"
            " ORDER BY closed_at", (person, _local_midnight_utc())).fetchall()
    return [r["text"] for r in rows]


def _asks_today(conn: Any, person: str) -> tuple[int, str | None]:
    row = conn.execute(
        "SELECT count(*) AS n FROM threads WHERE lower(person_name)=lower(?) AND last_asked_at >= ?",
        (person, _local_midnight_utc())).fetchone()
    last = conn.execute("SELECT max(last_asked_at) AS last FROM threads WHERE lower(person_name)=lower(?)",
                        (person,)).fetchone()
    return int(row["n"] or 0), last["last"]


def _in_window() -> bool:
    from app.services.notification_service import NotificationService
    return NotificationService._is_within_announce_window()


def take_impulse(person: str | None, channel: str = "display") -> dict[str, Any] | None:
    """Wählt die wichtigste fällige Nachfrage für ``person`` und markiert sie
    als gestellt. None, wenn nichts fällig ist oder eine Grenze greift."""
    if not person or not enabled() or not person_enabled(person) or not _in_window():
        return None
    now = _now()
    with _conn() as conn:
        n_today, last = _asks_today(conn, person)
        if n_today >= DAILY_CAP:
            return None
        if last and now - datetime.fromisoformat(last) < timedelta(hours=GAP_HOURS):
            return None
        kinds = ("vorhaben", "termin", "sonstiges") if channel == "display" else KINDS
        q = ",".join("?" * len(kinds))
        row = conn.execute(
            f"SELECT * FROM threads WHERE lower(person_name)=lower(?) AND status='open' AND next_ask_at <= ?"
            f" AND asked_count < {_ASKS_SQL} AND kind IN ({q})"
            " ORDER BY CASE kind WHEN 'termin' THEN 0 WHEN 'befinden' THEN 1 ELSE 2 END, next_ask_at LIMIT 1",
            (person, now.isoformat(), *kinds)).fetchone()
        if not row:
            return None
        t = _row(row)
        upd = conn.execute(
            "UPDATE threads SET asked_count=asked_count+1, last_asked_at=?, next_ask_at=?, updated_at=?"
            " WHERE id=? AND asked_count=?",
            (now.isoformat(), (now + timedelta(days=REASK_DAYS)).isoformat(), now.isoformat(),
             t["id"], t["asked_count"])).rowcount
        if not upd:
            return None
        # In den Gesprächsverlauf der Person: die Antwort versteht Erika dann im Zusammenhang,
        # und die App zeigt die Frage im Chat.
        conn.execute("INSERT INTO conversation_messages(role, person_name, message, created_at) VALUES (?,?,?,?)",
                     ("assistant", t["person_name"], t["question"], now.isoformat()))
    _audit("info", f"Nachgefragt ({channel}) bei {t['person_name']}: {t['question'][:120]}")
    return {"id": t["id"], "question": t["question"], "kind": t["kind"], "person": t["person_name"]}


def expire_stale() -> int:
    """Fäden ohne Antwort still schließen, dazu Überholtes und alles, was sich Erika heute nicht mehr merken würde."""
    _drop_pointless()
    now = _now()
    with _conn() as conn:
        n = conn.execute(
            "UPDATE threads SET status='expired', closed_at=?, updated_at=? WHERE status='open'"
            f" AND asked_count >= {_ASKS_SQL} AND last_asked_at < ?",
            (now.isoformat(), now.isoformat(), (now - timedelta(days=REASK_DAYS)).isoformat())).rowcount
    if n:
        _audit("info", f"{n} Faden/Fäden ohne Antwort geschlossen")
    return n


def _drop_pointless() -> int:
    """Nur selbst Erkanntes; was die Person ausdrücklich nachgefragt haben wollte (source „tool“), bleibt."""
    from . import worth
    now = _now()
    with _conn() as conn:
        rows = [_row(r) for r in conn.execute("SELECT * FROM threads WHERE status='open' AND source IN ('auto','calendar')").fetchall()]
    n = 0
    for t in rows:
        why = worth.reason_against(t["text"], t["question"], t["kind"])
        if not why and t["source"] == "calendar" and not worth.event_question({"summary": t["text"]}):
            why = "kein Termin zum Nachfragen"
        if not why and t["kind"] == "befinden" and now - datetime.fromisoformat(t["created_at"]) > timedelta(days=FEELING_DAYS):
            why = "überholt"
        if why and close(t["id"], "dropped"):
            n += 1
            _audit("info", f"Nachfrage verworfen ({why}): {t['text'][:120]}")
    return n


def app_fallback_tick(now_local: datetime | None = None) -> int:
    """Ab APP_FROM_HOUR: Personen mit fälliger Nachfrage, die heute noch keine
    bekommen haben, bekommen sie in den App-Chat (+ Push an ihre Handys)."""
    now_local = now_local or _now().astimezone(_tz())
    if now_local.hour < APP_FROM_HOUR or not enabled():
        return 0
    with _conn() as conn:
        people = [r["person_name"] for r in conn.execute(
            f"SELECT DISTINCT person_name FROM threads WHERE status='open' AND next_ask_at <= ? AND asked_count < {_ASKS_SQL}",
            (_now().isoformat(),)).fetchall()]
        asked_today = {_norm(r["person_name"]) for r in conn.execute(
            "SELECT DISTINCT person_name FROM threads WHERE last_asked_at >= ?", (_local_midnight_utc(),)).fetchall()}
    sent = 0
    for person in people:
        if _norm(person) in asked_today:
            continue   # heute schon gefragt (z. B. am Display) — morgen weiter
        imp = take_impulse(person, channel="app")
        if not imp:
            continue
        try:
            from app.services.push_service import send_notification
            send_notification("Erika fragt nach", imp["question"], channel="reminders",
                              data={"open": "chat"}, person=person)
        except Exception as exc:  # noqa: BLE001
            _audit("warn", f"Push für Nachfrage fehlgeschlagen: {type(exc).__name__}: {exc}")
        sent += 1
    return sent


def context_for(person: str | None) -> str | None:
    """Für den Gesprächskontext der Person: ihre offenen Fäden mit Nummer."""
    if not person or not enabled():
        return None
    threads = open_for(person)[:12]
    if not threads:
        return None
    tz = _tz()
    lines = []
    for t in threads:
        at = datetime.fromisoformat(t["next_ask_at"]).astimezone(tz)
        asked = f", schon {t['asked_count']}× gefragt" if t["asked_count"] else ""
        lines.append(f"- #{t['id']} {t['text']} ({t['kind']}, nachfragen ab {at:%d.%m.}{asked})")
    return ("Offene Fäden (Erika fragt später von selbst nach; erzählt die Person, dass etwas erledigt ist, "
            "sich erledigt hat oder sie nicht mehr gefragt werden will → faden_aendern; das Wort 'Faden' nie zur "
            "Person sagen):\n" + "\n".join(lines))
