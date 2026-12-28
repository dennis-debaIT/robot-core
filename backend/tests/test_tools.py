"""Werkzeuge für das Sprachmodell (app/brain/tools.py) und ihr Einbau ins Gespräch."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest


def _call(name, **args):
    return {"id": f"c_{name}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


@pytest.fixture
def T(temp_db):
    from app.brain import tools
    return tools


# ------------------------------------------------------------ Kern-Werkzeuge

def test_reminder_tool_stores_utc_and_rejects_past(T):
    from app.database.db import get_connection
    ctx = T.ToolContext(person_name="Tobias")
    at = (datetime.now(T.local_tz()) + timedelta(hours=2)).replace(second=0, microsecond=0)
    res = T.execute(_call("erinnerung_setzen", text="Kuchen aus dem Ofen", zeitpunkt=at.strftime("%Y-%m-%dT%H:%M")), ctx)
    assert res.startswith("OK: Erinnerung „Kuchen aus dem Ofen“ für Tobias")
    with get_connection() as conn:
        row = conn.execute("SELECT text, fire_at, person_name FROM reminders").fetchone()
    assert row["person_name"] == "Tobias"
    assert datetime.fromisoformat(row["fire_at"]) == at.astimezone(timezone.utc)

    past = (datetime.now(T.local_tz()) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    assert T.execute(_call("erinnerung_setzen", text="x", zeitpunkt=past), ctx).startswith("FEHLER: Der Zeitpunkt")
    assert T.execute(_call("erinnerung_setzen", text="x", zeitpunkt="morgen"), ctx).startswith("FEHLER")


def test_timer_note_shopping(T):
    ctx = T.ToolContext()
    assert T.execute(_call("timer_setzen", minuten=12, bezeichnung="Nudeln"), ctx) == \
        "OK: Timer „Nudeln“ über 12 Minuten läuft."
    assert T.execute(_call("timer_setzen", minuten=0), ctx).startswith("FEHLER")

    assert T.execute(_call("notiz_speichern", titel="WLAN", inhalt="Gast: sonne123"), ctx) == "OK: Notiz „WLAN“ gespeichert."
    from app.services.note_service import NoteService
    assert NoteService().search("WLAN")[0]["content"] == "Gast: sonne123"

    assert T.execute(_call("einkaufsliste_hinzufuegen", artikel=["Milch", "Eier"]), ctx) == \
        "OK: auf die Einkaufsliste gesetzt: Milch, Eier."
    assert T.execute(_call("einkaufsliste_hinzufuegen", artikel=["milch", "Brot"]), ctx) == \
        "OK: auf die Einkaufsliste gesetzt: Brot; stand schon drauf: Milch."


def test_execute_errors_never_raise(T, monkeypatch):
    ctx = T.ToolContext()
    assert "gibt es nicht" in T.execute(_call("rakete_starten"), ctx)
    bad = {"function": {"name": "timer_setzen", "arguments": "{kaputt"}}
    assert T.execute(bad, ctx).startswith("FEHLER: Parameter nicht lesbar")

    def boom(args, ctx):
        raise RuntimeError("HA weg")
    tool = T.Tool(name="x", label="X", description="", parameters={"properties": {}}, run=boom)
    assert T.execute(_call("x"), ctx, tools=[tool]) == "FEHLER: RuntimeError: HA weg"

    from app.audit.service import AuditService
    msgs = " | ".join(e.get("summary") or "" for e in AuditService().list_entries(limit=10))
    assert "Aktion x" in msgs


def test_switches_and_module_tools(T):
    from app.services.integration_config_service import IntegrationConfigService
    ics = IntegrationConfigService()
    ics.update_config({"chores": {"enabled": True}})
    names = {t.name for t in T.active_tools()}
    assert {"erinnerung_setzen", "timer_setzen", "notiz_speichern", "einkaufsliste_hinzufuegen",
            "termin_eintragen", "licht_schalten", "hausaufgabe_erledigt"} <= names
    ics.update_config({"situation": {"actions": {"licht_schalten": False}}})
    assert "licht_schalten" not in {t.name for t in T.active_tools()}
    ics.update_config({"situation": {"actions_enabled": False}})
    assert T.active_tools() == []
    schema = T.Tool(name="a", label="A", description="d", parameters={"properties": {"x": {"type": "string"}}},
                    run=lambda a, c: "OK", required=("x",)).schema()
    assert schema == {"type": "function", "function": {"name": "a", "description": "d", "parameters": {
        "properties": {"x": {"type": "string"}}, "type": "object", "required": ["x"]}}}


def test_light_tool_resolves_names(T, monkeypatch):
    import importlib
    svc_mod = importlib.import_module("app.modules.lights.service")
    calls = []

    class FakeLights:
        def list_lights(self, config=None):
            return [{"entity_id": "light.wz", "name": "Wohnzimmer Decke", "supports_brightness": True},
                    {"entity_id": "light.kueche", "name": "Küche", "supports_brightness": False}]

        def control_light(self, payload):
            calls.append(payload)
            return {"success": True}

    monkeypatch.setattr(svc_mod, "LightService", FakeLights)
    tools = importlib.import_module("app.modules.lights.tools").tools({"lights": {"enabled": True}})
    ctx = T.ToolContext()
    res = T.execute(_call("licht_schalten", lichter=["wohnzimmer"], aktion="an", helligkeit_prozent=40), ctx, tools)
    assert res == "OK: auf 40 Prozent gestellt: Wohnzimmer Decke."
    assert calls[-1] == {"entity_id": "light.wz", "service": "turn_on", "brightness_pct": 40}
    assert T.execute(_call("licht_schalten", lichter=["alle"], aktion="aus"), ctx, tools).startswith(
        "OK: ausgeschaltet: Wohnzimmer Decke, Küche")
    res = T.execute(_call("licht_schalten", lichter=["Garage"], aktion="an"), ctx, tools)
    assert res.startswith("FEHLER: Kein Licht passt") and "Küche" in res


def test_chore_tool_needs_known_person(T):
    pytest.importorskip("app.modules.chores.service")
    import importlib
    from app.database.db import get_connection
    from app.modules.chores.service import ChoreService
    with get_connection() as conn:
        conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES ('Anna', '2026-01-01', '2026-01-01')")
    svc = ChoreService()
    svc.create_task(name="Treppe saugen", icon="🧹", points=2)
    tools = importlib.import_module("app.modules.chores.tools").tools({"chores": {"enabled": True}})
    assert T.execute(_call("hausaufgabe_erledigt", aufgabe="treppe"), T.ToolContext(), tools).startswith("FEHLER: Für wen?")
    assert T.execute(_call("hausaufgabe_erledigt", aufgabe="treppe"), T.ToolContext(person_name="Anna"), tools) == \
        "OK: „Treppe saugen“ für Anna eingetragen (2 Punkte)."
    assert "schon eingetragen" in T.execute(_call("hausaufgabe_erledigt", aufgabe="Treppe saugen", person="anna"),
                                            T.ToolContext(), tools)


# ------------------------------------------------------------ LLM-Client

def test_llm_client_body_and_stream_deltas(temp_db):
    from app.brain.llm_client import ExternalLLMClient
    c = ExternalLLMClient(model_override="openai/gpt-oss-20b")
    c.api_url = "https://api.example.invalid/v1/chat/completions"
    body = c._build_request_body({"messages": [], "tools": [{"type": "function"}]})
    assert body["reasoning_effort"] == "low" and body["tool_choice"] == "auto" and body["tools"]
    c.model = "qwen/qwen3.8-27b"
    assert c._build_request_body({"messages": []})["reasoning_effort"] == "none"
    assert "tools" not in c._build_request_body({"messages": []})

    pending: dict = {}
    for chunk in (
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "a1", "function": {"name": "timer_setzen", "arguments": ""}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "{\"minuten\":"}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": " 5}"}}]}}]},
    ):
        c._collect_tool_call_deltas(chunk, pending)
    assert pending[0]["id"] == "a1" and json.loads(pending[0]["function"]["arguments"]) == {"minuten": 5}
    assert c._extract_tool_calls({"choices": [{"message": {"tool_calls": [{"function": {"name": "x"}}]}}]})


# ------------------------------------------------------------ Gespräch

def _fake_generate(replies):
    seen = []

    def generate(payload, timeout_seconds=15):
        seen.append(payload)
        return replies.pop(0)
    return generate, seen


def test_chat_confirms_success_without_second_request(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    core = RobotCore()
    gen, seen = _fake_generate([
        {"reply": "", "provider": "external", "used_fallback": False,
         "tool_calls": [_call("einkaufsliste_hinzufuegen", artikel=["Hafermilch"])]},
    ])
    monkeypatch.setattr(core.llm, "generate", gen)
    # „Wir brauchen noch …“ erledigt inzwischen der Skill quick_action ganz ohne Modell
    result = core.chat("Uns fehlt langsam wieder Hafermilch", person_name=None)
    assert result["reply"] == "Auf die Einkaufsliste gesetzt: Hafermilch."
    assert len(seen) == 1                                   # keine zweite Anfrage (Kontingent)
    assert any(t["function"]["name"] == "einkaufsliste_hinzufuegen" for t in seen[0]["tools"])
    from app.services.sync_service import list_items
    assert [i["text"] for i in list_items()] == ["Hafermilch"]


def test_chat_asks_model_again_after_error(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    core = RobotCore()
    gen, seen = _fake_generate([
        {"reply": "", "provider": "external", "used_fallback": False,
         "tool_calls": [_call("timer_setzen", minuten=0, bezeichnung="Tee")]},
        {"reply": "", "provider": "external", "used_fallback": False,
         "tool_calls": [_call("timer_setzen", minuten=3, bezeichnung="Tee")]},
    ])
    monkeypatch.setattr(core.llm, "generate", gen)
    reply = core.chat("Mach mal Tee-Zeit an", person_name=None)["reply"]
    assert reply == "Timer „Tee“ über 3 Minuten läuft."
    follow = seen[1]["messages"]
    assert follow[-2]["role"] == "assistant" and follow[-2]["tool_calls"][0]["function"]["name"] == "timer_setzen"
    assert follow[-1]["role"] == "tool" and follow[-1]["content"].startswith("FEHLER")
    assert "tools" not in seen[1] or len(seen) == 2


def test_chat_summarizes_when_model_stays_silent(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    core = RobotCore()
    gen, seen = _fake_generate([
        {"reply": "", "provider": "external", "used_fallback": False,
         "tool_calls": [_call("timer_setzen", minuten=0)]},
        {"reply": "", "provider": "external", "used_fallback": False,
         "tool_calls": [_call("timer_setzen", minuten=0)]},
        {"reply": "", "provider": "external", "used_fallback": False},
    ])
    monkeypatch.setattr(core.llm, "generate", gen)
    reply = core.chat("Stell was ein", person_name=None)["reply"]
    assert reply.startswith("Das hat leider nicht geklappt:")
    assert "tools" not in seen[-1] and len(seen) == 3       # letzte Runde ohne Werkzeuge


def test_stream_chat_runs_tools(temp_db, monkeypatch):
    from app.brain.tools import ToolCalls
    from app.integrations.robot_core import RobotCore
    core = RobotCore()
    rounds = [
        iter(["Mach ich.", ToolCalls([_call("notiz_speichern", titel="Schuhe", inhalt="Anna: Größe 38")])]),
    ]
    seen = []

    def stream_generate(payload, timeout_seconds=15):
        seen.append(payload)
        return "external", rounds.pop(0), False
    monkeypatch.setattr(core.llm, "stream_generate", stream_generate)
    events = "".join(core.stream_chat("Anna hat übrigens Schuhgröße 38", person_name=None))
    done = json.loads(events.split("event: done\ndata: ")[1].split("\n\n")[0])
    assert done["reply"] == "Mach ich. Notiz „Schuhe“ gespeichert."
    assert len(seen) == 1


def test_unavailable_llm_is_honest_in_chat_only(temp_db, monkeypatch):
    from app.brain import llm_client
    router = llm_client.LLMRouter()

    class Down(llm_client.ExternalLLMClient):
        def __init__(self, model_override=None):
            self.api_url, self.model = "https://x.invalid", model_override or "m"

        def generate(self, payload, timeout_seconds=15):
            raise llm_client.RateLimitError("429")

    monkeypatch.setattr(llm_client, "ExternalLLMClient", Down)
    monkeypatch.setattr(router, "_fallback_model", staticmethod(lambda: None))
    r = router.generate({"message": "Brauche ich einen Schirm?", "messages": []})
    assert r["reply"] == llm_client.LLMRouter.UNAVAILABLE_REPLY and r["provider"] == "unavailable"
    with pytest.raises(RuntimeError):
        router.generate({"messages": [{"role": "user", "content": "Formuliere eine Meldung"}]})


def test_prompt_mentions_actions_only_with_tools(temp_db):
    from app.brain.prompt_builder import PromptBuilder
    base = dict(
        message="Hallo", person_name=None,
        personality={k: 0.5 for k in ("friendliness", "humor", "curiosity", "talkativeness",
                                      "caution", "directness", "sarcasm", "patience")},
        approved_memories=[], recent_messages=[],
        runtime_facts={"battery_level": 80, "display_status": "on", "device_state": "idle"},
        response_style="kurz", explain_only_on_request=True, situation="Jetzt: Dienstag.",
    )
    with_tools = PromptBuilder().build_chat_payload(**base, has_tools=True)["system_prompt"]
    assert "AKTIONEN" in with_tools and "Soll ich dich um 15 Uhr" in with_tools and "DENK MIT" in with_tools
    assert "Mitdenken" in with_tools
    without = PromptBuilder().build_chat_payload(**base)["system_prompt"]
    assert "AKTIONEN" not in without and "Keine Hardware direkt steuern" in without


def test_actions_endpoint(temp_db):
    import importlib
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(importlib.import_module("app.modules.situation.router").router)
    d = TestClient(app).get("/situation/actions").json()
    assert d["enabled"] is True
    assert {"erinnerung_setzen", "timer_setzen"} <= {a["id"] for a in d["actions"]}


# ------------------------------------------------------- nachschlagen

def test_lookup_tool_and_brief_prompt(temp_db, monkeypatch):
    from app.brain import tools as T
    from app.services import situation_service
    monkeypatch.setattr(situation_service, "lookup",
                        lambda areas=None, budget_s=8: [f"Daten zu {','.join(areas or [])}."])
    tool = T.lookup_tool()
    assert tool is not None and "vehicles" in tool.schema()["function"]["parameters"]["properties"]["bereiche"]["items"]["enum"]
    res = T.execute(_call("nachschlagen", bereiche=["vehicles"]), T.ToolContext(), [tool])
    assert res == "DATEN:\nDaten zu vehicles."
    assert not T.all_ok([({}, res)])                       # Daten → Modell formuliert selbst

    brief_calls = []
    monkeypatch.setattr(situation_service, "collect_lines",
                        lambda *a, brief=False, **k: brief_calls.append(brief) or ["Kurz."])
    situation_service.clear_cache()
    from app.integrations.robot_core import RobotCore
    payload = RobotCore().preview_chat_prompt("Wo ist der Dacia?", person_name=None)
    assert brief_calls == [True]
    assert "Werkzeug 'nachschlagen'" in payload["system_prompt"]
    assert any(t["function"]["name"] == "nachschlagen" for t in payload["tools"])

    # Aktion abgeschaltet → volles Lagebild wie früher
    from app.services.integration_config_service import IntegrationConfigService
    IntegrationConfigService().update_config({"situation": {"actions": {"nachschlagen": False}}})
    situation_service.clear_cache()
    payload = RobotCore().preview_chat_prompt("Wo ist der Dacia?", person_name=None)
    assert brief_calls == [True, False]
    assert "Werkzeug 'nachschlagen'" not in payload["system_prompt"]


def test_chat_answers_from_lookup(temp_db, monkeypatch):
    from app.services import situation_service
    monkeypatch.setattr(situation_service, "lookup",
                        lambda areas=None, budget_s=8: ["Fahrzeuge – Dacia: ist unterwegs, Standort: Markt 1, Neustadt."])
    from app.integrations.robot_core import RobotCore
    core = RobotCore()
    gen, seen = _fake_generate([
        {"reply": "", "provider": "external", "used_fallback": False,
         "tool_calls": [_call("nachschlagen", bereiche=["vehicles"])]},
        {"reply": "Der Dacia steht gerade am Markt 1 in Neustadt.", "provider": "external", "used_fallback": False},
    ])
    monkeypatch.setattr(core.llm, "generate", gen)
    reply = core.chat("Wo ist der Dacia gerade?", person_name=None)["reply"]
    assert reply == "Der Dacia steht gerade am Markt 1 in Neustadt."
    assert len(seen) == 2 and seen[1]["messages"][-1]["content"].startswith("DATEN:")
    assert "tools" not in seen[1]                          # nur nachgeschlagen → ohne Werkzeuge antworten


def test_obvious_question_gets_details_without_extra_request(temp_db, monkeypatch):
    from app.services import situation_service as sit
    from app.services.integration_config_service import IntegrationConfigService
    IntegrationConfigService().update_config({"vehicles": {"items": [{"id": "d", "label": "Dacia"}]}})
    assert sit.topics_for("Kannst du mir sagen, wo der Dacia gerade ist?") == ["vehicles"]
    assert sit.topics_for("Brauche ich morgen einen Schirm?") == ["weather"]
    assert sit.topics_for("Wann kommt die Biotonne?") == ["waste"]
    assert sit.topics_for("Erzähl mir einen Witz") == []

    asked = []
    monkeypatch.setattr(sit, "lookup", lambda areas=None, budget_s=8: asked.append(areas) or
                        ["Fahrzeuge – Dacia: ist unterwegs, Standort: Markt 1, Neustadt."])
    from app.integrations.robot_core import RobotCore
    prompt = RobotCore().preview_chat_prompt("Wo ist der Dacia gerade?", person_name=None)["system_prompt"]
    assert asked == [["vehicles"]]
    assert "Nachgeschlagen zu dieser Frage:\nFahrzeuge – Dacia: ist unterwegs, Standort: Markt 1, Neustadt." in prompt
    assert "veraltet" in prompt


def test_repeated_question_drops_old_answer(temp_db):
    from app.integrations.robot_core import RobotCore
    hist = [
        {"role": "user", "content": "Wo ist der Dacia gerade?"},
        {"role": "assistant", "content": "Steht mir nicht zur Verfügung."},
        {"role": "user", "content": "Licht an"},
        {"role": "assistant", "content": "Licht an."},
        {"role": "user", "content": "wo ist der  Dacia gerade"},
    ]
    assert RobotCore._drop_repeated_question(hist, "Wo ist der Dacia gerade?") == hist[2:]
