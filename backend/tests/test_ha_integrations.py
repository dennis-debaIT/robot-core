"""Home Assistant → Integrationen: Liste aus den HA-Konfigurationseinträgen."""
from app.api.routers import system


class _HA:
    def __init__(self, entries):
        self._entries = entries

    def get_config_entries(self):
        return self._entries


def _patch(monkeypatch, entries):
    import app.services.homeassistant_service as hs
    monkeypatch.setattr(hs, "HomeAssistantService", lambda: _HA(entries))


def test_lists_user_integrations_errors_first(monkeypatch):
    _patch(monkeypatch, [
        {"domain": "sun", "title": "Sun", "state": "loaded", "source": "import"},
        {"domain": "hassio", "title": "Supervisor", "state": "loaded", "source": "system"},
        {"domain": "group", "title": "Flur", "state": "loaded", "source": "user"},
        {"domain": "dreame_vacuum", "title": "Krümel Knecht", "state": "loaded", "source": "user"},
        {"domain": "fusion_solar", "title": "Fusion Solar", "state": "setup_retry", "source": "user", "reason": "timeout"},
        {"domain": "huawei_solar", "title": "", "state": "not_loaded", "source": "user", "disabled_by": "user"},
    ])
    d = system.get_ha_integrations()
    assert d["ok"] and d["hidden"] == 3
    assert [i["domain"] for i in d["items"]] == ["fusion_solar", "dreame_vacuum", "huawei_solar"]
    assert d["items"][1]["name"] == "Dreame-Saugroboter" and d["items"][1]["title"] == "Krümel Knecht"
    assert d["items"][0]["level"] == "warning" and d["items"][0]["reason"] == "timeout"
    assert d["items"][1]["label"] == "läuft"
    assert d["items"][2]["label"] == "deaktiviert" and d["items"][2]["title"] == ""


def test_ha_unreachable(monkeypatch):
    _patch(monkeypatch, None)
    d = system.get_ha_integrations()
    assert not d["ok"] and d["items"] == []
