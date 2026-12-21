"""Tests für app.services.narration — Abwechslung in Erikas Ansagen."""
from datetime import datetime

from app.services import narration


def _router(replies, captured):
    class FakeRouter:
        def generate(self, payload, timeout_seconds=15):
            captured.append(payload)
            return {"reply": replies.pop(0) if replies else ""}
    return FakeRouter


def test_too_similar_ignores_numbers_and_catches_same_opening():
    prev = ["Mit 2,139 Euro pro Liter ist der Diesel heute spürbar teurer als im Wochentief."]
    assert narration.too_similar("Mit 2,059 Euro pro Liter ist der Diesel heute spürbar teurer als im Wochentief.", prev)
    assert narration.too_similar("Mit 2,05 Euro pro Liter wird es heute teuer.", prev)  # gleicher Satzanfang
    assert not narration.too_similar("Tanken lohnt sich gerade kaum, warte lieber bis morgen.", prev)
    assert not narration.too_similar("irgendwas", [])


def test_generate_sends_context_angle_avoid_and_temperature(monkeypatch):
    captured = []
    monkeypatch.setattr("app.brain.llm_client.LLMRouter", _router(["Tanken lohnt sich heute eher nicht."], captured))
    text = narration.generate("SYS", "Dieselpreis 2,10 €/L", avoid=["Alter Satz eins.", "Alter Satz zwei."],
                              temperature=0.9, angle="Formuliere es als kurzen, praktischen Tipp.")
    assert text == "Tanken lohnt sich heute eher nicht."
    assert len(captured) == 1
    p = captured[0]
    assert p["temperature"] == 0.9
    assert p["messages"][0]["content"] == "SYS"
    user = p["messages"][1]["content"]
    assert "Zeitpunkt:" in user and "Uhr" in user
    assert "Dieselpreis 2,10" in user
    assert "praktischen Tipp" in user
    assert "- Alter Satz eins." in user and "- Alter Satz zwei." in user


def test_generate_retries_once_when_too_similar(monkeypatch):
    captured = []
    prev = ["Der Krümel Knecht hat gerade einen Fehler gemeldet und scheint kurz aus dem Takt zu sein."]
    monkeypatch.setattr("app.brain.llm_client.LLMRouter", _router([
        "Der Krümel Knecht hat soeben einen Fehler gemeldet und scheint kurz aus dem Takt zu sein.",
        "Fehlermeldung vom Krümel Knecht – da braucht wohl jemand kurz Hilfe.",
    ], captured))
    text = narration.generate("SYS", "Roboter meldet Fehler", avoid=prev)
    assert text == "Fehlermeldung vom Krümel Knecht – da braucht wohl jemand kurz Hilfe."
    assert len(captured) == 2
    assert "zu nah an einer früheren Ansage" in captured[1]["messages"][1]["content"]


def test_generate_ignores_mock_reply_and_errors(monkeypatch):
    class MockRouter:
        def generate(self, payload, timeout_seconds=15):
            return {"reply": "Ich bin ein Platzhalter.", "provider": "mock", "used_fallback": True}
    monkeypatch.setattr("app.brain.llm_client.LLMRouter", MockRouter)
    assert narration.generate("SYS", "x") is None

    class Boom:
        def generate(self, payload, timeout_seconds=15):
            raise RuntimeError("kein Netz")
    monkeypatch.setattr("app.brain.llm_client.LLMRouter", Boom)
    assert narration.generate("SYS", "x") is None


def test_generate_strips_quotes(monkeypatch):
    monkeypatch.setattr("app.brain.llm_client.LLMRouter", _router(['„Gleich geht es los."'], []))
    assert narration.generate("SYS", "x") == "Gleich geht es los."


def test_time_context_names_weekday_and_daypart():
    ctx = narration.time_context(datetime(2026, 12, 11, 6, 31))
    assert "Freitag" in ctx and "06:31" in ctx and "Morgen" in ctx


def test_record_and_recent_roundtrip(temp_db):
    for i in range(12):
        narration.record("t", f"Satz {i}")
    assert narration.recent("t", limit=3) == ["Satz 9", "Satz 10", "Satz 11"]
    assert len(narration.recent("t", limit=50)) == narration.HISTORY_KEEP


def test_appointment_prompt_has_minutes_until(monkeypatch, temp_db):
    captured = []
    monkeypatch.setattr("app.brain.llm_client.LLMRouter", _router(["Theater um 7 – in einer halben Stunde geht's los."], captured))
    from app.main import _llm_appointment_message
    text = _llm_appointment_message("Theater", "07:00", 29.4, "Stadttheater")
    assert text
    user = captured[0]["messages"][1]["content"]
    assert "beginnt in 29 Minuten" in user and "Stadttheater" in user
    assert narration.recent("appointment") == [text]


def test_llm_client_uses_payload_temperature(monkeypatch):
    from app.brain.llm_client import ExternalLLMClient
    monkeypatch.setattr(ExternalLLMClient, "_temperature_from_personality", staticmethod(lambda: None))
    monkeypatch.setattr(ExternalLLMClient, "_load_db_config", staticmethod(lambda: {"api_url": "http://x", "temperature": 0.4}))
    c = ExternalLLMClient()
    body = c._build_request_body({"messages": [], "temperature": 0.95})
    assert body["temperature"] == 0.95
    assert c._build_request_body({"messages": []})["temperature"] == 0.4


def test_failed_retry_keeps_first_draft(monkeypatch):
    prev = ["Der Krümel Knecht hat gerade einen Fehler gemeldet und scheint kurz aus dem Takt zu sein."]
    calls = []

    class Flaky:
        def generate(self, payload, timeout_seconds=15):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("Timeout")
            return {"reply": "Der Krümel Knecht hat soeben einen Fehler gemeldet und scheint kurz aus dem Takt zu sein."}

    monkeypatch.setattr("app.brain.llm_client.LLMRouter", Flaky)
    assert narration.generate("SYS", "x", avoid=prev).startswith("Der Krümel Knecht hat soeben")


def test_invented_numbers_are_rejected(monkeypatch):
    captured = []
    monkeypatch.setattr("app.brain.llm_client.LLMRouter",
                        _router(["Die Waschmaschine lief 35 Minuten.", "Die Waschmaschine ist nach 1 Std. 42 fertig."],
                                captured))
    text = narration.generate("SYS", "Waschmaschine fertig, Laufzeit 1 Std. 42 Min.", with_time=False)
    assert text == "Die Waschmaschine ist nach 1 Std. 42 fertig."
    assert len(captured) == 2
    monkeypatch.setattr("app.brain.llm_client.LLMRouter", _router(["Lief 35 Minuten.", "Lief 50 Minuten."], []))
    assert narration.generate("SYS", "Waschmaschine fertig, Laufzeit 1 Std. 42 Min.", with_time=False) is None
    assert not narration.invented_numbers("Die Wäsche ist fertig.", "Laufzeit 42")


def test_numbers_from_old_messages_do_not_count(monkeypatch):
    monkeypatch.setattr("app.brain.llm_client.LLMRouter",
                        _router(["Fertig um 10:18 Uhr.", "Wieder fertig um 10:18 Uhr."], []))
    assert narration.generate("SYS", "Krümel Knecht ist fertig.", avoid=["Fertig seit 10:18 Uhr."],
                              with_time=False) is None


def test_written_numbers_are_checked():
    src = "Termin: NJOY - Mashup um 14:00 Uhr (beginnt in 29 Minuten). Zeitpunkt: Montag, 21.12., 13:31 Uhr."
    assert narration.invented_numbers("Der Termin startet in zweiundachtzig Minuten.", src)
    assert not narration.invented_numbers("Der Termin startet in neunundzwanzig Minuten um vierzehn Uhr.", src)
    assert not narration.invented_numbers("In einer halben Stunde geht es los, eine kurze Erinnerung.", src)
    assert narration.invented_numbers("Noch fünf Minuten.", src)


def test_final_check_after_similarity_retry(monkeypatch):
    prev = ["Der Termin beginnt in 29 Minuten um 14:00 Uhr, also bald."]
    monkeypatch.setattr("app.brain.llm_client.LLMRouter",
                        _router(["Der Termin beginnt in 29 Minuten um 14:00 Uhr, also bald.",
                                 "Er startet erst in zweiundachtzig Minuten."], []))
    assert narration.generate("SYS", "Termin um 14:00 Uhr (beginnt in 29 Minuten).", avoid=prev,
                              with_time=False) is None
    monkeypatch.setattr("app.brain.llm_client.LLMRouter",
                        _router(["Nichts hinzuerfinden; der Termin beginnt um 14:00 Uhr."], []))
    assert narration.generate("SYS", "Termin um 14:00 Uhr.", with_time=False) is None
