"""Sync-Service — allgemeiner Relay-Sync mit dem erika-sync-server.

Lokale SQLite-Tabelle als primäre Quelle (funktioniert auch offline).
Sync-Credentials werden automatisch aus der Lizenz-Datei geladen sobald
eine Plus/Family-Lizenz installiert ist — kein manuelles .env nötig.

Auth-Pfade (Priorität):
  1. license.json: sync_device_token → eigenständige Geräte-Identität
     (siehe POST /auth/device-token, lokale Admin-UI "Als eigenständiges
     Gerät koppeln") — kein Login, kein Ablauf, bis zur Neu-Kopplung gültig
  2. license.json: sync_email + sync_password → Login via /auth/login (JWT)
  3. license.json: sync_jwt → statisches Token (Legacy, license_id-basiert —
     nur für Single-Tenant-Setups gültig, siehe _resolve_auth in auth.py)
  4. Env-Vars: SYNC_EMAIL + SYNC_PASSWORD → Login via /auth/login
  5. Env-Vars: SYNC_SERVER_TOKEN → statisches Token (Self-Hosted)

Sync-Protokoll:
  GET  /items?since=<ISO>  → Delta-Sync (inkl. deleted=1)
  POST /items              → Eintrag anlegen (idempotent)
  PATCH /items/{id}        → Text / checked / sort_order
  DELETE /items/{id}       → Soft-Delete
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import ssl
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from app.database.db import get_connection

_LICENSE_FILE = Path("/data/license.json")
_ITEMS_WATERMARK_FILE = Path("/data/sync_items_watermark.txt")

_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode    = ssl.CERT_NONE


# ── HTTP-Verbindungspool (Keep-Alive) ──────────────────────────────────────
#
# Früher öffnete jeder Sync-Request per urllib.urlopen eine eigene TCP+TLS-
# Verbindung (inkl. DNS-Lookup) und schloss sie sofort wieder. Bei den
# Poll-Loops (Lichtbefehle 1 s, Nachrichten-Stream 1 s je Client, Einkaufsliste
# 3 s, PV 5 s, …) ergab das mehrere neue Verbindungen pro Sekunde — genug, um
# das Verbindungs-/NAT-Limit eines CGNAT-Anschlusses auszureizen.
# Jetzt werden Verbindungen wiederverwendet: ein Request leiht sich eine freie
# Verbindung aus dem Pool und gibt sie danach zurück.

class SyncHTTPError(Exception):
    """HTTP-Status >= 400 vom Sync-Server."""

    def __init__(self, code: int, reason: str, body: bytes = b"") -> None:
        super().__init__(f"HTTP {code} {reason}")
        self.code = code
        self.reason = reason
        self.body = body


# uvicorn (Sync-Server) schließt Keep-Alive-Verbindungen standardmäßig nach 5 s
# Leerlauf. Ältere Verbindungen gar nicht erst wiederverwenden, um nicht in
# genau diesem Moment auf eine serverseitig geschlossene Verbindung zu senden.
_POOL_IDLE_MAX_SECONDS = 4.0
_POOL_MAX_IDLE_PER_HOST = 4
_pool_lock = threading.Lock()
_pool_idle: dict[tuple[str, str, int], list[tuple[http.client.HTTPConnection, float]]] = {}


def _pool_acquire(key: tuple[str, str, int], timeout: float) -> tuple[http.client.HTTPConnection, bool]:
    now = time.monotonic()
    stale: list[http.client.HTTPConnection] = []
    conn: http.client.HTTPConnection | None = None
    with _pool_lock:
        idle = _pool_idle.get(key) or []
        while idle:
            candidate, last_used = idle.pop()  # LIFO: die zuletzt benutzte ist am "wärmsten"
            if now - last_used <= _POOL_IDLE_MAX_SECONDS:
                conn = candidate
                break
            stale.append(candidate)
        # Alles, was jetzt noch übrig ist, ist älter als die gerade gezogene
        stale.extend(c for c, ts in idle if now - ts > _POOL_IDLE_MAX_SECONDS)
        idle[:] = [(c, ts) for c, ts in idle if now - ts <= _POOL_IDLE_MAX_SECONDS]
    for c in stale:
        c.close()
    if conn is not None:
        conn.timeout = timeout
        if conn.sock is not None:
            conn.sock.settimeout(timeout)
        return conn, True
    scheme, host, port = key
    if scheme == "https":
        return http.client.HTTPSConnection(host, port, timeout=timeout, context=_SSL_CTX), False
    return http.client.HTTPConnection(host, port, timeout=timeout), False


def _pool_release(key: tuple[str, str, int], conn: http.client.HTTPConnection) -> None:
    with _pool_lock:
        idle = _pool_idle.setdefault(key, [])
        if len(idle) < _POOL_MAX_IDLE_PER_HOST:
            idle.append((conn, time.monotonic()))
            return
    conn.close()


def close_pool() -> None:
    """Alle Leerlauf-Verbindungen schließen (z.B. nach Wechsel des Sync-Servers)."""
    with _pool_lock:
        conns = [c for idle in _pool_idle.values() for c, _ in idle]
        _pool_idle.clear()
    for c in conns:
        c.close()


def _http_request(
    method: str,
    url: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 8,
) -> tuple[int, http.client.HTTPMessage, bytes]:
    """Führt einen HTTP-Request über eine (wiederverwendete) Pool-Verbindung aus.

    Gibt (status, headers, body) zurück; wirft SyncHTTPError bei Status >= 400.
    War eine wiederverwendete Verbindung inzwischen serverseitig geschlossen,
    wird genau einmal mit einer frischen Verbindung wiederholt.
    """
    parts = urlsplit(url)
    scheme = parts.scheme or "https"
    host = parts.hostname or ""
    port = parts.port or (443 if scheme == "https" else 80)
    target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    key = (scheme, host, port)

    for attempt in (0, 1):
        conn, reused = _pool_acquire(key, timeout)
        try:
            conn.request(method, target, body=body, headers=headers or {})
            resp = conn.getresponse()
            data = resp.read()
        except (ConnectionError, http.client.BadStatusLine, http.client.CannotSendRequest):
            conn.close()
            if reused and attempt == 0:
                continue
            raise
        except BaseException:
            conn.close()
            raise
        if resp.will_close:
            conn.close()
        else:
            _pool_release(key, conn)
        if resp.status >= 400:
            raise SyncHTTPError(resp.status, resp.reason, data)
        return resp.status, resp.headers, data
    raise ConnectionError("unreachable")  # pragma: no cover


# ── Änderungserkennung für Voll-Pushes ─────────────────────────────────────
#
# Personen, Aufgaben, Kalender, Abfall, Lichtszenen usw. wurden jede Minute
# vollständig neu hochgeladen — auch wenn sich nichts geändert hatte. Jetzt
# wird ein Payload nur gesendet, wenn er sich seit dem letzten erfolgreichen
# Push geändert hat, spätestens aber nach `refresh` Sekunden (Sicherheitsnetz,
# falls der Server Daten verloren hat).

_PUSH_REFRESH_SECONDS = 1800.0
_push_cache: dict[str, tuple[str, float]] = {}
_push_cache_lock = threading.Lock()


def _push_if_changed(
    key: str, method: str, path: str, body: dict, refresh: float = _PUSH_REFRESH_SECONDS
) -> dict | None:
    digest = hashlib.sha256(
        json.dumps([method, path, body], sort_keys=True, default=str).encode()
    ).hexdigest()
    now = time.monotonic()
    with _push_cache_lock:
        prev = _push_cache.get(key)
    if prev and prev[0] == digest and now - prev[1] < refresh:
        return {"skipped": True}
    result = _sync_request(method, path, body)
    if result is not None and not (isinstance(result, dict) and result.get("error")):
        with _push_cache_lock:
            _push_cache[key] = (digest, now)
    return result


def reset_push_cache() -> None:
    with _push_cache_lock:
        _push_cache.clear()

# Token-Cache für email/password Auth (verhindert Login-Spam)
_token_cache: dict[str, Any] = {
    "access_token":   "",
    "refresh_token":  "",
    "expires_at":     None,  # datetime oder None
    "base_url":       "",
}
_token_lock = threading.Lock()


def reset_token_cache() -> None:
    """Token-Cache leeren — sofort neuen Login erzwingen (z.B. nach Credential-Änderung)."""
    with _token_lock:
        _token_cache.update({"access_token": "", "refresh_token": "", "expires_at": None, "base_url": ""})
    reset_push_cache()
    close_pool()


def push_device_heartbeat() -> None:
    """Registriert dieses Gerät mit seinem Namen am Sync-Server."""
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.license_service import LicenseService
    try:
        device_id = LicenseService.device_id()
        cfg = IntegrationConfigService().get_config()
        name = (cfg.get("system") or {}).get("device", {}).get("name") or "Erika"
    except Exception:
        return
    _sync_request("POST", "/devices/erika/heartbeat", {"device_id": device_id, "name": name})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _do_login(url: str, email: str, password: str) -> tuple[str, str] | None:
    """Führt POST /auth/login aus. Gibt (access_token, refresh_token) zurück."""
    body = json.dumps({"email": email, "password": password}).encode()
    try:
        _, _, raw = _http_request(
            "POST", f"{url}/auth/login", body, {"Content-Type": "application/json"}, timeout=10
        )
        data = json.loads(raw)
        return data["access_token"], data.get("refresh_token", "")
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="sync", message=f"Login am Sync Server fehlgeschlagen ({url}): {type(exc).__name__}: {exc}")
        return None


def _do_refresh(url: str, refresh_token: str) -> tuple[str, str] | None:
    """Führt POST /auth/refresh aus. Gibt (access_token, refresh_token) zurück."""
    body = json.dumps({"refresh_token": refresh_token}).encode()
    try:
        _, _, raw = _http_request(
            "POST", f"{url}/auth/refresh", body, {"Content-Type": "application/json"}, timeout=10
        )
        data = json.loads(raw)
        return data["access_token"], data.get("refresh_token", "")
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="sync", message=f"Token-Refresh am Sync Server fehlgeschlagen ({url}): {type(exc).__name__}: {exc}")
        return None


def _do_issue_device_token(url: str, access_token: str) -> str | None:
    """Führt POST /auth/device-token aus (authentifiziert mit einem frischen
    persönlichen Access-Token). Gibt den neuen Geräte-Token zurück oder None."""
    try:
        _, _, raw = _http_request(
            "POST", f"{url}/auth/device-token", b"", {"Authorization": f"Bearer {access_token}"}, timeout=10
        )
        data = json.loads(raw)
        return str(data.get("device_token") or "") or None
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="sync", message=f"Geräte-Token-Anfrage am Sync Server fehlgeschlagen ({url}): {type(exc).__name__}: {exc}")
        return None


def _get_token_via_email(url: str, email: str, password: str) -> str:
    """Gibt ein gültiges Access-Token zurück (mit automatischem Refresh)."""
    now = datetime.now(timezone.utc)
    with _token_lock:
        c = _token_cache
        if (
            c["access_token"]
            and c["base_url"] == url
            and c["expires_at"] is not None
            and now < c["expires_at"] - timedelta(minutes=5)
        ):
            return c["access_token"]

        # Refresh versuchen wenn Token vorhanden aber abgelaufen
        if c["refresh_token"] and c["base_url"] == url:
            result = _do_refresh(url, c["refresh_token"])
            if result:
                access, refresh = result
                c["access_token"]  = access
                c["refresh_token"] = refresh
                c["expires_at"]    = now + timedelta(hours=1)
                c["base_url"]      = url
                return access

        # Frischer Login
        result = _do_login(url, email, password)
        if result:
            access, refresh = result
            c["access_token"]  = access
            c["refresh_token"] = refresh
            c["expires_at"]    = now + timedelta(hours=1)
            c["base_url"]      = url
            return access

    return ""


def get_credentials() -> tuple[str, str]:
    """Sync-URL und Token laden.

    Gibt (sync_url, bearer_token) zurück. Beide leer → kein Sync konfiguriert.
    """
    try:
        lic = json.loads(_LICENSE_FILE.read_text(encoding="utf-8"))
        url   = str(lic.get("sync_url")      or "").rstrip("/")
        device_token = str(lic.get("sync_device_token") or "").strip()
        if url and device_token:
            return url, device_token
        email = str(lic.get("sync_email")    or "").strip()
        pw    = str(lic.get("sync_password") or "").strip()
        if url and email and pw:
            tok = _get_token_via_email(url, email, pw)
            return url, tok
        tok = str(lic.get("sync_jwt") or "")
        if url and tok:
            return url, tok
    except Exception:
        pass

    # Fallback: Env-Vars
    url   = os.getenv("SYNC_SERVER_URL",   "").rstrip("/")
    email = os.getenv("SYNC_EMAIL",        "").strip()
    pw    = os.getenv("SYNC_PASSWORD",     "").strip()
    if url and email and pw:
        tok = _get_token_via_email(url, email, pw)
        return url, tok
    return url, os.getenv("SYNC_SERVER_TOKEN", "")


def _row(r) -> dict[str, Any]:
    return {
        "id":         r["id"],
        "text":       r["text"],
        "checked":    bool(r["checked"]),
        "sort_order": r["sort_order"],
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
        "deleted":    bool(r["deleted"]),
    }


# ── Lokale CRUD ────────────────────────────────────────────────────────────

def list_items() -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM sync_items WHERE deleted = 0 ORDER BY sort_order ASC, created_at ASC"
        ).fetchall()
    return [_row(r) for r in rows]


def items_max_updated_at() -> str | None:
    """Für Change-Detection im SSE-Stream — schließt gelöschte Einträge ein,
    damit eine Löschung ebenfalls ein Update auslöst."""
    with get_connection() as conn:
        row = conn.execute("SELECT MAX(updated_at) AS m FROM sync_items").fetchone()
    return row["m"] if row else None


def create_item(text: str) -> dict[str, Any]:
    text = text.strip()
    if not text:
        raise ValueError("text darf nicht leer sein")
    now     = _now()
    item_id = str(uuid.uuid4())
    with get_connection() as conn:
        next_order = (conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM sync_items WHERE deleted = 0"
        ).fetchone()[0])
        conn.execute(
            "INSERT INTO sync_items(id, text, checked, sort_order, created_at, updated_at, deleted) VALUES (?,?,0,?,?,?,0)",
            (item_id, text, next_order, now, now),
        )
        row = conn.execute("SELECT * FROM sync_items WHERE id = ?", (item_id,)).fetchone()
    return _row(row)


def update_item(item_id: str, text: str | None = None, checked: bool | None = None, sort_order: int | None = None) -> dict[str, Any] | None:
    now = _now()
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM sync_items WHERE id = ? AND deleted = 0", (item_id,)
        ).fetchone()
        if not row:
            return None
        new_text       = text.strip()    if text       is not None else row["text"]
        new_checked    = int(checked)    if checked    is not None else row["checked"]
        new_sort_order = int(sort_order) if sort_order is not None else row["sort_order"]
        conn.execute(
            "UPDATE sync_items SET text=?, checked=?, sort_order=?, updated_at=? WHERE id=?",
            (new_text, new_checked, new_sort_order, now, item_id),
        )
        row = conn.execute("SELECT * FROM sync_items WHERE id=?", (item_id,)).fetchone()
    return _row(row)


def delete_item(item_id: str) -> bool:
    now = _now()
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE sync_items SET deleted=1, updated_at=? WHERE id=? AND deleted=0",
            (now, item_id),
        )
    return cur.rowcount > 0


def clear_checked() -> int:
    now = _now()
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE sync_items SET deleted=1, updated_at=? WHERE checked=1 AND deleted=0",
            (now,),
        )
    return cur.rowcount


# ── Sync-Hilfsfunktionen ───────────────────────────────────────────────────

def _sync_request(method: str, path: str, body: dict | None = None) -> dict | None:
    url_base, token = get_credentials()
    if not url_base or not token:
        return None
    data = json.dumps(body).encode() if body else None
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    try:
        _, _, raw = _http_request(method, f"{url_base}{path}", data, headers, timeout=8)
        return json.loads(raw)
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="sync", message=f"Sync-Request {method} {path} fehlgeschlagen: {type(exc).__name__}: {exc}")
        return None


def _sync_request_bytes(
    method: str, path: str, body: bytes | None = None, content_type: str | None = None
) -> tuple[bytes, str] | None:
    """Wie _sync_request, aber für rohe Binärdaten (z.B. Foto-Nachrichten) —
    liefert (bytes, content_type) statt geparstem JSON."""
    url_base, token = get_credentials()
    if not url_base or not token:
        return None
    headers = {"Authorization": f"Bearer {token}"}
    if content_type:
        headers["Content-Type"] = content_type
    try:
        _, resp_headers, raw = _http_request(method, f"{url_base}{path}", body, headers, timeout=8)
        return raw, resp_headers.get("Content-Type", "image/jpeg")
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="sync", message=f"Sync-Request (binär) {method} {path} fehlgeschlagen: {type(exc).__name__}: {exc}")
        return None


def push_item(item: dict[str, Any]) -> None:
    if item.get("deleted"):
        _sync_request("DELETE", f"/items/{item['id']}")
    else:
        # checked in derselben Anfrage mitschicken statt in einem separaten
        # PATCH hinterher — vermeidet ein Zeitfenster mit falschem Status auf
        # dem Server und eine dauerhafte Divergenz falls der zweite Aufruf
        # fehlschlägt, während der erste bereits durchging.
        _sync_request("POST", "/items", {
            "id":         item["id"],
            "text":       item["text"],
            "sort_order": item["sort_order"],
            "created_at": item["created_at"],
            "checked":    bool(item.get("checked")),
        })
    _mark_synced(item["id"])


def pull_and_merge(since: str | None = None) -> int:
    path   = "/items" + (f"?since={since}" if since else "")
    result = _sync_request("GET", path)
    if not result:
        return 0
    merged = 0
    now    = _now()
    with get_connection() as conn:
        for item in result.get("items", []):
            existing  = conn.execute(
                "SELECT updated_at FROM sync_items WHERE id = ?", (item["id"],)
            ).fetchone()
            remote_ts = item.get("updated_at", "")
            if existing and existing["updated_at"] >= remote_ts:
                continue
            conn.execute(
                """
                INSERT OR REPLACE INTO sync_items
                    (id, text, checked, sort_order, created_at, updated_at, deleted, synced_at)
                VALUES (?,?,?,?,?,?,?,?)
                """,
                (
                    item["id"], item.get("text", ""),
                    int(bool(item.get("checked"))),
                    item.get("sort_order", 0),
                    item.get("created_at", now),
                    remote_ts,
                    int(bool(item.get("deleted"))),
                    now,
                ),
            )
            merged += 1
    # Server-Watermark aus der Antwort persistieren — NICHT lokale synced_at-Zeiten
    # verwenden. Ein lokaler Push (push_unsynced) darf den "since"-Cursor für den
    # NÄCHSTEN Pull nicht künstlich auf "jetzt" vorziehen, sonst werden zeitgleiche
    # Änderungen anderer Geräte (z.B. der App), die noch nicht abgeholt wurden,
    # dauerhaft übersprungen.
    server_time = result.get("server_time")
    if server_time:
        _save_last_sync_time(server_time)
    return merged


def get_last_sync_time() -> str | None:
    try:
        return _ITEMS_WATERMARK_FILE.read_text(encoding="utf-8").strip() or None
    except FileNotFoundError:
        return None


def _save_last_sync_time(server_time: str) -> None:
    _ITEMS_WATERMARK_FILE.parent.mkdir(parents=True, exist_ok=True)
    _ITEMS_WATERMARK_FILE.write_text(server_time, encoding="utf-8")


def _mark_synced(item_id: str) -> None:
    now = _now()
    with get_connection() as conn:
        conn.execute("UPDATE sync_items SET synced_at=? WHERE id=?", (now, item_id))


def push_unsynced() -> int:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM sync_items WHERE synced_at IS NULL OR updated_at > synced_at"
        ).fetchall()
    count = 0
    for r in rows:
        push_item(_row(r) | {"deleted": bool(r["deleted"])})
        count += 1
    return count


def reconcile_items() -> int:
    """Push active local items that are missing from the server (handles server data loss)."""
    result = _sync_request("GET", "/items")
    if result is None:
        return 0
    server_ids = {item["id"] for item in result.get("items", []) if not item.get("deleted")}
    with get_connection() as conn:
        local_active = conn.execute("SELECT * FROM sync_items WHERE deleted=0").fetchall()
    count = 0
    for r in local_active:
        if r["id"] not in server_ids:
            push_item(_row(r) | {"deleted": False})
            count += 1
    return count


# ── Personen ───────────────────────────────────────────────────────────────

def push_persons() -> int:
    with get_connection() as conn:
        rows = conn.execute("SELECT id, name FROM persons").fetchall()
    count = 0
    for r in rows:
        result = _push_if_changed(f"person:{r['id']}", "POST", "/persons", {
            "id":   str(r["id"]),
            "name": r["name"],
        })
        if result:
            count += 1
    return count


# ── Notizen ────────────────────────────────────────────────────────────────

def _notes_push_key() -> str:
    return "__notes_push_sync__"


def _notes_pull_key() -> str:
    return "__notes_pull_sync__"


def _get_notes_last_sync() -> str | None:
    return _get_state_ts(_notes_push_key())


def _set_notes_last_sync(ts: str) -> None:
    _set_state_ts(_notes_push_key(), ts)


def _get_notes_pull_sync() -> str | None:
    return _get_state_ts(_notes_pull_key())


def _set_notes_pull_sync(ts: str) -> None:
    _set_state_ts(_notes_pull_key(), ts)


def push_notes() -> int:
    since = _get_notes_last_sync()
    with get_connection() as conn:
        if since:
            rows = conn.execute(
                "SELECT * FROM person_notes WHERE updated_at > ? ORDER BY updated_at ASC",
                (since,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM person_notes ORDER BY updated_at ASC"
            ).fetchall()
    now = _now()
    count = 0
    for r in rows:
        sync_id = str(r["id"])
        result = _sync_request("POST", "/notes", {
            "id":         sync_id,
            "title":      r["title"],
            "content":    r["content"],
            "person_id":  str(r["person_id"]) if r["person_id"] else None,
            "created_at": r["created_at"],
        })
        if result and not result.get("error"):
            # sync_server_id lokal setzen damit pull_notes das Original erkennt
            if not r["sync_server_id"]:
                with get_connection() as conn2:
                    conn2.execute(
                        "UPDATE person_notes SET sync_server_id=? WHERE id=?",
                        (sync_id, r["id"]),
                    )
            count += 1
    if count > 0:
        _set_notes_last_sync(now)
    return count


def pull_notes() -> int:
    since = _get_notes_pull_sync()
    now   = _now()
    path  = "/notes" + (f"?since={since}" if since else "")
    result = _sync_request("GET", path)
    if not result:
        return 0
    merged = 0
    with get_connection() as conn:
        for note in result.get("notes", []):
            sync_id = str(note["id"])
            remote_ts = note.get("updated_at", "")
            if note.get("deleted"):
                conn.execute(
                    "DELETE FROM person_notes WHERE sync_server_id = ?", (sync_id,)
                )
                merged += 1
                continue
            existing = conn.execute(
                "SELECT id, updated_at FROM person_notes WHERE sync_server_id = ?", (sync_id,)
            ).fetchone()
            if existing and existing["updated_at"] >= remote_ts:
                continue
            person_id = int(note["person_id"]) if note.get("person_id") else None
            if existing:
                conn.execute(
                    "UPDATE person_notes SET title=?, content=?, person_id=?, updated_at=? WHERE id=?",
                    (note["title"], note.get("content", ""), person_id, remote_ts, existing["id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO person_notes(title, content, person_id, created_at, updated_at, sync_server_id) VALUES (?,?,?,?,?,?)",
                    (
                        note["title"], note.get("content", ""),
                        person_id,
                        note.get("created_at", remote_ts),
                        remote_ts,
                        sync_id,
                    ),
                )
            merged += 1
    _set_notes_pull_sync(now)
    return merged


# ── Erinnerungen ───────────────────────────────────────────────────────────

def _reminders_push_key() -> str:
    return "__reminders_push_sync__"


def _reminders_pull_key() -> str:
    return "__reminders_pull_sync__"


def _get_reminders_last_sync() -> str | None:
    return _get_state_ts(_reminders_push_key())


def _set_reminders_last_sync(ts: str) -> None:
    _set_state_ts(_reminders_push_key(), ts)


def _get_reminders_pull_sync() -> str | None:
    return _get_state_ts(_reminders_pull_key())


def _set_reminders_pull_sync(ts: str) -> None:
    _set_state_ts(_reminders_pull_key(), ts)


def _get_state_ts(key: str) -> str | None:
    import json as _json
    with get_connection() as conn:
        row = conn.execute(
            "SELECT value FROM system_state WHERE key = ?", (key,)
        ).fetchone()
    if not row:
        return None
    try:
        return _json.loads(row["value"]).get("t")
    except Exception:
        return None


def _set_state_ts(key: str, ts: str) -> None:
    import json as _json
    with get_connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO system_state(key, value) VALUES (?,?)",
            (key, _json.dumps({"t": ts})),
        )


def _push_dismissal(sync_id: str, local_id: int) -> None:
    """Wie _sync_request PATCH, unterscheidet aber 404 (Erinnerung existiert
    serverseitig nicht mehr) von anderen Fehlern: bei 404 wird die lokale
    Verknüpfung gelöst, damit push_reminders() sie nicht jede Minute erneut
    (erfolglos) an denselben inzwischen gelöschten Server-Datensatz schickt."""
    url_base, token = get_credentials()
    if not url_base or not token:
        return
    try:
        _http_request(
            "PATCH",
            f"{url_base}/reminders/{sync_id}",
            json.dumps({"dismissed": True}).encode(),
            {"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            timeout=8,
        )
    except SyncHTTPError as exc:
        if exc.code == 404:
            with get_connection() as conn:
                conn.execute("UPDATE reminders SET sync_server_id=NULL WHERE id=?", (local_id,))
        else:
            from app.audit.service import AuditService
            AuditService().log_warn(source="sync", message=f"Sync-Request PATCH /reminders/{sync_id} fehlgeschlagen: HTTPError: {exc}")
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="sync", message=f"Sync-Request PATCH /reminders/{sync_id} fehlgeschlagen: {type(exc).__name__}: {exc}")


def push_reminders() -> int:
    since = _get_reminders_last_sync()
    with get_connection() as conn:
        if since:
            rows = conn.execute(
                "SELECT * FROM reminders WHERE created_at > ? ORDER BY created_at ASC",
                (since,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM reminders ORDER BY created_at ASC").fetchall()
        # Push dismissals for already-synced reminders — created_at might predate since
        dismissed_rows = conn.execute(
            "SELECT * FROM reminders WHERE dismissed=1 AND sync_server_id IS NOT NULL"
        ).fetchall()
    now = _now()
    count = 0
    for r in rows:
        sync_id = str(r["id"])
        result = _sync_request("POST", "/reminders", {
            "id":          sync_id,
            "text":        r["text"],
            "fire_at":     r["fire_at"],
            "person_name": r["person_name"],
            "created_at":  r["created_at"],
        })
        if result and not result.get("error"):
            if r["dismissed"]:
                _sync_request("PATCH", f"/reminders/{sync_id}", {"dismissed": True})
            if r["notified"]:
                _sync_request("PATCH", f"/reminders/{sync_id}", {"notified": True})
            if not r["sync_server_id"]:
                with get_connection() as conn2:
                    conn2.execute(
                        "UPDATE reminders SET sync_server_id=? WHERE id=?",
                        (sync_id, r["id"]),
                    )
            count += 1
    # Push dismissals for reminders that were already synced before last push
    for r in dismissed_rows:
        _push_dismissal(r["sync_server_id"], r["id"])
    if count > 0:
        _set_reminders_last_sync(now)
    return count


def pull_reminders() -> int:
    since = _get_reminders_pull_sync()
    now   = _now()
    path  = "/reminders" + (f"?since={since}" if since else "")
    result = _sync_request("GET", path)
    if not result:
        return 0
    merged = 0
    with get_connection() as conn:
        for rem in result.get("reminders", []):
            sync_id = str(rem["id"])
            if rem.get("deleted"):
                conn.execute("DELETE FROM reminders WHERE sync_server_id = ?", (sync_id,))
                merged += 1
                continue
            existing = conn.execute(
                "SELECT id, dismissed FROM reminders WHERE sync_server_id = ?", (sync_id,)
            ).fetchone()
            if existing:
                if rem.get("dismissed") and not existing["dismissed"]:
                    conn.execute("UPDATE reminders SET dismissed=1 WHERE id=?", (existing["id"],))
                merged += 1
            else:
                conn.execute(
                    "INSERT INTO reminders(text, fire_at, person_name, notified, dismissed, created_at, sync_server_id) VALUES (?,?,?,0,0,?,?)",
                    (
                        rem["text"],
                        rem["fire_at"],
                        rem.get("person_name"),
                        rem.get("created_at", _now()),
                        sync_id,
                    ),
                )
                merged += 1
    _set_reminders_pull_sync(now)
    return merged


# ── Hausaufgaben ───────────────────────────────────────────────────────────

def _chores_last_sync_key() -> str:
    return "__chores_last_sync__"


def _get_chores_last_sync() -> str | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT value FROM system_state WHERE key = ?", (_chores_last_sync_key(),)
        ).fetchone()
    if not row:
        return None
    import json as _json
    try:
        return _json.loads(row["value"]).get("t")
    except Exception:
        return None


def _set_chores_last_sync(ts: str) -> None:
    import json as _json
    with get_connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO system_state(key, value) VALUES (?,?)",
            (_chores_last_sync_key(), _json.dumps({"t": ts})),
        )


def push_chore_tasks() -> int:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, name, icon, sort_order, active, points, created_at, updated_at FROM chore_tasks"
        ).fetchall()
    count = 0
    for r in rows:
        result = _push_if_changed(f"chore_task:{r['id']}", "POST", "/chores/tasks", {
            "id":         str(r["id"]),
            "name":       r["name"],
            "icon":       r["icon"],
            "sort_order": r["sort_order"],
            "active":     bool(r["active"]),
            "points":     r["points"] if r["points"] is not None else 1,
            "created_at": r["created_at"],
        })
        if result and not result.get("error"):
            count += 1
    return count


def push_chore_completions() -> int:
    since = _get_chores_last_sync()
    with get_connection() as conn:
        if since:
            rows = conn.execute(
                "SELECT * FROM chore_completions WHERE completed_at > ? ORDER BY completed_at ASC",
                (since,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM chore_completions ORDER BY completed_at ASC"
            ).fetchall()
    count = 0
    last_pushed_at: str | None = None
    for r in rows:
        result = _sync_request("POST", "/chores/completions", {
            "id":           str(r["id"]),
            "task_id":      str(r["task_id"]),
            "person_id":    str(r["person_id"]),
            "completed_at": r["completed_at"],
        })
        if result and not result.get("error"):
            count += 1
            last_pushed_at = r["completed_at"]
    # Advance cursor only to the last successfully pushed completion's timestamp.
    # Using _now() would skip all existing completions when a newer pull-derived
    # entry happens to succeed first.
    if last_pushed_at:
        _set_chores_last_sync(last_pushed_at)
    return count


def _get_chores_last_pull() -> str | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT value FROM system_state WHERE key = ?", ("__chores_last_pull__",)
        ).fetchone()
    if not row:
        return None
    import json as _json
    try:
        return _json.loads(row["value"]).get("t")
    except Exception:
        return None


def _set_chores_last_pull(ts: str) -> None:
    import json as _json
    with get_connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO system_state(key, value) VALUES (?,?)",
            ("__chores_last_pull__", _json.dumps({"t": ts})),
        )


def pull_chore_completions() -> int:
    since = _get_chores_last_pull()
    path  = "/chores/completions" + (f"?since={since}" if since else "")
    result = _sync_request("GET", path)
    if not result:
        return 0
    merged = 0
    with get_connection() as conn:
        for comp in result.get("completions", []):
            sync_id = str(comp.get("id", ""))

            # task_id / person_id müssen lokale Integer sein
            try:
                task_id   = int(comp["task_id"])
                person_id = int(comp["person_id"])
            except (ValueError, TypeError):
                continue

            if comp.get("deleted"):
                try:
                    local_id = int(sync_id)
                    conn.execute("DELETE FROM chore_completions WHERE id = ?", (local_id,))
                except (ValueError, TypeError):
                    conn.execute(
                        "DELETE FROM chore_completions WHERE sync_id = ?", (sync_id,)
                    )
                merged += 1
                continue

            # Duplikat-Prüfung: Integer-IDs über id, UUID-IDs über sync_id
            try:
                local_id = int(sync_id)
                existing = conn.execute(
                    "SELECT id FROM chore_completions WHERE id = ?", (local_id,)
                ).fetchone()
            except (ValueError, TypeError):
                local_id = None
                existing = conn.execute(
                    "SELECT id FROM chore_completions WHERE sync_id = ?", (sync_id,)
                ).fetchone()

            if existing:
                continue

            try:
                if local_id is not None:
                    conn.execute(
                        "INSERT INTO chore_completions(id, task_id, person_id, completed_at) VALUES (?,?,?,?)",
                        (local_id, task_id, person_id, comp["completed_at"]),
                    )
                else:
                    conn.execute(
                        "INSERT INTO chore_completions(task_id, person_id, completed_at, sync_id) VALUES (?,?,?,?)",
                        (task_id, person_id, comp["completed_at"], sync_id),
                    )
                merged += 1
            except Exception:
                pass
    _set_chores_last_pull(_now())
    return merged


def push_chore_completion_deletion(completion_id: int, sync_id: str | None = None) -> None:
    """Informiert den Sync-Server über eine lokal gelöschte Completion."""
    remote_id = sync_id if sync_id else str(completion_id)
    _sync_request("DELETE", f"/chores/completions/{remote_id}")


# ── Abfallkalender ─────────────────────────────────────────────────────────

def push_waste() -> bool:
    from datetime import date
    try:
        from app.services.waste_service import WasteService
        from app.services.integration_config_service import IntegrationConfigService
        config = IntegrationConfigService().get_config()
        waste_cfg = config.get("waste") or {}
        if not waste_cfg.get("enabled"):
            return False
        bins_cfg = waste_cfg.get("bins") or []
        entity   = (waste_cfg.get("calendar_entity") or "calendar.abfallkalender").strip()
        from app.search.providers.homeassistant import HomeAssistantProvider
        ha     = HomeAssistantProvider()
        events = ha.get_events_upcoming(days=42, selected_calendars=[entity])
        today  = date.today()
        result_events: list[dict] = []
        seen: set[tuple] = set()
        for ev in events:
            title = (ev.get("summary") or ev.get("title") or "").lower()
            start = ev.get("start") or {}
            dstr  = start.get("date") or (start.get("dateTime", "")[:10])
            if not dstr:
                continue
            try:
                edate = date.fromisoformat(dstr)
            except ValueError:
                continue
            if edate < today:
                continue
            days = (edate - today).days
            for rule in bins_cfg:
                match = str(rule.get("match") or "").lower().strip()
                if match and match in title:
                    key = (dstr, rule.get("label", match))
                    if key not in seen:
                        seen.add(key)
                        result_events.append({
                            "date":   dstr,
                            "label":  rule.get("label") or match,
                            "color":  rule.get("color") or "black",
                            "days":   days,
                        })
                    break
        result_events.sort(key=lambda e: e["date"])
        _push_if_changed("waste", "POST", "/waste", {"events": result_events})
        return True
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="sync", message=f"Abfallkalender-Sync fehlgeschlagen: {type(exc).__name__}: {exc}")
        return False


# ── News ────────────────────────────────────────────────────────────────────

_news_push_key = "__news_push_sync__"


def push_news() -> bool:
    try:
        import time as _time
        import json as _json
        # Nur alle 10 Minuten pushen — News ändern sich selten
        with get_connection() as conn:
            row = conn.execute(
                "SELECT value FROM system_state WHERE key=?", (_news_push_key,)
            ).fetchone()
        if row:
            last = _json.loads(row["value"]).get("t", 0)
            if _time.time() - float(last) < 600:
                return True

        from app.api.routers.content import get_news, _news_cache
        from app.services.integration_config_service import IntegrationConfigService
        from datetime import datetime, timezone, timedelta
        # Populate cache if empty
        if not _news_cache.get("items"):
            get_news()
        cfg = IntegrationConfigService()
        lookback = cfg.get_news_lookback_hours()
        cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback)

        def _pd(v: str):
            try:
                dt = datetime.fromisoformat(v)
                return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
            except Exception:
                return datetime.min.replace(tzinfo=timezone.utc)

        items = [
            {
                "title":      i["title"],
                "link":       i.get("link", ""),
                "pub_date":   i.get("pub_date", ""),
                "description": (i.get("description") or "")[:200],
                "source":     i.get("source", ""),
                "source_key": i.get("source_key", ""),
            }
            for i in _news_cache.get("items", [])
            if _pd(i.get("pub_date", "")) >= cutoff
        ][:30]

        _sync_request("POST", "/news", {"items": items})
        with get_connection() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO system_state(key,value) VALUES(?,?)",
                (_news_push_key, _json.dumps({"t": str(_time.time())})),
            )
        return True
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="sync", message=f"News-Sync fehlgeschlagen: {type(exc).__name__}: {exc}")
        return False


# ── PV ──────────────────────────────────────────────────────────────────────

# Tagesdaten (feed-in, grid draw, costs) werden aus der HA-History berechnet —
# das ist teuer, daher nur alle 60 Sekunden neu abgerufen.
_pv_daily_cache: dict = {"data": None, "ts": 0.0}
_PV_DAILY_TTL = 60.0


def push_pv() -> bool:
    import time as _time
    try:
        from app.services.integration_config_service import IntegrationConfigService
        from app.services.pv_service import PvService
        from app.api.routers.ha_energy_costs import (
            _energy_sensors,
            _energy_tariffs,
            _integrate_power_daily_from_history,
            _energy_costs,
            _fixed_costs,
            _LOCAL_TZ,
        )
        from app.search.providers.homeassistant import HomeAssistantProvider
        from datetime import datetime, timezone

        cfg = IntegrationConfigService().get_config()
        pv_cfg = cfg.get("pv") or {}
        if not pv_cfg.get("enabled"):
            return False

        # ── Echtzeitdaten (immer frisch) ──────────────────────────────────
        sensors = pv_cfg.get("sensors") or {}
        state = PvService().get_state(sensors)

        def _val(key: str):
            entry = state.get(key)
            if not entry:
                return None
            v = entry.get("value")
            if v is None or str(v).lower() in ("unavailable", "unknown", ""):
                return None
            try:
                return float(v)
            except (TypeError, ValueError):
                return None

        # ── Tagesdaten aus HA-History (gecacht) ──────────────────────────
        now_t = _time.time()
        if now_t - _pv_daily_cache["ts"] >= _PV_DAILY_TTL:
            sensors_cfg = _energy_sensors(cfg)
            feed_in_ct, grid_ct, base_eur_year, extra_eur_year = _energy_tariffs(cfg)
            annual_fixed = base_eur_year + extra_eur_year

            now_loc = datetime.now(_LOCAL_TZ)
            now_utc = now_loc.astimezone(timezone.utc)
            start_utc = now_loc.replace(
                hour=0, minute=0, second=0, microsecond=0
            ).astimezone(timezone.utc)
            today_key = now_loc.strftime("%Y-%m-%d")

            ha = HomeAssistantProvider()
            daily_feed_in  = 0.0
            daily_grid_draw = 0.0

            for s in sensors_cfg:
                eid = s.get("entity_id", "")
                if not eid:
                    continue
                signed = s.get("role") == "grid"
                daily = _integrate_power_daily_from_history(
                    eid, start_utc, now_utc, ha, signed
                )
                today = daily.get(today_key, {})
                if signed:
                    daily_feed_in  += today.get("einspeisung", 0.0)
                    daily_grid_draw += today.get("netzbezug", 0.0)

            costs = None
            if feed_in_ct > 0 or grid_ct > 0 or annual_fixed > 0:
                fixed_today = _fixed_costs(now_loc, now_loc, annual_fixed)
                costs = _energy_costs(daily_feed_in, daily_grid_draw, feed_in_ct, grid_ct, fixed_today)

            _pv_daily_cache["data"] = {
                "daily_feed_in_kwh":  round(daily_feed_in, 2)  if sensors_cfg else None,
                "daily_grid_draw_kwh": round(daily_grid_draw, 2) if sensors_cfg else None,
                "daily_earnings_eur": costs["einspeisung_value"] if costs else None,
                "daily_cost_eur":     costs["netzbezug_cost"]    if costs else None,
                "daily_saldo_eur":    costs["saldo"]             if costs else None,
            }
            _pv_daily_cache["ts"] = now_t

        cached = _pv_daily_cache["data"] or {}

        data = {
            "power_w":            _val("power"),
            "daily_kwh":          _val("daily"),
            "battery_pct":        _val("battery"),
            "grid_w":             _val("grid"),
            "house_w":            _val("house_consumption"),
            **cached,
        }
        # Unveränderte Werte (z.B. nachts) nur noch jede Minute erneut senden
        _push_if_changed("pv", "POST", "/pv", {"data": data}, refresh=60)
        return True
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="sync", message=f"PV-Sync fehlgeschlagen: {type(exc).__name__}: {exc}")
        return False


# ── Lichter ────────────────────────────────────────────────────────────────────

def push_lights() -> bool:
    try:
        from app.services.integration_config_service import IntegrationConfigService
        from app.services.light_service import LightService
        config = IntegrationConfigService().get_config()
        light_cfg = config.get("lights") or {}
        if not light_cfg.get("enabled", True):
            return False
        lights = LightService().list_lights(config)
        # Nur Top-Level-Gruppen: Mitglieder ausblenden (gleiche Logik wie Display-Panel)
        member_ids: set[str] = set()
        for light in lights:
            member_ids.update(str(m) for m in (light.get("members") or []))
        top_level = [l for l in lights if l.get("entity_id") not in member_ids]
        # HA meldet auch Attribut-Änderungen ohne sichtbare Auswirkung — nur
        # tatsächlich geänderte Zustände hochladen
        _push_if_changed("lights", "POST", "/lights", {"lights": top_level}, refresh=300)
        return True
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="sync", message=f"Lichter-Sync fehlgeschlagen: {type(exc).__name__}: {exc}")
        return False


def push_light_scenes() -> bool:
    try:
        from app.services.integration_config_service import IntegrationConfigService
        from app.database.db import get_connection as _rc_conn
        config = IntegrationConfigService().get_config()
        light_cfg = config.get("lights") or {}
        if not light_cfg.get("enabled", True):
            return False
        with _rc_conn() as conn:
            rows = conn.execute(
                "SELECT id, name FROM light_scenes ORDER BY created_at ASC"
            ).fetchall()
        scenes = [{"id": r["id"], "name": r["name"]} for r in rows]
        _push_if_changed("light_scenes", "POST", "/lights/scenes", {"scenes": scenes})
        return True
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="sync", message=f"Lichtszenen-Sync fehlgeschlagen: {type(exc).__name__}: {exc}")
        return False


def poll_light_commands() -> int:
    try:
        result = _sync_request("GET", "/lights/commands/pending")
        if not result:
            return 0
        commands = result.get("commands") or []
        if not commands:
            return 0
        import json as _json
        from app.services.integration_config_service import IntegrationConfigService
        from app.services.light_service import LightService
        from app.database.db import get_connection as _rc_conn
        config = IntegrationConfigService().get_config()
        svc = LightService()
        done_ids: list[str] = []
        for cmd in commands:
            try:
                if cmd["type"] == "control":
                    svc.control_light(cmd["payload"])
                elif cmd["type"] == "scene_apply":
                    scene_id = cmd["payload"].get("scene_id")
                    if scene_id is not None:
                        with _rc_conn() as conn:
                            row = conn.execute(
                                "SELECT light_states FROM light_scenes WHERE id = ?", (scene_id,)
                            ).fetchone()
                        if row:
                            states: list[dict] = _json.loads(row["light_states"])
                            for light in states:
                                entity_id = light.get("entity_id", "")
                                if not entity_id:
                                    continue
                                if light.get("state") == "off":
                                    svc.control_light({"entity_id": entity_id, "service": "turn_off"})
                                else:
                                    payload: dict = {"entity_id": entity_id, "service": "turn_on"}
                                    if light.get("brightness_pct") is not None:
                                        payload["brightness_pct"] = light["brightness_pct"]
                                    if light.get("hs_color"):
                                        payload["hs_color"] = light["hs_color"]
                                    elif light.get("color_temp_kelvin"):
                                        payload["color_temp_kelvin"] = light["color_temp_kelvin"]
                                    svc.control_light(payload)
            except Exception as exc:
                from app.audit.service import AuditService
                AuditService().log_warn(source="sync", message=f"Lichtbefehl {cmd.get('id')} ({cmd.get('type')}) fehlgeschlagen: {type(exc).__name__}: {exc}")
            done_ids.append(cmd["id"])
        if done_ids:
            _sync_request("POST", "/lights/commands/done", {"ids": done_ids})
        return len(done_ids)
    except Exception:
        return 0


# ── Kalender ────────────────────────────────────────────────────────────────

def push_calendar() -> bool:
    try:
        from app.services.integration_config_service import IntegrationConfigService
        from app.search.providers.homeassistant import HomeAssistantProvider

        cfg = IntegrationConfigService().get_config()
        cal_cfg = cfg.get("calendar") or {}
        selected = cal_cfg.get("selected_calendars") or None
        excluded = list(cal_cfg.get("excluded_calendars") or [])
        days = int(cal_cfg.get("sync_days") or 30)

        # Mülltonnen-Kalender nicht synchronisieren — wird in der App separat dargestellt
        waste_entity = ((cfg.get("waste") or {}).get("calendar_entity") or "calendar.abfallkalender").strip()
        if waste_entity not in excluded:
            excluded.append(waste_entity)

        ha = HomeAssistantProvider()
        raw_events = ha.get_events_upcoming(
            days=days,
            selected_calendars=selected,
            exclude_calendars=excluded if excluded else None,
        )

        events = []
        for ev in raw_events:
            start = ev.get("start") or {}
            end   = ev.get("end")   or {}
            events.append({
                "summary":     ev.get("summary", ""),
                "description": ev.get("description") or "",
                "start":       start.get("dateTime") or start.get("date") or "",
                "end":         end.get("dateTime")   or end.get("date")   or "",
                "all_day":     "dateTime" not in start,
                "calendar":    ev.get("_calendar", ""),
            })

        _push_if_changed("calendar", "POST", "/calendar", {"events": events})
        return True
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="sync", message=f"Kalender-Sync fehlgeschlagen: {type(exc).__name__}: {exc}")
        return False
