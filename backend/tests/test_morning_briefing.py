"""Morgenbriefing beim ersten Erkennen (5–11 Uhr, 1x pro Person und Tag)."""
from __future__ import annotations

from datetime import datetime

import pytest

import app.services.summary_service as ss
from app.services.integration_config_service import IntegrationConfigService


def _at(monkeypatch, hour: int):
    class _Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            d = datetime(2026, 12, 18, hour, 15, 0)
            return d.replace(tzinfo=tz) if tz else d
    monkeypatch.setattr(ss, "datetime", _Fixed)


@pytest.fixture
def fake_summary(monkeypatch):
    calls = []

    def fake(person_id, person_name, only_types=None):
        calls.append(only_types)
        return f"Guten Morgen {person_name}. Briefing."
    monkeypatch.setattr(ss, "build_summary", fake)
    return calls


def test_briefing_once_per_day_in_morning(temp_db, monkeypatch, fake_summary, free_tier):
    _at(monkeypatch, 7)
    assert ss.maybe_morning_briefing(1, "Tobias") == "Guten Morgen Tobias. Briefing."
    assert fake_summary == [ss._BRIEFING_TYPES]
    assert ss.maybe_morning_briefing(1, "Tobias") is None          # schon gehabt
    assert ss.maybe_morning_briefing(2, "Carsten")                  # andere Person schon


def test_no_briefing_outside_morning(temp_db, monkeypatch, fake_summary):
    for hour in (4, 11, 15):
        _at(monkeypatch, hour)
        assert ss.maybe_morning_briefing(1, "Tobias") is None
    assert fake_summary == []


def test_briefing_can_be_disabled(temp_db, monkeypatch, fake_summary):
    _at(monkeypatch, 8)
    IntegrationConfigService().update_config({"attention": {"morning_briefing_enabled": False}})
    assert ss.maybe_morning_briefing(1, "Tobias") is None
    IntegrationConfigService().update_config({"attention": {"morning_briefing_enabled": True,
                                                            "proactive_enabled": False}})
    assert ss.maybe_morning_briefing(1, "Tobias") is None


def test_waste_module_mentions_today_and_tomorrow(monkeypatch):
    import importlib
    wr = importlib.import_module("app.modules.waste.router")
    monkeypatch.setattr(wr, "get_waste", lambda: {"bins": [
        {"label": "Restmüll", "days": 1}, {"label": "Biotonne", "days": 1}, {"label": "Gelbe Tonne", "days": 10}]})
    text = ss._module_waste({})
    assert text == "Morgen kommt Restmüll und Biotonne, also heute Abend rausstellen."
    monkeypatch.setattr(wr, "get_waste", lambda: {"bins": [{"label": "Gelbe Tonne", "days": 10}]})
    assert ss._module_waste({}) is None


def test_build_summary_only_types_respects_person_settings(temp_db, monkeypatch):
    seen = []
    monkeypatch.setattr(ss, "_build_module", lambda mtype, *a, **k: seen.append(mtype) or None)
    ss.save_config(1, {"modules": [{"type": "calendar", "enabled": False}, {"type": "pv", "enabled": True}]})
    ss.build_summary(1, "Tobias", only_types=ss._BRIEFING_TYPES)
    assert "calendar" not in seen and "pv" not in seen
    assert seen == ["reminders", "weather", "waste", "vehicles"]
