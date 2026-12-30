"""Ohne Admin-PIN endet die Einrichtung nicht, und entfernen lässt sie sich nicht mehr. Der Support kann eine vergessene ersetzen."""
from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(temp_db, monkeypatch, tmp_path):
    from app.api import admin_auth
    from app.api.routers import admin_pin
    from app.modules.remote import agent
    admin_auth.revoke_all()
    monkeypatch.setattr(admin_pin, "_audit", lambda *a, **k: None)
    monkeypatch.setattr(admin_pin, "_fail_count", 0)
    monkeypatch.setattr(admin_pin, "_locked_until", 0.0)
    monkeypatch.setattr(agent, "_SECRET_FILE", tmp_path / "remote_secret")
    monkeypatch.setattr(agent, "_enabled", lambda: True)
    import app.main as main_module

    def make(host="192.168.1.60"):
        async def asgi(scope, receive, send):
            await main_module.app({**scope, "client": (host, 50000)} if scope["type"] == "http" else scope, receive, send)
        return TestClient(asgi)
    yield make
    admin_auth.revoke_all()


def test_setup_needs_a_pin(client):
    c = client()
    assert c.get("/setup/status").json()["pin_set"] is False
    r = c.post("/setup/complete")
    assert r.status_code == 400 and "Admin-PIN" in r.json()["detail"]
    assert c.get("/setup/status").json()["completed"] is False
    assert c.post("/admin/pin/set", json={"pin": "12"}).status_code == 400
    assert c.post("/admin/pin/set", json={"pin": "4826"}).json()["ok"] is True
    assert c.post("/setup/complete").json() == {"ok": True}
    assert c.get("/setup/status").json()["completed"] is True


def test_cannot_be_removed(client):
    c = client()
    c.post("/admin/pin/set", json={"pin": "4826"})
    assert c.request("DELETE", "/admin/pin", json={"pin": "1111"}).status_code == 403
    assert c.request("DELETE", "/admin/pin", json={"pin": "4826"}).status_code == 409
    assert c.get("/admin/pin/status").json()["set"] is True


def test_support_replaces_a_forgotten_pin(client):
    from app.modules.remote import agent
    client().post("/admin/pin/set", json={"pin": "4826"})
    kiosk = client("127.0.0.1")
    assert kiosk.post("/admin/pin/set", json={"pin": "7391"}).status_code == 403                      # der Bildschirm im Flur darf das nicht
    proof = {"X-Erika-Remote": hashlib.sha256(agent._secret().encode()).hexdigest()}
    assert client().post("/admin/pin/set", json={"pin": "7391"}, headers=proof).status_code == 403    # nicht durch den Tunnel
    assert kiosk.post("/admin/pin/set", json={"pin": "7391"}, headers=proof).json()["ok"] is True
    assert client().post("/admin/pin/verify", json={"pin": "7391"}).json()["ok"] is True
