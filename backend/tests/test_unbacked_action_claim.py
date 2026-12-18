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
