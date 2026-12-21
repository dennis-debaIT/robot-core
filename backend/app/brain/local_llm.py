"""Lokales Sprachmodell auf dem Gerät (llama.cpp-Server, Dienst ``local-llm``).

Betriebsarten (Admin → Sprachmodell):
- ``off``   — wie bisher nur das externe Sprachmodell
- ``first`` — zuerst lokal; antwortet das lokale Modell nicht, übernimmt das externe.
              Standard, sobald das Modell auf dem Gerät liegt (update.sh richtet es ein)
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
    "Qwen3.5-2B-Q4_K_M":   {"name": "Qwen3.5 2B — klein", "size_mb": 1281},
}
# 0.8B war zu schwach (Ansagen wie „Krümel Knecht fängt gerade erst auf dem Weg zurück,
# um dort zu landen“) — 2B ist das kleinste brauchbare.
DEFAULT_MODEL = "Qwen3.5-2B-Q4_K_M"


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
    m = load().get("mode")
    if m in MODES:
        return m       # im Admin gewählt — auch „aus“ bleibt aus
    return "first" if DEFAULT_MODEL in installed_models() else "off"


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
    model = cfg.get("model") if cfg.get("model") in MODELS else DEFAULT_MODEL
    conf = {"api_url": cfg.get("api_url") or DEFAULT_URL, "api_key": "", "model": model}
    for k in ("max_tokens", "temperature"):
        if main.get(k) is not None:
            conf[k] = main[k]
    return ExternalLLMClient(config=conf, local=True)


def without_tools(payload: dict[str, Any]) -> dict[str, Any]:
    """Payload fürs lokale Modell: keine Werkzeuge; Gesprächs-Payloads bekommen den kurzen Prompt."""
    out = {k: v for k, v in payload.items() if k not in ("tools", "tool_choice")}
    if isinstance(payload.get("context"), dict) and payload.get("messages"):
        out["messages"] = compact_messages(payload)
    elif payload.get("llm_task") == "narration" and payload.get("messages"):
        out["messages"] = [{"role": "system", "content": NARRATION_SYSTEM}, *payload["messages"][1:]]
    return out


# Ansagen (Gerät fertig, Roboter-Problem, Hinweise): die langen Regel-Listen der
# Aufrufer sind fürs große Modell; das kleine verheddert sich darin („Huh? Neun,
# das ist ein Fehler!“ statt „Krümel Knecht ist fertig“). Die Angaben, die
# Bedeutung und die Stil-Beispiele stehen ohnehin in der Nutzer-Nachricht.
NARRATION_SYSTEM = (
    "Du bist Erika, ein Haushaltsassistent mit freundlichem, leicht trocken-humorvollem Ton. "
    "Formuliere die Meldung aus den Angaben neu, in genau einem kurzen Satz auf Deutsch. "
    "Die Bedeutung bleibt exakt gleich: nichts hinzuerfinden, keine Fragen, keine Anrede, "
    "keine Emojis. Geräte sind Maschinen. Namen und Zahlen genau übernehmen."
)


def use_for(payload: dict[str, Any]) -> bool:
    """Strukturierte Auswertungen (JSON aus Gesprächen, Kalender) kann ein sehr kleines Modell
    nicht zuverlässig — bei „zuerst lokal“ gehen sie direkt ans externe Modell.
    Bei „nur lokal“ trotzdem lokal (nichts darf raus)."""
    return not (payload.get("llm_task") == "extract" and mode() == "first")


# ── Kurzer Prompt fürs lokale Modell ──────────────────────────────────────
# Der lange Prompt (prompt_builder.py) ist für das große externe Modell mit Werkzeugen
# geschrieben — Werkzeug-Regeln, SUCHE:, offene Fäden, Tagesrückblick. Ein Modell mit
# 1–2 Mrd. Parametern verliert darin den Faden (Wiederholungsschleifen, erfundene
# Aktionen). Hier: Rolle, Ton, Lage, Gesprächsverlauf — mehr nicht. Die Hauptaufgabe
# des Modells ist das Formulieren; Fakten kommen aus Erikas eigenen Daten.
HISTORY_MESSAGES = 6
HISTORY_CHARS = 300


def _words(text: str) -> set[str]:
    import re
    return {w for w in re.findall(r"[a-zäöüß]{5,}", (text or "").lower())}


def compact_system_prompt(context: dict[str, Any], hint_text: str = "") -> str:
    import re
    person = context.get("known_person") or "unbekannt"
    humor = 0.5
    for line in context.get("personality_lines") or []:
        m = re.match(r"-\s*humor:\s*([\d.]+)", line)
        if m:
            humor = float(m.group(1))
    parts = [
        "Du bist Erika, ein freundlicher Haushaltsroboter.",
        (f"Du sprichst mit {person}. " if person != "unbekannt" else "") + (context.get("person_gender_line") or ""),
        "Antworte auf Deutsch in 1 bis 3 kurzen Sätzen, im Du, ohne Markdown, Listen und Emojis"
        + (", gern mit etwas Humor." if humor >= 0.5 else "."),
        "Du schaltest und erledigst hier nichts selbst — behaupte nie, etwas getan zu haben.",
        "Erfinde keine Fakten. Weißt du etwas nicht sicher, sag das ehrlich in einem Satz.",
        "Knüpft die Frage an das bisherige Gespräch an (dort, das, dann), beziehe dich darauf.",
    ]
    # Aus dem Gesprächsgedächtnis nur Zeilen, die zur Frage passen (z. B. eine geplante Reise)
    words = _words(hint_text)
    memory = [ln.strip() for ln in str(context.get("session_memory") or "").splitlines() if ln.strip()]
    relevant = [ln[:200] for ln in memory if words and (_words(ln) & words) and not ln.endswith(":")][:3]
    if relevant:
        parts.append("Dazu weißt du: " + " | ".join(relevant))
    text = " ".join(p.strip() for p in parts if p.strip())
    situation = str(context.get("situation") or "").strip()
    if situation:
        text += "\nAktuelle Lage (nur nutzen, wenn es passt):\n" + situation
    return text


def compact_messages(payload: dict[str, Any]) -> list[dict[str, Any]]:
    context = payload.get("context") or {}
    msgs = payload["messages"]
    last = dict(msgs[-1])
    if isinstance(last.get("content"), str):
        last["content"] = last["content"][:1500]
    history = [m for m in (context.get("recent_messages") or msgs[1:-1])
               if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)][-HISTORY_MESSAGES:]
    history = [{"role": m["role"], "content": m["content"][:HISTORY_CHARS]} for m in history]
    hint = " ".join([str(last.get("content") or "")] + [m["content"] for m in history[-2:]])
    return [{"role": "system", "content": compact_system_prompt(context, hint)}, *history, last]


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
