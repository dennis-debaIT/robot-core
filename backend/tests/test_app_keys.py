import secrets

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services import app_keys as ak


def _app():
    app = FastAPI()
    app.add_middleware(ak.AppKeyMiddleware)

    @app.get("/app/who")
    def who(person_name: str | None = None):
        return {"person": ak.bound_person(person_name)}

    @app.get("/notifications")
    def shared():
        return {"ok": True}

    @app.post("/chat/stream")
    def chat(body: dict):
        return {"person": ak.bound_person(body.get("person_name"))}
    return TestClient(app)


def _token():
    t = secrets.token_urlsafe(32)
    return t, ak.hash_key(t)


def test_log_mode_allows_and_notes_unkeyed(temp_db):
    c = _app()
    assert c.get("/app/who?person_name=Lina").json() == {"person": "Lina"}
    assert "testclient" in ak.unkeyed_clients()
    assert c.get("/notifications").status_code == 200


def test_key_binds_person_and_overrides_param(temp_db):
    c = _app()
    t, h = _token()
    assert ak.register(h, "Tobias", "Pixel 8")["person"] == "Tobias"
    hdr = {"X-Erika-Key": t}
    assert c.get("/app/who?person_name=Lina", headers=hdr).json() == {"person": "Tobias"}
    assert c.post("/chat/stream", json={"person_name": "Lina"}, headers=hdr).json() == {"person": "Tobias"}
    assert c.post("/chat/stream", json={"person_name": "Lina"}).json() == {"person": "Lina"}   # Display
    assert c.get("/app/who", headers={"X-Erika-Key": "falsch"}).status_code == 401
    dev = ak.list_devices()[0]
    assert "hash" not in dev and dev["last_seen"]


def test_enforce_and_revoke(temp_db):
    c = _app()
    t, h = _token()
    dev = ak.register(h, "Tobias")
    ak.set_mode("enforce")
    r = c.get("/app/who")
    assert r.status_code == 401 and "aktualisieren" in r.json()["detail"]
    assert c.get("/notifications").status_code == 200          # Display-Adressen bleiben offen
    assert c.get("/app/who", headers={"X-Erika-Key": t}).status_code == 200
    assert ak.revoke(dev["id"]) is True
    ak._cache["data"] = None
    assert c.get("/app/who", headers={"X-Erika-Key": t}).status_code == 401
    try:
        ak.register(h, "Tobias")
        assert False, "gesperrter Schlüssel darf nicht wieder gelten"
    except ValueError:
        pass


def test_register_validates_and_relay(temp_db, monkeypatch):
    import pytest
    with pytest.raises(ValueError):
        ak.register("abc", "Tobias")
    from app.modules.sync import erika_relay
    from app.services import person_resolve
    monkeypatch.setattr(person_resolve, "person_for_sync_user", lambda uid: "Tobias" if uid == "u1" else None)
    t, h = _token()
    res = erika_relay.execute_command({"type": "lan_key", "user_id": "u1", "payload": {"key_hash": h, "label": "Pixel"}},
                                      {}, set())
    assert res["ok"] and res["person"] == "Tobias"
    assert ak.verify(t)["person"] == "Tobias"
    assert erika_relay.execute_command({"type": "lan_key", "payload": {"key_hash": "x"}}, {}, set())["ok"] is False


def test_register_replaces_same_device(temp_db):
    ak._cache["data"] = None
    a = ak.register("a" * 64, "Tobias", "Xiaomi X")
    b = ak.register("b" * 64, "Tobias", "Xiaomi X")
    c = ak.register("c" * 64, "Lina", "Xiaomi X")
    ids = [d["id"] for d in ak.list_devices()]
    assert a["id"] not in ids and b["id"] in ids and c["id"] in ids
    assert ak.verify("x") is None
