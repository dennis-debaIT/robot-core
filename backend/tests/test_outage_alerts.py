"""Push-Meldung bei längeren Ausfällen (Modul outage_alerts)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.modules.outage_alerts import normalize_config, service
from app.services import last_good

T0 = datetime(2026, 12, 11, 9, 0, tzinfo=timezone.utc)
CFG = {"outage_alerts": normalize_config({})}


@pytest.fixture
def opened(temp_db, monkeypatch):
    state: dict = {}
    monkeypatch.setattr(last_good, "open_outages", lambda: dict(state))
    return state


def _run(minutes, send, cfg=CFG):
    return service.check(cfg, send=send, now=T0 + timedelta(minutes=minutes))


def test_defaults():
    assert CFG["outage_alerts"] == {"enabled": True, "after_minutes": 30, "notify_recovery": True, "devices": True, "device_minutes": 60}
    assert normalize_config({"after_minutes": "1"})["after_minutes"] == 5


def test_alert_once_after_threshold_then_recovery(opened):
    sent = []
    send = lambda t, b: sent.append((t, b)) or 2  # noqa: E731
    opened["weather:x"] = {"since": T0.isoformat(), "module": "Wetter", "target": "api.open-meteo.com"}
    assert _run(29, send) == []
    assert _run(31, send) == ["⚠️ Wetter nicht erreichbar"]
    assert "api.open-meteo.com" in sent[0][1] and "31 Min" in sent[0][1]
    assert _run(45, send) == []            # nur einmal pro Ausfall
    opened.clear()
    assert _run(50, send) == ["✅ Wetter wieder erreichbar"]
    assert "50 Min" in sent[-1][1]
    assert _run(51, send) == []


def test_short_outage_gives_no_push_and_no_recovery(opened):
    sent = []
    send = lambda t, b: sent.append(t) or 1  # noqa: E731
    opened["llm"] = {"since": T0.isoformat(), "module": "Sprachmodell", "target": "api.groq.com"}
    _run(10, send)
    opened.clear()
    _run(12, send)
    assert sent == []


def test_failed_push_is_retried_and_new_outage_alerts_again(opened):
    calls = []
    result = {"n": 0}
    send = lambda t, b: calls.append(t) or result["n"]  # noqa: E731
    opened["fuel"] = {"since": T0.isoformat(), "module": "Kraftstoffpreise", "target": "HA"}
    _run(31, send)                 # Push klappt nicht (0 Geräte erreicht)
    result["n"] = 1
    assert _run(32, send) == ["⚠️ Kraftstoffpreise nicht erreichbar"]
    assert len(calls) == 2
    # neuer Ausfall desselben Dienstes (anderer Beginn) → neue Meldung
    later = T0 + timedelta(hours=2)
    opened["fuel"] = {"since": later.isoformat(), "module": "Kraftstoffpreise", "target": "HA"}
    assert service.check(CFG, send=send, now=later + timedelta(minutes=40)) == ["⚠️ Kraftstoffpreise nicht erreichbar"]


def test_disabled_and_no_recovery_option(opened):
    sent = []
    send = lambda t, b: sent.append(t) or 1  # noqa: E731
    opened["news"] = {"since": T0.isoformat(), "module": "News", "target": "x"}
    assert _run(60, send, {"outage_alerts": {"enabled": False}}) == []
    cfg = {"outage_alerts": normalize_config({"notify_recovery": False})}
    _run(60, send, cfg)
    opened.clear()
    _run(70, send, cfg)
    assert sent == ["⚠️ News nicht erreichbar"]


def test_push_tokens_are_cached_for_outages(temp_db, monkeypatch):
    from app.services import push_service, sync_service
    monkeypatch.setattr(sync_service, "get_credentials", lambda: ("https://sync", "tok"))
    monkeypatch.setattr(sync_service, "_sync_request", lambda m, p: {"tokens": ["a", "b"]})
    assert push_service._get_device_tokens() == ["a", "b"]
    monkeypatch.setattr(sync_service, "_sync_request", lambda m, p: None)  # Sync Server weg
    assert push_service._get_device_tokens() == ["a", "b"]


def test_personal_push_goes_only_to_owner_phones(temp_db, monkeypatch):
    from app.services import push_service, sync_service
    monkeypatch.setattr(sync_service, "get_credentials", lambda: ("https://sync", "tok"))
    monkeypatch.setattr(sync_service, "_sync_request", lambda m, p: {
        "tokens": ["d", "m", "lan"],
        "devices": [{"token": "d", "name": "Tobias Baum"}, {"token": "m", "name": "Marie"},
                    {"token": "lan", "name": None}]})
    assert push_service.tokens_for("Tobias") == ["d"]
    assert push_service.tokens_for("marie") == ["m"]
    assert push_service.tokens_for(None) == ["d", "m", "lan"]
    assert push_service.tokens_for("Oma") == ["d", "m", "lan"]   # kein Handy zugeordnet → alle
    monkeypatch.setattr(sync_service, "_sync_request", lambda m, p: None)  # Cache behält die Namen
    assert push_service.tokens_for("Marie") == ["m"]
    # älterer Sync Server ohne "devices": alle
    monkeypatch.setattr(sync_service, "_sync_request", lambda m, p: {"tokens": ["x", "y"]})
    assert push_service.tokens_for("Marie") == ["x", "y"]


def test_message_can_be_read_again(temp_db, monkeypatch):
    from app.services import chat_feed_service, push_service
    got = []
    monkeypatch.setattr(push_service, "send_notification", lambda **k: got.append(k["data"]) or len(got) % 2)
    assert service._push("Wetter nicht erreichbar", "Seit 10 Uhr") == 1 and got == [{"open": "chat"}]
    service._push("Noch einmal", "kein Handy erreicht")
    assert [i["title"] for i in chat_feed_service.history("Tobias")["items"]] == ["Wetter nicht erreichbar"]
