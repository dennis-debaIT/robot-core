from app.skills import registry as mod
from app.skills.base import Skill, SkillContext

EXPECTED_ORDER = [
    "emergency", "routines", "presence_rules", "robot_after", "calendar_title", "documents", "find_all", "holiday", "photo_ask", "photo_offer", "two_commands", "never_mind", "confirm_command", "repeat", "setup_help", "upgrade", "not_set_up", "robot_followup", "what_costs", "device_power", "freezer", "runtime_question", "why_switched", "straight_answers", "capabilities", "new_year", "privacy", "car_file", "receipts", "recipes", "places", "presence", "reachable", "winter_sleep", "tell_person", "birthday", "about_me", "household_person", "person_knowledge", "character", "wishes", "moderation", "day_briefing", "stories", "week_review", "forecast", "habits", "later_and_regular", "light_schedule", "light_blink", "light_warm", "light_followup", "radio", "voice_volume", "display_look", "fragments", "light_facts", "which_light", "light_command",
    "scene", "everyday", "power_hours", "world_time", "countdown", "power_check", "convert", "power_cost", "plans", "calendar_change", "calendar", "calendar_ask", "dry_hours", "power_advice", "robot_battery", "vehicle_command", "car_details", "car_range", "car_questions", "vehicle", "solar_past", "pv", "conversation_summary", "summary",
    "tasks", "reminders", "tell_me_when", "wake_up", "every", "reminder", "note", "timer", "printer", "robot_now", "robot_faults", "robot_history", "robot_care", "robot_facts", "robot_condition", "robot_wishes", "robot", "stop", "shopping_list", "shopping", "waste_done",
]

try:  # Plus-Skill — fehlt im Community-Build (backend/Dockerfile)
    import app.modules.chores.service  # noqa: F401
    EXPECTED_ORDER.append("chores")
except ImportError:
    pass
EXPECTED_ORDER += ["home_check", "home_status", "door_and_cameras", "house_sensors", "outing", "news", "quick_action", "weather", "joke", "say_it", "cannot"]


def test_get_skills_finds_all_migrated_skills_in_order():
    skills = mod.reload_skills()
    names = [s.name for s in skills]
    assert names == EXPECTED_ORDER


def test_broken_skill_import_is_skipped_not_raised(monkeypatch, temp_db):
    """Ein Skill-Modul, das beim Import crasht, darf den Loader nicht mitreißen —
    andere Skills müssen trotzdem geladen werden (graceful degradation)."""

    def fake_iter_modules(_path):
        return [
            (None, "010_runtime_question", False),
            (None, "does_not_exist_at_all", False),
        ]

    monkeypatch.setattr(mod.pkgutil, "iter_modules", fake_iter_modules)
    skills = mod._load_skills()
    assert [s.name for s in skills] == ["runtime_question"]


def test_skill_missing_SKILL_attribute_is_skipped(monkeypatch, temp_db):
    def fake_iter_modules(_path):
        return [(None, "010_runtime_question", False)]

    class _FakeModuleNoSkill:
        pass

    monkeypatch.setattr(mod.pkgutil, "iter_modules", fake_iter_modules)
    monkeypatch.setattr(mod.importlib, "import_module", lambda _name: _FakeModuleNoSkill())
    skills = mod._load_skills()
    assert skills == []


def test_dispatch_stops_at_first_match():
    """Kleine, in-memory Registry: erster can_handle==True gewinnt, danach wird
    nicht mehr weitergemacht."""
    calls = []

    def make_skill(name, matches, reply):
        def can_handle(ctx):
            calls.append(name)
            return matches

        def handle(ctx):
            return reply, None

        return Skill(name=name, reason="core_direct_answer", can_handle=can_handle, handle=handle)

    skills = [
        make_skill("a", False, "A"),
        make_skill("b", True, "B"),
        make_skill("c", True, "C"),
    ]
    ctx = SkillContext(message="hi", captured="hi", person_name=None, core=None)
    winner = None
    for skill in skills:
        if skill.can_handle(ctx):
            reply, _extra = skill.handle(ctx)
            if reply:
                winner = reply
                break
    assert winner == "B"
    assert calls == ["a", "b"]  # "c" wird nie geprüft
