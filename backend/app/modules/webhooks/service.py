from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from datetime import datetime, timezone
from typing import Any

from app.database.db import get_connection, read_state, write_state

_KEY = "webhooks"
MAX_HOOKS = 20
MAX_MESSAGE = 500
RATE_PER_MINUTE = 20
ACTIONS = ("announce", "quiet")

_rate: dict[str, list[float]] = {}
_lock = threading.Lock()


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _load() -> list[dict[str, Any]]:
    with get_connection() as conn:
        hooks = read_state(conn, _KEY, [])
    return hooks if isinstance(hooks, list) else []


def _save(hooks: list[dict[str, Any]]) -> None:
    with get_connection() as conn:
        write_state(conn, _KEY, hooks)


def public(h: dict[str, Any]) -> dict[str, Any]:
    return {k: h.get(k) for k in ("id", "name", "action", "enabled", "created_at", "last_used_at",
                                   "use_count", "token_hint")}


def list_hooks() -> list[dict[str, Any]]:
    return [public(h) for h in _load()]


def create(name: str, action: str = "announce") -> tuple[dict[str, Any], str]:
    name = (name or "").strip()[:60]
    if not name:
        raise ValueError("Name fehlt")
    if action not in ACTIONS:
        action = "announce"
    with _lock:
        hooks = _load()
        if len(hooks) >= MAX_HOOKS:
            raise ValueError(f"Höchstens {MAX_HOOKS} Webhooks")
        token = "erk_" + secrets.token_urlsafe(24)
        hook = {"id": secrets.token_hex(4), "name": name, "action": action, "enabled": True,
                "token_sha256": _hash(token), "token_hint": token[:8] + "…",
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "last_used_at": None, "use_count": 0}
        hooks.append(hook)
        _save(hooks)
    return public(hook), token


def update(hook_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
    with _lock:
        hooks = _load()
        for h in hooks:
            if h["id"] == hook_id:
                if "name" in patch and str(patch["name"]).strip():
                    h["name"] = str(patch["name"]).strip()[:60]
                if patch.get("action") in ACTIONS:
                    h["action"] = patch["action"]
                if "enabled" in patch:
                    h["enabled"] = bool(patch["enabled"])
                _save(hooks)
                return public(h)
    return None


def delete(hook_id: str) -> bool:
    with _lock:
        hooks = _load()
        rest = [h for h in hooks if h["id"] != hook_id]
        if len(rest) == len(hooks):
            return False
        _save(rest)
    return True


def find_by_token(token: str) -> dict[str, Any] | None:
    if not token:
        return None
    digest = _hash(token.strip())
    for h in _load():
        if hmac.compare_digest(h.get("token_sha256", ""), digest):
            return h
    return None


def rate_ok(hook_id: str, now: float | None = None) -> bool:
    now = now or time.monotonic()
    with _lock:
        recent = [t for t in _rate.get(hook_id, []) if now - t < 60]
        if len(recent) >= RATE_PER_MINUTE:
            _rate[hook_id] = recent
            return False
        recent.append(now)
        _rate[hook_id] = recent
    return True


def deliver(hook: dict[str, Any], message: str, title: str | None) -> int:
    from app.services.notification_service import NotificationService
    message = " ".join(message.split())[:MAX_MESSAGE]
    title = (title or hook["name"]).strip()[:60] or "Erika"
    nid = NotificationService().create_manual_notification(
        message, entity_id=f"webhook.{hook['id']}", title=title, quiet=hook.get("action") == "quiet")
    with _lock:
        hooks = _load()
        for h in hooks:
            if h["id"] == hook["id"]:
                h["last_used_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                h["use_count"] = int(h.get("use_count") or 0) + 1
        _save(hooks)
    return nid
