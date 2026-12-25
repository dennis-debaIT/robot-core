"""Lokales Sprachmodell: zuerst lokal / nur lokal / aus (app/brain/local_llm.py)."""
import pytest

from app.brain import llm_client, local_llm
from app.brain.llm_client import ExternalLLMClient, LLMRouter


@pytest.fixture
def calls(temp_db, monkeypatch):
    class Seen(list):
        pass

    seen = Seen()

    def fake_generate(self, payload, timeout_seconds=15):
        seen.append(("local" if self.local else "external", "tools" in payload, timeout_seconds))
        if self.local and getattr(fake_generate, "local_down", False):
            raise RuntimeError("connection refused")
        return {"reply": "lokal" if self.local else "extern", "provider": "external", "used_fallback": False}

    def fake_stream(self, payload, timeout_seconds=15):
        seen.append(("local" if self.local else "external", "tools" in payload, timeout_seconds))
        if self.local and getattr(fake_generate, "local_down", False):
            raise RuntimeError("connection refused")
        yield "lokal" if self.local else "extern"

    monkeypatch.setattr(ExternalLLMClient, "generate", fake_generate)
    monkeypatch.setattr(ExternalLLMClient, "stream_generate", fake_stream)
    monkeypatch.setattr(ExternalLLMClient, "is_configured", lambda self: True)
    seen.fake = fake_generate
    return seen


PAYLOAD = {"message": "Erklär mir Quanten", "messages": [{"role": "user", "content": "hallo"}], "tools": [{"type": "function"}]}


def test_off_uses_external_only(calls):
    assert LLMRouter().generate(PAYLOAD)["reply"] == "extern"
    assert [c[0] for c in calls] == ["external"]


def test_first_answers_locally_without_tools(calls):
    local_llm.save("first", "Qwen3.5-2B-Q4_K_M")
    r = LLMRouter().generate(PAYLOAD)
    assert r["reply"] == "lokal" and r["provider"] == "local"
    assert calls == [("local", False, local_llm.TIMEOUT_SECONDS)]
    provider, frags, fb = LLMRouter().stream_generate(PAYLOAD)
    assert provider == "local" and "".join(frags) == "lokal" and fb is False


def test_first_falls_back_to_external(calls):
    local_llm.save("first", "Qwen3.5-2B-Q4_K_M")
    calls.fake.local_down = True
    assert LLMRouter().generate(PAYLOAD)["reply"] == "extern"
    provider, frags, _ = LLMRouter().stream_generate(PAYLOAD)
    assert "".join(frags) == "extern"
    assert [c[0] for c in calls] == ["local", "external", "local", "external"]


def test_only_never_goes_external(calls):
    local_llm.save("only", "Qwen3.5-2B-Q4_K_M")
    calls.fake.local_down = True
    r = LLMRouter().generate(PAYLOAD)
    assert r["reply"] == LLMRouter.LOCAL_UNAVAILABLE_REPLY
    provider, frags, fb = LLMRouter().stream_generate(PAYLOAD)
    assert provider == "unavailable" and fb is True
    with pytest.raises(RuntimeError):
        LLMRouter().generate({"messages": []})
    assert all(c[0] == "local" for c in calls)


def test_local_usage_not_counted(temp_db, monkeypatch):
    from app.brain import llm_usage
    seen = []
    monkeypatch.setattr(llm_usage, "record", lambda *a, **k: seen.append(a))
    ExternalLLMClient(config={"api_url": local_llm.DEFAULT_URL, "model": "x"}, local=True)._record_usage({}, {})
    assert seen == []
    body = ExternalLLMClient(config={"api_url": local_llm.DEFAULT_URL, "model": "x"}, local=True)._build_request_body(
        local_llm.without_tools(PAYLOAD))
    assert "tools" not in body and body["chat_template_kwargs"] == {"enable_thinking": False}


def test_install_flag(temp_db, monkeypatch, tmp_path):
    flag = tmp_path / "local-llm.flag"
    monkeypatch.setenv("LOCAL_LLM_FLAG", str(flag))
    with pytest.raises(RuntimeError):
        local_llm.request_install(["Qwen3.5-2B-Q4_K_M"])
    flag.write_text("{}")
    local_llm.request_install(["Qwen3.5-2B-Q4_K_M"])
    assert "Qwen3.5-2B-Q4_K_M" in flag.read_text()
    with pytest.raises(ValueError):
        local_llm.request_install(["../../etc/passwd"])
    with pytest.raises(ValueError):
        local_llm.save("first", "irgendwas")


def test_local_only_skips_web_search(temp_db):
    from app.integrations.robot_core import RobotCore
    assert RobotCore._local_only() is False
    local_llm.save("only", "Qwen3.5-2B-Q4_K_M")
    assert RobotCore._local_only() is True


def _chat_payload():
    from app.brain.prompt_builder import PromptBuilder
    pers = {k: 0.6 for k in ("friendliness", "humor", "curiosity", "talkativeness", "caution", "directness",
                             "sarcasm", "patience")}
    history = [{"role": "user", "content": "Wie ist das Wetter in Oslo?"},
               {"role": "assistant", "content": "In Oslo sind es gerade minus 3 Grad und es schneit leicht."},
               {"role": "user", "content": "Ich reise am Freitag dorthin."},
               {"role": "assistant", "content": "Wie schön, dann pack warme Sachen ein!"}]
    return PromptBuilder().build_chat_payload(
        message="Was kann ich dort machen?", person_name="Dennis", personality=pers, approved_memories=[],
        recent_messages=history, runtime_facts={"battery_level": 90, "display_status": "on", "device_state": "ok"},
        response_style="kurz", explain_only_on_request=True, has_tools=True, has_lookup=True,
        session_memory="Offene Fäden:\n#3 Reise nach Oslo am Freitag\n#4 Zahnarzt nächste Woche",
        situation="Jetzt: Montag, 21. Dezember 2026, 11:50 Uhr.\nWetter: jetzt 4 °C, bewölkt.") | {"tools": [{}]}


def test_compact_prompt_keeps_followups():
    payload = _chat_payload()
    msgs = local_llm.without_tools(payload)["messages"]
    system = msgs[0]["content"]
    assert len(system) < 1200 < len(payload["messages"][0]["content"])
    assert "SUCHE" not in system and "Werkzeug" not in system and "Zahnarzt" not in system
    assert "Jetzt: Montag" in system and "Dennis" in system
    assert any("Oslo" in m["content"] for m in msgs[1:-1])     # Verlauf für „dort“
    assert msgs[-1]["content"] == "Was kann ich dort machen?"
    assert "tools" not in local_llm.without_tools(payload)


def test_compact_prompt_picks_matching_memory():
    payload = _chat_payload()
    payload["messages"][-1]["content"] = "Was soll ich für Oslo einpacken?"
    system = local_llm.without_tools(payload)["messages"][0]["content"]
    assert "Reise nach Oslo" in system and "Zahnarzt" not in system


def test_extraction_goes_external_in_first_mode(calls):
    local_llm.save("first", "Qwen3.5-2B-Q4_K_M")
    LLMRouter().generate({"messages": [], "llm_task": "extract"})
    assert [c[0] for c in calls] == ["external"]
    local_llm.save("only", "Qwen3.5-2B-Q4_K_M")
    LLMRouter().generate({"messages": [], "llm_task": "extract"})
    assert [c[0] for c in calls] == ["external", "local"]


def test_narration_gets_short_system_prompt():
    p = {"messages": [{"role": "system", "content": "Lange Regeln " * 100},
                      {"role": "user", "content": "Bedeutung: Krümel Knecht ist fertig."}],
         "llm_task": "narration"}
    msgs = local_llm.without_tools(p)["messages"]
    assert msgs[0]["content"] == local_llm.NARRATION_SYSTEM and msgs[1]["content"].endswith("ist fertig.")


def test_default_is_external_even_with_model(temp_db, monkeypatch, tmp_path):
    monkeypatch.setenv("LOCAL_LLM_DIR", str(tmp_path))
    assert local_llm.mode() == "fallback" and local_llm.client() is None
    (tmp_path / "Qwen3.5-2B-Q4_K_M.gguf").write_bytes(b"x")
    assert local_llm.mode() == "fallback" and local_llm.client() is None      # zuerst immer extern
    local_llm.save("first", "Qwen3.5-2B-Q4_K_M")
    assert local_llm.mode() == "first" and local_llm.client().model == "Qwen3.5-2B-Q4_K_M"


def test_situation_only_when_it_fits():
    sit = "Jetzt: Montag, 21. Dezember 2026, 13:05 Uhr.\nWetter: jetzt 4 °C, bewölkt.\nSaugroboter: Krümel Knecht putzt gerade."
    assert local_llm.relevant_situation(sit, "Erzähl mir einen Witz") == ["Jetzt: Montag, 21. Dezember 2026, 13:05 Uhr."]
    assert "Wetter: jetzt 4 °C, bewölkt." in local_llm.relevant_situation(sit, "Brauche ich eine Jacke?")
    assert "Saugroboter: Krümel Knecht putzt gerade." in local_llm.relevant_situation(sit, "was macht krümel knecht")


def test_memories_only_when_asked_about_me():
    payload = _chat_payload()
    payload["context"]["approved_memories"] = ["Dennis mag Pizza", "Dennis mag Katzen"]
    payload["messages"][-1]["content"] = "Weißt du was ich mag?"
    system = local_llm.without_tools(payload)["messages"][0]["content"]
    assert "Pizza" in system and "schalt" not in system.lower()
    payload["messages"][-1]["content"] = "Erzähl mir einen Witz"
    system = local_llm.without_tools(payload)["messages"][0]["content"]
    assert "Pizza" not in system and "Wetter" not in system


def test_unknown_robot_error_code_is_readable(temp_db):
    from app.services.robot_service import RobotService
    svc = RobotService()
    assert svc._translate_error_state("battery_temperature_error") == "Akku-Temperatur außerhalb des zulässigen Bereichs"
    assert svc._translate_error_state("wheel_motor_stuck").startswith("Gerätefehler")


def test_local_output_has_no_emoji(calls, monkeypatch):
    def emoji_stream(self, payload, timeout_seconds=15):
        yield "Klar, Dennis! 😄🔍 "
        yield "Gern. 🧥☔"
    monkeypatch.setattr(ExternalLLMClient, "stream_generate", emoji_stream)
    local_llm.save("first", "Qwen3.5-2B-Q4_K_M")
    _, frags, _ = LLMRouter().stream_generate(PAYLOAD)
    assert "".join(frags) == "Klar, Dennis!  Gern. "
    assert local_llm.without_tools(_chat_payload())["temperature"] == local_llm.CHAT_TEMPERATURE


@pytest.fixture
def outage(calls, monkeypatch, tmp_path):
    """Extern fällt aus; Modell liegt auf dem Gerät, genug Speicher."""
    monkeypatch.setenv("LOCAL_LLM_DIR", str(tmp_path))
    (tmp_path / "Qwen3.5-2B-Q4_K_M.gguf").write_bytes(b"x")
    monkeypatch.setattr(local_llm, "enough_memory", lambda: True)

    def gen(self, payload, timeout_seconds=15):
        calls.append("local" if self.local else "external")
        if not self.local:
            raise RuntimeError("429")
        return {"reply": "lokal 😄", "provider": "external", "used_fallback": False}

    def stream(self, payload, timeout_seconds=15):
        yield gen(self, payload)["reply"]
    monkeypatch.setattr(ExternalLLMClient, "generate", gen)
    monkeypatch.setattr(ExternalLLMClient, "stream_generate", stream)
    return calls


def test_fallback_answers_chat_only_after_external_failed(outage):
    r = LLMRouter().generate(PAYLOAD)
    assert (r["reply"], r["provider"]) == ("lokal", "local")
    assert outage[0] == "external" and outage[-1] == "local"
    provider, frags, _ = LLMRouter().stream_generate(PAYLOAD)
    assert provider == "local" and "".join(frags).strip() == "lokal"


def test_fallback_never_words_notifications(outage):
    with pytest.raises(RuntimeError):            # Aufrufer nimmt seinen festen Text
        LLMRouter().generate({"messages": [], "llm_task": "narration"})
    assert "local" not in outage


def test_fallback_needs_memory_model_and_mode(outage, monkeypatch, tmp_path):
    monkeypatch.setattr(local_llm, "enough_memory", lambda: False)      # Raspberry Pi 4 GB
    assert LLMRouter().generate(PAYLOAD)["reply"] == LLMRouter.UNAVAILABLE_REPLY
    monkeypatch.setattr(local_llm, "enough_memory", lambda: True)
    local_llm.save("off", "Qwen3.5-2B-Q4_K_M")
    assert LLMRouter().generate(PAYLOAD)["provider"] == "unavailable"
    local_llm.save("fallback", "Qwen3.5-2B-Q4_K_M")
    (tmp_path / "Qwen3.5-2B-Q4_K_M.gguf").unlink()
    assert LLMRouter().generate(PAYLOAD)["provider"] == "unavailable"
    assert "local" not in outage


def test_every_mode_can_be_saved_in_admin(temp_db, monkeypatch):
    from types import SimpleNamespace
    from app.api.routers import system
    logged = []
    monkeypatch.setattr(system, "get_core",
                        lambda: SimpleNamespace(audit=SimpleNamespace(log=lambda **k: logged.append(k["summary"]))))
    monkeypatch.setattr(local_llm, "server_status", lambda timeout=2.0: {"reachable": False})
    for m in local_llm.MODES:
        assert system.save_llm_local({"mode": m})["mode"] == m
    assert "nur als Ersatz" in logged[0]


def test_memory_limit_matches_update_script():
    from pathlib import Path
    sh = Path(__file__).resolve().parents[2] / "update.sh"
    if sh.is_file():
        assert f"-ge {local_llm.MIN_MEM_KB} ]" in sh.read_text(encoding="utf-8")
