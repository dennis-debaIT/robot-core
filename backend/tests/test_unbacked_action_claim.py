"""Erfundene Aktionen ("Ich habe dir einen Timer gestellt" ohne Werkzeug) werden erkannt."""
from app.integrations.robot_core import RobotCore


def test_detects_invented_timer():
    r = RobotCore._unbacked_action_claim(
        "Das ist ja knapp! Ich habe dir gerade einen Timer für drei Minuten gestellt, damit du die Zeit im Blick behältst.")
    assert r == ("Das ist ja knapp!", "Timer")
    assert RobotCore._claim_correction("Timer") == "Korrektur: Das habe ich nicht wirklich erledigt. Soll ich den Timer stellen?"


def test_detects_light_and_reminder():
    assert RobotCore._unbacked_action_claim("Klar. Ich hab das Licht im Wohnzimmer ausgeschaltet.")[1] == "Licht"
    assert RobotCore._unbacked_action_claim("Habe ich dir als Erinnerung für morgen eingetragen.")[1] == "Erinnerung"


def test_ignores_harmless_sentences():
    for text in (
        "Ich habe leider keinen Zugriff auf die aktuelle Uhrzeit.",
        "Ich habe gerade an die Treppe saugen denken, falls du das noch erledigen möchtest.",
        "Soll ich dir einen Timer stellen?",
        "Den Timer habe ich nicht gestellt.",
        "Ich habe nachgeschaut: Morgen wird es sonnig.",
        "Der Timer ist gestellt.",
    ):
        assert RobotCore._unbacked_action_claim(text) is None, text


def test_models_url_for_all_providers():
    from app.api.routers.system import _models_url, _LLM_PROVIDERS
    assert _models_url(_LLM_PROVIDERS["groq"]["url"]) == "https://api.groq.com/openai/v1/models"
    assert _models_url(_LLM_PROVIDERS["gemini"]["url"]) == "https://generativelanguage.googleapis.com/v1beta/openai/models"
    assert _models_url(_LLM_PROVIDERS["mistral"]["url"]) == "https://api.mistral.ai/v1/models"
    assert _models_url("") == ""


def test_retired_groq_models_are_migrated(temp_db):
    from app.database.db import get_connection, read_state, write_state
    from app.main import _migrate_deprecated_llm_models
    with get_connection() as conn:
        write_state(conn, "llm_config", {"model": "llama-3.3-70b-versatile", "fallback_model": "llama-3.1-8b-instant"})
    _migrate_deprecated_llm_models()
    with get_connection() as conn:
        cfg = read_state(conn, "llm_config", {})
    assert cfg["model"] == "qwen/qwen3.8-27b" and cfg["fallback_model"] == "openai/gpt-oss-20b"


def test_fcm_credentials_fetched_from_sync_and_cached(temp_db, monkeypatch):
    import app.services.push_service as ps
    import app.services.sync_service as sync
    calls = []
    monkeypatch.setattr(sync, "get_credentials", lambda: ("https://sync", "tok"))
    monkeypatch.setattr(sync, "_sync_request", lambda m, p, *a, **k: calls.append(p) or {"credentials_b64": "QUJD"})
    monkeypatch.setattr(ps, "_fcm_last_try", 0.0)
    assert ps._credentials_from_sync() == "QUJD"
    assert ps._credentials_from_sync() == "QUJD"          # aus der DB, kein zweiter Abruf
    assert calls == ["/devices/fcm-credentials"]


def test_update_scripts_survive_rewritten_history():
    from pathlib import Path
    import pytest
    root = Path(__file__).resolve().parents[2]
    if not (root / "update.sh").exists():
        pytest.skip("Skripte nicht im Testumfeld (nur backend/ kopiert)")
    upd = (root / "update.sh").read_text(encoding="utf-8")
    assert upd.count("+main:refs/remotes/origin/main") == 2
    assert "_FCM_B64" not in upd
    for f in ("install.sh", "install-complete.sh"):
        assert "pull --ff-only" not in (root / f).read_text(encoding="utf-8")
