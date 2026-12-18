"""Erika automatisch mit Home Assistant verbinden (für den Installer).

Ablauf:
- Frisches HA (Onboarding offen): Besitzerkonto anlegen, Onboarding abschließen.
- Bereits eingerichtetes HA: mit Benutzername + Passwort anmelden.
In beiden Fällen erzeugt Erika sich danach einen eigenen Langzeit-Token
(„Erika“, 10 Jahre) und trägt URL + Token in ihre Konfiguration ein.

Das Passwort wird nur für diese Anmeldung benutzt und nirgends gespeichert.
Aufruf aus dem Installer: ``python -m app.services.ha_connect_service`` mit
JSON auf stdin ({"url", "username", "password", "name"}).
"""
from __future__ import annotations

import asyncio
import json
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class ConnectError(RuntimeError):
    pass


def _http(method: str, url: str, data: Any = None, token: str = "", form: bool = False,
          timeout: float = 20) -> Any:
    headers = {}
    body = None
    if data is not None:
        if form:
            body = urllib.parse.urlencode(data).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            body = json.dumps(data).encode()
            headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode() or "null"
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:200]
        raise ConnectError(f"Home Assistant antwortet {exc.code} auf {urllib.parse.urlparse(url).path}: {detail}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ConnectError(f"Home Assistant nicht erreichbar ({type(exc).__name__}).") from None
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def wait_until_ready(url: str, timeout_s: float = 600) -> None:
    """Wartet, bis HA nach dem (ersten) Start Anfragen beantwortet."""
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            _http("GET", f"{url}/api/onboarding", timeout=5)
            return
        except ConnectError as exc:
            # 404 = Onboarding schon erledigt → HA läuft
            if " 404 " in str(exc):
                return
            if time.monotonic() > deadline:
                raise ConnectError("Home Assistant ist nach 10 Minuten noch nicht bereit.") from None
            time.sleep(5)


def _onboarding_open(url: str) -> bool:
    try:
        steps = _http("GET", f"{url}/api/onboarding")
    except ConnectError as exc:
        if " 404 " in str(exc):
            return False
        raise
    return any(s.get("step") == "user" and not s.get("done") for s in steps or [])


def _token_from_code(url: str, client_id: str, code: str) -> str:
    tok = _http("POST", f"{url}/auth/token", {
        "grant_type": "authorization_code", "code": code, "client_id": client_id,
    }, form=True)
    access = (tok or {}).get("access_token")
    if not access:
        raise ConnectError("Home Assistant hat keinen Zugang ausgestellt.")
    return access


def _onboard(url: str, client_id: str, name: str, username: str, password: str, language: str) -> str:
    res = _http("POST", f"{url}/api/onboarding/users", {
        "client_id": client_id, "name": name, "username": username,
        "password": password, "language": language,
    })
    access = _token_from_code(url, client_id, (res or {}).get("auth_code", ""))
    # Restliche Onboarding-Schritte abschließen (Standort/Einheiten übernimmt
    # HA aus den Voreinstellungen, Analytics bleibt aus)
    for step, payload in (("core_config", {}), ("analytics", {}),
                          ("integration", {"client_id": client_id,
                                           "redirect_uri": f"{client_id}?auth_callback=1"})):
        try:
            _http("POST", f"{url}/api/onboarding/{step}", payload, token=access)
        except ConnectError:
            pass  # Schritt evtl. schon erledigt oder in dieser HA-Version anders
    return access


def _login(url: str, client_id: str, username: str, password: str) -> str:
    flow = _http("POST", f"{url}/auth/login_flow", {
        "client_id": client_id, "handler": ["homeassistant", None],
        "redirect_uri": f"{client_id}?auth_callback=1",
    })
    res = _http("POST", f"{url}/auth/login_flow/{flow['flow_id']}", {
        "client_id": client_id, "username": username, "password": password,
    })
    if (res or {}).get("type") != "create_entry":
        errors = (res or {}).get("errors") or {}
        if errors.get("base") == "invalid_auth":
            raise ConnectError("Benutzername oder Passwort für Home Assistant stimmt nicht.")
        if (res or {}).get("step_id") == "mfa":
            raise ConnectError("Das HA-Konto nutzt Zwei-Faktor-Anmeldung — bitte Token im Admin eintragen.")
        raise ConnectError("Anmeldung bei Home Assistant fehlgeschlagen.")
    return _token_from_code(url, client_id, res.get("result", ""))


async def _long_lived(url: str, access: str) -> str:
    import websockets
    ws_url = url.replace("https://", "wss://").replace("http://", "ws://") + "/api/websocket"
    async with websockets.connect(ws_url, open_timeout=10, close_timeout=2) as ws:
        await asyncio.wait_for(ws.recv(), 10)
        await ws.send(json.dumps({"type": "auth", "access_token": access}))
        if json.loads(await asyncio.wait_for(ws.recv(), 10)).get("type") != "auth_ok":
            raise ConnectError("Home Assistant hat den Zugang abgelehnt.")
        await ws.send(json.dumps({"id": 1, "type": "auth/long_lived_access_token",
                                  "client_name": f"Erika {time.strftime('%Y-%m-%d %H:%M')} {secrets.token_hex(2)}",
                                  "lifespan": 3650}))
        r = json.loads(await asyncio.wait_for(ws.recv(), 10))
    if not r.get("success") or not r.get("result"):
        err = (r.get("error") or {}).get("message") or ""
        raise ConnectError(f"Home Assistant hat keinen Langzeit-Token erzeugt. {err}".strip())
    return r["result"]


def _save(url: str, token: str) -> None:
    from app.services.integration_config_service import IntegrationConfigService
    p = urllib.parse.urlparse(url)
    IntegrationConfigService().update_config({"system": {"home_assistant": {
        "scheme": p.scheme or "http", "host": p.hostname or "localhost",
        "port": p.port or (443 if p.scheme == "https" else 8123), "token": token,
    }}})
    try:
        from app.database.db import get_connection, read_state, write_state
        with get_connection() as conn:
            state = read_state(conn, "setup_state", {}) or {}
            state.update({"ha_done": True, "ha_mode": "installer"})
            write_state(conn, "setup_state", state)
    except Exception:  # noqa: BLE001 — Setup-Status ist nur Komfort
        pass


def connect(url: str, username: str, password: str, name: str = "", language: str = "de",
            wait: bool = True) -> dict[str, Any]:
    url = url.rstrip("/")
    if not (username and password):
        raise ConnectError("Benutzername und Passwort werden benötigt.")
    if wait:
        wait_until_ready(url)
    client_id = f"{url}/"
    if _onboarding_open(url):
        access, created = _onboard(url, client_id, name or username, username, password, language), True
    else:
        access, created = _login(url, client_id, username, password), False
    token = asyncio.run(_long_lived(url, access))
    _save(url, token)
    return {"ok": True, "created_owner": created, "url": url}


def main() -> int:
    try:
        args = json.loads(sys.stdin.read() or "{}")
        res = connect(str(args.get("url") or "http://127.0.0.1:8123"),
                      str(args.get("username") or ""), str(args.get("password") or ""),
                      str(args.get("name") or ""))
    except ConnectError as exc:
        print(f"FEHLER: {exc}")
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"FEHLER: {type(exc).__name__}: {exc}")
        return 1
    print("Konto in Home Assistant angelegt, " if res["created_owner"] else "Bei Home Assistant angemeldet, ", end="")
    print(f"Erika ist mit {res['url']} verbunden.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
