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


# ── Woran lag es? (17.12.: Integrationsfehler, nicht die Cloud) ──────────────

class DetailHA(HA):
    def __init__(self, results, states, log_error=""):
        super().__init__([r[0] for r in results], states)
        self.detail_results = list(results)
        self.log_error = log_error

    def call_service_detail(self, domain, service, data):
        self.calls += 1
        return self.detail_results.pop(0) if self.detail_results else (False, "unknown", "")

    def recent_log_error(self, keyword, max_age_s=300):
        assert keyword == "dreame"
        return self.log_error


def test_integration_error_from_ha_log_is_reported(temp_db):
    err = "TypeError: DreameVacuumDevice.clean_segment() got an unexpected keyword argument 'water_stain_cleaning'"
    ha = DetailHA([(False, "http", "HTTP 500"), (False, "http", "HTTP 500")], ["docked", "docked"], log_error=err)
    ok, why = _svc(ha)._start_segments_detail("vacuum.krumel_knecht", {}, sleep=lambda s: None)
    assert not ok
    assert why["kind"] == "integration"
    assert "water_stain_cleaning" in why["text"]
    assert "Cloud" not in why["text"]


def test_timeout_still_blames_cloud(temp_db):
    ha = DetailHA([(False, "timeout", "The read operation timed out")] * 2, ["docked", "docked"])
    ok, why = _svc(ha)._start_segments_detail("vacuum.krumel_knecht", {}, sleep=lambda s: None)
    assert not ok and why["kind"] == "timeout"
    assert "Dreame-Cloud" in why["text"]


def test_ha_rejection_without_log_shows_ha_message(temp_db):
    ha = DetailHA([(False, "http", "HTTP 400: Segment 9 unbekannt")] * 2, ["docked", "docked"])
    ok, why = _svc(ha)._start_segments_detail("vacuum.krumel_knecht", {}, sleep=lambda s: None)
    assert not ok and why["kind"] == "ha_error"
    assert "Segment 9 unbekannt" in why["text"]


def test_spoken_message_matches_reason():
    from app.integrations.robot_core import _robot_start_failure_speech
    assert "Integration" in _robot_start_failure_speech("Krümel", "integration")
    assert "Cloud" not in _robot_start_failure_speech("Krümel", "integration")
    assert "Cloud" in _robot_start_failure_speech("Krümel", "timeout")


def test_recent_log_error_extracts_exception_line():
    from datetime import datetime
    from app.search.providers import homeassistant as hamod
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.123")
    log = (
        f"{ts} ERROR (MainThread) [homeassistant.helpers.script] Fehler bei light\n"
        f"{ts} ERROR (MainThread) [custom_components.dreame_vacuum] Error executing service\n"
        "Traceback (most recent call last):\n"
        '  File "x.py", line 1, in clean\n'
        "    raise TypeError(...)\n"
        "TypeError: DreameVacuumDevice.clean_segment() got an unexpected keyword argument 'water_stain_cleaning'\n"
    ).encode()

    prov = hamod.HomeAssistantProvider.__new__(hamod.HomeAssistantProvider)
    prov._token = "t"
    prov._base_url = "http://ha"
    orig = hamod.http_pool.request
    hamod.http_pool.request = lambda *a, **k: (200, {}, log)
    try:
        assert prov.recent_log_error("dreame").startswith("TypeError: DreameVacuumDevice.clean_segment()")
        assert prov.recent_log_error("roborock") == ""
    finally:
        hamod.http_pool.request = orig


def test_recent_log_error_ignores_old_entries():
    from app.search.providers import homeassistant as hamod
    log = b"2020-01-01 10:00:00.000 ERROR (MainThread) [custom_components.dreame_vacuum] alt\n"
    prov = hamod.HomeAssistantProvider.__new__(hamod.HomeAssistantProvider)
    prov._token = "t"
    prov._base_url = "http://ha"
    orig = hamod.http_pool.request
    hamod.http_pool.request = lambda *a, **k: (200, {}, log)
    try:
        assert prov.recent_log_error("dreame") == ""
    finally:
        hamod.http_pool.request = orig


def test_recent_log_error_reads_supervisor_log_with_colors():
    from datetime import datetime
    from app.search.providers import homeassistant as hamod
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.123+01:00")
    log = (f"\x1b[31m{ts} ERROR (MainThread) [custom_components.dreame_vacuum] Fehler beim Start\x1b[0m\n"
           "TypeError: clean_segment() got an unexpected keyword argument 'x'\n").encode()
    seen = []

    def fake(method, url, *a, **k):
        seen.append(url)
        return 200, {}, log

    prov = hamod.HomeAssistantProvider.__new__(hamod.HomeAssistantProvider)
    prov._token = "t"
    prov._base_url = "http://ha"
    orig = hamod.http_pool.request
    hamod.http_pool.request = fake
    try:
        assert prov.recent_log_error("dreame") == "TypeError: clean_segment() got an unexpected keyword argument 'x'"
        assert seen[0].endswith("/api/hassio/core/logs")
    finally:
        hamod.http_pool.request = orig
