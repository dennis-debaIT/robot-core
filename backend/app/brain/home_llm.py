"""Sprachmodell auf dem eigenen PC (LM Studio) — vor dem externen Anbieter.

Nur auf Wunsch (Admin → Sprachmodell), Standard aus. Der PC bekommt den vollen Prompt
mit Werkzeugen, anders als das kleine Modell auf dem Gerät (``local_llm``). Ist er aus,
der Dienst nicht erreichbar oder das Modell nicht geladen, übernimmt ohne spürbare
Wartezeit das externe Modell; ein nicht geladenes Modell wird im Hintergrund geladen.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any
from urllib import error, request
from urllib.parse import urlparse

STATE_KEY = "llm_home"
DEFAULT_URL = "http://127.0.0.1:18082"      # Tunnel vom PC, siehe docs/EIGENER_PC_LLM.md
CONTEXT = 8192                              # langer Prompt + Werkzeuge ≈ 5.500 Tokens
PROBE_TIMEOUT_S = 1.5
OK_CACHE_S = 20
FAIL_CACHE_S = 30
LOAD_RETRY_S = 120
TIMEOUT_SECONDS = 25

_probe: dict[str, Any] = {"at": 0.0, "ok": False, "key": None, "reason": ""}
_loading_at = 0.0
_lock = threading.Lock()


def load() -> dict[str, Any]:
    try:
        from app.database.db import get_connection, read_state
        with get_connection() as conn:
            cfg = read_state(conn, STATE_KEY, {}) or {}
        return cfg if isinstance(cfg, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def save(enabled: bool, url: str, model: str) -> dict[str, Any]:
    from app.database.db import get_connection, write_state
    url = (url or DEFAULT_URL).strip().rstrip("/").removesuffix("/v1")
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Ungültige Adresse")
    model = (model or "").strip()[:120]
    if enabled and not model:
        raise ValueError("Bitte ein Modell wählen")
    cfg = {"enabled": bool(enabled), "url": url, "model": model}
    with get_connection() as conn:
        write_state(conn, STATE_KEY, cfg)
    _probe.update(at=0.0, key=None)
    return cfg


def models(url: str) -> list[dict[str, Any]]:
    with request.urlopen(f"{url}/api/v0/models", timeout=PROBE_TIMEOUT_S) as resp:  # noqa: S310
        data = json.loads(resp.read().decode()).get("data") or []
    return [{"id": m.get("id"), "loaded": m.get("state") == "loaded",
             "context": m.get("loaded_context_length") or 0}
            for m in data if m.get("type") in ("llm", "vlm")]


def _load_model(url: str, model: str) -> None:
    """Lädt mit passender Kontextlänge — das automatische Laden nähme die Voreinstellung,
    in die Erikas Prompt evtl. nicht passt."""
    body = json.dumps({"model": model, "context_length": CONTEXT}).encode()
    try:
        with request.urlopen(request.Request(f"{url}/api/v1/models/load", body,  # noqa: S310
                                             {"Content-Type": "application/json"}), timeout=180) as resp:
            resp.read()
    except (OSError, ValueError):
        pass
    _probe.update(at=0.0)


def status(cfg: dict[str, Any] | None = None, start_load: bool = True) -> tuple[bool, str]:
    """(bereit, Grund) — Ergebnis kurz gemerkt, damit ein ausgeschalteter PC nicht bremst."""
    global _loading_at
    cfg = cfg or load()
    url, model = cfg.get("url") or DEFAULT_URL, cfg.get("model") or ""
    key, now = (url, model), time.monotonic()
    if _probe["key"] == key and now - _probe["at"] < (OK_CACHE_S if _probe["ok"] else FAIL_CACHE_S):
        return _probe["ok"], _probe["reason"]
    ok, reason = False, ""
    try:
        hit = next((m for m in models(url) if m["id"] == model), None)
        if hit is None:
            reason = "Modell auf dem PC nicht gefunden"
        elif not hit["loaded"]:
            reason = "Modell wird auf dem PC geladen"
            with _lock:
                if start_load and now - _loading_at > LOAD_RETRY_S:
                    _loading_at = now
                    threading.Thread(target=_load_model, args=(url, model), daemon=True).start()
        elif hit["context"] and hit["context"] < CONTEXT:
            reason = f"Modell mit zu kleinem Kontext geladen ({hit['context']} statt {CONTEXT})"
        else:
            ok = True
    except (OSError, ValueError, error.URLError):
        reason = "PC nicht erreichbar"
    _probe.update(at=time.monotonic(), ok=ok, key=key, reason=reason)
    return ok, reason


def failed() -> None:
    """Anfrage gescheitert → eine Weile direkt extern."""
    _probe.update(at=time.monotonic(), ok=False, reason="Anfrage an den PC fehlgeschlagen")


def client() -> Any:
    """Client für den eigenen PC — None, wenn aus oder gerade nicht bereit."""
    cfg = load()
    if not cfg.get("enabled") or not status(cfg)[0]:
        return None
    from app.brain.llm_client import ExternalLLMClient
    return ExternalLLMClient(config={"api_url": f"{cfg['url']}/v1/chat/completions", "api_key": "",
                                     "model": cfg["model"]}, home=True)
