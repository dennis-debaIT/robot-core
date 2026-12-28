"""Bilder zu Rezepten: Dateien neben der Datenbank, im Rezept oder im Haushaltseintrag (``mark``) steht nur die Kennung.

Die Kennung ist der Anfang der SHA-256 der Datei, ein Bild ändert sich also nie, ein neues hat eine neue Kennung. Zu jedem gibt es eine große
Fassung (``full``) und eine kleine für Listen (``thumb``); beide verkleinert das Handy, dabei fallen Ort und Aufnahmedaten weg. Erika holt alle
Bilder, die der Haushalt sieht, und bringt dem Sync-Server zurück, was ihm fehlt. Ein fehlendes Bild hält nie ein Rezept auf."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

from . import core, store

LIMIT = {"full": 600_000, "thumb": 80_000}
KEEP_S = 7 * 86400                      # so lange darf ein Bild ohne Rezept liegen, sein Dokument kommt vielleicht noch
RETRY_S, AGAIN_S = 60, 3600
_busy = threading.Lock()
_state = {"version": -1, "at": 0.0, "ok": False}
new = threading.Event()                 # ein Handy hat im Heimnetz ein Bild gebracht


def folder() -> Path:
    from app.database import db
    return Path(db.get_db_path()).parent / "kitchen_pictures"


def path(pid: str, size: str) -> Path:
    if size not in LIMIT or not core.PHOTO.match(pid):
        raise ValueError("Unbekanntes Bild")
    return folder() / f"{pid}-{size}.jpg"


def read(pid: str, size: str) -> bytes | None:
    try:
        return path(pid, size).read_bytes()
    except (OSError, ValueError):
        return None


def write(pid: str, size: str, data: bytes) -> None:
    """Wirft ``ValueError`` mit einem Satz für Menschen."""
    to = path(pid, size)
    if len(data) > LIMIT[size]:
        raise ValueError("Das Bild ist zu groß.")
    if not data.startswith(b"\xff\xd8\xff") or size == "full" and hashlib.sha256(data).hexdigest()[:32] != pid:
        raise ValueError("Das ist kein gültiges Bild.")
    if to.exists():
        return
    to.parent.mkdir(parents=True, exist_ok=True)
    tmp = to.with_suffix(f".{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    tmp.replace(to)


def used() -> set[str]:
    """Alle Bilder, auf die ein Rezept, ein Haushaltseintrag oder der Kochstand zeigt."""
    docs = [*store.recipes(), *store.docs("mark").values(), *((d.get("fixed") or {}) for d in store.docs("cook").values())]
    return {p for d in docs if isinstance(p := d.get("photo"), str) and core.PHOTO.match(p)}


def _http(method: str, rest: str, body: bytes | None = None, kind: str = "image/jpeg") -> bytes | None:
    from app.services import sync_service as s
    base, token = s.get_credentials()
    if not base or not token:
        return None
    try:
        return s._http_request(method, f"{base}/kitchen/{rest}", body, {"Authorization": f"Bearer {token}", "Content-Type": kind}, timeout=20)[2]
    except Exception:  # noqa: BLE001 — Bilder kommen beim nächsten Mal, der Abgleich der Rezepte meldet Störungen schon
        return None


def sync() -> bool:
    """Holt, was hier fehlt, und bringt, was dem Server fehlt. False = später noch einmal."""
    want = {(p, size) for p in used() for size in LIMIT}
    ok = True
    for pid, size in sorted(want, key=lambda x: x[1], reverse=True):               # erst alle kleinen
        if path(pid, size).exists():
            continue
        try:
            write(pid, size, _http("GET", f"picture/{pid}/{size}") or b"")
        except ValueError:
            ok = False
    here = sorted({p for p, _ in want if all(path(p, s).exists() for s in LIMIT)})
    if here:
        got = _http("POST", "pictures/missing", json.dumps({"ids": here[:1000]}).encode(), "application/json")
        try:
            missing = json.loads(got or b"")["missing"]
        except (ValueError, KeyError, TypeError):
            return False
        for pid in [p for p in missing if p in here]:
            for size in LIMIT:
                ok = _http("PUT", f"picture/{pid}/{size}", read(pid, size)) is not None and ok
    return ok


def work() -> None:
    """Läuft im Hintergrund: nach jeder Änderung an Rezepten, bei Fehlern jede Minute, sonst stündlich."""
    since = time.monotonic() - _state["at"]
    if not new.is_set() and _state["at"] and since < (AGAIN_S if _state["ok"] and _state["version"] == store.version else RETRY_S if not _state["ok"] else 0):
        return
    if not _busy.acquire(blocking=False):
        return
    try:
        new.clear()
        version = store.version
        ok = sync()
        _state.update(version=version, at=time.monotonic(), ok=ok)
    finally:
        _busy.release()


def sweep() -> int:
    """Räumt Bilder weg, zu denen es kein Rezept mehr gibt."""
    if not folder().is_dir():
        return 0
    keep, n = used(), 0
    for f in folder().iterdir():
        if f.name[:32] not in keep and time.time() - f.stat().st_mtime > KEEP_S:
            f.unlink(missing_ok=True)
            n += 1
    return n
