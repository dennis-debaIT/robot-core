"""Mensch, Fahrzeug oder Tier auf dem Kamerabild erkennen, nur mit dem Modell auf dem eigenen PC.

Bilder gehen nie an einen fremden Dienst, auch nicht an das geteilte Modell: ohne eigenen PC bleibt es bei dem, was die Kamera
selbst meldet. Verglichen werden das Bild vor der Bewegung und das danach. Mit einem Bild allein wäre jede Bewegung ein
„Fahrzeug“, weil in der Einfahrt immer Autos stehen."""
from __future__ import annotations

import base64
import json
import re
import time
from typing import Any
from urllib import request

_ASK = ("Das sind zwei Bilder derselben Überwachungskamera, das erste kurz vorher, das zweite jetzt. Was ist im zweiten Bild neu dazugekommen oder steht "
        "an einer anderen Stelle: Mensch, Fahrzeug, Tier? Was in beiden Bildern gleich steht, zählt nicht. Antworte nur mit den zutreffenden Wörtern, "
        "sonst mit: nichts.")
_FOUND = (("person", re.compile(r"\bmensch", re.IGNORECASE)), ("vehicle", re.compile(r"\bfahrzeug", re.IGNORECASE)), ("animal", re.compile(r"\btier", re.IGNORECASE)))
_pause = {"until": 0.0}


def wanted(cfg: dict[str, Any]) -> bool:
    from app.brain import home_llm
    return bool((cfg.get("cameras") or {}).get("vision", True)) and bool(home_llm.load().get("enabled"))


def ask(parts: list[bytes | str], question: str, max_tokens: int) -> str:
    """Bilder (JPEG) und Text der Reihe nach, dann die Frage."""
    from app.brain import home_llm
    cfg = home_llm.load()
    content = [{"type": "text", "text": p} if isinstance(p, str) else {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(p).decode()}}
               for p in [*parts, question]]
    body = {"model": cfg["model"], "temperature": 0, "max_tokens": max_tokens, "reasoning_effort": "none", "messages": [{"role": "user", "content": content}]}
    req = request.Request(f"{cfg['url']}/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    with request.urlopen(req, timeout=20) as resp:  # noqa: S310
        return str(json.loads(resp.read().decode())["choices"][0]["message"]["content"] or "")


def _ask(before: bytes, after: bytes) -> str:
    return ask(["Bild 1:", before, "Bild 2:", after], _ASK, 30)


def ready() -> bool:
    from app.brain import home_llm
    return time.monotonic() >= _pause["until"] and bool(home_llm.status(start_load=False)[0])


def failed(exc: Exception) -> None:
    _pause["until"] = time.monotonic() + 900
    from app.audit.service import AuditService
    AuditService().log_warn(source="camera_vision", message=f"Bilderkennung auf dem eigenen PC ging nicht, 15 Minuten Pause: {type(exc).__name__}: {str(exc)[:120]}")


def compare(before: bytes, after: bytes) -> set[str]:
    """Was ist dazugekommen? Leer, wenn nichts, wenn der PC aus ist oder das Modell keine Bilder versteht."""
    if not before or not after or before == after or not ready():
        return set()
    try:
        out = {k for k, rx in _FOUND if rx.search(_ask(before, after))}
        if "vehicle" not in out and _FOUND[1][1].search(_ask(after, before)):
            out.add("vehicle")              # weggefahren
        return out
    except Exception as exc:  # noqa: BLE001 — die Bewegung steht schon im Protokoll
        failed(exc)
        return set()
