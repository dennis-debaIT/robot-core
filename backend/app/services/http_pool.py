"""Gemeinsamer HTTP-Verbindungspool (Keep-Alive) für Sync Server und Home Assistant.

urllib.request.urlopen öffnet für jeden Request eine neue TCP- (und ggf. TLS-)
Verbindung inkl. DNS-Lookup und schließt sie danach sofort wieder. Bei den
Poll-Loops und Display-Abfragen waren das hunderte neue Verbindungen pro
Minute. Hier leiht sich ein Request eine freie Verbindung aus dem Pool und
gibt sie danach zurück.

Thread-sicher: Eine Verbindung wird immer nur von einem Thread gleichzeitig
benutzt; der Pool selbst ist per Lock geschützt.
"""
from __future__ import annotations

import http.client
import ssl
import threading
import time
from urllib.parse import urlsplit


class HTTPError(Exception):
    """HTTP-Status >= 400."""

    def __init__(self, code: int, reason: str, body: bytes = b"") -> None:
        super().__init__(f"HTTP {code} {reason}")
        self.code = code
        self.reason = reason
        self.body = body


# uvicorn (Sync Server) und aiohttp (Home Assistant) schließen Leerlauf-
# Verbindungen nach wenigen Sekunden. Ältere Verbindungen gar nicht erst
# wiederverwenden, um nicht genau dann auf eine geschlossene zu senden.
IDLE_MAX_SECONDS = 4.0
# Gelegentlich bleibt ein Verbindungsaufbau hängen, der nächste klappt sofort (Dez. 2026 gemessen).
CONNECT_FIRST_S = 3.0
MAX_IDLE_PER_HOST = 4

_lock = threading.Lock()
_idle: dict[tuple, list[tuple[http.client.HTTPConnection, float]]] = {}


def _acquire(key: tuple, timeout: float, context: ssl.SSLContext | None) -> tuple[http.client.HTTPConnection, bool]:
    now = time.monotonic()
    stale: list[http.client.HTTPConnection] = []
    conn: http.client.HTTPConnection | None = None
    with _lock:
        idle = _idle.get(key) or []
        while idle:
            candidate, last_used = idle.pop()  # LIFO: die zuletzt benutzte ist am "wärmsten"
            if now - last_used <= IDLE_MAX_SECONDS:
                conn = candidate
                break
            stale.append(candidate)
        stale.extend(c for c, ts in idle if now - ts > IDLE_MAX_SECONDS)
        idle[:] = [(c, ts) for c, ts in idle if now - ts <= IDLE_MAX_SECONDS]
    for c in stale:
        c.close()
    if conn is not None:
        conn.timeout = timeout
        if conn.sock is not None:
            conn.sock.settimeout(timeout)
        return conn, True
    return _fresh(key, timeout, context)


def _fresh(key: tuple, timeout: float, context: ssl.SSLContext | None) -> tuple[http.client.HTTPConnection, bool]:
    scheme, host, port = key[0], key[1], key[2]
    if scheme == "https":
        return http.client.HTTPSConnection(host, port, timeout=timeout, context=context), False
    return http.client.HTTPConnection(host, port, timeout=timeout), False


def _release(key: tuple, conn: http.client.HTTPConnection) -> None:
    with _lock:
        idle = _idle.setdefault(key, [])
        if len(idle) < MAX_IDLE_PER_HOST:
            idle.append((conn, time.monotonic()))
            return
    conn.close()


def close_pool() -> None:
    """Alle Leerlauf-Verbindungen schließen."""
    with _lock:
        conns = [c for idle in _idle.values() for c, _ in idle]
        _idle.clear()
    for c in conns:
        c.close()


def _connect(key: tuple, conn: http.client.HTTPConnection, timeout: float, context: ssl.SSLContext | None) -> http.client.HTTPConnection:
    """Baut die Verbindung auf, bei Zeitüberschreitung ein zweites Mal. Gesendet ist hier noch nichts,
    ein Befehl kann dadurch also nie doppelt ankommen."""
    conn.timeout = min(timeout, CONNECT_FIRST_S)
    try:
        conn.connect()
    except TimeoutError:
        conn.close()
        conn, _ = _fresh(key, timeout, context)
        conn.connect()
    if conn.sock is not None:
        conn.sock.settimeout(timeout)
    conn.timeout = timeout
    return conn


def request(
    method: str,
    url: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 8,
    context: ssl.SSLContext | None = None,
) -> tuple[int, http.client.HTTPMessage, bytes]:
    """Führt einen HTTP-Request über eine (wiederverwendete) Pool-Verbindung aus.

    Gibt (status, headers, body) zurück; wirft HTTPError bei Status >= 400.
    `context` gilt nur für https (None = Standard mit Zertifikatsprüfung).
    War eine wiederverwendete Verbindung inzwischen serverseitig geschlossen,
    wird genau einmal mit einer frischen Verbindung wiederholt.
    """
    parts = urlsplit(url)
    scheme = parts.scheme or "https"
    host = parts.hostname or ""
    port = parts.port or (443 if scheme == "https" else 80)
    target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    if scheme == "https" and context is None:
        context = _default_context()
    # Verbindungen mit unterschiedlicher TLS-Konfiguration nie mischen
    key = (scheme, host, port, id(context) if scheme == "https" else None)

    for attempt in (0, 1):
        conn, reused = _acquire(key, timeout, context)
        try:
            if not reused:
                conn = _connect(key, conn, timeout, context)
            conn.request(method, target, body=body, headers=headers or {})
            resp = conn.getresponse()
            data = resp.read()
        except (ConnectionError, http.client.BadStatusLine, http.client.CannotSendRequest):
            conn.close()
            if reused and attempt == 0:
                continue
            raise
        except BaseException:
            conn.close()
            raise
        if resp.will_close:
            conn.close()
        else:
            _release(key, conn)
        if resp.status >= 400:
            raise HTTPError(resp.status, resp.reason, data)
        return resp.status, resp.headers, data
    raise ConnectionError("unreachable")  # pragma: no cover


_default_ctx: ssl.SSLContext | None = None


def _default_context() -> ssl.SSLContext:
    global _default_ctx
    if _default_ctx is None:
        _default_ctx = ssl.create_default_context()
    return _default_ctx
