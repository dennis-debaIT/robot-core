"""Sprachmodell als Dienst des Sync-Servers, Standard aus.

Diese Erika fragt über den Sync-Server das Modell des Betreibers. „zuerst“ = vor dem externen Anbieter,
„ersatz“ = erst, wenn dieser nicht antwortet. Die Texte des Gesprächs gehen dabei an den Sync-Server und
an den PC des Betreibers. Bereitgestellt wird das Modell nie von einer Erika, sondern vom Modell-Anschluss
neben LM Studio (``tools/modell-anschluss``). Fragen darf, wer eine gekaufte Lizenz eingetragen hat (Ausnahmen im
Support-Portal). Mit der Lizenz schaltet es sich ein, ohne sie wieder aus.

Ausweis ist die Geräte-Bindung der Fernwartung; der Schlüssel des Servers wird geprüft (Pinning).
"""
from __future__ import annotations

import http.client
import json
import time
from typing import Any
from urllib.parse import urlsplit

STATE_KEY = "llm_shared"
USE = ("aus", "zuerst", "ersatz")
TIMEOUT_SECONDS = 20
FAIL_PAUSE_S = 60           # nicht erreichbar oder PC aus
DENIED_PAUSE_S = 600        # nicht freigegeben, Tageslimit
FIELDS = ("messages", "tools", "tool_choice", "temperature", "stream")

_pause = {"until": 0.0, "reason": ""}


def load() -> dict[str, Any]:
    try:
        from app.database.db import get_connection, read_state
        with get_connection() as conn:
            cfg = read_state(conn, STATE_KEY, {}) or {}
    except Exception:  # noqa: BLE001
        cfg = {}
    cfg = cfg if isinstance(cfg, dict) else {}
    return {"use": cfg.get("use") if cfg.get("use") in USE else "aus",
            "by": cfg.get("by") if cfg.get("by") in ("besitzer", "betreiber") else ""}


def save(use: str | None = None, by: str = "besitzer") -> dict[str, Any]:
    from app.database.db import get_connection, write_state
    cfg = load()
    if use is not None:
        if use not in USE:
            raise ValueError("Unbekannte Einstellung")
        cfg.update(use=use, by=by)
    with get_connection() as conn:
        write_state(conn, STATE_KEY, cfg)
    _pause.update(until=0.0, reason="")
    return cfg


def set_from_operator(use: Any, auto: bool = False) -> dict[str, str]:
    """Ein- oder Ausschalten aus dem Support-Portal. Hat der Besitzer den Dienst selbst abgeschaltet,
    bleibt er aus; was er selbst eingeschaltet hat, schaltet das Portal nicht ab (es sperrt nur).
    ``auto``: kommt von der Lizenz, nicht von Hand. Wer schon ein eigenes Modell im Haus nutzt, behält es."""
    cfg = load()
    if auto:
        from app.brain import home_llm
        if home_llm.load().get("enabled"):
            return {"use": cfg["use"], "by": cfg["by"]}
    change = None
    if use == "zuerst" and cfg["use"] == "aus" and cfg["by"] != "besitzer":
        change = "zuerst"
    elif use == "aus" and cfg["use"] != "aus" and cfg["by"] == "betreiber":
        change = "aus"
    if change:
        cfg = save(change, by="betreiber")
        try:
            from app.audit.service import AuditService
            AuditService().log(action="llm.shared_updated", target_type="llm_config", actor_type="remote", actor_id="support-portal",
                               summary=f"Sprachmodell vom Sync-Server {'mit der Lizenz' if auto else 'vom Betreiber'} {'eingeschaltet' if change != 'aus' else 'ausgeschaltet'}.",
                               details={"use": change}, level="info")
        except Exception:  # noqa: BLE001
            pass
    return {"use": cfg["use"], "by": cfg["by"]}


def _connect(timeout: float) -> http.client.HTTPSConnection:
    from app.modules.remote import agent
    parts = urlsplit(agent.SERVER_URL)
    conn = http.client.HTTPSConnection(parts.hostname or "", parts.port or 443, timeout=timeout, context=agent._ssl_context())
    try:
        conn.connect()
        der = conn.sock.getpeercert(binary_form=True)
        if not der or agent.spki_pin(der) not in agent.SERVER_PINS:
            raise OSError("Schlüssel des Sync-Servers stimmt nicht")
    except BaseException:
        conn.close()
        raise
    return conn


def _headers() -> dict[str, str]:
    from app.modules.remote import agent
    from app.services.license_service import LicenseService
    return {"X-Erika-Device": LicenseService.device_id(), "X-Erika-Secret": agent._secret(), "Content-Type": "application/json"}


def server_status(want: bool = False) -> dict[str, Any]:
    """{"allowed", "online", "used", "limit"} oder {"error"}. ``want``: um Freigabe bitten."""
    try:
        conn = _connect(6)
        try:
            conn.request("GET", "/llm/status" + ("?want=true" if want else ""), headers=_headers())
            resp = conn.getresponse()
            data = json.loads(resp.read() or b"{}")
        finally:
            conn.close()
        return data if resp.status == 200 else {"error": str(data.get("detail") or f"Fehler {resp.status}")}
    except (OSError, ValueError, http.client.HTTPException) as exc:
        return {"error": f"Sync-Server nicht erreichbar ({type(exc).__name__})"}


def failed(reason: str, seconds: float = FAIL_PAUSE_S) -> None:
    _pause.update(until=time.monotonic() + seconds, reason=reason)


def ask_pictures(messages: list[dict[str, Any]], max_tokens: int) -> str:
    """Frage zu Kamerabildern (``modules/cameras/vision.py``). Eigener Weg und eigenes Tageslimit am Sync-Server, die Pause der Gespräche bleibt unberührt."""
    conn = _connect(8)
    try:
        conn.sock.settimeout(35)                # der Server lässt Gespräche vor
        conn.request("POST", "/llm/bild", json.dumps({"messages": messages, "temperature": 0, "max_tokens": max_tokens, "stream": False}).encode(), _headers())
        resp = conn.getresponse()
        raw = resp.read()
        if resp.status != 200:
            raise PictureRefused(resp.status)
        return str(json.loads(raw)["choices"][0]["message"]["content"] or "")
    finally:
        conn.close()


class PictureRefused(OSError):
    def __init__(self, status: int) -> None:
        super().__init__(f"Status {status}")
        self.status = status


class _Response:
    """Antwort samt Verbindung, damit ``with`` und Zeilenlesen wie bei ``urlopen`` gehen."""

    def __init__(self, conn: http.client.HTTPSConnection, resp: http.client.HTTPResponse) -> None:
        self._conn, self._resp, self.headers = conn, resp, resp.headers

    def read(self, *a: Any) -> bytes:
        return self._resp.read(*a)

    def __iter__(self):
        return iter(self._resp)

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *_: Any) -> None:
        self._conn.close()


def client(when: str) -> Any:
    """Client, wenn der Dienst an dieser Stelle (``zuerst``/``ersatz``) gewünscht und nicht pausiert ist."""
    if load()["use"] != when or time.monotonic() < _pause["until"]:
        return None
    from app.brain.llm_client import ExternalLLMClient, RateLimitError

    class SharedClient(ExternalLLMClient):
        def _open_request(self, body: dict[str, Any], timeout_seconds: int):
            data = json.dumps({**{k: body[k] for k in FIELDS if k in body}, "max_tokens": body.get("max_tokens")}).encode()
            # RateLimitError: der Aufrufer versucht es dann nicht noch einmal ohne Streaming
            try:
                conn = _connect(min(timeout_seconds, TIMEOUT_SECONDS))
            except OSError as exc:
                raise RateLimitError(f"nicht erreichbar ({type(exc).__name__})") from exc
            try:
                conn.request("POST", "/llm/chat", data, _headers())
                resp = conn.getresponse()
                if resp.status == 200:
                    return _Response(conn, resp)
                resp.read()
            except (OSError, http.client.HTTPException) as exc:
                conn.close()
                raise RateLimitError(f"nicht erreichbar ({type(exc).__name__})") from exc
            conn.close()
            failed({403: "nicht freigegeben", 429: "Tageslimit erreicht"}.get(resp.status, "gerade nicht verfügbar"),
                   DENIED_PAUSE_S if resp.status in (401, 403, 429) else FAIL_PAUSE_S)
            raise RateLimitError(f"Status {resp.status}")

    return SharedClient(config={"api_url": "sync-server", "api_key": "", "model": "geteiltes Modell"}, home=True)
