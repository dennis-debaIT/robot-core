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
# Verbindung (inkl. DNS-Lookup). Der Pool liegt in app.services.http_pool und
# wird auch vom Home-Assistant-Provider genutzt; hier nur der Sync-spezifische
# Aufruf mit dem (selbstsignierten) Server-Zertifikat.

from app.services import http_pool as _http_pool
from app.services.http_pool import HTTPError as SyncHTTPError, close_pool  # noqa: F401  (Re-Export)


def _http_request(
    method: str,
    url: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 8,
) -> tuple[int, http.client.HTTPMessage, bytes]:
    return _http_pool.request(method, url, body, headers, timeout, context=_SSL_CTX)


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

# Sperrzeit nach fehlgeschlagenem Login: 30 s, verdoppelt bis max. 10 Min.
# (sonst versucht der 3-s-Einkaufslisten-Loop pausenlos neu)
_LOGIN_BACKOFF_MIN_S = 30.0
_LOGIN_BACKOFF_MAX_S = 600.0
_login_backoff: dict[str, float] = {"until": 0.0, "delay": 0.0}


def reset_token_cache() -> None:
    """Token-Cache leeren — sofort neuen Login erzwingen (z.B. nach Credential-Änderung)."""
    with _token_lock:
        _token_cache.update({"access_token": "", "refresh_token": "", "expires_at": None, "base_url": ""})
        _login_backoff.update({"until": 0.0, "delay": 0.0})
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


LOGIN_WRONG = "E-Mail oder Passwort falsch"


def check_login(url: str, email: str, password: str) -> str:
    """Leer, wenn die Anmeldung klappt, sonst der Grund in Worten. „-“: Server nicht erreichbar, also nicht zu beurteilen."""
    body = json.dumps({"email": email, "password": password}).encode()
    try:
        _http_request("POST", f"{url}/auth/login", body, {"Content-Type": "application/json"}, timeout=10)
        return ""
    except SyncHTTPError as exc:
        return {401: LOGIN_WRONG, 403: "Dieses Konto ist gesperrt oder abgelaufen"}.get(exc.code, "-")
    except Exception:  # noqa: BLE001
        return "-"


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

        # Frischer Login — nach Fehlschlag erst nach Ablauf der Sperrzeit
        mono = time.monotonic()
        if mono < _login_backoff["until"]:
            return ""
        result = _do_login(url, email, password)
        if result:
            _login_backoff.update({"until": 0.0, "delay": 0.0})
            access, refresh = result
            c["access_token"]  = access
            c["refresh_token"] = refresh
            c["expires_at"]    = now + timedelta(hours=1)
            c["base_url"]      = url
            return access
        delay = min(_LOGIN_BACKOFF_MAX_S, max(_LOGIN_BACKOFF_MIN_S, _login_backoff["delay"] * 2))
        _login_backoff.update({"until": mono + delay, "delay": delay})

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

# Kurze Aussetzer der Leitung holt der nächste Durchlauf nach. Ins Protokoll kommt erst, was länger
# dauert, und dann einmal statt für jede einzelne Abfrage (2471 Warnungen in zehn Tagen, Dez. 2026).
OUTAGE_LOG_S = 300
_outage: dict[str, Any] = {"since": 0.0, "logged": False}
_outage_lock = threading.Lock()


def _net_ok() -> None:
    with _outage_lock:
        since, logged = _outage["since"], _outage["logged"]
        _outage.update(since=0.0, logged=False)
    if logged:
        from app.audit.service import AuditService
        AuditService().log_info(source="sync", message=f"Sync-Server wieder erreichbar, Ausfall etwa {max(1, round((time.monotonic() - since) / 60))} Minuten.")


def _net_failed(method: str, path: str, exc: Exception) -> None:
    from app.audit.service import AuditService
    if not isinstance(exc, (OSError, http.client.HTTPException)) or isinstance(exc, SyncHTTPError):
        AuditService().log_warn(source="sync", message=f"Sync-Request {method} {path} fehlgeschlagen: {type(exc).__name__}: {exc}")
        return
    now = time.monotonic()
    with _outage_lock:
        _outage["since"] = _outage["since"] or now
        tell = not _outage["logged"] and now - _outage["since"] >= OUTAGE_LOG_S
        _outage["logged"] = _outage["logged"] or tell
    if tell:
        AuditService().log_warn(source="sync", message=f"Sync-Server seit {OUTAGE_LOG_S // 60} Minuten nicht erreichbar ({method} {path.split('?')[0]}): {type(exc).__name__}: {exc}")


def _sync_request(method: str, path: str, body: dict | None = None) -> dict | None:
    url_base, token = get_credentials()
    if not url_base or not token:
        return None
    data = json.dumps(body).encode() if body else None
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    try:
        _, _, raw = _http_request(method, f"{url_base}{path}", data, headers, timeout=8)
        _net_ok()
        return json.loads(raw)
    except Exception as exc:
        _net_failed(method, path, exc)
        return None


def _sync_call(method: str, path: str, body: dict | None = None) -> tuple[int | None, Any]:
    """Wie _sync_request, liefert aber zusätzlich den HTTP-Status:
    (Status, JSON) bei Erfolg, (Fehlercode, None) bei HTTP-Fehler,
    (None, None) ohne Zugang oder bei Netzfehler."""
    url_base, token = get_credentials()
    if not url_base or not token:
        return None, None
    data = json.dumps(body).encode() if body else None
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    try:
        status, _, raw = _http_request(method, f"{url_base}{path}", data, headers, timeout=8)
        _net_ok()
        return status, (json.loads(raw) if raw else {})
    except SyncHTTPError as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="sync", message=f"Sync-Request {method} {path} fehlgeschlagen: HTTPError: {exc}")
        return exc.code, None
    except Exception as exc:
        _net_failed(method, path, exc)
        return None, None


def _ok(result: Any) -> bool:
    return result is not None and not (isinstance(result, dict) and result.get("error"))


# ── Dirty-Flag je Zeile (Notizen, Erinnerungen, Hausaufgaben-Erledigungen) ──
#
# Früher rückte je Tabelle ein Zeitstempel-Wasserzeichen vor (updated_at /
# created_at / completed_at > Wasserzeichen). Das verpasste rückdatierte
# Zeilen, Bearbeitungen (Erinnerungen nur nach created_at) und hing an der
# lokalen Uhr. Jetzt trägt jede Zeile ``sync_dirty``:
#
# * 0 = vom Server bestätigt (oder vom Server gezogen), > 0 = noch zu senden
# * neue Zeilen: Spalten-DEFAULT 1 — damit sind auch INSERTs aus fremdem Code
#   (NoteService, ChoreService, Erinnerungs-Tools) ohne Änderung dort erfasst
# * lokale Änderungen: Trigger zählt sync_dirty hoch (Generation)
# * Push sendet Zeilen mit sync_dirty > 0 und setzt nach der Bestätigung
#   ``sync_dirty = 0 WHERE sync_dirty = <gesendete Generation>`` — eine
#   Änderung während des Sendens bleibt so dirty
# * Pull schreibt mit sync_dirty = 0 (neue Zeilen) bzw. setzt den Wert nach
#   dem Überschreiben zurück — gezogene Zeilen werden nie dirty
# * Pull-Cursor bleibt die ``server_time`` der Antwort
#
# Einkaufsliste (sync_items) hatte schon einen Zeilen-Merker (synced_at =
# bestätigter updated_at) und bleibt dabei; Personen, Aufgaben, Kalender usw.
# sind Voll-Pushes mit Änderungserkennung (_push_if_changed).

_DIRTY_TABLES = ("person_notes", "reminders", "chore_completions")

# Lokale Änderungen, die gesendet werden müssen. Erinnerungen: nur "erledigt"
# (Text/Zeit werden lokal nicht bearbeitet; "notified" ging schon bisher nur
# beim ersten Senden mit — bleibt so, kein zusätzlicher Verkehr)
_DIRTY_TRIGGERS = {
    "person_notes": (
        "CREATE TRIGGER IF NOT EXISTS trg_person_notes_sync_dirty "
        "AFTER UPDATE OF title, content, person_id ON person_notes "
        "BEGIN UPDATE person_notes SET sync_dirty = sync_dirty + 1 WHERE id = NEW.id; END"
    ),
    "reminders": (
        "CREATE TRIGGER IF NOT EXISTS trg_reminders_sync_dirty "
        "AFTER UPDATE OF dismissed ON reminders "
        "WHEN NEW.dismissed IS NOT OLD.dismissed "
        "BEGIN UPDATE reminders SET sync_dirty = sync_dirty + 1 WHERE id = NEW.id; END"
    ),
    "chore_completions": (
        "CREATE TRIGGER IF NOT EXISTS trg_chore_completions_sync_dirty "
        "AFTER UPDATE OF task_id, person_id, completed_at ON chore_completions "
        "BEGIN UPDATE chore_completions SET sync_dirty = sync_dirty + 1 WHERE id = NEW.id; END"
    ),
}

_schema_lock = threading.Lock()


def _state_json(conn: Any, key: str, default: Any = None) -> Any:
    row = conn.execute("SELECT value FROM system_state WHERE key = ?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except Exception:
        return default


def _initial_dirty(conn: Any, table: str) -> None:
    """Anfangszustand aus den alten Wasserzeichen ableiten: was laut altem
    Verfahren schon gesendet war, ist sauber; was es noch gesendet hätte, ist
    dirty. So wird nichts massenhaft erneut gesendet und nichts geht verloren."""
    def wm(key: str) -> str | None:
        val = _state_json(conn, key)
        return val.get("t") if isinstance(val, dict) else None

    if table == "person_notes":
        since = wm("__notes_push_sync__")
        conn.execute(
            "UPDATE person_notes SET sync_dirty = CASE WHEN "
            " (sync_server_id IS NULL OR sync_server_id = CAST(id AS TEXT))"
            " AND TRIM(COALESCE(title, '')) != ''"
            " AND (? IS NULL OR updated_at > ?) THEN 1 ELSE 0 END",
            (since, since),
        )
    elif table == "reminders":
        since = wm("__reminders_push_sync__")
        conn.execute(
            "UPDATE reminders SET sync_dirty = CASE WHEN "
            " sync_server_id IS NULL AND (? IS NULL OR created_at > ?) THEN 1 ELSE 0 END",
            (since, since),
        )
        # Erledigt-Status, der laut altem Merker noch nicht gemeldet war
        sent = {str(v) for v in (_state_json(conn, _DISMISS_SENT_KEY, []) or [])}
        for r in conn.execute(
            "SELECT id, sync_server_id FROM reminders WHERE dismissed = 1 AND sync_server_id IS NOT NULL"
        ).fetchall():
            if str(r["sync_server_id"]) not in sent:
                conn.execute("UPDATE reminders SET sync_dirty = 1 WHERE id = ?", (r["id"],))
    elif table == "chore_completions":
        since = wm("__chores_last_sync__")
        conn.execute(
            "UPDATE chore_completions SET sync_dirty = CASE WHEN "
            " sync_id IS NULL AND (? IS NULL OR completed_at > ?) THEN 1 ELSE 0 END",
            (since, since),
        )


def ensure_sync_schema() -> None:
    """Legt ``sync_dirty`` + Trigger an (idempotent, atomar je Aufruf).

    Läuft vor jedem Push/Pull dieser Tabellen statt einmalig in init_db: so
    bekommt auch eine per Restore eingespielte ältere DB die Spalten, und vor
    der Migration gibt es keine gezogenen oder gesendeten Zeilen ohne Merker."""
    from app.database.db import create_connection
    with _schema_lock:
        conn = create_connection()
        try:
            conn.isolation_level = None
            missing = [
                t for t in _DIRTY_TABLES
                if "sync_dirty" not in {r["name"] for r in conn.execute(f"PRAGMA table_info({t})").fetchall()}
            ]
            have = {r["name"] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall()}
            if not missing and all(f"trg_{t}_sync_dirty" in have for t in _DIRTY_TABLES):
                return
            conn.execute("BEGIN IMMEDIATE")
            try:
                for t in _DIRTY_TABLES:
                    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({t})").fetchall()}
                    if "sync_dirty" not in cols:
                        conn.execute(f"ALTER TABLE {t} ADD COLUMN sync_dirty INTEGER NOT NULL DEFAULT 1")
                        _initial_dirty(conn, t)
                    conn.execute(_DIRTY_TRIGGERS[t])
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()


def _mark_clean(table: str, row_id: int, generation: int) -> None:
    """Zeile als bestätigt markieren — nur wenn sie seit dem Lesen nicht
    erneut lokal geändert wurde (sonst bleibt die neuere Änderung dirty)."""
    with get_connection() as conn:
        conn.execute(
            f"UPDATE {table} SET sync_dirty = 0 WHERE id = ? AND sync_dirty = ?",
            (row_id, generation),
        )


def _acked(status: int | None) -> bool | None:
    """True = Server hat die Zeile (2xx) oder lehnt sie dauerhaft ab (400/404/
    409/422 — würde ewig scheitern); None = Server nicht erreichbar / 5xx /
    Auth-Fehler → Lauf abbrechen, Zeilen bleiben dirty."""
    if status is None:
        return None
    if 200 <= status < 300 or status in (400, 404, 409, 422):
        return True
    return None


def _sync_request_bytes(
    method: str, path: str, body: bytes | None = None, content_type: str | None = None, timeout: float = 8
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
        _, resp_headers, raw = _http_request(method, f"{url_base}{path}", body, headers, timeout=timeout)
        _net_ok()
        return raw, resp_headers.get("Content-Type", "image/jpeg")
    except Exception as exc:
        _net_failed(method, path, exc)
        return None


def push_item(item: dict[str, Any]) -> bool:
    if item.get("deleted"):
        status, _ = _sync_call("DELETE", f"/items/{item['id']}")
    else:
        # checked in derselben Anfrage mitschicken statt in einem separaten
        # PATCH hinterher — vermeidet ein Zeitfenster mit falschem Status auf
        # dem Server und eine dauerhafte Divergenz falls der zweite Aufruf
        # fehlschlägt, während der erste bereits durchging.
        status, _ = _sync_call("POST", "/items", {
            "id":         item["id"],
            "text":       item["text"],
            "sort_order": item["sort_order"],
            "created_at": item["created_at"],
            "checked":    bool(item.get("checked")),
        })
    # Nur bei Erfolg als synchron markieren, sonst holt push_unsynced es nach.
    # 404 (beim Löschen: schon weg) und 400 (ungültig) würden ewig scheitern.
    ok = status is not None and (200 <= status < 300 or status in (400, 404))
    if ok:
        _mark_synced(item["id"], item.get("updated_at"))
    return ok


def _q(value: str) -> str:
    """Query-Wert URL-kodieren — ISO-Zeitstempel enthalten "+00:00", ein
    unkodiertes "+" kommt beim Server als Leerzeichen an."""
    from urllib.parse import quote
    return quote(str(value), safe="")


# Ergebnis des letzten Einkaufslisten-Abrufs (False = Server nicht erreichbar)
# — der 3-s-Loop verlängert danach seine Pause (loop.py, Backoff)
last_items_pull_ok = True


def pull_and_merge(since: str | None = None) -> int:
    global last_items_pull_ok
    path   = "/items" + (f"?since={_q(since)}" if since else "")
    result = _sync_request("GET", path)
    last_items_pull_ok = result is not None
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
                    # = updated_at: sonst gilt der Eintrag bei abweichender
                    # Uhr als lokal geändert und wird erneut hochgeladen
                    remote_ts,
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


def _mark_synced(item_id: str, updated_at: str | None = None) -> None:
    # Stand des gesendeten Eintrags merken (nicht "jetzt"): eine Änderung
    # während des Pushes bleibt so als ungesendet erkennbar
    ts = updated_at or _now()
    with get_connection() as conn:
        conn.execute("UPDATE sync_items SET synced_at=? WHERE id=?", (ts, item_id))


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
    _push_person_deletions({str(r["id"]) for r in rows})
    return count


def _push_person_deletions(now: set[str]) -> None:
    """Hier gelöschte Personen auch auf dem Server ausblenden, sonst stehen sie in der App weiter zur Auswahl."""
    from app.database.db import read_state, write_state
    with get_connection() as conn:
        before = {str(x) for x in read_state(conn, "__persons_pushed__", []) or []}
    if not now or before == now:
        return
    failed = {pid for pid in before - now if not _acked(_sync_call("DELETE", f"/persons/{_q(pid)}")[0])}
    with get_connection() as conn:
        write_state(conn, "__persons_pushed__", sorted(now | failed))


# ── Notizen ────────────────────────────────────────────────────────────────

def _notes_pull_key() -> str:
    return "__notes_pull_sync__"


def _get_notes_pull_sync() -> str | None:
    return _get_state_ts(_notes_pull_key())


def _set_notes_pull_sync(ts: str) -> None:
    _set_state_ts(_notes_pull_key(), ts)


def push_notes() -> int:
    """Sendet lokal neue/geänderte Notizen (sync_dirty > 0).

    Eigene Notizen unter ihrer lokalen ID, vom Server gezogene unter deren
    Server-ID (Bearbeitung auf Erika → Upsert desselben Datensatzes, keine
    Kopie). Bricht ab, sobald der Server nicht erreichbar ist."""
    ensure_sync_schema()
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM person_notes WHERE sync_dirty > 0 ORDER BY updated_at ASC"
        ).fetchall()
    count = 0
    for r in rows:
        sync_id = str(r["sync_server_id"] or r["id"])
        if not str(r["title"] or "").strip():
            # Server lehnt leere Titel ab — nicht jede Minute erneut versuchen
            _mark_clean("person_notes", r["id"], r["sync_dirty"])
            continue
        status, _ = _sync_call("POST", "/notes", {
            "id":         sync_id,
            "title":      r["title"],
            "content":    r["content"],
            "person_id":  str(r["person_id"]) if r["person_id"] else None,
            "created_at": r["created_at"],
        })
        if not _acked(status):
            break
        with get_connection() as conn:
            if not r["sync_server_id"]:
                # sync_server_id lokal setzen damit pull_notes das Original erkennt
                conn.execute("UPDATE person_notes SET sync_server_id=? WHERE id=?", (sync_id, r["id"]))
            conn.execute(
                "UPDATE person_notes SET sync_dirty = 0 WHERE id = ? AND sync_dirty = ?",
                (r["id"], r["sync_dirty"]),
            )
        count += 1
    push_note_deletions()
    return count


NOTES_DELETE_QUEUE_KEY = "__notes_pending_deletes__"


def push_note_deletions() -> int:
    """Lokal gelöschte Notizen dem Server melden (Warteschlange aus
    NoteService.delete); bleibt bei Fehlschlag für den nächsten Lauf liegen."""
    from app.database.db import read_state
    with get_connection() as conn:
        pending = read_state(conn, NOTES_DELETE_QUEUE_KEY, []) or []
    if not pending:
        return 0
    sent: list[str] = []
    for sid in pending:
        status, _ = _sync_call("DELETE", f"/notes/{sid}")
        if status is not None and (200 <= status < 300 or status == 404):
            sent.append(sid)
    if sent:
        from app.database.db import write_state
        with get_connection() as conn:
            # erneut lesen: während des Sendens könnten neue dazugekommen sein
            current = read_state(conn, NOTES_DELETE_QUEUE_KEY, []) or []
            write_state(conn, NOTES_DELETE_QUEUE_KEY, [s for s in current if s not in sent])
    return len(sent)


def pull_notes() -> int:
    ensure_sync_schema()
    since = _get_notes_pull_sync()
    path  = "/notes" + (f"?since={_q(since)}" if since else "")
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
                # Trigger hat die Zeile als lokal geändert markiert — sie kommt
                # aber vom Server (neuerer Stand gewinnt) → nicht zurücksenden
                conn.execute("UPDATE person_notes SET sync_dirty = 0 WHERE id = ?", (existing["id"],))
            else:
                conn.execute(
                    "INSERT INTO person_notes(title, content, person_id, created_at, updated_at, sync_server_id, sync_dirty) VALUES (?,?,?,?,?,?,0)",
                    (
                        note["title"], note.get("content", ""),
                        person_id,
                        note.get("created_at", remote_ts),
                        remote_ts,
                        sync_id,
                    ),
                )
            merged += 1
    # Cursor mit Server-Uhr (wie Einkaufsliste) — lokale Uhr kann abweichen
    if result.get("server_time"):
        _set_notes_pull_sync(result["server_time"])
    return merged


# ── Erinnerungen ───────────────────────────────────────────────────────────

def _reminders_pull_key() -> str:
    return "__reminders_pull_sync__"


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


def _patch_reminder(sync_id: str, local_id: int, body: dict) -> bool | None:
    """PATCH des Status (dismissed/notified). Bei 404 (serverseitig gelöscht)
    wird die lokale Verknüpfung gelöst, damit nicht jede Minute erneut an den
    verschwundenen Datensatz gesendet wird. True = erledigt, None = später
    erneut versuchen (Server nicht erreichbar)."""
    status, _ = _sync_call("PATCH", f"/reminders/{sync_id}", body)
    if status == 404:
        # "" = abgekoppelt: nie wieder senden (auch kein erneutes POST, das
        # eine in der App gelöschte Erinnerung wiederbeleben würde)
        with get_connection() as conn:
            conn.execute("UPDATE reminders SET sync_server_id='' WHERE id=?", (local_id,))
        return True
    return _acked(status)


# Alter Merker (bis Dez. 2026) für bereits gemeldete Erledigt-Status — wird nur
# noch von der Migration (_initial_dirty) gelesen
_DISMISS_SENT_KEY = "__reminders_dismiss_sent__"


def push_reminders() -> int:
    """Sendet Erinnerungen mit sync_dirty > 0.

    * noch nie bestätigt (sync_server_id leer): POST unter der lokalen ID,
      danach ggf. Status per PATCH
    * schon auf dem Server (eigene oder gezogene): nur "erledigt" per PATCH,
      genau einmal je Änderung — nie erneut POSTen, der Server würde
      dabei den Status zurücksetzen bzw. eine Kopie anlegen
    Bricht ab, sobald der Server nicht erreichbar ist."""
    ensure_sync_schema()
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM reminders WHERE sync_dirty > 0 ORDER BY created_at ASC, id ASC"
        ).fetchall()
    count = 0
    for r in rows:
        if r["sync_server_id"] == "":
            _mark_clean("reminders", r["id"], r["sync_dirty"])
            continue
        sync_id = str(r["sync_server_id"] or r["id"])
        status_body: dict[str, bool] = {}
        if r["dismissed"]:
            status_body["dismissed"] = True
        if r["sync_server_id"] is None:
            if r["notified"]:
                status_body["notified"] = True
            status, _ = _sync_call("POST", "/reminders", {
                "id":          sync_id,
                "text":        r["text"],
                "fire_at":     r["fire_at"],
                "person_name": r["person_name"],
                "created_at":  r["created_at"],
            })
            if not _acked(status):
                break
            if status is not None and 200 <= status < 300:
                with get_connection() as conn:
                    conn.execute("UPDATE reminders SET sync_server_id=? WHERE id=?", (sync_id, r["id"]))
                count += 1
            else:
                status_body = {}   # dauerhaft abgelehnt → kein Status hinterher
        if status_body and not _patch_reminder(sync_id, r["id"], status_body):
            break
        _mark_clean("reminders", r["id"], r["sync_dirty"])
    return count


def _fire_at_passed(fire_at: Any) -> bool:
    try:
        dt = datetime.fromisoformat(str(fire_at).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.astimezone()  # naive = lokale Zeit
        return dt <= datetime.now(timezone.utc)
    except Exception:
        return False


def pull_reminders() -> int:
    ensure_sync_schema()
    since = _get_reminders_pull_sync()
    path  = "/reminders" + (f"?since={_q(since)}" if since else "")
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
                "SELECT id, dismissed, sync_dirty FROM reminders WHERE sync_server_id = ?", (sync_id,)
            ).fetchone()
            if existing:
                if rem.get("dismissed") and not existing["dismissed"]:
                    # Status kam vom Server — nicht zurückmelden: der Trigger
                    # zählt sync_dirty hoch, daher den vorigen Wert wiederherstellen
                    conn.execute("UPDATE reminders SET dismissed=1 WHERE id=?", (existing["id"],))
                    conn.execute("UPDATE reminders SET sync_dirty=? WHERE id=?",
                                 (existing["sync_dirty"], existing["id"]))
                merged += 1
            else:
                # Status übernehmen; vergangene Erinnerungen nicht erneut auslösen
                notified = 1 if (rem.get("notified") or _fire_at_passed(rem.get("fire_at"))) else 0
                dismissed = 1 if rem.get("dismissed") else 0
                conn.execute(
                    "INSERT INTO reminders(text, fire_at, person_name, notified, dismissed, created_at, sync_server_id, sync_dirty) VALUES (?,?,?,?,?,?,?,0)",
                    (
                        rem["text"],
                        rem["fire_at"],
                        rem.get("person_name"),
                        notified,
                        dismissed,
                        rem.get("created_at", _now()),
                        sync_id,
                    ),
                )
                merged += 1
    # Cursor mit Server-Uhr (wie Einkaufsliste)
    if result.get("server_time"):
        _set_reminders_pull_sync(result["server_time"])
    return merged


# ── Hausaufgaben ───────────────────────────────────────────────────────────

def sync_chores(config: dict) -> tuple[int, int]:
    """Personen, Aufgaben und Erledigungen abgleichen: (gesendet, geholt).

    Ist das Modul aus oder die Lizenz abgelaufen, werden die Aufgaben auf dem Server nur ausgeblendet, damit die App nicht
    weiter einen alten Stand zeigt. Gelöscht wird dabei nichts."""
    from app.services import equipment
    on = equipment.chores(config)
    if not on:
        return push_chore_tasks(hidden=True), 0
    push_persons()
    sent = push_chore_tasks() + push_chore_completions()
    return sent, pull_chore_completions()


def push_chore_tasks(hidden: bool = False) -> int:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, name, icon, sort_order, active, points, interval_days, created_at, updated_at FROM chore_tasks"
        ).fetchall()
    count = 0
    for r in rows:
        result = _push_if_changed(f"chore_task:{r['id']}", "POST", "/chores/tasks", {
            "id":         str(r["id"]),
            "name":       r["name"],
            "icon":       r["icon"],
            "sort_order": r["sort_order"],
            "active":     bool(r["active"]) and not hidden,
            "points":     r["points"] if r["points"] is not None else 1,
            "interval_days": r["interval_days"],
            "created_at": r["created_at"],
        })
        if result and not result.get("error"):
            count += 1
    return count


def push_chore_completions() -> int:
    """Sendet lokal angelegte Erledigungen (sync_dirty > 0) und danach
    ausstehende Löschungen. Vom Server gezogene Zeilen sind nie dirty."""
    ensure_sync_schema()
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM chore_completions WHERE sync_dirty > 0 ORDER BY completed_at ASC, id ASC"
        ).fetchall()
    count = 0
    for r in rows:
        # Zeilen mit eigener Kennung nie unter der lokalen Nummer senden, sonst stehen sie doppelt auf dem Server
        status, _ = _sync_call("POST", "/chores/completions", {
            "id":           r["sync_id"] or str(r["id"]),
            "task_id":      str(r["task_id"]),
            "person_id":    str(r["person_id"]),
            "completed_at": r["completed_at"],
        })
        if not _acked(status):
            break
        _mark_clean("chore_completions", r["id"], r["sync_dirty"])
        if 200 <= status < 300:
            count += 1
    push_chore_completion_deletions()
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


CHORE_FULL_KEY = "__chores_last_full__"
CHORE_FULL_EVERY = 24 * 3600


def _repair_chore_gaps(conn: Any, completions: list[dict]) -> int:
    """Einträge, die als gesendet gelten, auf dem Server aber fehlen, noch einmal vormerken."""
    known = {str(c.get("id", "")) for c in completions}
    rows = conn.execute("SELECT id, sync_id FROM chore_completions WHERE sync_dirty = 0").fetchall()
    missing = [r["id"] for r in rows if (r["sync_id"] or str(r["id"])) not in known]
    conn.executemany("UPDATE chore_completions SET sync_dirty = 1 WHERE id = ?", [(i,) for i in missing])
    return len(missing)


def pull_chore_completions() -> int:
    """Holt neue und gelöschte Erledigungen. Einmal am Tag den ganzen Bestand: Was einmal verloren ging, fehlte sonst für immer."""
    from app.database.db import read_state, write_state
    ensure_sync_schema()
    since = _get_chores_last_pull()
    with get_connection() as conn:
        last_full = float(read_state(conn, CHORE_FULL_KEY, 0) or 0)
    full = since is None or not 0 <= time.time() - last_full < CHORE_FULL_EVERY
    if full:
        since = None
    path  = "/chores/completions" + (f"?since={_q(since)}" if since else "")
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
                    # nur Zeilen ohne eigene Kennung: Eine andere kann zufällig dieselbe laufende Nummer haben
                    cur = conn.execute("DELETE FROM chore_completions WHERE sync_id = ? OR (id = ? AND sync_id IS NULL)", (sync_id, local_id))
                except (ValueError, TypeError):
                    cur = conn.execute(
                        "DELETE FROM chore_completions WHERE sync_id = ?", (sync_id,)
                    )
                merged += max(0, cur.rowcount)
                continue

            # Duplikat-Prüfung: Integer-IDs über id, UUID-IDs über sync_id
            try:
                local_id = int(sync_id)
                existing = conn.execute(
                    "SELECT id FROM chore_completions WHERE sync_id = ? OR (id = ? AND sync_id IS NULL)", (sync_id, local_id)
                ).fetchone()
            except (ValueError, TypeError):
                local_id = None
                existing = conn.execute(
                    "SELECT id FROM chore_completions WHERE sync_id = ?", (sync_id,)
                ).fetchone()

            # dieselbe Erledigung unter zwei Kennungen (Altlast vom Sommer 2026) nicht noch einmal eintragen
            if existing or conn.execute("SELECT 1 FROM chore_completions WHERE task_id = ? AND person_id = ? AND completed_at = ?",
                                        (task_id, person_id, comp.get("completed_at"))).fetchone():
                continue

            try:
                if local_id is not None and not conn.execute("SELECT 1 FROM chore_completions WHERE id = ?", (local_id,)).fetchone():
                    conn.execute(
                        "INSERT INTO chore_completions(id, task_id, person_id, completed_at, sync_dirty) VALUES (?,?,?,?,0)",
                        (local_id, task_id, person_id, comp["completed_at"]),
                    )
                else:
                    conn.execute(
                        "INSERT INTO chore_completions(task_id, person_id, completed_at, sync_id, sync_dirty) VALUES (?,?,?,?,0)",
                        (task_id, person_id, comp["completed_at"], sync_id),
                    )
                merged += 1
            except Exception as exc:  # noqa: BLE001
                from app.audit.service import AuditService
                AuditService().log_warn(source="sync_chores", message=f"Erledigung {sync_id[:8]} nicht übernommen: {type(exc).__name__}: {exc}")
        if full and "completions" in result:
            _repair_chore_gaps(conn, result["completions"])
            write_state(conn, CHORE_FULL_KEY, time.time())
    # Cursor mit Server-Uhr (wie Einkaufsliste)
    if result.get("server_time"):
        _set_chores_last_pull(result["server_time"])
    return merged


CHORE_DELETE_QUEUE_KEY = "__chores_pending_deletes__"


def push_chore_completion_deletion(completion_id: int, sync_id: str | None = None) -> None:
    """Informiert den Sync-Server über eine lokal gelöschte Completion.
    Scheitert das (Server weg), bleibt sie in einer Warteschlange und wird von
    push_chore_completions() nachgeholt — vorher ging sie verloren."""
    remote_id = sync_id if sync_id else str(completion_id)
    status, _ = _sync_call("DELETE", f"/chores/completions/{remote_id}")
    if _acked(status):
        return
    from app.database.db import read_state, write_state
    with get_connection() as conn:
        queue = read_state(conn, CHORE_DELETE_QUEUE_KEY, []) or []
        if remote_id not in queue:
            write_state(conn, CHORE_DELETE_QUEUE_KEY, [*queue, remote_id])


def push_chore_completion_deletions() -> int:
    from app.database.db import read_state, write_state
    with get_connection() as conn:
        pending = read_state(conn, CHORE_DELETE_QUEUE_KEY, []) or []
    sent: list[str] = []
    for rid in pending:
        status, _ = _sync_call("DELETE", f"/chores/completions/{rid}")
        if not _acked(status):
            break
        sent.append(rid)
    if sent:
        with get_connection() as conn:
            current = read_state(conn, CHORE_DELETE_QUEUE_KEY, []) or []
            write_state(conn, CHORE_DELETE_QUEUE_KEY, [x for x in current if x not in sent])
    return len(sent)


# ── Abfallkalender ─────────────────────────────────────────────────────────

def push_waste() -> bool:
    from datetime import date
    try:
        from app.modules.waste.service import WasteService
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

        from app.modules.news.router import get_news, _news_cache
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
        from app.modules.energy.router import (
            _energy_sensors,
            _energy_tariffs,
            _integrate_power_daily_from_history,
            _watts_scale,
            _energy_costs,
            _fixed_costs,
            _LOCAL_TZ,
        )
        from app.search.providers.homeassistant import HomeAssistantProvider
        from app.services import power_history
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
            from app.services import premium
            # Kosten sind Erika Plus, auch in der App
            feed_in_ct, grid_ct, base_eur_year, extra_eur_year = _energy_tariffs(cfg) if premium.has("energy_costs") else (0.0, 0.0, 0.0, 0.0)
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
                signed = s.get("role") == "grid"
                if not eid or not signed:           # hier zählt nur der Netzzähler
                    continue
                daily = _integrate_power_daily_from_history(
                    eid, start_utc, now_utc, ha, signed, _watts_scale(ha, eid)      # kW-Zähler standen 1000-fach zu niedrig in der App
                )
                today = dict(daily.get(today_key, {}))
                if signed:
                    for export, name in ((False, "netzbezug"), (True, "einspeisung")):
                        if (entity := power_history.counter(cfg, export)) and (kwh := power_history.counter_today(ha, entity, now_utc)) is not None:
                            today[name] = kwh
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
        from app.modules.lights.service import LightService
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
        done_ids = execute_light_commands(commands)
        if done_ids:
            _sync_request("POST", "/lights/commands/done", {"ids": done_ids})
        return len(done_ids)
    except Exception:
        return 0


def execute_light_commands(commands: list[dict]) -> list[str]:
    """Führt Lichtbefehle aus der App aus und gibt die erledigten IDs zurück
    (auch fehlgeschlagene — sie würden sonst endlos wiederholt)."""
    import json as _json
    from app.modules.lights.service import LightService
    from app.database.db import get_connection as _rc_conn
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
    return done_ids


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

        from app.modules.calendar.events import features, ref
        known = features() if raw_events else {}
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
                "location":    ev.get("location") or "",
                **ref(ev, ev.get("_entity_id", ""), known),
            })

        _push_if_changed("calendar", "POST", "/calendar", {"events": events})
        return True
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="sync", message=f"Kalender-Sync fehlgeschlagen: {type(exc).__name__}: {exc}")
        return False
