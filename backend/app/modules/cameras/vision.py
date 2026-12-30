"""Mensch, Fahrzeug oder Tier auf dem Kamerabild erkennen, mit dem Modell auf dem eigenen PC oder dem des Betreibers.

Mit eigenem PC bleiben die Bilder im Haus. Ohne ihn sieht das geteilte Modell (``brain/shared_llm.py``) sie an, aber nur von Kameras, die der
Besitzer dafür einzeln angekreuzt hat (``camera_configs.*.share_pictures``, von Haus aus aus). An andere Dienste gehen Bilder nie. Verglichen werden das Bild vor der Bewegung und das danach. Mit einem Bild allein wäre jede Bewegung ein
„Fahrzeug“, weil in der Einfahrt immer Autos stehen."""
from __future__ import annotations

import base64
import json
import re
import time
from typing import Any
from urllib import error, request

_ASK = ("Das sind zwei Bilder derselben Überwachungskamera, das erste kurz vorher, das zweite jetzt. Was ist im zweiten Bild neu dazugekommen oder steht "
        "an einer anderen Stelle: Mensch, Fahrzeug, Tier? Was in beiden Bildern gleich steht, zählt nicht. Antworte nur mit den zutreffenden Wörtern, "
        "sonst mit: nichts.")
_ALIVE = "Ist auf diesem Bild ein lebendes Tier zu sehen, zum Beispiel Hund, Katze, Vogel oder Igel? Antworte nur mit ja oder nein."
_FOUND = (("person", re.compile(r"\bmensch", re.IGNORECASE)), ("vehicle", re.compile(r"\bfahrzeug", re.IGNORECASE)), ("animal", re.compile(r"\btier", re.IGNORECASE)))
_logged = {"at": -1e9}


class Unreadable(ValueError):
    """Dieses eine Bild kann das Modell nicht öffnen. Das sagt nichts über die anderen."""


def _own() -> bool:
    from app.brain import home_llm
    return bool(home_llm.load().get("enabled"))


def shared(cfg: dict[str, Any]) -> set[str]:
    """Kameras, deren Bilder das Modell des Betreibers ansehen darf."""
    from app.brain import shared_llm
    section = cfg.get("cameras") or {}
    own = section.get("camera_configs") or {}
    allowed = {e for e in section.get("selected_entities") or [] if (own.get(e) or {}).get("share_pictures") is True}
    return allowed if allowed and shared_llm.load()["use"] != "aus" else set()


def wanted(cfg: dict[str, Any], camera: str = "") -> bool:
    """Sieht ein Modell die Bilder dieser Kamera an? Ohne ``camera``: irgendeiner."""
    if not (cfg.get("cameras") or {}).get("vision", True):
        return False
    if _own():
        return True
    allowed = shared(cfg)
    return camera in allowed if camera else bool(allowed)


def ask(parts: list[bytes | str], question: str, max_tokens: int) -> str:
    """Bilder (JPEG) und Text der Reihe nach, dann die Frage."""
    from app.brain import home_llm
    cfg = home_llm.load()
    own = bool(cfg.get("enabled"))
    content = [{"type": "text", "text": p} if isinstance(p, str) else {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(p).decode()}}
               for p in [*parts, question]]
    if not own:
        from app.brain import shared_llm
        try:
            return shared_llm.ask_pictures([{"role": "user", "content": content}], max_tokens)
        except shared_llm.PictureRefused as exc:
            if exc.status in (400, 413, 422):
                raise Unreadable(f"Status {exc.status}") from exc
            raise
    body = {"model": cfg["model"], "temperature": 0, "max_tokens": max_tokens, "reasoning_effort": "none", "messages": [{"role": "user", "content": content}]}
    req = request.Request(f"{cfg['url']}/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with request.urlopen(req, timeout=20) as resp:  # noqa: S310
            return str(json.loads(resp.read().decode())["choices"][0]["message"]["content"] or "")
    except error.HTTPError as exc:
        if exc.code == 400:
            raise Unreadable("Bild nicht lesbar") from exc
        raise


def _ask(before: bytes, after: bytes) -> str:
    return ask(["Bild 1:", before, "Bild 2:", after], _ASK, 30)


def ready() -> bool:
    from app.brain import home_llm
    return not _own() or bool(home_llm.status(start_load=False)[0])


def failed(exc: Exception) -> None:
    """Nur vermerken, höchstens stündlich. Eine Pause gibt es nicht: Am 29.12.2026 hielt ein einziges kaputtes Standbild 15 Minuten lang alle
    anderen auf. Was liegen bleibt, holt ``story.catch_up`` alle zwei Minuten nach."""
    if not _own():                          # der PC des Betreibers ist oft einfach aus: kein Fehler dieser Erika, ``catch_up`` holt es nach
        return
    if time.monotonic() - _logged["at"] < 3600:
        return
    _logged["at"] = time.monotonic()
    from app.audit.service import AuditService
    AuditService().log_warn(source="camera_vision", message=f"Bilderkennung auf dem eigenen PC ging nicht: {type(exc).__name__}: {str(exc)[:120]}")


def compare(before: bytes, after: bytes) -> set[str]:
    """Was ist dazugekommen? Leer, wenn nichts, wenn der PC aus ist oder das Modell keine Bilder versteht."""
    if not before or not after or before == after or not ready():
        return set()
    try:
        out = {k for k, rx in _FOUND if rx.search(_ask(before, after))}
        if "animal" in out and "ja" not in ask([after], _ALIVE, 8).lower():
            out.discard("animal")           # am 28.12.2026 war ein Auto mit offener Klappe auch ein Tier
        if "vehicle" not in out and _FOUND[1][1].search(_ask(after, before)):
            out.add("vehicle")              # weggefahren
        return out
    except Exception as exc:  # noqa: BLE001 — die Bewegung steht schon im Protokoll
        failed(exc)
        return set()
