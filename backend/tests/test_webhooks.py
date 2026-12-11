"""Webhook-Eingang (/hook) und Verwaltung (/webhooks)."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.database.db import get_connection
from app.modules.webhooks.router import router as wh_router
from app.modules.webhooks import service


@pytest.fixture
def client(temp_db, monkeypatch):
    import app.services.push_service as push
    monkeypatch.setattr(push, "send_notification", lambda **kw: None)
    service._rate.clear()
    app = FastAPI()
    app.include_router(wh_router)
    return TestClient(app)


def _notifs():
    with get_connection() as conn:
        return [dict(r) for r in conn.execute("SELECT message, entity_id, silent FROM notifications").fetchall()]


def test_create_returns_token_once_and_stores_only_hash(client):
    r = client.post("/webhooks", json={"name": "NAS"}).json()
    token = r["token"]
    assert token.startswith("erk_") and len(token) > 30
    listed = client.get("/webhooks").json()["hooks"]
    assert listed[0]["name"] == "NAS" and "token" not in listed[0] and "token_sha256" not in listed[0]
    with get_connection() as conn:
        raw = conn.execute("SELECT value FROM system_state WHERE key='webhooks'").fetchone()[0]
    assert token not in raw


def test_json_and_plain_text_delivery(client):
    token = client.post("/webhooks", json={"name": "HA"}).json()["token"]
    r = client.post("/hook", headers={"X-Erika-Token": token}, json={"message": "Backup  fertig", "title": "NAS"})
    assert r.status_code == 200 and r.json()["ok"]
    r = client.post("/hook", headers={"Authorization": f"Bearer {token}"}, content="Paket ist da")
    assert r.status_code == 200
    msgs = [n["message"] for n in _notifs()]
    assert msgs == ["Backup fertig", "Paket ist da"]
    assert client.get("/webhooks").json()["hooks"][0]["use_count"] == 2


def test_rejects_bad_token_disabled_and_empty(client):
    h = client.post("/webhooks", json={"name": "X"}).json()
    assert client.post("/hook", json={"message": "a"}).status_code == 401
    assert client.post("/hook", headers={"X-Erika-Token": "erk_falsch"}, json={"message": "a"}).status_code == 401
    tok = {"X-Erika-Token": h["token"]}
    assert client.post("/hook", headers=tok, json={"title": "nur titel"}).status_code == 400
    assert client.post("/hook", headers=tok, content="{kaputt").status_code == 400
    client.patch(f"/webhooks/{h['hook']['id']}", json={"enabled": False})
    assert client.post("/hook", headers=tok, json={"message": "a"}).status_code == 403
    assert _notifs() == []


def test_quiet_action_is_silent(client, monkeypatch):
    from app.services.notification_service import NotificationService
    monkeypatch.setattr(NotificationService, "_is_within_announce_window", staticmethod(lambda: True))
    loud = client.post("/webhooks", json={"name": "Laut"}).json()["token"]
    quiet = client.post("/webhooks", json={"name": "Leise", "action": "quiet"}).json()["token"]
    client.post("/hook", headers={"X-Erika-Token": loud}, json={"message": "laut"})
    client.post("/hook", headers={"X-Erika-Token": quiet}, json={"message": "leise"})
    assert [(n["message"], n["silent"]) for n in _notifs()] == [("laut", 0), ("leise", 1)]


def test_rate_limit(client):
    token = client.post("/webhooks", json={"name": "Spam"}).json()["token"]
    codes = [client.post("/hook", headers={"X-Erika-Token": token}, content=f"m{i}").status_code
             for i in range(service.RATE_PER_MINUTE + 2)]
    assert codes.count(200) == service.RATE_PER_MINUTE and codes[-1] == 429


def test_message_is_truncated_and_delete_works(client):
    h = client.post("/webhooks", json={"name": "Lang"}).json()
    client.post("/hook", headers={"X-Erika-Token": h["token"]}, content="x" * 2000)
    assert len(_notifs()[0]["message"]) == service.MAX_MESSAGE
    assert client.delete(f"/webhooks/{h['hook']['id']}").json()["ok"]
    assert client.post("/hook", headers={"X-Erika-Token": h["token"]}, content="a").status_code == 401
    assert client.delete("/webhooks/nix").status_code == 404


def test_create_requires_name(client):
    assert client.post("/webhooks", json={"name": "  "}).status_code == 400
