"""Zählt die Anfragen an das Sprachmodell (für das Groq-Kontingent).

Je Tag und Art: Anfragen, Eingabe-/Ausgabe-Tokens, größte Anfrage,
Limit-Treffer (429), dazu die meisten Eingabe-Tokens in einer Minute — das
ist die Größe, gegen die Groq begrenzt (bei uns 8.000 pro Minute).

Art: "gespraech" (mit Werkzeugen, also aus einem Gespräch), "sonstiges"
(Meldungstexte, Begrüßung, Insights …) oder "websuche" (Groq-Websuche).
Fehler beim Zählen stören nie die eigentliche Anfrage.

Dazu ein Kostenvergleich: was diese Menge bei bezahlten Anbietern kosten würde
(``costs``). Die Preise sind im Admin-Bereich änderbar.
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
           now: datetime | None = None, cached_tokens: int = 0) -> None:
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
                    if cached_tokens:
                        entry["cached_tokens"] = int(entry.get("cached_tokens") or 0) + int(cached_tokens)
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


# ── Kostenvergleich ────────────────────────────────────────────────────────
PRICES_KEY = "llm_price_compare"
KINDS = ("gespraech", "sonstiges", "websuche")
# US-Dollar je 1 Mio. Tokens, Standardtarif (Stand 21.12.2026, laut Preisübersichten;
# im Admin-Bereich änderbar). cached = Eingabe aus dem Zwischenspeicher.
DEFAULT_PRICES: list[dict[str, Any]] = [
    {"id": "gpt-6-luna", "name": "OpenAI GPT-6 Luna", "input": 0.10, "cached": 0.01, "output": 0.50},
    {"id": "gemini-3.1-flash-lite", "name": "Gemini 3.1 Flash-Lite", "input": 0.25, "cached": 0.025, "output": 1.50},
]


def prices() -> list[dict[str, Any]]:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        saved = read_state(conn, PRICES_KEY, None)
    out = []
    for d in DEFAULT_PRICES:
        s = (saved or {}).get(d["id"]) or {}
        out.append({**d, **{k: float(s[k]) for k in ("input", "cached", "output") if s.get(k) is not None}})
    return out


def save_prices(values: dict[str, Any]) -> list[dict[str, Any]]:
    """{"gpt-6-luna": {"input": 0.1, "output": 0.5, "cached": 0.01}, …} — nur bekannte Modelle."""
    from app.database.db import get_connection, read_state, write_state
    known = {d["id"] for d in DEFAULT_PRICES}
    with get_connection() as conn:
        saved = read_state(conn, PRICES_KEY, {}) or {}
        for mid, v in (values or {}).items():
            if mid not in known or not isinstance(v, dict):
                continue
            clean = {}
            for k in ("input", "cached", "output"):
                if v.get(k) is None or v.get(k) == "":
                    continue
                x = float(str(v[k]).replace(",", "."))
                if not 0 <= x <= 1000:
                    raise ValueError("Preis muss zwischen 0 und 1000 $ je 1 Mio. Tokens liegen")
                clean[k] = x
            saved[mid] = clean
        write_state(conn, PRICES_KEY, saved)
    return prices()


def _day_totals(d: dict[str, Any]) -> dict[str, int]:
    t = {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "rate_limited": 0}
    for k in KINDS:
        e = d.get(k) or {}
        for f in t:
            t[f] += int(e.get(f) or 0)
    return t


def _cost(t: dict[str, int], p: dict[str, Any], *, use_cache: bool = False) -> float:
    cached = min(t["cached_tokens"], t["prompt_tokens"]) if use_cache else 0
    return ((t["prompt_tokens"] - cached) * p["input"] + cached * p["cached"]
            + t["completion_tokens"] * p["output"]) / 1_000_000


def costs(today: str | None = None) -> dict[str, Any]:
    """Je Tag: Menge und Kosten je Modell; dazu Hochrechnung auf Monat und Jahr aus
    dem Schnitt der vollständigen Tage (ohne heute). Ohne Zwischenspeicher-Rabatt
    gerechnet, also eher zu hoch."""
    today = today or datetime.now().astimezone().strftime("%Y-%m-%d")
    data = summary()
    ps = prices()
    days = []
    for day, d in data.items():
        t = _day_totals(d)
        days.append({"day": day, **t, "cost": {p["id"]: round(_cost(t, p), 6) for p in ps}})
    full = [x for x in days if x["day"] < today] or days
    n = len(full)
    avg = {f: (sum(x[f] for x in full) / n if n else 0)
           for f in ("requests", "prompt_tokens", "completion_tokens", "cached_tokens")}
    models = []
    for p in ps:
        per_day = sum(x["cost"][p["id"]] for x in full) / n if n else 0.0
        models.append({**p, "per_day": round(per_day, 6), "per_month": round(per_day * 30, 4),
                       "per_year": round(per_day * 365, 2)})
    return {"currency": "USD", "days": days, "avg_per_day": {k: round(v, 1) for k, v in avg.items()},
            "days_counted": n, "models": models}
