"""Lokales Sprachmodell auf dem Gerät (llama.cpp-Server, Dienst ``local-llm``).

Betriebsarten (Admin → Sprachmodell):
- ``fallback`` — Standard: alles extern (Groq); lokal nur im Gespräch und nur, wenn weder
              Haupt- noch Ersatzmodell erreichbar ist. Ansagen nehmen dann ihren festen
              Text — der ist besser als das, was das 2B-Modell daraus macht.
              Braucht das Modell auf dem Gerät und genug Arbeitsspeicher (MIN_MEM_KB).
- ``off``   — nur das externe Sprachmodell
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
MODES = ("fallback", "off", "first", "only")
# Geladen ~1,9 GB: auf einem 4-GB-Gerät (Raspberry Pi) passt das nicht neben Home
# Assistant, Display und Erika. Gleicher Wert wie in update.sh.
MIN_MEM_KB = 4_600_000   # 4-GB-Geräte melden höchstens ~4,2 Mio. kB
FALLBACK_TIMEOUT_SECONDS = 45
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
    # Standard: extern (Groq), lokal nur als Ersatz. Das 2B-Modell war für Ansagen und
    # Gespräche zu schwach (21.12.: erfundene Bezüge, holprige Sätze).
    return "fallback"


def enough_memory() -> bool:
    try:
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) >= MIN_MEM_KB
    except (OSError, ValueError, IndexError):
        pass
    return False


def fallback_client(payload: dict[str, Any]) -> Any:
    """Letzter Ersatz, wenn extern nichts antwortet — nur fürs Gespräch, sonst None."""
    if mode() != "fallback" or "message" not in payload:
        return None
    if not installed_models() or not enough_memory():
        return None
    return client(force=True)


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
    if not force and mode() in ("off", "fallback"):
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
        out["temperature"] = CHAT_TEMPERATURE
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
    "keine Emojis. Geräte sind Maschinen. Namen genau übernehmen, Zahlen und Uhrzeiten "
    "genau wie angegeben und als Ziffern schreiben."
)


_EMOJI = __import__("re").compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D\u2B00-\u2BFF]+")


def strip_emoji(text: str) -> str:
    """Das kleine Modell hängt trotz Anweisung Emojis an — vorgelesen klingen sie seltsam."""
    return _EMOJI.sub("", text)


def clean_stream(fragments: Any) -> Any:
    for f in fragments:
        yield strip_emoji(f) if isinstance(f, str) else f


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
HISTORY_MESSAGES = 4   # mehr Verlauf → das 2B-Modell wiederholt eigene Sätze („dreht sich im Kreis“)
CHAT_TEMPERATURE = 0.5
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
        "Erfinde keine Fakten. Weißt du etwas nicht sicher, sag das ehrlich in einem Satz.",
        "Knüpft die Frage an das bisherige Gespräch an (dort, das, dann), beziehe dich darauf.",
        "Wiederhole dich nicht.",
    ]
    # (Eine Regel „du schaltest hier nichts“ hat das 2B-Modell wörtlich weitererzählt —
    # erfundene Aktionen fängt robot_core._unbacked_action_claim ab.)
    # Vorlieben/Wissen über die Person nur, wenn danach gefragt wird
    if _ABOUT_ME.search(hint_text or ""):
        facts = [m for m in context.get("approved_memories") or [] if m and not m.startswith("Keine freigegebenen")]
        if facts:
            parts.append(f"Was du über {person} weißt (sprich {person} mit du an): " + " | ".join(facts[:12]))
        else:
            parts.append(f"Über {person} hast du noch nichts gespeichert — sag das ehrlich.")
    # Aus dem Gesprächsgedächtnis nur Zeilen, die zur Frage passen (z. B. eine geplante Reise)
    words = _words(hint_text)
    memory = [ln.strip() for ln in str(context.get("session_memory") or "").splitlines() if ln.strip()]
    relevant = [ln[:200] for ln in memory if words and (_words(ln) & words) and not ln.endswith(":")][:3]
    if relevant:
        parts.append("Dazu weißt du: " + " | ".join(relevant))
    text = " ".join(p.strip() for p in parts if p.strip())
    lines = relevant_situation(str(context.get("situation") or ""), hint_text)
    if lines:
        text += "\nDaten (nur diese nutzen, nichts dazu erfinden):\n" + "\n".join(lines)
    return text


import re as _re

_ABOUT_ME = _re.compile(r"\b(?:was\s+ich\s+(?:mag|gern|liebe)|mag\s+ich|über\s+mich|von\s+mir|kennst\s+du\s+mich|"
                        r"meine?n?\s+(?:lieblings\w*|hobb\w*|vorliebe\w*)|wer\s+bin\s+ich)\b", _re.IGNORECASE)
# Themen der Lage-Zeilen → Wörter, bei denen die Zeile mitgeschickt wird. Sonst zieht
# das kleine Modell z. B. das Wetter in jede Antwort („es schneit gerade“).
_TOPICS = {
    "wetter": r"wetter|regen|schnee|schneit|kalt|warm|grad|sonne|draußen|jacke|schirm|wind|gewitter|glatt",
    "termin": r"termin|kalender|heute|morgen|nachher|später|vorhaben|geplant|zeit",
    "müll": r"müll|tonne|abfall",
    "saugroboter": r"roboter|saug|putz|wisch|krümel|carsten|reinig",
    "mähroboter": r"mäh|rasen|robert",
    "auto": r"auto|dacia|fahr|akku|reichweite|laden|kilometer|km",
    "pv": r"strom|pv|solar|sonne|einspeis",
    "sprit": r"sprit|diesel|benzin|tank",
}


def relevant_situation(situation: str, hint_text: str) -> list[str]:
    """Nur die Lage-Zeilen, die zur Frage passen; die Uhrzeit-Zeile immer."""
    hint = (hint_text or "").lower()
    out = []
    for line in [ln.strip() for ln in situation.splitlines() if ln.strip()]:
        label = line.split(":", 1)[0].lower()
        if label.startswith("jetzt"):
            out.append(line)
            continue
        pattern = next((p for k, p in _TOPICS.items() if k in label), None)
        if pattern and _re.search(pattern, hint):
            out.append(line)
        elif not pattern and (_words(line) & _words(hint)):
            out.append(line)
    return out


def compact_messages(payload: dict[str, Any]) -> list[dict[str, Any]]:
    context = payload.get("context") or {}
    msgs = payload["messages"]
    last = dict(msgs[-1])
    if isinstance(last.get("content"), str):
        last["content"] = last["content"][:1500]
    history = [m for m in (context.get("recent_messages") or msgs[1:-1])
               if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)][-HISTORY_MESSAGES:]
    history = [{"role": m["role"], "content": m["content"][:HISTORY_CHARS]} for m in history]
    # Bezug: aktuelle Frage + vorige Frage der Person (nicht Erikas Antworten — sonst
    # trägt sich ein einmal falsch erwähntes Thema wie das Wetter immer weiter)
    prev_user = next((m["content"] for m in reversed(history) if m["role"] == "user"), "")
    hint = f"{last.get('content') or ''} {prev_user}"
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
