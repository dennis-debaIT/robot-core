import pytest

from app.services import ha_setup_service as hs
from app.services.ha_flow_service import FlowError

DESC = {
    "core": {"integration": {
        "shelly": {"name": "shelly", "integrations": {
            "shelly": {"integration_type": "device", "config_flow": True, "iot_class": "local_push", "name": "Shelly"}}},
        "sonos": {"name": "Sonos", "config_flow": True, "iot_class": "local_push", "integration_type": "hub"},
        "fritzbox": {"name": "FRITZ!SmartHome", "config_flow": True, "iot_class": "local_polling"},
        "yaml_only": {"name": "Nur YAML", "config_flow": False},
        "ikea": {"name": "IKEA", "integration_type": "virtual", "supported_by": "tradfri"},
    }},
    "custom": {"integration": {
        "huawei_solar": {"name": "Huawei Solar", "config_flow": True, "iot_class": "local_polling"}}},
}


def test_flatten_catalog():
    items = {i["domain"] + ("*" if i["alias"] else ""): i for i in hs._flatten_catalog(DESC)}
    assert items["shelly"]["name"] == "Shelly" and items["shelly"]["local"] is True
    assert items["huawei_solar"]["custom"] is True
    assert "yaml_only" not in items
    assert items["tradfri*"]["name"] == "IKEA"


def test_catalog_search(monkeypatch):
    monkeypatch.setattr(hs, "_catalog_all", lambda: hs._flatten_catalog(DESC))
    monkeypatch.setattr(hs, "_request", lambda *a, **k: [{"domain": "sonos"}])
    assert [i["domain"] for i in hs.catalog("fritz")] == ["fritzbox"]
    son = hs.catalog("son")
    assert son[0]["domain"] == "sonos" and son[0]["installed"] is True
    assert hs.catalog("x") == []


def test_discovered_filters_internal(monkeypatch):
    monkeypatch.setattr(hs, "_catalog_all", lambda: hs._flatten_catalog(DESC))
    monkeypatch.setattr(hs, "_ws_result", lambda cmd, *a: [
        {"flow_id": "01AAAAAAAA", "handler": "fritzbox", "context": {"source": "ssdp", "title_placeholders": {"name": "FRITZ!Box 7530"}}},
        {"flow_id": "01BBBBBBBB", "handler": "upnp", "context": {"source": "ssdp"}},
        {"flow_id": "01CCCCCCCC", "handler": "sonos", "context": {"source": "user"}},
    ])
    d = hs.discovered()
    assert len(d) == 1 and d[0]["name"] == "FRITZ!Box 7530" and d[0]["integration"] == "FRITZ!SmartHome"


def test_hacs_needs_confirmation(monkeypatch):
    called = []
    monkeypatch.setattr(hs, "_ws_result", lambda *a, **k: called.append(a) or [])
    with pytest.raises(FlowError):
        hs.hacs_download("123", confirm=False)
    with pytest.raises(FlowError):
        hs.hacs_install(confirm=False)
    with pytest.raises(FlowError):
        hs.hacs_download("../etc", confirm=True)
    assert called == []


def test_hacs_search_ranking(monkeypatch):
    monkeypatch.setattr(hs, "_hacs_repos", lambda: [
        {"id": 1, "name": "Other solar", "full_name": "a/b", "description": "huawei inverter", "stars": 900},
        {"id": 2, "name": "Huawei Solar", "full_name": "wlcrs/huawei_solar", "stars": 500, "domain": "huawei_solar"},
    ])
    r = hs.hacs_search("huawei")
    assert [x["id"] for x in r] == ["2", "1"]


def test_adopt_only_matching_sections(monkeypatch):
    saved = {}

    class Svc:
        def get_config(self):
            return {"lights": {"selected_entities": ["light.a"]}, "robots": {"selected_entities": []}}

        def update_config(self, patch):
            saved.update(patch)

    import app.services.integration_config_service as ics
    monkeypatch.setattr(ics, "IntegrationConfigService", Svc)
    r = hs.adopt([
        {"module": "lights", "entity_id": "light.b"},
        {"module": "lights", "entity_id": "light.a"},          # schon drin
        {"module": "robots", "entity_id": "light.c"},          # falscher Bereich
        {"module": "system", "entity_id": "light.d"},          # nicht erlaubt
        {"module": "robots", "entity_id": "vacuum.x"},
    ])
    assert r["added"] == 2
    assert saved == {"lights": {"selected_entities": ["light.a", "light.b"]}, "robots": {"selected_entities": ["vacuum.x"]}}
