"""Hängende Verbindungsaufbauten nach kurzer Zeit neu versuchen.

An manchen Anschlüssen (gemessen am 23.12.2026: etwa jeder achte Versuch über IPv4) bleibt der
Aufbau einer https-Verbindung einfach stehen, der nächste klappt sofort. Bisher wartete Erika dann
die volle Zeit und meldete „Wetter nicht erreichbar“. Es geht nur um den Aufbau (TCP und TLS):
Gesendet ist da noch nichts, ein zweiter Versuch kann also nichts doppelt auslösen.
"""
from __future__ import annotations

import http.client
import socket

FIRST_TRY_S = 1.5
_original = None


def install() -> None:
    """Gilt für alles, was ``http.client`` nutzt (auch ``urllib``). Mehrfach aufrufbar."""
    global _original
    if _original is not None:
        return
    _original = http.client.HTTPSConnection.connect
    http.client.HTTPSConnection.connect = _connect  # type: ignore[method-assign]


def _waits(total: float | None) -> list[float | None]:
    """Wartezeiten der Versuche; zusammen nie länger als vorgegeben."""
    if total is None:
        return [FIRST_TRY_S, FIRST_TRY_S, None]
    if total >= 3 * FIRST_TRY_S:
        return [FIRST_TRY_S, FIRST_TRY_S, total - 2 * FIRST_TRY_S]
    return [total / 2, total / 2]


def _connect(self: http.client.HTTPSConnection) -> None:
    total = self.timeout
    unlimited = total is None or total is socket._GLOBAL_DEFAULT_TIMEOUT  # type: ignore[attr-defined]
    waits = _waits(None if unlimited else total)
    try:
        for n, wait in enumerate(waits, 1):
            self.timeout = total if wait is None else wait
            try:
                _original(self)
                break
            except (TimeoutError, ConnectionResetError):
                # Nicht self.close(): das setzt den Zustand der laufenden Anfrage zurück („ResponseNotReady“)
                stuck, self.sock = self.sock, None
                if stuck is not None:
                    stuck.close()
                if n == len(waits):
                    raise
    finally:
        self.timeout = total
    if self.sock is not None:
        self.sock.settimeout(None if unlimited else total)
