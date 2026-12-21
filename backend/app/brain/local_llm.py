"""Lokales Sprachmodell auf dem Gerät (llama.cpp-Server, Dienst ``local-llm``).

Betriebsarten (Admin → Sprachmodell):
- ``off``   — wie bisher nur das externe Sprachmodell
- ``first`` — zuerst lokal; antwortet das lokale Modell nicht, übernimmt das externe
- ``only``  — nur lokal, nichts verlässt das Gerät (auch keine Websuche per SUCHE:)

Das lokale Modell bekommt keine Werkzeuge: Schalten, Roboter, Erinnerungen usw.
erledigen die festen Abläufe (Skills) vorher. Kleine Modelle wählen Werkzeuge
unzuverlässig und würden sonst Aktionen erfinden.

Die Modelldateien lädt der Setup-Wächter auf dem Host (``local-llm.flag``) nach
``models/llm`` — im Container read-only unter ``/models/llm`` sichtbar.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

STATE_KEY = "llm_local"
MODES = ("off", "first", "only")
DEFAULT_URL = "http://127.0.0.1:18081/v1/chat/completions"
# CPU: das Einlesen des Prompts dauert je nach Modell einige Sekunden
TIMEOUT_SECONDS = 120

# Muss zur Tabelle in setup-watcher.sh passen (Download-Adresse und Prüfsumme stehen dort).
MODELS: dict[str, dict[str, Any]] = {
    "Qwen3.5-0.8B-Q4_K_M": {"name": "Qwen3.5 0.8B — sehr klein", "size_mb": 533},
    "Qwen3.5-2B-Q4_K_M":   {"name": "Qwen3.5 2B — klein", "size_mb": 1281},
}
DEFAULT_MODEL = "Qwen3.5-0.8B-Q4_K_M"


def model_dir() -> Path:
    return Path(os.environ.get("LOCAL_LLM_DIR", "/models/llm"))


def flag_path() -> Path:
    return Path(os.environ.get("LOCAL_LLM_FLAG", "/local-llm.flag"))


def load() -> dict[str, Any]:
    try:
        from app.database.db import get_connection, read_state
        with get_connection() as conn:
            cfg = read_state(conn, STATE_KEY, {}) or {}
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def save(mode: str, model: str) -> dict[str, Any]:
    from app.database.db import get_connection, write_state
    if mode not in MODES:
        raise ValueError("Unbekannte Betriebsart")
    if model not in MODELS:
        raise ValueError("Unbekanntes Modell")
    cfg = {**load(), "mode": mode, "model": model}
    with get_connection() as conn:
        write_state(conn, STATE_KEY, cfg)
    return cfg


def mode() -> str:
    m = load().get("mode") or "off"
    return m if m in MODES else "off"


def local_only() -> bool:
    return mode() == "only"


def installed_models() -> list[str]:
    try:
        return sorted(p.stem for p in model_dir().glob("*.gguf"))
    except OSError:
        return []


def install_status() -> dict[str, Any]:
    try:
        return json.loads((model_dir() / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def client(force: bool = False) -> Any:
    """Client fürs lokale Modell — None, wenn ausgeschaltet (außer ``force`` für den Test)."""
    cfg = load()
    if not force and mode() == "off":
        return None
    from app.brain.llm_client import ExternalLLMClient
    try:
        from app.database.db import get_connection, read_state
        with get_connection() as conn:
            main = read_state(conn, "llm_config", {}) or {}
    except Exception:
        main = {}
    conf = {"api_url": cfg.get("api_url") or DEFAULT_URL, "api_key": "",
            "model": cfg.get("model") or DEFAULT_MODEL}
    for k in ("max_tokens", "temperature"):
        if main.get(k) is not None:
            conf[k] = main[k]
    return ExternalLLMClient(config=conf, local=True)


def without_tools(payload: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in payload.items() if k not in ("tools", "tool_choice")}


def request_install(models: list[str]) -> None:
    unknown = [m for m in models if m not in MODELS]
    if unknown or not models:
        raise ValueError("Unbekanntes Modell")
    _write_flag({"models": models})


def request_stop() -> None:
    _write_flag({"stop": True})


def _write_flag(data: dict[str, Any]) -> None:
    p = flag_path()
    if not p.is_file():
        raise RuntimeError("Dieses Gerät kann noch keine lokalen Modelle laden — bitte erst ein Update einspielen.")
    p.write_text(json.dumps(data), encoding="utf-8")


def server_status(timeout: float = 2.0) -> dict[str, Any]:
    """Fragt den llama.cpp-Server, welche Modelle er kennt (nur lokal, 127.0.0.1)."""
    from urllib import request
    base = (load().get("api_url") or DEFAULT_URL).split("/v1/")[0]
    try:
        with request.urlopen(f"{base}/v1/models", timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        ids = [m.get("id") for m in data.get("data") or [] if isinstance(m, dict)]
        return {"reachable": True, "models": ids}
    except Exception as exc:  # noqa: BLE001
        return {"reachable": False, "error": type(exc).__name__}
