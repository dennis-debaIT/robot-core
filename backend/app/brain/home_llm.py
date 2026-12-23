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
DEFAULT_URL = "http://127.0.0.1:1234"       # LM Studio, siehe docs/EIGENER_PC_LLM.md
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
    # parallel=1: LM Studio reserviert sonst Platz für vier Gespräche. Bei 12 GB lief die Karte damit
    # über, und die erste Antwort dauerte 6 statt 0,8 Sekunden (22.12.2026).
    for extra in ({"parallel": 1}, {}):
        body = json.dumps({"model": model, "context_length": CONTEXT, **extra}).encode()
        try:
            with request.urlopen(request.Request(f"{url}/api/v1/models/load", body,  # noqa: S310
                                                 {"Content-Type": "application/json"}), timeout=180) as resp:
                resp.read()
            break
        except error.HTTPError as exc:
            if exc.code != 400:
                break               # 400 = ältere Version kennt „parallel“ nicht → ohne
        except (OSError, ValueError):
            break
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


SLOW_S = 4.0            # so lange darf es bis zum ersten Wort dauern
SLOW_LIMIT = 3
SLOW_PAUSE_S = 600
_slow = {"count": 0, "until": 0.0}


def note_speed(seconds: float) -> None:
    """Ist die Grafikkarte anderweitig belegt (Spiel, Video), wird das Modell zäh. Nach drei
    langsamen Antworten in Folge übernimmt für zehn Minuten das externe Modell."""
    if seconds <= SLOW_S:
        _slow["count"] = 0
        return
    _slow["count"] += 1
    if _slow["count"] >= SLOW_LIMIT:
        _slow.update(count=0, until=time.monotonic() + SLOW_PAUSE_S)
        try:
            from app.audit.service import AuditService
            AuditService().log_warn(source="llm.fallback", message=(
                f"Eigener PC antwortet langsam ({seconds:.1f} s bis zum ersten Wort) — 10 Minuten extern"))
        except Exception:  # noqa: BLE001
            pass


def failed() -> None:
    """Anfrage gescheitert → eine Weile direkt extern."""
    _probe.update(at=time.monotonic(), ok=False, reason="Anfrage an den PC fehlgeschlagen")


def client() -> Any:
    """Client für den eigenen PC — None, wenn aus oder gerade nicht bereit."""
    cfg = load()
    if not cfg.get("enabled") or time.monotonic() < _slow["until"] or not status(cfg)[0]:
        return None
    from app.brain.llm_client import ExternalLLMClient
    return ExternalLLMClient(config={"api_url": f"{cfg['url']}/v1/chat/completions", "api_key": "",
                                     "model": cfg["model"]}, home=True)


def calm(payload: dict[str, Any]) -> dict[str, Any]:
    """Kleinere Modelle erfinden bei hoher Temperatur Wörter und Erlebnisse. Gilt nur fürs
    Gespräch — Ansagen sollen weiter abwechslungsreich klingen."""
    if not isinstance(payload.get("context"), dict):
        return payload
    if payload.get("llm_long"):
        return {**payload, "temperature": 0.6}
    return {**payload, "temperature": 0.3, "llm_max_tokens": min(int(payload.get("llm_max_tokens") or 100), 100)}
