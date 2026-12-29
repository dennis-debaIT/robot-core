"""Bilder zum Kameraprotokoll: wer oder was war da?

Jeder Hersteller liefert etwas anderes, deshalb mehrere Quellen, die beste gewinnt:

1. ``clip``  – Aufnahme der Ring-Cloud (Ring-Integration ``video_url``, ring-mqtt ``recordingUrl``). In der Ring-Kennung steckt die
   Aufnahmezeit, so passt sie sicher zum Eintrag. Daraus die Einzelbilder, auf denen sich am meisten vom Hintergrund abhebt.
2. ``event`` – fertiges Ereignisbild als ``image.``-Entität, deren Zustand die Aufnahmezeit ist (Frigate, Eufy, DoorBird, EZVIZ …).
3. ``still`` – Standbild der Kamera. Mit Aufnahmezeit (ring-mqtt) das letzte davor und das erste danach, sonst sofort und noch ein paar Mal
   kurz darauf (Reolink, UniFi, Hikvision, ONVIF, Tapo …). Ändert sich das Bild nicht, ist es ein altes (Blink, Akkukameras) und zählt erst,
   wenn ein neues kommt.

Alles bleibt auf dieser Erika unter ``/data/kamerabilder`` und verschwindet nach ``events.KEEP_DAYS`` mit dem Eintrag. Von Haus aus aus
(``cameras.pictures``): Besucher und Gehweg darf nicht jeder aufzeichnen. Ausschalten löscht die Bilder."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib import request

from . import events as E

WIDTH, SMALL = 1280, 320
PER_CLIP, MAX_PER_EVENT = 4, 10
CLIP_WAIT_S, CLIP_NEAR_S = 300, 30
MAX_CLIP_BYTES, MAX_TOTAL_BYTES = 60 * 1024 * 1024, 600 * 1024 * 1024
STILLS_AT = (2, 5, 10)              # Sekunden nach dem ersten Bild
RANK = {"still": 0, "event": 1, "clip": 2}
_work = threading.Lock()            # nur eine Umrechnung zur Zeit, Erika läuft auch auf kleinen Rechnern
_busy: dict[int, int] = {}          # Einträge, zu denen noch Bilder kommen
_last: dict[int, list[float]] = {}  # Eintrag → Zeitpunkte der schon gesuchten Aufnahmen
_swept = {"at": -1e9}


def wanted(cfg: dict[str, Any]) -> bool:
    return bool((cfg.get("cameras") or {}).get("pictures"))


def folder() -> Path:
    from app.database.db import get_db_path
    return Path(get_db_path()).parent / "kamerabilder"


# ── Speicher ────────────────────────────────────────────────────────────────

def _table(conn: Any) -> None:
    E._table(conn)
    conn.execute("CREATE TABLE IF NOT EXISTS camera_pictures (id INTEGER PRIMARY KEY AUTOINCREMENT, event_id INTEGER NOT NULL, taken_at TEXT NOT NULL, "
                 "source TEXT NOT NULL, main INTEGER NOT NULL DEFAULT 0, bytes INTEGER NOT NULL DEFAULT 0)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_camera_pictures ON camera_pictures(event_id)")


def _file(picture_id: int, small: bool = False) -> Path:
    return folder() / f"{int(picture_id)}{'_klein' if small else ''}.jpg"


def _drop(conn: Any, ids: list[int]) -> None:
    for i in ids:
        for small in (False, True):
            _file(i, small).unlink(missing_ok=True)
        conn.execute("DELETE FROM camera_pictures WHERE id=?", (i,))


def save(event_id: int, source: str, shots: list[tuple[datetime, bytes, bytes, bool]]) -> int:
    """(Aufnahmezeit, groß, klein, bestes Bild). Eine bessere Quelle ersetzt die schlechtere, dieselbe Aufnahme zählt nur einmal."""
    from app.database.db import get_connection
    with get_connection() as conn:
        _table(conn)
        if not shots or not conn.execute("SELECT 1 FROM camera_events WHERE id=?", (event_id,)).fetchone():
            return 0
        have = conn.execute("SELECT id, source, taken_at FROM camera_pictures WHERE event_id=?", (event_id,)).fetchall()
        if any(RANK.get(r["source"], 0) > RANK[source] for r in have):
            return 0
        known = {r["taken_at"] for r in have if r["source"] == source}
        if source == "clip" and all(E._iso(s[0]) in known for s in shots):
            return len(shots)
        worse = [r["id"] for r in have if RANK.get(r["source"], 0) < RANK[source]]
        room = MAX_PER_EVENT - (len(have) - len(worse))
        folder().mkdir(parents=True, exist_ok=True)
        done = 0
        for at, big, small, main in shots[:max(0, room)]:
            cur = conn.execute("INSERT INTO camera_pictures(event_id, taken_at, source, main, bytes) VALUES (?,?,?,?,?)",
                               (event_id, E._iso(at), source, int(main), len(big) + len(small)))
            _file(cur.lastrowid).write_bytes(big)
            _file(cur.lastrowid, True).write_bytes(small)
            done += 1
        if done:
            _drop(conn, worse)
    return done


def of(event_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    """Bilder je Eintrag in der Reihenfolge der Aufnahme."""
    from app.database.db import get_connection
    out: dict[int, list[dict[str, Any]]] = {}
    seen: set[tuple[int, str, str]] = set()
    with get_connection() as conn:
        _table(conn)
        for start in range(0, len(event_ids), 400):
            part = event_ids[start:start + 400]
            for r in conn.execute(f"SELECT id, event_id, taken_at, source, main FROM camera_pictures WHERE event_id IN ({','.join('?' * len(part))}) ORDER BY taken_at, id", part):
                if (r["event_id"], r["source"], r["taken_at"]) in seen and r["source"] == "clip":
                    continue                # am 29.12.2026 mehrfach gespeichert
                seen.add((r["event_id"], r["source"], r["taken_at"]))
                out.setdefault(r["event_id"], []).append({"id": r["id"], "at": E.parse_time(r["taken_at"]), "main": bool(r["main"])})
    return out


def attach(items: list[dict[str, Any]], tz: Any) -> list[dict[str, Any]]:
    """Den Einträgen der Ansicht ihre Bilder dazulegen. ``preview``: das Bild für die kleine Vorschau."""
    found = of([int(i["id"]) for i in items])
    for item in items:
        got = found.get(int(item["id"])) or []
        item["pictures"] = [{"id": p["id"], "time": f"{p['at'].astimezone(tz):%H:%M:%S}"} for p in got]
        item["preview"] = next((p["id"] for p in got if p["main"]), got[0]["id"]) if got else None
        item["pending"] = not got and int(item["id"]) in _busy
    return items


def load(picture_id: int, small: bool = False) -> bytes | None:
    """Nur, solange der Eintrag dazu noch im Protokoll steht."""
    from app.database.db import get_connection
    with get_connection() as conn:
        _table(conn)
        if not conn.execute("SELECT 1 FROM camera_pictures p JOIN camera_events e ON e.id=p.event_id WHERE p.id=?", (picture_id,)).fetchone():
            return None
    try:
        return _file(picture_id, small).read_bytes()
    except OSError:
        return None


def sweep(cfg: dict[str, Any], force: bool = False) -> int:
    """Stündlich: Abgelaufenes, Verwaistes und alles über der Obergrenze löschen; ist die Funktion aus, alles."""
    from app.database.db import get_connection
    if not force and time.monotonic() - _swept["at"] < 3600:
        return 0
    _swept["at"] = time.monotonic()
    with get_connection() as conn:
        _table(conn)
        if not wanted(cfg):
            gone = [r["id"] for r in conn.execute("SELECT id FROM camera_pictures")]
        else:
            gone = [r["id"] for r in conn.execute(
                "SELECT p.id FROM camera_pictures p LEFT JOIN camera_events e ON e.id=p.event_id WHERE e.id IS NULL OR e.last_at < ?",
                (E._iso(datetime.now(timezone.utc) - timedelta(days=E.KEEP_DAYS)),))]
            total = 0
            for r in conn.execute("SELECT id, bytes FROM camera_pictures ORDER BY id DESC"):
                total += r["bytes"]
                if total > MAX_TOTAL_BYTES and r["id"] not in gone:
                    gone.append(r["id"])
        _drop(conn, gone)
        known = {str(r["id"]) for r in conn.execute("SELECT id FROM camera_pictures")}
    if folder().is_dir():
        for f in folder().glob("*.jpg"):
            if f.stem.removesuffix("_klein") not in known and time.time() - f.stat().st_mtime > 600:
                f.unlink(missing_ok=True)
    return len(gone)


# ── Umrechnen ───────────────────────────────────────────────────────────────

def _ffmpeg(args: list[str], data: bytes | None = None, timeout: int = 60) -> bytes:
    return subprocess.run(["nice", "-n", "15", "ffmpeg", "-v", "error", "-threads", "2", *args], input=data, capture_output=True, timeout=timeout, check=True).stdout


def shrink(data: bytes) -> tuple[bytes, bytes]:
    """(groß, klein) als JPEG. Kameras liefern bis zu 4K, so viel braucht niemand auf dem Handy."""
    def one(width: int, quality: int) -> bytes:
        return _ffmpeg(["-i", "pipe:0", "-frames:v", "1", "-vf", f"scale='min({width},iw)':-2", "-q:v", str(quality), "-f", "mjpeg", "pipe:1"], data)
    with _work:
        big, small = one(WIDTH, 5), one(SMALL, 7)
    if big[:2] != b"\xff\xd8" or small[:2] != b"\xff\xd8":
        raise ValueError("kein Bild")
    return big, small


_W, _H, _TILE, _FPS = 320, 180, 20, 2


def _activity(shots: list[bytes]) -> list[int]:
    """Wie viel sich je Bild vom Hintergrund abhebt, gezählt in Kacheln: Ein Mensch hinten im Garten füllt eine Kachel, Bildrauschen verteilt
    sich über alle. Kacheln, in denen ständig etwas flackert (Laub im Wind), zählen nur mit dem, was darüber hinausgeht."""
    half, cols = len(shots) // 2, _W // _TILE
    back = bytes(sorted(px)[half] for px in zip(*shots))
    counts = []
    for shot in shots:
        n = [0] * (cols * (_H // _TILE))
        for y in range(_H):
            row, base = y * _W, (y // _TILE) * cols
            for x, (a, b) in enumerate(zip(shot[row:row + _W], back[row:row + _W])):
                if a - b > 28 or b - a > 28:
                    n[base + x // _TILE] += 1
        counts.append(n)
    usual = [sorted(c)[half] for c in zip(*counts)]
    return [sum(more for c, u in zip(n, usual) if (more := c - 2 * u) >= 15) for n in counts]


def best_moments(raw: bytes, count: int = PER_CLIP) -> tuple[list[float], float]:
    """Die besten Sekunden der Aufnahme mit etwas Abstand und die allerbeste davon. ``raw``: Graustufenbilder hintereinander."""
    size = _W * _H
    shots = [raw[i:i + size] for i in range(0, len(raw) - size + 1, size)]
    if not shots:
        return [], 0.0
    score, apart = _activity(shots), max(3 * _FPS, len(shots) // 7)
    picked: list[int] = []
    for i in sorted(range(len(shots)), key=lambda i: (-score[i], i)):
        if len(picked) < count and score[i] > max(score) * 0.05 and all(abs(i - j) >= apart for j in picked):
            picked.append(i)
    if not picked:                                          # nichts bewegt sich: gleichmäßig verteilen
        step = max(1, len(shots) // count)
        picked = list(range(step // 2, len(shots), step))[:count]
    return [i / _FPS for i in sorted(picked)], picked[0] / _FPS


def frames(video: bytes, start: datetime) -> list[tuple[datetime, bytes, bytes, bool]]:
    out = []
    with _work, tempfile.NamedTemporaryFile(suffix=".mp4") as f:
        f.write(video)
        f.flush()
        moments, best = best_moments(_ffmpeg(["-i", f.name, "-an", "-vf", f"fps={_FPS},scale={_W}:{_H},format=gray", "-t", "90", "-f", "rawvideo", "pipe:1"]))
        for sec in moments:
            def shot(width: int, quality: int) -> bytes:
                return _ffmpeg(["-ss", f"{sec:.1f}", "-i", f.name, "-frames:v", "1", "-vf", f"scale='min({width},iw)':-2", "-q:v", str(quality), "-f", "mjpeg", "pipe:1"])
            big, small = shot(WIDTH, 5), shot(SMALL, 7)
            if big and small:
                out.append((start + timedelta(seconds=sec), big, small, sec == best))
    return out


# ── Quellen ─────────────────────────────────────────────────────────────────

def _get(setup: dict[str, Any], path: str) -> bytes:
    with request.urlopen(request.Request(setup["url"] + path, headers={"Authorization": f"Bearer {setup['token']}"}), timeout=10) as r:  # noqa: S310
        return r.read(12 * 1024 * 1024)


def _state(setup: dict[str, Any], entity_id: str) -> dict[str, Any]:
    return json.loads(_get(setup, f"/api/states/{entity_id}").decode())


def ring_time(video_id: Any) -> datetime | None:
    """Ring-Kennungen tragen in den oberen 32 Bit die Sekunde der Aufnahme."""
    try:
        sec = int(video_id) >> 32
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(sec, timezone.utc) if 1_500_000_000 < sec < 4_000_000_000 else None


def _find_clip(setup: dict[str, Any], cam: dict[str, Any], at: datetime) -> tuple[datetime, str] | None:
    for eid in cam["clips"]:
        a = _state(setup, eid).get("attributes") or {}
        url, taken = str(a.get("video_url") or a.get("recordingUrl") or ""), ring_time(a.get("last_video_id") or a.get("eventId"))
        if url.startswith("https://") and taken and abs((taken - at).total_seconds()) <= CLIP_NEAR_S:
            return taken, url
    return None


def _download(url: str) -> bytes:
    with request.urlopen(url, timeout=30) as r:  # noqa: S310 — nur https, die Adresse kommt aus Home Assistant
        data = r.read(MAX_CLIP_BYTES + 1)
    if len(data) > MAX_CLIP_BYTES:
        raise ValueError("Aufnahme zu groß")
    return data


async def _clip(setup: dict[str, Any], cam: dict[str, Any], event_id: int, at: datetime) -> None:
    """Ring gibt die Aufnahme erst frei, wenn sie fertig ist, das dauert meist eine bis zwei Minuten."""
    tries = 0
    for _ in range(CLIP_WAIT_S // 10 if cam["clips"] else 0):
        await asyncio.sleep(10)
        if tries >= 3:
            return
        try:
            found = await asyncio.to_thread(_find_clip, setup, cam, at)
            if found:
                tries += 1
                shots = await asyncio.to_thread(lambda: frames(_download(found[1]), found[0]))
                if await asyncio.to_thread(save, event_id, "clip", shots):
                    return
        except Exception as exc:  # noqa: BLE001 — Aufnahme noch nicht fertig oder Netz weg
            _complain("Aufnahme", exc)


async def _event_images(setup: dict[str, Any], cam: dict[str, Any], event_id: int, at: datetime) -> None:
    seen: set[str] = set()
    for _ in range(12 if cam["images"] else 0):
        await asyncio.sleep(5)
        for eid in cam["images"]:
            try:
                taken = E.parse_time((await asyncio.to_thread(_state, setup, eid)).get("state"))
                if eid in seen or not taken or taken < at - timedelta(seconds=5):
                    continue
                big, small = await asyncio.to_thread(lambda e=eid: shrink(_get(setup, f"/api/image_proxy/{e}")))
                await asyncio.to_thread(save, event_id, "event", [(taken, big, small, len(seen) == 0)])
                seen.add(eid)
            except Exception as exc:  # noqa: BLE001
                _complain("Ereignisbild", exc)
        if len(seen) == len(cam["images"]):
            return


async def _stills(setup: dict[str, Any], cam: dict[str, Any], event_id: int, at: datetime) -> None:
    path = f"/api/camera_proxy/{cam['image_entity']}"

    async def grab() -> bytes:
        return await asyncio.to_thread(_get, setup, path)

    async def keep(data: bytes, taken: datetime, main: bool) -> None:
        big, small = await asyncio.to_thread(shrink, data)
        await asyncio.to_thread(save, event_id, "still", [(taken, big, small, main)])
    now = lambda: datetime.now(timezone.utc)  # noqa: E731
    try:
        if cam["dated"]:
            before = None
            for _ in range(12):
                stamp = float(((await asyncio.to_thread(_state, setup, cam["image_entity"])).get("attributes") or {}).get("timestamp") or 0)
                data = await grab()
                if stamp >= at.timestamp():
                    if before:
                        await keep(before[1], datetime.fromtimestamp(before[0], timezone.utc), False)
                    await keep(data, datetime.fromtimestamp(stamp, timezone.utc), True)
                    return
                before = (stamp, data)
                await asyncio.sleep(5)
            return
        start, first = now(), await grab()
        if (now() - at).total_seconds() > 60:
            return                                          # zu spät dran, das Bild zeigt den Besuch nicht mehr
        kept, last = 0, first
        for wait in STILLS_AT:
            await asyncio.sleep(max(0.0, wait - (now() - start).total_seconds()))
            taken, data = now(), await grab()
            if data != last:
                if last is first and not kept and wait == STILLS_AT[0]:
                    await keep(first, start, False)         # es bewegt sich was: auch das erste Bild war frisch
                await keep(data, taken, kept == 0)
                kept, last = kept + 1, data
        for _ in range(0 if kept else 10):                  # Akkukameras reichen ihr Bild später nach
            await asyncio.sleep(6)
            data = await grab()
            if data != last:
                return await keep(data, now(), True)
    except Exception as exc:  # noqa: BLE001
        _complain("Standbild", exc)


_told: dict[str, float] = {}


def _complain(what: str, exc: Exception) -> None:
    """Höchstens einmal am Tag je Quelle, ohne Adresse (die der Aufnahme ist ein Zugang)."""
    if time.monotonic() - _told.get(what, -1e9) < 86400:
        return
    _told[what] = time.monotonic()
    from app.audit.service import AuditService
    AuditService().log_warn(source="camera_pictures", message=f"{what} zum Kameraprotokoll nicht bekommen: {type(exc).__name__}")


async def collect(setup: dict[str, Any], cam: dict[str, Any], event_id: int, at: datetime) -> None:
    """Alle Quellen gleichzeitig. Bei einem langen Besuch darf das mehrfach laufen, aber nicht für jede Meldung."""
    if not setup.get("pictures") or any(abs(at.timestamp() - t) < 45 for t in _last.get(event_id, ())):
        return
    if len(_last) > 200:
        _last.clear()
    first = event_id not in _last
    _last.setdefault(event_id, []).append(at.timestamp())
    _busy[event_id] = _busy.get(event_id, 0) + 1
    try:
        await asyncio.gather(_clip(setup, cam, event_id, at), *([_event_images(setup, cam, event_id, at), _stills(setup, cam, event_id, at)] if first else []))
    finally:
        _busy[event_id] -= 1
        if not _busy[event_id]:
            _busy.pop(event_id)
            from . import story
            try:
                await asyncio.to_thread(story.look, event_id)
            except Exception as exc:  # noqa: BLE001
                _complain("Beschreibung", exc)


def busy(event_id: int) -> bool:
    return event_id in _busy


# ── Weg zur App ─────────────────────────────────────────────────────────────

MAX_IDS = 24


def ids_from(value: Any) -> list[int]:
    out = [int(x) for x in str(value or "").split(",") if x.strip().isdigit() and len(x.strip()) < 12]
    return list(dict.fromkeys(out))[:MAX_IDS]


def bundle(ids: Any, small: bool) -> dict[str, Any]:
    """Mehrere Bilder auf einmal als ``{Kennung: base64}``. Nur mit Erika Plus und eingeschalteter Funktion."""
    import base64
    from app.services import premium
    from app.services.integration_config_service import IntegrationConfigService
    from app.modules.plus import receipts
    want = ids_from(ids)[:MAX_IDS if small else MAX_PER_EVENT]
    if want and min(want) > receipts.PICTURE_BASE:        # Belege nehmen denselben Weg zur App
        return {"pictures": {str(i): base64.b64encode(b).decode() for i in want if (b := receipts.picture(i, small))}}
    if not premium.has(E.FEATURE) or not wanted(IntegrationConfigService().get_config()):
        return {"pictures": {}}
    got = {i: load(i, small) for i in want}
    return {"pictures": {str(i): base64.b64encode(b).decode() for i, b in got.items() if b}}
