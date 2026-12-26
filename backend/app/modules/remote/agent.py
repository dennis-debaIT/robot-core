"""Fernwartungs-Agent: hält eine ausgehende Verbindung zum Sync-Server.

Ablauf (Gegenstück: erika-sync-server ``app/routers/remote.py``):

1. Erika verbindet sich mit ``wss://…/remote/agent`` und meldet Geräte-ID,
   ein zufälliges Geräte-Geheimnis (``/data/remote_secret``), Name, Version.
2. Will ein Techniker zugreifen, schickt der Server ``{"type":"open","sid","target"}``.
3. Erika öffnet eine TCP-Verbindung zum Ziel (nur aus ``TARGETS``!) und eine
   zweite WebSocket-Verbindung ``/remote/stream/{sid}`` und reicht Bytes durch.

Sicherheit:
* Das Zertifikat des Sync-Servers wird über den Hash seines öffentlichen
  Schlüssels geprüft (Pinning). Ohne passenden Schlüssel baut Erika keinen
  Tunnel auf — sonst könnte sich jemand dazwischenschalten und hätte
  Vollzugriff.
* Der Server kann nur die festen Ziele anfordern, keine beliebigen Adressen.
* Jede Sitzung landet in Erikas Protokoll.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import secrets
import ssl
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

SERVER_URL = os.environ.get("REMOTE_MAINTENANCE_URL", "wss://erika.wdk-it.de:9000").rstrip("/")
# SHA-256 des öffentlichen Schlüssels (SPKI) von erika.wdk-it.de:9000
# (Zertifikat gültig bis 2036). Mehrere erlaubt, durch Komma getrennt.
SERVER_PINS = tuple(p.strip() for p in os.environ.get(
    "REMOTE_MAINTENANCE_PINS", "0/W7WbFBEBExuStHMrJBsK73CTa9caEogH3sUoycqGc=").split(",") if p.strip())

# Ziel → (Host, Port, Bezeichnung). Robot-Core läuft im Host-Netz: 127.0.0.1 ist das Gerät.
TARGETS: dict[str, tuple[str, int, str]] = {
    "ssh": ("127.0.0.1", 22, "SSH"),
    "web": ("127.0.0.1", 8000, "Admin- und Display-Seite"),
    "devtools": ("127.0.0.1", 9222, "Display live (Chromium)"),
}

_SECRET_FILE = Path("/data/remote_secret")
PING_S = 30
REPORT_CHECK_S, REPORT_REFRESH_S = 300, 6 * 3600     # Versionsmeldung bei ausgeschalteter Fernwartung
UPDATE_EVERY = 10               # Update-Ergebnis nur bei jedem zehnten Ping nachsehen (alle 5 min)
CHUNK = 64 * 1024
_BACKOFF_MIN, _BACKOFF_MAX = 5.0, 300.0

state: dict[str, Any] = {
    "connected": False,
    "since": None,
    "last_error": "",
    "sessions": 0,
    "last_session": None,
}


class PinError(Exception):
    pass


def _secret() -> str:
    try:
        s = _SECRET_FILE.read_text(encoding="utf-8").strip()
        if len(s) >= 32:
            return s
    except OSError:
        pass
    s = secrets.token_urlsafe(32)
    _SECRET_FILE.write_text(s, encoding="utf-8")
    try:
        os.chmod(_SECRET_FILE, 0o600)
    except OSError:
        pass
    return s


def _ssl_context() -> ssl.SSLContext:
    # Selbstsigniertes Server-Zertifikat: keine CA-Prüfung, dafür Pinning (_check_pin)
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def spki_pin(cert_der: bytes) -> str:
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    cert = x509.load_der_x509_certificate(cert_der)
    spki = cert.public_key().public_bytes(serialization.Encoding.DER,
                                          serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(hashlib.sha256(spki).digest()).decode()


def _check_pin(ws: Any) -> None:
    transport = getattr(ws, "transport", None)
    sslobj = transport.get_extra_info("ssl_object") if transport else None
    der = sslobj.getpeercert(binary_form=True) if sslobj else None
    if not der or spki_pin(der) not in SERVER_PINS:
        raise PinError("Schlüssel des Sync-Servers stimmt nicht — Fernwartung blockiert")


def remote_proof() -> str:
    """Nachweis, den der Fernwartungs-Server bei Anfragen durch den Tunnel mitschickt.

    sha256 des Gerätegeheimnisses — kennen nur dieses Gerät und der Server (der
    speichert genau diesen Hash). Legt KEIN Geheimnis an; ohne Datei kein Nachweis.
    """
    try:
        s = _SECRET_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return hashlib.sha256(s.encode()).hexdigest() if len(s) >= 32 else ""


def _enabled() -> bool:
    try:
        from app.services.integration_config_service import IntegrationConfigService
        return bool((IntegrationConfigService().get_config().get("remote_maintenance") or {}).get("enabled", True))
    except Exception:  # noqa: BLE001
        return True


def _sync_auth() -> str:
    """Sync-Zugang dieses Geräts — damit der Server das Gerät dem richtigen
    Kunden zuordnen kann (Support-Übersicht). Nur wenn der Sync-Server
    derselbe ist wie der Fernwartungs-Server, sonst nie weitergeben."""
    try:
        from urllib.parse import urlparse
        from app.services.sync_service import get_credentials
        url, token = get_credentials()
        same = urlparse(url).hostname and urlparse(url).hostname == urlparse(SERVER_URL).hostname
        return token if same and token else ""
    except Exception:  # noqa: BLE001
        return ""


def _llm_use() -> dict[str, str]:
    try:
        from app.brain import shared_llm
        cfg = shared_llm.load()
        return {"use": cfg["use"], "by": cfg["by"]}
    except Exception:  # noqa: BLE001
        return {"use": "aus", "by": ""}


def _license() -> dict[str, Any]:
    """Eingetragene, gültige Lizenz (nur die signierten Felder), sonst leer. Danach richtet sich das Premium-Sprachmodell."""
    try:
        from app.services.license_service import LicenseService, _SIGNED_FIELDS
        svc = LicenseService()
        if not svc.status().get("valid"):
            return {}
        return {k: v for k, v in (svc.load() or {}).items() if k in _SIGNED_FIELDS or k == "signature"}
    except Exception:  # noqa: BLE001
        return {}


def _update() -> dict[str, str]:
    """Version, Kanal und Ausgang des letzten Update-Laufs (schreibt update.sh in die Git-Konfiguration)."""
    try:
        from app.api.routers import system
        rows = system._git("config", "--get-regexp", r"^erika\.(last|badcommit)").splitlines()
        last = {key: value for key, _, value in (r.partition(" ") for r in rows)}
        return {"version": system._current_version(), "channel": "server" if system._source() == "server" else system._channel(), "result": last.get("erika.lastresult", ""),
                "reason": last.get("erika.lastreason", ""), "at": last.get("erika.lastat", ""),
                "failed": last.get("erika.badcommit", "")}
    except Exception:  # noqa: BLE001
        return {}


def _hello() -> dict[str, Any]:
    from app.services.license_service import LicenseService
    name, edition = "Erika", "community"
    try:
        from app.services.integration_config_service import IntegrationConfigService
        name = (IntegrationConfigService().get_config().get("system") or {}).get("device", {}).get("name") or "Erika"
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.services.feature_service import FeatureService
        edition = FeatureService().get_edition()
    except Exception:  # noqa: BLE001
        pass
    return {
        "type": "hello",
        "sync_auth": _sync_auth(),
        "device_id": LicenseService.device_id(),
        "secret": _secret(),
        "name": name,
        "version": (os.environ.get("GIT_HASH") or "dev")[:12],
        "edition": edition,
        "targets": list(TARGETS),
        "llm_use": _llm_use(),
        "license": _license(),
        "update": _update(),
    }


def _request(method: str, path: str, body: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> tuple[int, str]:
    """Eine einzelne Anfrage an unseren Server. Ohne passenden Schlüssel geht nichts hinaus."""
    import http.client
    from urllib.parse import urlparse
    where = urlparse(SERVER_URL)
    conn = http.client.HTTPSConnection(where.hostname, where.port or 443, timeout=15, context=_ssl_context())
    try:
        conn.connect()
        der = conn.sock.getpeercert(binary_form=True)
        if not der or spki_pin(der) not in SERVER_PINS:
            raise PinError("Schlüssel des Sync-Servers stimmt nicht")
        conn.request(method, path, json.dumps(body) if body is not None else None, {"Content-Type": "application/json", **(headers or {})})
        answer = conn.getresponse()
        return answer.status, answer.read(100_000).decode("utf-8", "replace")
    finally:
        conn.close()


def offered_update(commit: str) -> dict[str, str]:
    """Beipackzettel des Pakets, das der Update-Dienst für dieses Gerät hat, sonst leer. Nur zur Anzeige:
    Unterschrift und Prüfsumme prüft update.sh vor dem Einspielen."""
    from app.services.license_service import LicenseService
    status, text = _request("GET", f"/update/anfrage?commit={commit}", headers={"X-Erika-Device": LicenseService.device_id(), "X-Erika-Secret": _secret()})
    if status not in (200, 204):
        raise RuntimeError("Der Update-Server ist gerade nicht erreichbar.")
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


def _report_version(update: dict[str, str]) -> None:
    """Version melden, wenn die Fernwartung aus ist: eine einzelne Anfrage ohne Tunnel, ohne Namen und ohne Kundendaten.
    Updates und ihre Kontrolle hängen nicht an der Fernwartung."""
    from app.services.license_service import LicenseService
    status, _ = _request("POST", "/remote/report", {"device_id": LicenseService.device_id(), "secret": _secret(),
                                                    "version": (os.environ.get("GIT_HASH") or "dev")[:12], "update": update})
    if status != 200:
        raise RuntimeError(f"Server antwortet mit {status}")


_report: dict[str, Any] = {"told": None, "at": 0.0, "checked": 0.0}


async def _report_if_due() -> None:
    now = time.monotonic()
    if _report["checked"] and now - _report["checked"] < REPORT_CHECK_S:
        return
    _report["checked"] = now
    update = await asyncio.to_thread(_update)
    if update == _report["told"] and now - _report["at"] < REPORT_REFRESH_S:
        return
    try:
        await asyncio.to_thread(_report_version, update)
        _report.update(told=update, at=now)
    except Exception as exc:  # noqa: BLE001
        log.debug("Versionsmeldung nicht möglich: %s", exc)


def _audit(summary: str, level: str = "info", **details: Any) -> None:
    try:
        from app.audit.service import AuditService
        AuditService().log(action="remote.session", target_type="remote_maintenance", actor_type="remote",
                           actor_id="fernwartung", summary=summary, details=details, level=level)
    except Exception:  # noqa: BLE001
        pass


async def _pipe_stream(sid: str, target: str, device_id: str) -> None:
    import websockets
    host, port, label = TARGETS[target]
    started = time.time()
    up = down = 0
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 10)
    except Exception as exc:  # noqa: BLE001
        _audit(f"Fernwartung: {label} nicht erreichbar ({type(exc).__name__}).", "warning", target=target)
        # Server trotzdem informieren, damit der Techniker nicht 20 s wartet
        try:
            async with websockets.connect(f"{SERVER_URL}/remote/stream/{sid}", ssl=_ssl_context(),
                                          open_timeout=10) as ws:
                _check_pin(ws)
                await ws.send(json.dumps({"device_id": device_id}))
        except Exception:  # noqa: BLE001
            pass
        return

    state["sessions"] += 1
    state["last_session"] = {"target": target, "label": label, "started": time.time()}
    _audit(f"Fernwartung: Sitzung „{label}“ gestartet.", target=target)
    try:
        async with websockets.connect(f"{SERVER_URL}/remote/stream/{sid}", ssl=_ssl_context(),
                                      open_timeout=10, max_size=None, ping_interval=20) as ws:
            _check_pin(ws)
            await ws.send(json.dumps({"device_id": device_id}))

            async def tcp_to_ws() -> None:
                nonlocal up
                while True:
                    data = await reader.read(CHUNK)
                    if not data:
                        return
                    up += len(data)
                    await ws.send(data)

            async def ws_to_tcp() -> None:
                nonlocal down
                async for msg in ws:
                    data = msg if isinstance(msg, bytes) else msg.encode()
                    down += len(data)
                    writer.write(data)
                    await writer.drain()

            tasks = [asyncio.create_task(tcp_to_ws()), asyncio.create_task(ws_to_tcp())]
            _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
    except PinError as exc:
        _audit(str(exc), "error", target=target)
    except Exception as exc:  # noqa: BLE001
        log.debug("Fernwartungs-Stream beendet: %s", exc)
    finally:
        state["sessions"] = max(0, state["sessions"] - 1)
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass
        secs = round(time.time() - started)
        dauer = f"{secs} s" if secs < 60 else f"{round(secs / 60)} min"
        _audit(f"Fernwartung: Sitzung „{label}“ beendet ({dauer}, {(up + down) // 1024} KB).",
               target=target, seconds=round(time.time() - started), bytes=up + down)


async def _session() -> None:
    """Eine Agent-Verbindung, bis sie abbricht."""
    import websockets
    hello = await asyncio.to_thread(_hello)   # Sync-Login kann blockieren
    async with websockets.connect(f"{SERVER_URL}/remote/agent", ssl=_ssl_context(), open_timeout=15,
                                  ping_interval=None, close_timeout=5) as ws:
        _check_pin(ws)
        await ws.send(json.dumps(hello))
        first = json.loads(await asyncio.wait_for(ws.recv(), 15))
        if first.get("type") != "welcome":
            raise RuntimeError(first.get("error") or "Server lehnt ab")
        state.update(connected=True, since=time.time(), last_error="")
        streams: set[asyncio.Task] = set()

        told, told_license, told_update = hello.get("llm_use"), hello.get("license"), hello.get("update")

        async def pinger() -> None:
            nonlocal told, told_license, told_update
            count = 0
            while True:
                await asyncio.sleep(PING_S)
                if not _enabled():
                    await ws.close()
                    return
                await ws.send(json.dumps({"type": "ping"}))
                if (now := await asyncio.to_thread(_llm_use)) != told:
                    told = now            # am Gerät geändert → das Portal zeigt es an
                    await ws.send(json.dumps({"type": "llm_use", **now}))
                if (lic := await asyncio.to_thread(_license)) != told_license:
                    told_license = lic    # eingetragen, verlängert, entfernt oder abgelaufen
                    await ws.send(json.dumps({"type": "license", "license": lic}))
                count += 1
                if count % UPDATE_EVERY == 0 and (upd := await asyncio.to_thread(_update)) != told_update:
                    told_update = upd     # nächtlicher Lauf fertig, auch ohne Neustart
                    await ws.send(json.dumps({"type": "update", "update": upd}))

        ping_task = asyncio.create_task(pinger())
        try:
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                except (ValueError, TypeError):
                    continue
                if msg.get("type") == "open" and msg.get("target") in TARGETS and msg.get("sid"):
                    t = asyncio.create_task(_pipe_stream(str(msg["sid"]), msg["target"], hello["device_id"]))
                    streams.add(t)
                    t.add_done_callback(streams.discard)
                elif msg.get("type") == "llm_use":
                    from app.brain import shared_llm
                    told = await asyncio.to_thread(shared_llm.set_from_operator, msg.get("use"), bool(msg.get("auto")))
                    await ws.send(json.dumps({"type": "llm_use", "answer": True, **told}))
        finally:
            ping_task.cancel()


async def remote_maintenance_loop() -> None:
    backoff = _BACKOFF_MIN
    await asyncio.sleep(20)   # Start nicht ausbremsen
    while True:
        if not _enabled():
            state.update(connected=False, last_error="")
            await _report_if_due()
            await asyncio.sleep(30)
            continue
        started = time.time()
        try:
            await _session()
            state["last_error"] = ""
        except asyncio.CancelledError:
            raise
        except PinError as exc:
            state["last_error"] = str(exc)
            log.warning("%s", exc)
        except Exception as exc:  # noqa: BLE001
            state["last_error"] = f"{type(exc).__name__}: {exc}"[:200]
        state["connected"] = False
        # Lief die Verbindung lange, sofort neu; sonst wachsende Pause
        backoff = _BACKOFF_MIN if time.time() - started > 120 else min(_BACKOFF_MAX, backoff * 2)
        await asyncio.sleep(backoff)
