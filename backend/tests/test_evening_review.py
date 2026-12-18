from datetime import datetime

import pytest

from app.services import summary_service as ss


@pytest.fixture(autouse=True)
def _db(temp_db):
    yield


def test_evening_review_parts(monkeypatch):
    tz = ss._tz()
    now = datetime(2026, 12, 18, 19, 30, tzinfo=tz)

    class HA:
        def get_state(self, eid):
            return {"state": "12.34", "attributes": {"unit_of_measurement": "kWh"}}

        def get_events_upcoming(self, days=2, selected_calendars=None):
            return [{"summary": "Zahnarzt", "start": {"dateTime": "2026-12-19T09:00:00+01:00"}},
                    {"summary": "Heute", "start": {"dateTime": "2026-12-18T20:00:00+01:00"}}]

    import app.search.providers.homeassistant as hap
    import app.services.integration_config_service as ics
    monkeypatch.setattr(hap, "HomeAssistantProvider", HA)
    monkeypatch.setattr(ics.IntegrationConfigService, "get_config",
                        lambda self: {"pv": {"enabled": True, "sensors": {"daily": "sensor.d"}}, "waste": {"enabled": False}})
    monkeypatch.setattr(ss, "_evening_fuel", lambda *a: None)
    monkeypatch.setattr(ss, "_evening_weather", lambda *a: "Wetter morgen: Regen, 3 bis 6 Grad.")
    from app.audit.service import AuditService
    AuditService().log_info(source="appliances", message="Waschmaschine fertig (Laufzeit 1 Std. 20 Min.): x")
    text = ss.build_evening_review("Dennis", now)
    assert text.startswith("Guten Abend Dennis.")
    assert "12,3 kWh" in text and "Waschmaschine" in text
    assert "Morgen steht an: um 09:00 Uhr Zahnarzt." in text and "Heute" not in text.split("Morgen")[1]
    assert "Regen" in text


def test_evening_review_once_per_day(monkeypatch):
    import app.services.integration_config_service as ics
    monkeypatch.setattr(ics.IntegrationConfigService, "get_config", lambda self: {"attention": {}})
    monkeypatch.setattr(ss, "build_evening_review", lambda name, now: "Guten Abend")

    class FakeDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 18, 19, 0, tzinfo=tz)
    monkeypatch.setattr(ss, "datetime", FakeDT)
    assert ss.maybe_evening_review(1, "Dennis") == "Guten Abend"
    assert ss.maybe_evening_review(1, "Dennis") is None
