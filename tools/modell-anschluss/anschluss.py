"""Modell-Anschluss: verbindet LM Studio auf diesem PC mit dem Sync-Server.

Freigegebene Erikas fragen den Sync-Server, dieser reicht die Frage hierher. Der PC baut die Verbindung
selbst auf (kein offener Port, keine Erika dazwischen). Wer fragen darf, bestimmt das Support-Portal.

* Nur Python-Bordmittel. Start mit „Erika-Modell starten.cmd“, zusammen mit LM Studio.
* Beim ersten Start entsteht ein eigener Schlüssel, verschlüsselt für den angemeldeten Windows-Benutzer.
  Der Server kennt nur dessen Prüfsumme (``kennung.txt``).
* Gesprächstexte werden weder gespeichert noch protokolliert.
"""
from __future__ import annotations

import ctypes
import hashlib
import http.client
import json
import secrets
import socket
import ssl
import sys
import time
from pathlib import Path
from typing import Any, Iterator

HOME = Path(__file__).resolve().parent
SERVER, PORT = "erika.wdk-it.de", 9000
STUDIO = ("127.0.0.1", 1234)
MAX_TOKENS = 400
FIELDS = ("messages", "tools", "tool_choice", "temperature")
LOCK_PORT = 47123


def log(text: str) -> None:
    path = HOME / "anschluss.log"
    if path.exists() and path.stat().st_size > 200_000:
        path.replace(HOME / "anschluss.alt.log")
    with path.open("a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%d.%m.%Y %H:%M:%S')} {text}\n")


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    """Windows-Verschlüsselung: nur dieser Benutzer auf diesem PC kann es wieder lesen."""
    src, out = _Blob(len(data), ctypes.create_string_buffer(data, len(data))), _Blob()
    call = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not call(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(out)):
        raise OSError("Schlüssel lässt sich nicht lesen")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(out.data, ctypes.c_void_p))


def key() -> str:
    path = HOME / "schluessel.bin"
    if not path.exists():
        path.write_bytes(_dpapi(secrets.token_urlsafe(48).encode(), True))
    value = _dpapi(path.read_bytes(), False).decode()
    (HOME / "kennung.txt").write_text(hashlib.sha256(value.encode()).hexdigest(), encoding="ascii")
    return value


def model() -> str:
    """Das gerade geladene Sprachmodell, leer wenn LM Studio aus ist oder keins geladen hat."""
    conn = http.client.HTTPConnection(*STUDIO, timeout=3)
    try:
        conn.request("GET", "/api/v0/models")
        rows = json.loads(conn.getresponse().read()).get("data") or []
        return next((str(m["id"]) for m in rows if m.get("state") == "loaded" and m.get("type") in ("llm", "vlm")), "")
    except (OSError, ValueError, KeyError, http.client.HTTPException):
        return ""
    finally:
        conn.close()


def clean(body: Any) -> dict[str, Any] | None:
    """Nur erlaubte Felder; Modell, Länge und Denkmodus bestimmt dieser PC."""
    if not isinstance(body, dict) or not isinstance(body.get("messages"), list) or not body["messages"]:
        return None
    out = {k: body[k] for k in FIELDS if body.get(k) is not None}
    try:
        out["max_tokens"] = max(1, min(int(body.get("max_tokens") or MAX_TOKENS), MAX_TOKENS))
        out["temperature"] = max(0.0, min(float(body.get("temperature") or 0.3), 1.0))
    except (TypeError, ValueError):
        return None
    return {**out, "stream": bool(body.get("stream")), "reasoning_effort": "none"}


def ask(request: Any, name: str) -> tuple[int, Iterator[bytes], Any]:
    """(Status, Antwortstücke, Verbindung zu LM Studio)"""
    body = clean(request)
    if body is None:
        return 400, iter(()), None
    conn = http.client.HTTPConnection(*STUDIO, timeout=20)
    try:
        conn.request("POST", "/v1/chat/completions", json.dumps({**body, "model": name}).encode(), {"Content-Type": "application/json"})
        resp = conn.getresponse()
    except (OSError, http.client.HTTPException):
        conn.close()
        return 503, iter(()), None
    if resp.status != 200:
        conn.close()
        return 503, iter(()), None
    return 200, (iter(resp) if body["stream"] else iter((resp.read(),))), conn


def serve(server: http.client.HTTPSConnection, head: dict[str, str]) -> None:
    """Eine Runde: auf eine Frage warten, sie beantworten."""
    name = model()
    server.request("GET", f"/llm/anschluss/next?ready={'1' if name else '0'}", headers=head)
    resp = server.getresponse()
    raw = resp.read()
    if resp.status == 401:
        raise PermissionError("Der Sync-Server kennt diesen Anschluss nicht (kennung.txt)")
    if resp.status == 204:
        return
    if resp.status != 200:
        raise OSError(f"Sync-Server antwortet mit {resp.status}")
    job = json.loads(raw)
    status, parts, studio = ask(job["request"], name) if name else (503, iter(()), None)
    try:
        # Bricht die fragende Erika ab, nimmt der Server nichts mehr an: Schreiben scheitert, LM Studio hört auf.
        server.request("POST", f"/llm/anschluss/answer/{job['sid']}", body=(p for p in parts if p), encode_chunked=True,
                       headers={**head, "X-Status": str(status), "Transfer-Encoding": "chunked", "Content-Type": "application/octet-stream"})
        server.getresponse().read()
    finally:
        if studio is not None:
            studio.close()


def main() -> None:
    lock = socket.socket()
    try:
        lock.bind(("127.0.0.1", LOCK_PORT))
    except OSError:
        return                                      # läuft schon
    head = {"X-Modell-Key": key()}
    if "--kennung" in sys.argv:
        return
    log("gestartet")
    wait, last = 2.0, ""
    while True:
        server = http.client.HTTPSConnection(SERVER, PORT, timeout=40, context=ssl.create_default_context())
        try:
            while True:
                serve(server, head)
                if last:
                    log("wieder verbunden")
                wait, last = 2.0, ""
                if not model():
                    time.sleep(5)
        except Exception as exc:  # noqa: BLE001 — der Anschluss läuft weiter
            text = str(exc) if isinstance(exc, PermissionError) else type(exc).__name__
            if text != last:
                log(f"Verbindung unterbrochen: {text}")
            last = text
        finally:
            server.close()
        time.sleep(wait)
        wait = min(wait * 2, 60.0)


if __name__ == "__main__":
    main()
