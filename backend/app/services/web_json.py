"""JSON aus dem Internet holen, mit kurzen Versuchen statt einem langen.

Bei Open-Meteo blieb am 27.12.2026 jeder vierte Verbindungsaufbau hängen, die übrigen brauchten 0,05 Sekunden.
Ein Versuch mit 6 Sekunden scheiterte dann nach 6 Sekunden; ein zweiter nach einer Sekunde klappt fast immer."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

TRIES = (1.2, 1.5, 3.0, 6.0)          # Sekunden; der letzte Versuch lässt auch langsamen Leitungen Zeit


def _again(exc: Exception) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code >= 500          # 4xx wird beim zweiten Mal nicht besser
    reason = getattr(exc, "reason", exc)
    return isinstance(reason, (TimeoutError, ConnectionError)) or "timed out" in str(reason).lower()


def get_json(url: str, headers: dict[str, str] | None = None, tries: tuple[float, ...] = TRIES) -> Any:
    """Wirft den Fehler des letzten Versuchs."""
    for i, timeout in enumerate(tries):
        try:
            req = urllib.request.Request(url, headers=headers or {"User-Agent": "robot-core/0.2"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
                return json.loads(resp.read().decode())
        except Exception as exc:  # noqa: BLE001
            if i == len(tries) - 1 or not _again(exc):
                raise
    raise RuntimeError("keine Versuche")
