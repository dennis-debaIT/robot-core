"""Zählt die Anfragen an das Sprachmodell (für das Groq-Kontingent).

Je Tag und Art: Anfragen, Eingabe-/Ausgabe-Tokens, größte Anfrage,
Limit-Treffer (429), dazu die meisten Eingabe-Tokens in einer Minute — das
ist die Größe, gegen die Groq begrenzt (bei uns 8.000 pro Minute).

Art: "gespraech" (mit Werkzeugen, also aus einem Gespräch) oder "sonstiges"
(Meldungstexte, Begrüßung, Insights …). Fehler beim Zählen stören nie die
eigentliche Anfrage.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta
from typing import Any

STATE_KEY = "llm_usage_daily"
KEEP_DAYS = 21

_lock = threading.Lock()
_minute: dict[str, int] = {}   # "YYYY-MM-DDTHH:MM" → Eingabe-Tokens in dieser Minute


def estimate_tokens(messages: Any) -> int:
    """Grobe Schätzung, falls der Anbieter keine Zahlen liefert (~4 Zeichen je Token)."""
    try:
        import json
        return max(1, len(json.dumps(messages, ensure_ascii=False)) // 4)
    except Exception:
        return 0


def record(kind: str, prompt_tokens: int = 0, completion_tokens: int = 0, rate_limited: bool = False,
           now: datetime | None = None) -> None:
    try:
        from app.database.db import get_connection, read_state, write_state
        now = (now or datetime.now()).astimezone()
        day, minute = now.strftime("%Y-%m-%d"), now.strftime("%Y-%m-%dT%H:%M")
        with _lock:
            if not rate_limited:
                _minute[minute] = _minute.get(minute, 0) + int(prompt_tokens or 0)
                for k in [k for k in _minute if k < (now - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M")]:
                    _minute.pop(k, None)
            with get_connection() as conn:
                data = read_state(conn, STATE_KEY, {}) or {}
                d = data.setdefault(day, {})
                entry = d.setdefault(kind, {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0,
                                            "max_prompt": 0, "rate_limited": 0})
                if rate_limited:
                    entry["rate_limited"] += 1
                else:
                    entry["requests"] += 1
                    entry["prompt_tokens"] += int(prompt_tokens or 0)
                    entry["completion_tokens"] += int(completion_tokens or 0)
                    entry["max_prompt"] = max(entry["max_prompt"], int(prompt_tokens or 0))
                    d["peak_minute_tokens"] = max(int(d.get("peak_minute_tokens") or 0), _minute.get(minute, 0))
                cutoff = (now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
                data = {k: v for k, v in data.items() if k >= cutoff}
                write_state(conn, STATE_KEY, data)
    except Exception:
        pass


def summary() -> dict[str, Any]:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        data = read_state(conn, STATE_KEY, {}) or {}
    return dict(sorted(data.items(), reverse=True))
