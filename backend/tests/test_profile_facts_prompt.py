from types import SimpleNamespace

from app.integrations.robot_core import RobotCore


def test_calendar_setting_is_not_sent_as_person_fact():
    person = {"facts": [
        {"trait_type": "preference", "value": "Kaffee"},
        {"trait_type": "write_calendar_entity", "value": "calendar.x_gmail_com"},
    ]}
    fake = SimpleNamespace(profile=SimpleNamespace(get_person=lambda name: person),
                           _FACT_LABELS=RobotCore._FACT_LABELS)
    lines = RobotCore._profile_facts_for_prompt(fake, "Tobias")
    assert lines == ["Du magst Kaffee."]
