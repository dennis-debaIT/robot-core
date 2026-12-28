"""Admin-Authentifizierung der API: Token aus /admin/pin/verify, Loopback- und
Ohne-PIN-Regel, maskierte Geheimnisse, offene Display-Routen."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

LAN = "192.168.1.50"
HA_TOKEN = "ha-secret-token-abcdefghijklmnopqrstuvwxyz-1234"
MQTT_PASS = "mqttpw42"


def _client_from(app, host: str) -> TestClient:
    """TestClient, dessen Anfragen von `host` zu kommen scheinen (unabhängig
    davon, ob die installierte Starlette-Version client=(…) kennt)."""
    async def asgi(scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            scope = {**scope, "client": (host, 50000)}
        await app(scope, receive, send)
    return TestClient(asgi)


@pytest.fixture()
def app_env(temp_db, monkeypatch):
    from app.api import admin_auth
    from app.api.routers import admin_pin
    admin_auth.revoke_all()
    monkeypatch.setattr(admin_pin, "_audit", lambda *a, **k: None)
    monkeypatch.setattr(admin_pin, "_fail_count", 0)
    monkeypatch.setattr(admin_pin, "_locked_until", 0.0)
    import app.main as main_module
    yield main_module.app
    admin_auth.revoke_all()


def _set_pin(pin: str = "1234") -> None:
    from app.api.routers import admin_pin
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, "admin_pin_hash", admin_pin._hash(pin))


def _seed_secrets() -> None:
    from app.services.integration_config_service import IntegrationConfigService
    IntegrationConfigService().update_config({
        "system": {"home_assistant": {"host": "ha.local", "port": 8123, "token": HA_TOKEN}},
        "printer": {"mqtt_user": "bambu", "mqtt_pass": MQTT_PASS},
    })


def _stored_config() -> dict:
    from app.services.integration_config_service import IntegrationConfigService
    return IntegrationConfigService().get_config()


def _login(client: TestClient, pin: str = "1234") -> str:
    r = client.post("/admin/pin/verify", json={"pin": pin})
    assert r.status_code == 200 and r.json()["ok"] is True
    return r.json()["token"]


# ── Schutz greift ─────────────────────────────────────────────────────────────

def test_protected_routes_401_from_lan_without_token(app_env):
    _set_pin()
    c = _client_from(app_env, LAN)
    assert c.patch("/local-admin/integrations/config", json={"attention": {"wake_word": "x"}}).status_code == 401
    assert c.get("/local-admin/integrations/catalog").status_code == 401
    assert c.get("/system/backup/download").status_code == 401
    assert c.post("/system/reboot").status_code == 401
    assert c.post("/system/update/install").status_code == 401
    assert c.get("/llm/config").status_code == 401
    assert c.delete("/license").status_code == 401
    assert c.post("/features/edition", json={"edition": "family"}).status_code == 401
    assert c.post("/admin/backup/restore").status_code == 401
    assert c.get("/admin/members").status_code == 401
    assert c.get("/sync/config").status_code == 401
    assert c.post("/webhooks", json={"name": "x"}).status_code == 401
    assert c.get("/audit-log").status_code == 401
    # falsches Token hilft nicht
    assert c.get("/llm/config", headers={"X-Admin-Token": "falsch"}).status_code == 401


def test_token_from_verify_grants_access(app_env):
    _set_pin()
    c = _client_from(app_env, LAN)
    assert c.post("/admin/pin/verify", json={"pin": "9999"}).json() == {"ok": False}
    token = _login(c)
    h = {"X-Admin-Token": token}
    r = c.patch("/local-admin/integrations/config", json={"attention": {"wake_word": "hallo"}}, headers=h)
    assert r.status_code == 200
    assert _stored_config()["attention"]["wake_word"] == "hallo"
    assert c.get("/local-admin/integrations/config", headers=h).json().get("restricted") is None
    st = c.get("/admin/pin/status", headers=h).json()
    assert st == {"set": True, "session": True, "remote": False}


def test_query_token_only_for_download(app_env):
    _set_pin()
    c = _client_from(app_env, LAN)
    token = _login(c)
    # Download-Route akzeptiert ?admin_token= (Antwort selbst ist hier egal —
    # ohne laufenden Core evtl. 500, aber nicht 401)
    assert c.get(f"/system/backup/download?admin_token={token}").status_code != 401
    # normale Routen nur per Header
    assert c.get(f"/llm/config?admin_token={token}").status_code == 401


def test_logout_and_pin_change_revoke_tokens(app_env):
    _set_pin()
    c = _client_from(app_env, LAN)
    t1 = _login(c)
    assert c.post("/admin/pin/logout", headers={"X-Admin-Token": t1}).status_code == 200
    assert c.get("/admin/pin/status", headers={"X-Admin-Token": t1}).json()["session"] is False

    t2 = _login(c)
    r = c.post("/admin/pin/set", json={"pin": "5678", "current_pin": "1234"})
    assert r.status_code == 200
    t3 = r.json()["token"]
    assert c.get("/admin/pin/status", headers={"X-Admin-Token": t2}).json()["session"] is False
    assert c.get("/admin/pin/status", headers={"X-Admin-Token": t3}).json()["session"] is True


def test_token_expires_after_idle(app_env, monkeypatch):
    from app.api import admin_auth
    now = [1_000_000.0]
    monkeypatch.setattr(admin_auth.time, "time", lambda: now[0])
    tok = admin_auth.issue_token()
    now[0] += admin_auth.TOKEN_TTL_S - 10
    assert admin_auth.validate_token(tok)           # Nutzung verlängert …
    now[0] += admin_auth.TOKEN_TTL_S - 10
    assert admin_auth.validate_token(tok)           # … gleitend
    now[0] += admin_auth.TOKEN_TTL_S + 1
    assert not admin_auth.validate_token(tok)


def test_pin_set_and_delete_share_bruteforce_lock(app_env):
    from app.api.routers import admin_pin
    _set_pin()
    c = _client_from(app_env, LAN)
    for _ in range(admin_pin._FAIL_FREE):
        assert c.request("DELETE", "/admin/pin", json={"pin": "0000"}).status_code == 403
    # gesperrt — auch über /set lässt sich nicht weiter probieren
    assert c.post("/admin/pin/set", json={"pin": "5678", "current_pin": "1234"}).status_code == 429


# ── Ausnahmen: Loopback, keine PIN, Einrichtung ──────────────────────────────

@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "::ffff:127.0.0.1"])
def test_loopback_allowed_without_token(app_env, host):
    _set_pin()
    c = _client_from(app_env, host)
    assert c.patch("/local-admin/integrations/config", json={"attention": {"wake_word": "lo"}}).status_code == 200
    assert c.get("/local-admin/integrations/config").json().get("restricted") is None
    # Oberfläche fragt am Kiosk trotzdem nach der PIN
    assert c.get("/admin/pin/status").json() == {"set": True, "session": False, "remote": False}


def test_no_pin_configured_allows_lan(app_env):
    c = _client_from(app_env, LAN)
    assert c.patch("/local-admin/integrations/config", json={"attention": {"wake_word": "frei"}}).status_code == 200
    assert c.get("/local-admin/integrations/catalog").status_code != 401


def test_setup_routes_open_until_setup_completed(app_env):
    from app.database.db import get_connection, write_state
    _set_pin()
    c = _client_from(app_env, LAN)
    assert c.post("/setup/components", json={"components": []}).status_code != 401
    with get_connection() as conn:
        write_state(conn, "setup_state", {"completed": True})
    assert c.post("/setup/components", json={"components": []}).status_code == 401
    assert c.post("/setup/reset").status_code == 401


# ── Geheimnisse maskieren ─────────────────────────────────────────────────────

def test_get_config_masks_secrets_even_without_pin(app_env):
    _seed_secrets()
    c = _client_from(app_env, LAN)
    cfg = c.get("/local-admin/integrations/config").json()["config"]
    ha_token = cfg["system"]["home_assistant"]["token"]
    assert ha_token != HA_TOKEN and ha_token.startswith("••••") and ha_token.endswith(HA_TOKEN[-4:])
    assert cfg["printer"]["mqtt_pass"] != MQTT_PASS and MQTT_PASS[-4:] not in cfg["printer"]["mqtt_pass"]
    assert cfg["printer"]["mqtt_user"] == "bambu"   # kein Geheimnis
    cat = c.get("/local-admin/integrations/catalog").json()["config"]
    assert HA_TOKEN not in str(cat) and MQTT_PASS not in str(cat)


def test_patch_with_masked_value_keeps_stored_secret(app_env):
    _seed_secrets()
    c = _client_from(app_env, LAN)
    cfg = c.get("/local-admin/integrations/config").json()["config"]
    ha = cfg["system"]["home_assistant"]
    ha["port"] = 8124
    r = c.patch("/local-admin/integrations/config", json={
        "system": {"home_assistant": ha},
        "printer": {"mqtt_pass": cfg["printer"]["mqtt_pass"]},
    })
    assert r.status_code == 200
    assert HA_TOKEN not in r.text and MQTT_PASS not in r.text
    stored = _stored_config()
    assert stored["system"]["home_assistant"]["token"] == HA_TOKEN
    assert stored["system"]["home_assistant"]["port"] == 8124
    assert stored["printer"]["mqtt_pass"] == MQTT_PASS
    # ein echter neuer Wert wird übernommen, leer löscht
    c.patch("/local-admin/integrations/config", json={"printer": {"mqtt_pass": "neu-pw"}})
    assert _stored_config()["printer"]["mqtt_pass"] == "neu-pw"
    c.patch("/local-admin/integrations/config", json={"printer": {"mqtt_pass": ""}})
    assert _stored_config()["printer"]["mqtt_pass"] == ""


def test_liga_and_tournament_masked_api_key_kept(app_env):
    from app.services.integration_config_service import IntegrationConfigService
    key = "liga-key-0123456789abcdef0123456789"
    IntegrationConfigService().update_config({"liga": {"api_key": key}, "tournament": {"api_key": ""}})
    c = _client_from(app_env, LAN)
    masked = c.get("/local-admin/integrations/config").json()["config"]["liga"]["api_key"]
    assert masked != key
    r1 = c.patch("/liga/config", json={"enabled": True, "api_key": masked})
    r2 = c.patch("/tournament/config", json={"enabled": True, "api_key": masked})
    assert r1.status_code == 200 and r2.status_code == 200
    assert key not in r1.text and key not in r2.text
    stored = _stored_config()
    assert stored["liga"]["api_key"] == key
    # Turnier hatte keinen eigenen Key — der geteilte Liga-Key wird übernommen
    assert stored["tournament"]["api_key"] == key


def test_mask_helpers():
    from app.api import admin_auth as a
    data = {"token": "x" * 20, "api_key": "short", "modes": [{"key": "eco"}],
            "max_tokens": 5, "token_required": True, "nested": {"mqtt_pass": "pw"}}
    m = a.mask_secrets(data)
    assert m["token"].startswith(a.MASK_PREFIX) and m["token"].endswith("xxxx")
    assert m["api_key"] == a.MASK_PREFIX + "••••"
    assert m["modes"] == [{"key": "eco"}] and m["max_tokens"] == 5 and m["token_required"] is True
    assert a.is_masked(m["nested"]["mqtt_pass"])
    assert a.restore_masked(m, data) == data
    assert a.mask_value("") == ""


# ── Display & App bleiben offen ───────────────────────────────────────────────

def test_display_and_app_routes_stay_open(app_env):
    _set_pin()
    _seed_secrets()
    c = _client_from(app_env, LAN)
    # Display liest Wake-Word/Gesichtserkennung aus der Konfig — gefilterte Sicht
    r = c.get("/local-admin/integrations/config")
    assert r.status_code == 200
    body = r.json()
    assert body["restricted"] is True and r.headers.get("X-Admin-Restricted") == "1"
    assert "attention" in body["config"] and "system" not in body["config"]
    assert HA_TOKEN not in r.text and MQTT_PASS not in r.text
    r = c.get("/display/attention-config")
    assert r.status_code == 200
    assert set(r.json()["config"]) == {"attention", "meta"}
    assert "wake_word_enabled" in r.json()["config"]["attention"]
    assert HA_TOKEN not in r.text
    for path in ("/health", "/features", "/admin/pin/status", "/notifications",
                 "/notifications/count", "/license/status", "/setup/status",
                 "/local-admin", "/display/layout", "/display/theme/effective"):
        assert c.get(path).status_code == 200, path
    assert c.post("/notifications/read-all").status_code == 200


def test_rejected_sync_login_does_not_ask_for_the_pin_again(app_env, monkeypatch):
    """„Mitglieder“ bei abgelaufenem Sync-Konto: Das 401 des Sync-Servers löste nach jeder PIN-Eingabe wieder die PIN-Abfrage aus."""
    import io
    import urllib.error
    from app.api.routers import admin_members as M
    _set_pin()
    client = _client_from(app_env, LAN)
    denied = client.get("/admin/members")
    assert denied.status_code == 401 and denied.headers["X-Admin-Pin"] == "required"
    head = {"X-Admin-Token": _login(client)}
    monkeypatch.setattr(M, "_require_family", lambda: None)

    def refuse(req, **k):
        raise urllib.error.HTTPError(req.full_url, 401, "x", {}, io.BytesIO(b'{"detail":"Unauthorized"}'))
    monkeypatch.setattr(M._ureq, "urlopen", refuse)
    for token in ("alt", ""):
        monkeypatch.setattr(M.svc, "get_credentials", lambda t=token: ("https://sync.example", t))
        r = client.get("/admin/members", headers=head)
        assert r.status_code == 502 and "Zugangsdaten" in r.json()["detail"] and "X-Admin-Pin" not in r.headers


def test_wrong_account_password_is_named_and_never_stored(app_env, monkeypatch, tmp_path):
    from app.api.routers import license as L
    import sys
    SR = sys.modules["app.modules.sync.router"]
    from app.services import sync_service as svc
    _set_pin()
    client = _client_from(app_env, LAN)
    head, body = {"X-Admin-Token": _login(client)}, {"email": "a@example.org", "password": "falsch"}
    file = tmp_path / "license.json"
    file.write_text('{"sync_url": "https://sync.example"}', encoding="utf-8")
    monkeypatch.setattr(L, "_LICENSE_FILE", file)
    monkeypatch.setattr(SR, "_LICENSE_FILE", file)
    monkeypatch.setattr(SR, "_bg_update_edition", lambda: None)

    def answer(code):
        def request(*a, **k):
            raise svc.SyncHTTPError(code, "x") if code else OSError("weg")
        monkeypatch.setattr(svc, "_http_request", request)
    answer(401)
    for path in ("/license/pair-device", "/sync/config"):
        r = client.post(path, json=body, headers=head)
        assert (r.status_code, r.json()["detail"]) == (400, "E-Mail oder Passwort falsch") and "X-Admin-Pin" not in r.headers
    assert "falsch" not in file.read_text(encoding="utf-8")
    answer(0)                                           # Server nicht erreichbar: nichts behaupten, Speichern bleibt möglich
    assert client.post("/license/pair-device", json=body, headers=head).status_code == 502
    assert client.post("/sync/config", json=body, headers=head).status_code == 200
