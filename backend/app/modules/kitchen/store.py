"""Die Kopie der Küche auf dieser Erika und ihr Abgleich.

Alles steht als kleines Dokument in ``kitchen_docs`` und bleibt auch ohne Internet voll benutzbar. Geändert wird immer zuerst hier
(``dirty=1``), danach geht es zum Sync-Server. Der neuere Stand (``at``, ms) gewinnt; haben zwei Geräte dasselbe Rezept unabhängig
geändert, bleibt die ältere Fassung als eigenes Rezept erhalten. Dasselbe Format spricht die App im Heimnetz direkt mit Erika
(``/app/kitchen``), falls das Internet weg ist.

Arten: ``recipe`` Rezept, ``plan`` Abendessen eines Tages, ``mark`` Bewertung und zuletzt gekocht, ``cook`` Kochstand, ``prefs`` Portionen und
Unverträglichkeiten, ``draft`` Vorschlag aus Foto oder Idee, der noch bestätigt werden muss, ``wish`` worauf eine Person Lust hat.
Bilder liegen als Dateien daneben (``pictures.py``); im Dokument steht nur ihre Kennung."""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from . import core

KINDS = ("recipe", "plan", "mark", "cook", "prefs", "draft", "wish")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
CATALOG_ID = re.compile(r"^(?:start|erika)-")
PAGE, SEND = 200, 50
CURSOR = "kitchen_sync"
_lock = threading.RLock()
_sync_lock = threading.Lock()
_book: dict[str, dict[str, Any]] | None = None
version = 0                             # zählt jede Änderung, damit Ansichten nur dann neu rechnen


def now_ms() -> int:
    return int(time.time() * 1000)


def _conn() -> Any:
    from app.database.db import get_connection
    return get_connection()


def _table(conn: Any) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS kitchen_docs (kind TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL, at INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0, "
                 "dirty INTEGER NOT NULL DEFAULT 0, base INTEGER NOT NULL DEFAULT 0, catalog INTEGER NOT NULL DEFAULT 0, seq INTEGER NOT NULL, PRIMARY KEY (kind, id))")


def _write(conn: Any, kind: str, rid: str, data: dict[str, Any], at: int, deleted: bool, dirty: int, base: int, catalog: bool = False) -> None:
    global version
    seq = conn.execute("SELECT COALESCE(MAX(seq),0)+1 FROM kitchen_docs").fetchone()[0]
    conn.execute("INSERT OR REPLACE INTO kitchen_docs(kind,id,data,at,deleted,dirty,base,catalog,seq) VALUES (?,?,?,?,?,?,?,?,?)",
                 (kind, rid, json.dumps(data, ensure_ascii=False), at, int(deleted), dirty, base, int(catalog), seq))
    version += 1


def bundled() -> dict[str, dict[str, Any]]:
    global _book
    if _book is None:
        _book = core.parse_book(Path(__file__).with_name("startrezepte.md").read_text(encoding="utf-8"))
    return _book


def docs(kind: str) -> dict[str, dict[str, Any]]:
    with _conn() as conn:
        _table(conn)
        return {r["id"]: {**json.loads(r["data"]), "id": r["id"]} for r in conn.execute("SELECT id, data FROM kitchen_docs WHERE kind=? AND deleted=0", (kind,))}


def get(kind: str, rid: str) -> dict[str, Any] | None:
    with _conn() as conn:
        _table(conn)
        row = conn.execute("SELECT data FROM kitchen_docs WHERE kind=? AND id=? AND deleted=0", (kind, rid)).fetchone()
    return json.loads(row["data"]) if row else None


def recipes() -> list[dict[str, Any]]:
    """Alles, was dieser Haushalt sieht: gemeinsame und eigene Rezepte; eine eigene Fassung ersetzt ihre Vorlage."""
    with _conn() as conn:
        _table(conn)
        rows = conn.execute("SELECT id, data, catalog, deleted FROM kitchen_docs WHERE kind='recipe'").fetchall()
    shared = {r["id"]: r for r in rows if r["catalog"]}
    out = {i: {**json.loads(r["data"]), "id": i, "own": False} for i, r in shared.items() if not r["deleted"]}
    if not shared:                      # noch nie mit dem Server verbunden: die mitgelieferten
        out = {i: {**r, "id": i, "own": False} for i, r in bundled().items()}
    own = {r["id"]: {**json.loads(r["data"]), "id": r["id"], "own": True} for r in rows if not r["catalog"] and not r["deleted"]}
    for r in own.values():
        out.pop(r.get("replaces", ""), None)
    return sorted([*out.values(), *own.values()], key=lambda r: r["title"].lower())


def save(kind: str, rid: str, data: dict[str, Any], deleted: bool = False) -> None:
    if kind not in KINDS or not _ID.match(rid) or kind == "recipe" and CATALOG_ID.match(rid):
        raise ValueError("Unbekannte Kennung")
    with _lock, _conn() as conn:
        _table(conn)
        conn.execute("BEGIN IMMEDIATE")
        old = conn.execute("SELECT * FROM kitchen_docs WHERE kind=? AND id=?", (kind, rid)).fetchone()
        at = max(now_ms(), (old["at"] if old else 0) + 1)
        base = (old["base"] if old["dirty"] else old["at"]) if old else 0
        _write(conn, kind, rid, data, at, deleted, 1, base)


def remove(kind: str, rid: str) -> None:
    if (old := get(kind, rid)) is not None:
        save(kind, rid, old, True)


def _doc(r: Any) -> dict[str, Any]:
    return {"kind": r["kind"], "id": r["id"], "data": json.loads(r["data"]), "at": r["at"], "deleted": bool(r["deleted"]), "catalog": bool(r["catalog"])}


# ── Abgleich mit dem Sync-Server ────────────────────────────────────────────

def _account() -> str:
    from app.services.sync_service import get_credentials
    url, token = get_credentials()
    # Nur gekoppelte Geräte haben einen dauerhaften Schlüssel; ein ablaufendes JWT darf keinen Neuabgleich auslösen
    return url and hashlib.sha256(f"{url}|{token if '.' not in token else ''}".encode()).hexdigest()[:16]


def _state() -> dict[str, Any]:
    from app.database.db import read_state
    with _conn() as conn:
        return read_state(conn, CURSOR, {}) or {}


def _set_state(value: dict[str, Any]) -> None:
    from app.database.db import write_state
    with _conn() as conn:
        write_state(conn, CURSOR, value)


def push() -> bool:
    """Reicht Änderungen ein. False, wenn der Server nicht erreichbar ist."""
    from app.services.sync_service import _sync_call
    while True:
        with _conn() as conn:
            _table(conn)
            rows = conn.execute("SELECT * FROM kitchen_docs WHERE dirty=1 AND catalog=0 ORDER BY at LIMIT ?", (SEND,)).fetchall()
        if not rows:
            return True
        status, got = _sync_call("POST", "/kitchen", {"docs": [{**{k: v for k, v in _doc(r).items() if k != "catalog"}, "base": r["base"]} for r in rows]})
        if status is None or not isinstance(got, dict) or len(got.get("docs") or []) != len(rows):
            return False
        with _lock, _conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for r, d in zip(rows, got["docs"]):
                here = conn.execute("SELECT at FROM kitchen_docs WHERE kind=? AND id=?", (r["kind"], r["id"])).fetchone()
                if d.get("error"):
                    conn.execute("UPDATE kitchen_docs SET dirty=2 WHERE kind=? AND id=? AND at=?", (r["kind"], r["id"], r["at"]))
                    _warn(f"{r['kind']} {r['id']} nicht angenommen: {d['error']}")
                elif here and here["at"] == r["at"]:
                    if d["at"] == r["at"]:
                        conn.execute("UPDATE kitchen_docs SET dirty=0, base=at WHERE kind=? AND id=?", (r["kind"], r["id"]))
                    else:
                        _write(conn, r["kind"], r["id"], d["data"], d["at"], bool(d["deleted"]), 0, d["at"])
                elif here:                      # inzwischen hier weiter geändert
                    conn.execute("UPDATE kitchen_docs SET base=? WHERE kind=? AND id=?", (d["at"], r["kind"], r["id"]))


def pull(state: dict[str, Any]) -> bool:
    from app.services.sync_service import _sync_call
    while True:
        status, got = _sync_call("GET", f"/kitchen?since={int(state.get('cursor') or 0)}")
        if status is None or not isinstance(got, dict) or "docs" not in got:
            return False
        if int(got.get("cursor") or 0) < int(state.get("cursor") or 0):
            _offer_again()                      # Server aus einer Sicherung zurückgeholt: Was er nicht mehr kennt, bekommt er von hier
        if got["docs"]:
            with _lock, _conn() as conn:
                _table(conn)
                conn.execute("BEGIN IMMEDIATE")
                for d in got["docs"]:
                    if d.get("kind") not in KINDS:
                        continue
                    here = conn.execute("SELECT at, dirty, deleted FROM kitchen_docs WHERE kind=? AND id=?", (d["kind"], d["id"])).fetchone()
                    if here and (here["dirty"] == 1 or here["at"] == d["at"] and bool(here["deleted"]) == bool(d["deleted"])):
                        continue                # eigene Änderung geht gleich hinaus, der Server entscheidet dann
                    if here and state.get("moving") and d["kind"] == "recipe" and not d.get("catalog") and here["at"] > d["at"]:
                        continue                # dasselbe Konto neu gekoppelt: Hier wurde das Rezept inzwischen weiter bearbeitet
                    _write(conn, d["kind"], d["id"], d["data"], int(d["at"]), bool(d["deleted"]), 0, int(d["at"]), bool(d.get("catalog")))
        if got.get("cursor") != state.get("cursor"):
            state["cursor"] = got.get("cursor")
            _set_state(state)
        if not got.get("more"):
            return True


def _offer_again(only: str = "") -> None:
    with _lock, _conn() as conn:
        _table(conn)
        conn.execute(f"UPDATE kitchen_docs SET dirty=1 WHERE catalog=0 {only}")


def sync() -> bool:
    """Ein Durchgang. True = Server hat geantwortet."""
    if not _sync_lock.acquire(blocking=False):
        return True
    try:
        account, state = _account(), _state()
        if not account:
            return False
        if state.get("account") != account:
            state = {"account": account, "cursor": 0, "moving": True, "kinds": len(KINDS)}
            _set_state(state)
        elif state.get("kinds") != len(KINDS):
            state = {**state, "cursor": 0, "kinds": len(KINDS)}        # Neue Arten hat die Fassung davor übersprungen: einmal alles ansehen
        if state.get("moving"):
            # Neu gekoppelt: Zuerst zählt, was im Konto schon steht. Danach ziehen Rezepte, Plan und Vorlieben dieser Erika dazu; Kochstand und Entwürfe nicht
            with _lock, _conn() as conn:
                _table(conn)
                conn.execute("UPDATE kitchen_docs SET dirty=0 WHERE catalog=0")
            if not pull(state):
                return False
            _offer_again("AND deleted=0 AND kind IN ('recipe','plan','mark','prefs','wish')")
            state.pop("moving")
            _set_state(state)
        return push() and pull(state) and push()
    finally:
        _sync_lock.release()


def _warn(message: str) -> None:
    from app.audit.service import AuditService
    AuditService().log_warn(source="kitchen", message=message[:200])


# ── App im Heimnetz (gleiches Format wie beim Sync-Server) ──────────────────

def lan_pull(since: int) -> dict[str, Any]:
    with _conn() as conn:
        _table(conn)
        top = conn.execute("SELECT COALESCE(MAX(seq),0) FROM kitchen_docs").fetchone()[0]
        since = 0 if since > top else since
        rows = conn.execute("SELECT * FROM kitchen_docs WHERE seq>? ORDER BY seq LIMIT ?", (since, PAGE + 1)).fetchall()
        shared = conn.execute("SELECT 1 FROM kitchen_docs WHERE catalog=1 LIMIT 1").fetchone()
    more, rows = len(rows) > PAGE, rows[:PAGE]
    out = [_doc(r) for r in rows]
    if since == 0 and not shared:
        out = [{"kind": "recipe", "id": i, "data": r, "at": 1, "deleted": False, "catalog": True} for i, r in bundled().items()] + out
    return {"docs": out, "cursor": rows[-1]["seq"] if rows else since, "more": more}


def lan_push(items: Any) -> list[dict[str, Any]]:
    if not isinstance(items, list) or len(items) > 100:
        raise ValueError("docs fehlt oder ist zu lang")
    with _lock, _conn() as conn:
        _table(conn)
        conn.execute("BEGIN IMMEDIATE")
        return [_merge(conn, d if isinstance(d, dict) else {}) for d in items]


def _merge(conn: Any, d: dict[str, Any]) -> dict[str, Any]:
    kind, rid = str(d.get("kind") or ""), str(d.get("id") or "")
    out = {"kind": kind, "id": rid}
    if kind not in KINDS or not _ID.match(rid) or kind == "recipe" and CATALOG_ID.match(rid):
        return {**out, "error": "Unbekannte Art oder Kennung"}
    try:
        at, base, deleted = min(int(d.get("at") or 0), now_ms() + 60_000), int(d.get("base") or 0), bool(d.get("deleted"))
        data = d.get("data") if isinstance(d.get("data"), dict) else {}
        if kind == "recipe" and not deleted:
            data = core.clean_recipe(data)
        if len(json.dumps(data)) > 60_000:
            raise ValueError("Zu groß")
    except (ValueError, TypeError, OverflowError) as exc:
        return {**out, "error": str(exc)[:120]}
    old = conn.execute("SELECT * FROM kitchen_docs WHERE kind=? AND id=?", (kind, rid)).fetchone()
    if old and kind == "cook" and not old["deleted"] and not deleted:
        here = json.loads(old["data"])
        newer, older = (data, here) if at > old["at"] else (here, data)
        if (both := core.merge_cook(newer, older)) is not newer:
            data, at = both, max(at, old["at"]) + 1
    if old and at <= old["at"]:
        return _doc(old)                        # die ältere Fassung reicht das Handy selbst beim Server ein, dort bleibt sie erhalten
    if old and old["dirty"] and kind == "recipe" and base != old["at"] and not old["deleted"] and not deleted and json.loads(old["data"]) != data:
        lost, cid = json.loads(old["data"]), f"{rid[:48]}-{old['at']:x}"
        _write(conn, "recipe", cid, {**{k: v for k, v in lost.items() if k != "replaces"}, "title": lost["title"][:80] + " (andere Fassung)"}, old["at"], False, 1, 0)
    _write(conn, kind, rid, data, at, deleted, 1, base)
    return {**out, "data": data, "at": at, "deleted": deleted}
