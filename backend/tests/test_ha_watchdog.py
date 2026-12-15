from datetime import datetime, timedelta, timezone

from app.modules.ha_watchdog import service as W

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def iso(minutes_ago: float) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).isoformat()


def robots(dreame_state="docked", dreame_reported=600, other="cleaning", other_changed=20):
    return [
        {"entity_id": "vacuum.r5023a", "state": other, "last_changed": iso(other_changed),
         "last_reported": iso(other_changed), "attributes": {"friendly_name": "Krümel Knecht"}},
        {"entity_id": "vacuum.krumel_knecht", "state": dreame_state, "last_changed": iso(dreame_reported),
         "last_reported": iso(dreame_reported), "attributes": {"friendly_name": "Krümel Knecht  Krümel Knecht"}},
        {"entity_id": "vacuum.carsten_carsten", "state": "docked", "last_changed": iso(900),
         "last_reported": iso(900), "attributes": {"friendly_name": "Carsten  Carsten"}},
    ]


def test_conflicting_robot_integrations_are_detected():
    problems, _ = W.find_problems([], robots(), {}, NOW)
    assert [p["service_data"] for p in problems] == [{"entity_id": "vacuum.krumel_knecht"}]


def test_no_problem_when_both_agree_or_conflict_is_fresh():
    assert W.find_problems([], robots(dreame_state="cleaning", dreame_reported=19), {}, NOW)[0] == []
    # erst 2 Min Widerspruch → abwarten (Integrationen melden zeitversetzt)
    assert W.find_problems([], robots(other_changed=2), {}, NOW)[0] == []
    # Dreame hat nach dem Start noch gemeldet → kein Hänger
    assert W.find_problems([], robots(dreame_reported=10), {}, NOW)[0] == []


def test_failed_entry_only_after_waiting():
    entries = [{"entry_id": "abc", "domain": "dreame_vacuum", "title": "Krümel", "state": "setup_retry"},
               {"entry_id": "off", "domain": "huawei_solar", "title": "", "state": "not_loaded", "disabled_by": "user"}]
    problems, seen = W.find_problems(entries, [], {}, NOW)
    assert problems == [] and "entry:abc" in seen
    problems, _ = W.find_problems(entries, [], {"entry:abc": iso(31)}, NOW)
    assert problems[0]["service_data"] == {"entry_id": "abc"}


class FakeHA:
    def __init__(self, states):
        self.states, self.calls = states, []

    def get_states(self):
        return self.states

    def call_service(self, domain, service, data):
        self.calls.append((domain, service, data))
        return True


class FakeProvider:
    def _get(self, path):
        return []


def test_reload_once_then_warn_once(temp_db, monkeypatch):
    notes = []
    monkeypatch.setattr(W.WatchdogService, "_notify", lambda self, text: notes.append(text))
    ha = FakeHA(robots())
    svc = W.WatchdogService(provider=FakeProvider(), ha=ha)
    assert svc.check(NOW)[0]["result"] == "neu geladen"
    assert ha.calls == [("homeassistant", "reload_config_entry", {"entity_id": "vacuum.krumel_knecht"})]
    # hängt weiter → kein zweites Neuladen innerhalb der Sperrzeit, aber einmal Bescheid
    assert svc.check(NOW + timedelta(minutes=5))[0]["result"] == "hilft nicht, gemeldet"
    assert svc.check(NOW + timedelta(minutes=10)) == []
    assert len(ha.calls) == 1 and len(notes) == 2
    assert W.status()["log"][0]["result"] == "hilft nicht, gemeldet"
    # nach der Sperrzeit wieder ein Versuch
    ha.states = robots(other_changed=7 * 60, dreame_reported=8 * 60)
    assert svc.check(NOW + timedelta(hours=7))[0]["result"] == "neu geladen"


def _silent_states(task="room_cleaning", sensor_minutes=16, camera_minutes=0):
    return [
        {"entity_id": "vacuum.krumel_knecht", "state": "cleaning", "last_changed": iso(40),
         "last_reported": iso(sensor_minutes), "attributes": {"friendly_name": "Krümel Knecht  Krümel Knecht"}},
        {"entity_id": "sensor.krumel_knecht_status", "state": task, "last_changed": iso(sensor_minutes)},
        {"entity_id": "sensor.krumel_knecht_cleaning_time", "state": "0", "last_changed": iso(sensor_minutes)},
        {"entity_id": "sensor.krumel_knecht_task_type", "state": "standard", "last_changed": iso(0)},
        {"entity_id": "camera.krumel_knecht_map", "state": "x", "last_changed": iso(camera_minutes)},
    ]


def test_silent_integration_during_cleaning_is_detected():
    problems, _ = W.find_problems([], _silent_states(), {}, NOW)
    assert [p["service_data"] for p in problems] == [{"entity_id": "vacuum.krumel_knecht"}]
    assert "Krümel Knecht" == problems[0]["label"]


def test_silent_rule_ignores_idle_robot_and_short_silence():
    assert W.find_problems([], _silent_states(task="charging"), {}, NOW)[0] == []
    assert W.find_problems([], _silent_states(sensor_minutes=10), {}, NOW)[0] == []


def test_silent_rule_needs_progress_sensor():
    states = [s for s in _silent_states() if not s["entity_id"].endswith("_cleaning_time")]
    assert W.find_problems([], states, {}, NOW)[0] == []
