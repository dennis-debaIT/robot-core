"""Modell-Anschluss (tools/modell-anschluss/anschluss.py): läuft auf dem PC neben LM Studio."""
import importlib.util
from pathlib import Path

import pytest

FILE = next((p for p in (d / "tools/modell-anschluss/anschluss.py" for d in Path(__file__).resolve().parents) if p.exists()), None)
pytestmark = pytest.mark.skipif(FILE is None, reason="tools/ liegt nicht im Image")


def test_request_is_cleaned():
    spec = importlib.util.spec_from_file_location("anschluss", FILE)
    a = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(a)
    out = a.clean({"messages": [{"role": "user", "content": "x"}], "model": "anderes", "max_tokens": 9999, "temperature": 7, "url": "http://x"})
    assert out == {"messages": [{"role": "user", "content": "x"}], "max_tokens": 400, "temperature": 1.0, "stream": False, "reasoning_effort": "none"}
    assert a.clean({"messages": []}) is None and a.clean("x") is None and a.clean({"messages": [1], "max_tokens": "viel"}) is None
