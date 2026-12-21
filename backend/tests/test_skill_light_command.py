from importlib import import_module

from app.skills.base import SkillContext

mod = import_module("app.skills.040_light_command")


class FakeCore:
    def __init__(self, reply):
        self._reply = reply
        self.intent_calls = 0

    def _try_light_command(self, captured, person_name=None):
        return self._reply

    def _set_lights_display_intent(self):
        self.intent_calls += 1


def test_light_command_success_sets_display_intent():
    core = FakeCore("Licht ist jetzt aus.")
    ctx = SkillContext(message="mach das licht aus", captured="mach das licht aus", person_name=None, core=core)
    reply, extra = mod.SKILL.handle(ctx)
    assert reply == "Licht ist jetzt aus."
    assert extra is None
    assert core.intent_calls == 1


def test_light_command_no_match_skips_display_intent():
    core = FakeCore(None)
    ctx = SkillContext(message="wie spät ist es", captured="wie spät ist es", person_name=None, core=core)
    reply, extra = mod.SKILL.handle(ctx)
    assert reply is None
    assert core.intent_calls == 0


def test_light_command_skill_metadata():
    assert mod.SKILL.name == "light_command"
    assert mod.SKILL.reason == "core_direct_answer"


import pytest


@pytest.mark.parametrize("text", ["Schalte das Licht in der Küche nicht aus",
                                  "Schalte bitte auf keinen Fall das Licht im Flur an",
                                  "mach das Licht im Wohnzimmer bloß nicht aus"])
def test_negated_light_command_changes_nothing(temp_db, monkeypatch, text):
    from app.integrations.robot_core import RobotCore
    from app.search.providers.homeassistant import HomeAssistantProvider
    calls = []
    monkeypatch.setattr(HomeAssistantProvider, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(HomeAssistantProvider, "call_service", lambda self, d, s, data: calls.append(s) or True)
    core = RobotCore.__new__(RobotCore)
    assert core._try_light_command(text) == "Alles klar, ich ändere am Licht nichts."
    assert calls == []


def test_light_tool_refuses_when_user_negated(monkeypatch):
    from app.brain.tools import ToolContext, last_user_text
    from app.modules.lights import tools as lt
    msgs = [{"role": "system", "content": "x"},
            {"role": "user", "content": "[Recherche: nicht relevant]\n\nMeine Frage: Schalte auf keinen Fall das Küchenlicht aus"}]
    ctx = ToolContext(person_name="Dennis", core=None, user_message=last_user_text(msgs))
    out = lt._switch({"aktion": "aus", "lichter": ["Küche"]}, ctx)
    assert out.startswith("FEHLER: Die Person hat das Schalten verneint")
    assert last_user_text([{"role": "user", "content": "[nicht] Meine Frage: Licht Küche aus"}]) == "Licht Küche aus"
