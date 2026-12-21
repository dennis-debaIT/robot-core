import io
import json
from datetime import datetime
from urllib import error

import pytest

from app.brain import llm_usage
from app.brain.llm_client import ExternalLLMClient, RateLimitError


def test_record_counts_per_day_and_kind(temp_db):
    t = datetime(2026, 12, 16, 7, 30, 10)
    llm_usage.record("gespraech", 3000, 40, now=t)
    llm_usage.record("gespraech", 3200, 60, now=t.replace(second=40))
    llm_usage.record("sonstiges", 500, 30, now=t)
    llm_usage.record("gespraech", rate_limited=True, now=t)
    day = llm_usage.summary()["2026-12-16"]
    g = day["gespraech"]
    assert g["requests"] == 2 and g["prompt_tokens"] == 6200 and g["max_prompt"] == 3200
    assert g["rate_limited"] == 1 and day["sonstiges"]["requests"] == 1
    assert day["peak_minute_tokens"] == 6700


class _Resp(io.BytesIO):
    headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _client():
    c = ExternalLLMClient.__new__(ExternalLLMClient)
    c.api_url, c.api_key, c.model, c.provider = "https://api.example/v1", "x", "m", "openai_compat"
    c.temperature, c.max_tokens = 0.4, 100
    return c


def test_stream_records_groq_usage(temp_db, monkeypatch):
    lines = [
        b'data: {"choices":[{"delta":{"content":"Hallo"}}]}\n',
        b'data: {"choices":[{"delta":{}}],"x_groq":{"usage":{"prompt_tokens":2900,"completion_tokens":12}}}\n',
        b"data: [DONE]\n",
    ]
    c = _client()
    monkeypatch.setattr(c, "_open_request", lambda body, timeout_seconds: _Resp(b"".join(lines)))
    out = list(c.stream_generate({"messages": [{"role": "user", "content": "hi"}],
                                  "tools": [{"type": "function"}]}))
    assert out == ["Hallo"]
    g = next(iter(llm_usage.summary().values()))["gespraech"]
    assert g["prompt_tokens"] == 2900 and g["completion_tokens"] == 12


def test_rate_limit_is_counted_and_not_retried(temp_db, monkeypatch):
    calls = []

    def fake_urlopen(req, timeout):
        calls.append(req)
        raise error.HTTPError(req.full_url, 429, "Too Many", {}, io.BytesIO(b'{"error":"limit"}'))

    monkeypatch.setattr("app.brain.llm_client.request.urlopen", fake_urlopen)
    c = _client()
    with pytest.raises(RuntimeError):
        list(c.stream_generate({"messages": [{"role": "user", "content": "hi"}]}))
    assert len(calls) == 1          # kein zweiter Versuch ohne Streaming
    day = next(iter(llm_usage.summary().values()))
    assert day["sonstiges"]["rate_limited"] == 1


def test_costs_per_model_and_projection(temp_db):
    d1, d2, today = datetime(2026, 12, 19, 9), datetime(2026, 12, 20, 9), datetime(2026, 12, 21, 9)
    llm_usage.record("gespraech", 1_000_000, 100_000, now=d1)       # Luna: 0.10 + 0.05 = 0.15 $
    llm_usage.record("websuche", 0, 0, now=d2)
    llm_usage.record("sonstiges", 999_999_999, 0, now=today)          # heute zählt nicht zur Hochrechnung
    c = llm_usage.costs(today="2026-12-21")
    luna = next(m for m in c["models"] if m["id"] == "gpt-6-luna")
    flash = next(m for m in c["models"] if m["id"] == "gemini-3.1-flash-lite")
    assert c["days_counted"] == 2 and c["avg_per_day"]["requests"] == 1
    assert luna["per_day"] == pytest.approx(0.075) and luna["per_month"] == pytest.approx(2.25)
    assert flash["per_day"] == pytest.approx((0.25 + 0.15) / 2)
    day = next(x for x in c["days"] if x["day"] == "2026-12-19")
    assert day["requests"] == 1 and day["cost"]["gpt-6-luna"] == pytest.approx(0.15)


def test_prices_editable_and_validated(temp_db):
    llm_usage.save_prices({"gpt-6-luna": {"input": "0,2", "output": 1}, "fremd": {"input": 9}})
    luna = next(p for p in llm_usage.prices() if p["id"] == "gpt-6-luna")
    assert luna["input"] == 0.2 and luna["output"] == 1.0 and luna["cached"] == 0.01
    assert [p["id"] for p in llm_usage.prices()] == ["gpt-6-luna", "gemini-3.1-flash-lite"]
    with pytest.raises(ValueError):
        llm_usage.save_prices({"gpt-6-luna": {"input": -1}})


def test_cached_tokens_recorded(temp_db):
    t = datetime(2026, 12, 16, 7, 30)
    llm_usage.record("gespraech", 3000, 40, now=t, cached_tokens=2048)
    assert llm_usage.summary()["2026-12-16"]["gespraech"]["cached_tokens"] == 2048
