"""Gebündelte Display-Abfrage (/display/bundle)."""
from __future__ import annotations

import time

from fastapi import HTTPException

from app.api.routers import display_bundle


def test_real_parts_map_to_existing_endpoint_functions():
    parts = display_bundle._parts()
    assert set(parts) == {"state", "doorbell", "reminders", "status", "layout", "theme", "reply", "pv", "radio"}
    assert all(callable(fn) for fn in parts.values())


def test_bundle_returns_requested_parts_and_ignores_unknown(monkeypatch):
    monkeypatch.setattr(display_bundle, "_parts", lambda: {"a": lambda: {"x": 1}, "b": lambda: [2]})
    assert display_bundle.display_bundle("a,unknown,b,a") == {"a": {"x": 1}, "b": [2]}
    assert display_bundle.display_bundle("nope") == {}


def test_failing_part_does_not_break_the_others(monkeypatch):
    def http_err():
        raise HTTPException(status_code=503, detail="weg")

    def boom():
        raise RuntimeError("kaputt")

    monkeypatch.setattr(display_bundle, "_parts",
                        lambda: {"ok": lambda: {"v": 1}, "http": http_err, "boom": boom})
    out = display_bundle.display_bundle("ok,http,boom")
    assert out == {"ok": {"v": 1}, "http": {"_error": 503}, "boom": {"_error": 500}}


def test_parts_run_in_parallel(monkeypatch):
    def slow():
        time.sleep(0.3)
        return {}

    monkeypatch.setattr(display_bundle, "_parts", lambda: {"a": slow, "b": slow, "c": slow})
    t = time.time()
    display_bundle.display_bundle("a,b,c")
    assert time.time() - t < 0.8
