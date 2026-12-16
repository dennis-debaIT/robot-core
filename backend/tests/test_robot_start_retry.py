"""Start über die Dreame-Cloud: hängt sie, erst nachsehen, dann einmal neu versuchen."""
from app.services.robot_service import RobotService


class HA:
    def __init__(self, results, states):
        self.results = list(results)      # Rückgaben von call_service für vacuum_clean_segment
        self.states = list(states)        # Zustände bei jeder Nachfrage
        self.calls = 0

    def call_service(self, domain, service, data):
        self.calls += 1
        return self.results.pop(0) if self.results else False

    def get_state(self, entity_id):
        state = self.states.pop(0) if self.states else "docked"
        return {"state": state, "attributes": {"status": "room_cleaning" if state == "cleaning" else "charging"}}


def _svc(ha):
    svc = RobotService.__new__(RobotService)
    svc.ha = ha
    return svc


def test_start_ok_first_try():
    ha = HA([True], [])
    assert _svc(ha)._start_segments("vacuum.krumel_knecht", {}, sleep=lambda s: None)
    assert ha.calls == 1


def test_timeout_but_robot_started_anyway():
    ha = HA([False], ["cleaning"])
    assert _svc(ha)._start_segments("vacuum.krumel_knecht", {}, sleep=lambda s: None)
    assert ha.calls == 1          # nicht doppelt starten


def test_retry_once_when_not_started():
    ha = HA([False, True], ["docked"])
    assert _svc(ha)._start_segments("vacuum.krumel_knecht", {}, sleep=lambda s: None)
    assert ha.calls == 2


def test_gives_up_after_two_tries(temp_db):
    ha = HA([False, False], ["docked", "docked"])
    assert not _svc(ha)._start_segments("vacuum.krumel_knecht", {}, sleep=lambda s: None)
    assert ha.calls == 2
