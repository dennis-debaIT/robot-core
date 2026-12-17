"""Integrationen über Erika einrichten: HA-Abläufe → einfache Formulare."""
from types import SimpleNamespace

import pytest

from app.services import ha_flow_service as hf

TR = {
    "component.dreame_vacuum.title": "Dreame Vacuum",
    "component.dreame_vacuum.config.step.user.title": "Konfiguration",
    "component.dreame_vacuum.config.step.user.data.configuration_type": "Konfigurationstyp",
    "component.dreame_vacuum.selector.configuration_type.options.dreame": "Dreamehome-Konto",
    "component.dreame_vacuum.config.step.login.data.username": "[%key:common::config_flow::data::username%]",
    "component.dreame_vacuum.config.error.login_error": "Anmeldung fehlgeschlagen",
    "component.dreame_vacuum.config.abort.already_configured": "Gerät ist bereits konfiguriert",
    "component.dreame_vacuum.options.step.init.data.notify": "Benachrichtigung",
}


@pytest.fixture(autouse=True)
def _no_ws(monkeypatch):
    monkeypatch.setattr(hf, "translations", lambda domain, language="de": TR)


def test_select_with_translated_options():
    step = {"type": "form", "flow_id": "01MA29DV7D", "step_id": "user", "data_schema": [
        {"selector": {"select": {"options": ["dreame", "mi"], "translation_key": "configuration_type"}},
         "name": "configuration_type", "required": True, "default": "dreame"}]}
    s = hf.normalize_step(step, "config", "dreame_vacuum")
    assert s["integration"] == "Dreame Vacuum" and s["title"] == "Konfiguration"
    f = s["fields"][0]
    assert f["kind"] == "select" and f["label"] == "Konfigurationstyp" and f["default"] == "dreame"
    assert f["options"] == [{"value": "dreame", "label": "Dreamehome-Konto"}, {"value": "mi", "label": "mi"}]


def test_login_fields_password_and_common_labels_and_errors():
    step = {"type": "form", "flow_id": "01MA29DV7D", "step_id": "login", "errors": {"base": "login_error"},
            "data_schema": [{"type": "string", "name": "username", "required": True},
                            {"type": "string", "name": "password", "required": True},
                            {"type": "integer", "name": "port", "required": False, "valueMin": 1}]}
    s = hf.normalize_step(step, "config", "dreame_vacuum")
    kinds = {f["name"]: f["kind"] for f in s["fields"]}
    assert kinds == {"username": "text", "password": "password", "port": "number"}
    assert s["fields"][0]["label"] == "Benutzername"
    assert s["errors"] == {"base": "Anmeldung fehlgeschlagen"}


def test_abort_menu_and_options_kind():
    a = hf.normalize_step({"type": "abort", "reason": "already_configured"}, "config", "dreame_vacuum")
    assert a["message"] == "Gerät ist bereits konfiguriert"
    m = hf.normalize_step({"type": "menu", "flow_id": "abcdef12", "step_id": "user",
                           "menu_options": ["cloud", "local"]}, "config", "dreame_vacuum")
    assert [o["value"] for o in m["menu"]] == ["cloud", "local"]
    o = hf.normalize_step({"type": "form", "flow_id": "abcdef12", "step_id": "init", "data_schema": [
        {"selector": {"select": {"options": ["a"], "multiple": True}}, "name": "notify", "required": True}]},
        "options", "dreame_vacuum")
    assert o["fields"][0]["label"] == "Benachrichtigung"
    assert o["fields"][0]["multiple"] is True


def test_start_rejects_bad_input_and_unsupported(monkeypatch):
    with pytest.raises(hf.FlowError):
        hf.start("config", domain="../etc")
    monkeypatch.setattr(hf, "_request", lambda *a, **k: [{"entry_id": "01KRATSH8S", "domain": "dreame_vacuum",
                                                          "supports_options": True, "supports_reconfigure": False}])
    with pytest.raises(hf.FlowError, match="nicht nachträglich"):
        hf.start("reconfigure", entry_id="01KRATSH8S")


def test_options_flow_uses_entry_id(monkeypatch):
    calls = []

    def fake(method, path, body=None, timeout=30):
        calls.append((method, path, body))
        if path.endswith("/entry"):
            return [{"entry_id": "01KRATSH8S", "domain": "dreame_vacuum", "supports_options": True}]
        return {"type": "form", "flow_id": "6ccf73d051", "step_id": "init", "data_schema": []}

    monkeypatch.setattr(hf, "_request", fake)
    s = hf.start("options", entry_id="01KRATSH8S")
    assert s["domain"] == "dreame_vacuum" and s["flow_id"] == "6ccf73d051"
    assert calls[-1] == ("POST", "/api/config/config_entries/options/flow", {"handler": "01KRATSH8S"})


def test_remove_requires_confirmation(monkeypatch):
    from app.api.routers import system
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        system.ha_integration_remove("01KRATSH8S", {})
    removed = []
    monkeypatch.setattr(hf, "remove_entry", lambda eid: removed.append(eid) or {"domain": "dreame_vacuum", "title": "Carsten"})
    logs = []
    monkeypatch.setattr(system, "get_core", lambda: SimpleNamespace(audit=SimpleNamespace(log=lambda **k: logs.append(k))))
    res = system.ha_integration_remove("01KRATSH8S", {"confirm": True})
    assert removed == ["01KRATSH8S"] and res["title"] == "Carsten"
    assert logs and "Carsten" in logs[0]["summary"]


def test_flow_audit_never_contains_user_input(monkeypatch):
    from app.api.routers import system
    logs = []
    monkeypatch.setattr(system, "get_core", lambda: SimpleNamespace(audit=SimpleNamespace(log=lambda **k: logs.append(k))))
    monkeypatch.setattr(hf, "submit", lambda kind, flow_id, domain, data: {
        "type": "create_entry", "kind": kind, "domain": domain, "integration": "Dreame Vacuum", "message": "ok"})
    system.ha_flow_step({"kind": "config", "flow_id": "01MA29DV7D", "domain": "dreame_vacuum",
                         "data": {"username": "a@b.c", "password": "geheim123"}})
    assert logs and "geheim123" not in repr(logs) and "a@b.c" not in repr(logs)
