"""Websuche über Groq (eingebaute Browser-Suche der gpt-oss-Modelle).

Ersatz, wenn DuckDuckGo blockt (Ratelimit 202 kommt regelmäßig vor) und
Wikipedia nichts findet. Nutzt den vorhandenen Groq-Schlüssel aus der
KI-Konfiguration. Eine Suche kostet ~25.000 Tokens → nur als letzte Stufe,
mit Zwischenspeicher (30 Min je Frage) und Tageslimit.
"""
from __future__ import annotations

import json
import re
import time
import urllib.request
from typing import Any

_URL = "https://api.groq.com/openai/v1/chat/completions"
_MODEL = "openai/gpt-oss-20b"
_CACHE_TTL_S = 30 * 60
_DAILY_LIMIT = 40
_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}
_day: dict[str, Any] = {"date": "", "count": 0}
_CITE = re.compile(r"【[^】]*】")


def _groq_key() -> str:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        cfg = read_state(conn, "llm_config", {}) or {}
    key = (cfg.get("api_keys") or {}).get("groq") or ""
    if not key and cfg.get("api_provider") == "groq":
        key = cfg.get("api_key") or ""
    return str(key).strip()


class GroqSearchProvider:
    def can_handle(self, query: str) -> bool:
        return True

    def search(self, query: str) -> dict[str, Any] | None:
        q = " ".join(str(query or "").split())
        if not q:
            return None
        now = time.time()
        hit = _cache.get(q.lower())
        if hit and now - hit[0] < _CACHE_TTL_S:
            return hit[1]
        today = time.strftime("%Y-%m-%d")
        if _day["date"] != today:
            _day.update(date=today, count=0)
        if _day["count"] >= _DAILY_LIMIT:
            return None
        key = _groq_key()
        if not key:
            return None
        _day["count"] += 1
        body = {
            "model": _MODEL,
            "messages": [
                {"role": "system", "content": "Suche im Internet und fasse das Ergebnis sachlich in höchstens "
                                              "3 Sätzen auf Deutsch zusammen. Nenne konkrete Zahlen und das Datum, "
                                              "wenn es um aktuelle Werte geht. Keine Quellenmarker."},
                {"role": "user", "content": q},
            ],
            "tools": [{"type": "browser_search"}],
            "tool_choice": "required",
            "max_completion_tokens": 700,
        }
        req = urllib.request.Request(_URL, data=json.dumps(body).encode(), headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {key}", "User-Agent": "Mozilla/5.0"})
        result: dict[str, Any] | None = None
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode())
            from app.brain import llm_usage
            u = data.get("usage") or {}
            llm_usage.record("websuche", int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0))
            text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            text = " ".join(_CITE.sub("", text).split())
            if len(text) >= 20:
                result = {"title": q, "snippet": text, "url": "", "source": "groq-websuche", "is_stable": False}
        except Exception as exc:  # noqa: BLE001
            from app.audit.service import AuditService
            AuditService().log_warn(source="search", message=f"Groq-Websuche fehlgeschlagen ({q[:60]}): {type(exc).__name__}: {exc}")
        _cache[q.lower()] = (now, result)
        return result
