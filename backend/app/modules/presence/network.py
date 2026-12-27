"""Ist ein Gerät im Heimnetz? Ein leeres Paket genügt, dann fragt der Kernel selbst nach dem Gerät.

Schlafende Handys antworten oft nicht auf Ping, aber auf diese Nachfrage müssen sie reagieren, sonst wären sie nicht
erreichbar. Braucht das Host-Netzwerk (docker-compose: ``network_mode: host``) und keine besonderen Rechte."""
from __future__ import annotations

import socket
import time
from pathlib import Path

SETTLE_S = 10       # Kernel: 5 s warten, dann drei Nachfragen im Sekundenabstand
_ARP, _ROUTE = Path("/proc/net/arp"), Path("/proc/net/route")
_NONE = "00:00:00:00:00:00"


def table() -> dict[str, str]:
    """{Adresse: Gerätekennung}, nur Geräte, die gerade antworten."""
    out: dict[str, str] = {}
    try:
        lines = _ARP.read_text().splitlines()[1:]
    except OSError:
        return out
    for line in lines:
        f = line.split()
        if len(f) >= 4 and int(f[2], 16) & 0x2 and f[3] != _NONE:
            out[f[0]] = f[3].lower()
    return out


def gateway() -> str | None:
    try:
        for line in _ROUTE.read_text().splitlines()[1:]:
            f = line.split()
            if len(f) > 2 and f[1] == "00000000" and f[2] != "00000000":
                return ".".join(str(b) for b in reversed(bytes.fromhex(f[2])))
    except (OSError, ValueError):
        pass
    return None


def ask(addresses: list[str], settle: float = SETTLE_S) -> dict[str, str]:
    """Geräte anstoßen, kurz warten, dann nachsehen, wer da ist."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        for a in addresses:
            try:
                s.sendto(b"", (a, 9))
            except OSError:
                pass
    time.sleep(settle)
    return table()
