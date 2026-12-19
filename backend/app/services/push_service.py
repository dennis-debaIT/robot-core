"""FCM Push-Notification Service.

Sendet Push-Nachrichten an alle registrierten Geräte eines Tenants.
Credentials werden aus der Umgebungsvariable FIREBASE_CREDENTIALS_B64 (Base64-JSON)
geladen. Fallback: Datei FIREBASE_CREDENTIALS_FILE (Pfad).
"""
from __future__ import annotations

import base64
import json
import os

_app = None


_FCM_STATE_KEY = "fcm_credentials_b64"
_FCM_RETRY_S = 10 * 60
_fcm_last_try = 0.0


def _credentials_from_sync() -> str:
    """Firebase-Dienstkonto vom Sync Server (nur für Erika-Geräte), lokal in der
    DB gemerkt. Früher stand es im öffentlichen Repo in update.sh; Geräte, die
    es dadurch schon in der .env haben, brauchen diesen Weg nicht."""
    import time as _time
    global _fcm_last_try
    from app.database.db import get_connection, read_state, write_state
    try:
        with get_connection() as conn:
            cached = read_state(conn, _FCM_STATE_KEY, None)
        if isinstance(cached, str) and cached:
            return cached
    except Exception:
        pass
    if _time.time() - _fcm_last_try < _FCM_RETRY_S:
        return ""
    _fcm_last_try = _time.time()
    try:
        from app.services.sync_service import get_credentials, _sync_request
        url, token = get_credentials()
        if not (url and token):
            return ""
        result = _sync_request("GET", "/devices/fcm-credentials")
        b64 = str((result or {}).get("credentials_b64") or "").strip()
        if b64:
            with get_connection() as conn:
                write_state(conn, _FCM_STATE_KEY, b64)
        return b64
    except Exception:
        return ""


def _get_firebase_app():
    global _app
    if _app is not None:
        return _app
    import firebase_admin
    from firebase_admin import credentials

    b64 = os.getenv("FIREBASE_CREDENTIALS_B64", "").strip() or _credentials_from_sync()
    if b64:
        cred_dict = json.loads(base64.b64decode(b64).decode())
        cred = credentials.Certificate(cred_dict)
    else:
        path = os.getenv("FIREBASE_CREDENTIALS_FILE", "")
        if not path or not os.path.exists(path):
            raise RuntimeError("FCM nicht konfiguriert: FIREBASE_CREDENTIALS_B64 fehlt in .env")
        cred = credentials.Certificate(path)

    _app = firebase_admin.initialize_app(cred)
    return _app


_TOKEN_CACHE_KEY = "push_device_tokens_cache"
_TOKEN_CACHE_MAX_AGE_S = 14 * 24 * 3600


def _get_device_tokens() -> list[str]:
    """Holt FCM-Tokens aller Geräte vom Sync Server.

    Die Liste wird lokal zwischengespeichert: Ist der Sync Server nicht
    erreichbar (er hat nur IPv4 — bei IPv4-Störungen also weg), geht der Push
    mit der zuletzt bekannten Liste direkt an Firebase (auch über IPv6)."""
    import time as _time
    from app.database.db import get_connection, read_state, write_state
    from app.services.sync_service import get_credentials, _sync_request
    url, token = get_credentials()
    if not (url and token):
        return []
    result = _sync_request("GET", "/devices/tokens")
    if result and isinstance(result.get("tokens"), list):
        tokens = [t for t in result["tokens"] if isinstance(t, str) and t]
        try:
            with get_connection() as conn:
                write_state(conn, _TOKEN_CACHE_KEY, {"tokens": tokens, "at": _time.time()})
        except Exception:
            pass
        return tokens
    try:
        with get_connection() as conn:
            cached = read_state(conn, _TOKEN_CACHE_KEY, None)
        if isinstance(cached, dict) and _time.time() - float(cached.get("at") or 0) < _TOKEN_CACHE_MAX_AGE_S:
            return list(cached.get("tokens") or [])
    except Exception:
        pass
    return []


def send_notification(title: str, body: str, channel: str = "reminders",
                      data: dict[str, str] | None = None) -> int:
    """Sendet Push-Notification an alle registrierten Geräte.
    Gibt die Anzahl der erfolgreich gesendeten Nachrichten zurück."""
    try:
        _get_firebase_app()
        from firebase_admin import messaging
        tokens = _get_device_tokens()
        if not tokens:
            return 0
        sent = 0
        for token in tokens:
            try:
                messaging.send(messaging.Message(
                    notification=messaging.Notification(title=title, body=body),
                    data={**{str(k): str(v) for k, v in (data or {}).items()}, "channel": channel},
                    android=messaging.AndroidConfig(
                        priority="high",
                        notification=messaging.AndroidNotification(channel_id=channel),
                    ),
                    token=token,
                ))
                sent += 1
            except Exception:
                pass
        return sent
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="push", message=f"Push-Benachrichtigung konnte nicht gesendet werden: {type(exc).__name__}: {exc}")
        return 0
