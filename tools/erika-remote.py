#!/usr/bin/env python3
"""Fernwartung für Erikas im Feld (Techniker-Werkzeug).

Braucht Python 3.10+ mit ``websockets`` und ``cryptography``
(``pip install websockets cryptography``) und den Admin-Schlüssel des
Sync-Servers in der Umgebungsvariable ``ERIKA_ADMIN_KEY``.

    erika-remote.py list
        Alle Geräte mit Online-Status.

    erika-remote.py open <gerät>
        Admin-/Display-Seite und Display live lokal bereitstellen:
          https://localhost:8443/local-admin   (Admin, ohne PIN — gilt als Gerät selbst)
          https://localhost:8443/display       (eigene Display-Ansicht)
          chrome://inspect → localhost:9222    (das echte Display live, bedienbar)

    erika-remote.py forward <gerät> <ssh|web|devtools> <lokaler-port>
        Ein Ziel auf einen lokalen Port legen.

    erika-remote.py ssh <gerät>
        Als Support-Benutzer aufs Gerät: fragt das Support-Kennwort, holt ein
        SSH-Zertifikat (4 h, nur dieses Gerät, nur über den Tunnel) und
        verbindet. Kein Passwort auf dem Gerät nötig.

    ssh -o ProxyCommand="python erika-remote.py ssh-proxy <gerät>" <user>@erika
        SSH mit einem eigenen Konto des Geräts.

<gerät> = Geräte-ID oder eindeutiger Teil des Namens (siehe ``list``).
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import ssl
import sys
import urllib.request

SERVER = os.environ.get("ERIKA_REMOTE_SERVER", "erika.wdk-it.de:9000")
PINS = tuple(p.strip() for p in os.environ.get(
    "ERIKA_REMOTE_PINS", "0/W7WbFBEBExuStHMrJBsK73CTa9caEogH3sUoycqGc=").split(",") if p.strip())
CHUNK = 64 * 1024


def _key() -> str:
    k = os.environ.get("ERIKA_ADMIN_KEY", "").strip()
    if not k:
        sys.exit("ERIKA_ADMIN_KEY ist nicht gesetzt.")
    return k


def _ctx() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE      # selbstsigniert → Pinning unten
    return ctx


def _pin_of(der: bytes) -> str:
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    spki = x509.load_der_x509_certificate(der).public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(hashlib.sha256(spki).digest()).decode()


def _check_pin_sock(sslsock: ssl.SSLSocket | ssl.SSLObject) -> None:
    der = sslsock.getpeercert(binary_form=True)
    if not der or _pin_of(der) not in PINS:
        sys.exit("Schlüssel des Sync-Servers stimmt nicht — Abbruch (möglicher Angriff).")


def _get(path: str) -> dict:
    import http.client
    host, _, port = SERVER.partition(":")
    conn = http.client.HTTPSConnection(host, int(port or 443), context=_ctx(), timeout=15)
    conn.connect()
    _check_pin_sock(conn.sock)
    conn.request("GET", path, headers={"X-Admin-Key": _key()})
    r = conn.getresponse()
    body = r.read()
    if r.status != 200:
        sys.exit(f"Server: HTTP {r.status} {body[:200]!r}")
    return json.loads(body)


def _support_cert(device_id: str, pubkey: str) -> dict:
    """Mit dem Support-Kennwort anmelden und ein SSH-Zertifikat holen."""
    import getpass
    import http.client
    pw = os.environ.get("ERIKA_SUPPORT_PASSWORD") or getpass.getpass("Support-Kennwort: ")
    host, _, port = SERVER.partition(":")

    def call(path: str, body: dict, cookie: str = "") -> tuple[int, dict, str]:
        conn = http.client.HTTPSConnection(host, int(port or 443), context=_ctx(), timeout=30)
        conn.connect()
        _check_pin_sock(conn.sock)
        hdr = {"Content-Type": "application/json"}
        if cookie:
            hdr["Cookie"] = cookie
        conn.request("POST", path, body=json.dumps(body), headers=hdr)
        r = conn.getresponse()
        data = json.loads(r.read() or b"{}")
        return r.status, data, (r.getheader("Set-Cookie") or "").split(";", 1)[0]

    st, data, cookie = call("/support/login", {"password": pw})
    if st != 200:
        sys.exit(f"Anmeldung fehlgeschlagen: {data.get('detail', st)}")
    st, data, _ = call("/support/api/cert", {"device_id": device_id, "public_key": pubkey}, cookie)
    if st != 200:
        sys.exit(f"Kein Zertifikat: {data.get('detail', st)}")
    return data


def _ssh(device_id: str, extra: list[str]) -> None:
    import shutil
    import subprocess
    from pathlib import Path
    base = Path.home() / ".erika-remote"
    kdir = base / "keys" / device_id.replace(":", "_")
    kdir.mkdir(parents=True, exist_ok=True)
    key = kdir / "id_ed25519"
    for p in (key, key.with_name("id_ed25519.pub"), key.with_name("id_ed25519-cert.pub")):
        p.unlink(missing_ok=True)
    keygen = shutil.which("ssh-keygen") or sys.exit("ssh-keygen fehlt (OpenSSH-Client installieren).")
    subprocess.run([keygen, "-q", "-t", "ed25519", "-N", "", "-C", "erika-support", "-f", str(key)], check=True)
    cert = _support_cert(device_id, key.with_name("id_ed25519.pub").read_text().strip())
    key.with_name("id_ed25519-cert.pub").write_text(cert["certificate"] + "\n")
    print(f"Zertifikat gültig bis {cert['valid_until'][:16].replace('T', ' ')} UTC (Nr. {cert['serial']}).")
    proxy = f'"{sys.executable}" "{os.path.abspath(__file__)}" ssh-proxy {device_id}'
    cmd = [shutil.which("ssh") or "ssh", "-i", str(key), "-o", f"CertificateFile={key.with_name('id_ed25519-cert.pub')}",
           "-o", "IdentitiesOnly=yes", "-o", f"UserKnownHostsFile={base / 'known_hosts'}",
           "-o", "StrictHostKeyChecking=accept-new", "-o", f"HostKeyAlias=erika-{device_id}",
           "-o", f"ProxyCommand={proxy}", f"{cert['user']}@erika-{device_id}", *extra]
    try:
        raise SystemExit(subprocess.call(cmd))
    finally:
        for p in (key, key.with_name("id_ed25519.pub"), key.with_name("id_ed25519-cert.pub")):
            p.unlink(missing_ok=True)


def _resolve(device: str) -> str:
    devs = _get("/remote/devices")["devices"]
    exact = [d for d in devs if d["device_id"] == device]
    if exact:
        return device
    hits = [d for d in devs if device.lower() in (d["name"] or "").lower()]
    if len(hits) == 1:
        return hits[0]["device_id"]
    sys.exit(f"Gerät „{device}“ {'nicht eindeutig' if hits else 'nicht gefunden'} — siehe „list“.")


async def _open_ws(device_id: str, target: str):
    import websockets
    url = f"wss://{SERVER}/remote/connect/{device_id}/{target}"
    hdr = {"X-Admin-Key": _key()}
    try:
        ws = await websockets.connect(url, ssl=_ctx(), additional_headers=hdr, max_size=None, open_timeout=30)
    except TypeError:   # ältere websockets-Versionen
        ws = await websockets.connect(url, ssl=_ctx(), extra_headers=hdr, max_size=None, open_timeout=30)
    _check_pin_sock(ws.transport.get_extra_info("ssl_object"))
    return ws


async def _bridge(ws, reader: asyncio.StreamReader, write) -> None:
    async def up() -> None:
        while True:
            data = await reader.read(CHUNK)
            if not data:
                return
            await ws.send(data)

    async def down() -> None:
        async for msg in ws:
            await write(msg if isinstance(msg, bytes) else msg.encode())

    tasks = [asyncio.create_task(up()), asyncio.create_task(down())]
    _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for t in pending:
        t.cancel()
    await ws.close()


async def _forward(device_id: str, target: str, port: int) -> asyncio.base_events.Server:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            ws = await _open_ws(device_id, target)
        except Exception as exc:  # noqa: BLE001
            print(f"[{target}] Verbindung fehlgeschlagen: {exc}", file=sys.stderr)
            writer.close()
            return

        async def write(b: bytes) -> None:
            writer.write(b)
            await writer.drain()

        try:
            await _bridge(ws, reader, write)
        finally:
            writer.close()

    return await asyncio.start_server(handle, "127.0.0.1", port)


async def _ssh_proxy(device_id: str) -> None:
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin.buffer)
    ws = await _open_ws(device_id, "ssh")
    out = sys.stdout.buffer

    async def write(b: bytes) -> None:
        out.write(b)
        out.flush()

    await _bridge(ws, reader, write)


def main() -> None:
    p = argparse.ArgumentParser(description="Erika-Fernwartung")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    o = sub.add_parser("open"); o.add_argument("device")
    o.add_argument("--web-port", type=int, default=8443); o.add_argument("--devtools-port", type=int, default=9222)
    f = sub.add_parser("forward"); f.add_argument("device"); f.add_argument("target", choices=["ssh", "web", "devtools"])
    f.add_argument("port", type=int)
    s = sub.add_parser("ssh-proxy"); s.add_argument("device")
    sh = sub.add_parser("ssh"); sh.add_argument("device"); sh.add_argument("command", nargs=argparse.REMAINDER)
    a = p.parse_args()

    if a.cmd == "list":
        for d in _get("/remote/devices")["devices"]:
            mark = "ONLINE " if d["online"] else "offline"
            print(f"{mark}  {d['device_id']:<20} {d['name'][:28]:<28} {d['edition']:<9} {d['version']:<10} zuletzt {d['last_seen'][:16]}")
        return
    device_id = _resolve(a.device)
    if a.cmd == "ssh":
        _ssh(device_id, a.command)
        return
    if a.cmd == "ssh-proxy":
        asyncio.run(_ssh_proxy(device_id))
        return

    async def serve() -> None:
        servers = []
        if a.cmd == "open":
            servers.append(await _forward(device_id, "web", a.web_port))
            servers.append(await _forward(device_id, "devtools", a.devtools_port))
            print(f"Admin:        https://localhost:{a.web_port}/local-admin")
            print(f"Display:      https://localhost:{a.web_port}/display")
            print(f"Display live: chrome://inspect → Configure → localhost:{a.devtools_port}")
        else:
            servers.append(await _forward(device_id, a.target, a.port))
            print(f"{a.target} von {device_id} liegt auf 127.0.0.1:{a.port}")
        print("Strg+C beendet.")
        await asyncio.gather(*(s.serve_forever() for s in servers))

    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
