"""Sprachausgabe, die schon spielt, während der Rest noch entsteht.

Bis zum 28.12.2026 wartete das Display auf die fertige Tondatei (0,9 bis 2,2 s). Jetzt meldet es den Text mit ``start`` an
und spielt ``read`` ab: Die Online-Stimme liefert die ersten Stücke deutlich früher. Oft gesagte Sätze bleiben im Speicher."""
from __future__ import annotations

import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator
from typing import Any

KEEP_S = 180
_MAX_JOBS, _MAX_CACHE, _MAX_CACHED_TEXT = 40, 150, 160
_jobs: OrderedDict[str, "Job"] = OrderedDict()
_cache: OrderedDict[tuple, tuple[bytes, str]] = OrderedDict()
_lock = threading.Lock()


class Job:
    def __init__(self, media: str) -> None:
        self.media, self.at = media, time.monotonic()
        self.chunks: list[bytes] = []
        self.done, self.failed = False, False
        self.ready = threading.Condition()

    def add(self, data: bytes) -> None:
        with self.ready:
            self.chunks.append(data)
            self.ready.notify_all()

    def finish(self, failed: bool = False) -> None:
        with self.ready:
            self.done, self.failed = True, failed
            self.ready.notify_all()


def _run(job: Job, tts: Any, text: str, key: tuple) -> None:
    try:
        for data in tts.pieces(text):
            job.add(data)
        if not job.chunks:
            raise RuntimeError("keine Audiodaten")
    except Exception as exc:  # noqa: BLE001 — das Display versucht es dann auf dem alten Weg
        job.finish(failed=True)
        from app.audit.service import AuditService
        AuditService().log_warn(source="tts", message=f"Sprachausgabe abgebrochen: {type(exc).__name__}: {exc}")
        return
    job.finish()
    if len(text) <= _MAX_CACHED_TEXT:
        with _lock:
            _cache[key] = (b"".join(job.chunks), job.media)
            while len(_cache) > _MAX_CACHE:
                _cache.popitem(last=False)


def start(tts: Any, text: str) -> str:
    """Nimmt den Text an, beginnt sofort und gibt die Nummer zum Abspielen zurück."""
    key = (*tts.voice_key(), text)
    job_id = secrets.token_urlsafe(12)
    with _lock:
        hit = _cache.get(key)
        if hit:
            _cache.move_to_end(key)
        job = Job(hit[1] if hit else tts.media_type())
        now = time.monotonic()
        for old in [k for k, j in _jobs.items() if now - j.at > KEEP_S]:
            del _jobs[old]
        while len(_jobs) >= _MAX_JOBS:
            _jobs.popitem(last=False)
        _jobs[job_id] = job
    if hit:
        job.add(hit[0])
        job.finish()
    else:
        threading.Thread(target=_run, args=(job, tts, text, key), daemon=True).start()
    return job_id


def get(job_id: str, wait_s: float = 12.0) -> Job | None:
    """Der Auftrag, sobald das erste Stück da ist. None: unbekannt, fehlgeschlagen oder zu langsam."""
    with _lock:
        job = _jobs.get(job_id)
    if job is None:
        return None
    with job.ready:
        job.ready.wait_for(lambda: job.chunks or job.done, wait_s)
    return job if job.chunks else None


def read(job: Job) -> Iterator[bytes]:
    n = 0
    while True:
        with job.ready:
            if not job.ready.wait_for(lambda: len(job.chunks) > n or job.done, 15):
                return
            fresh = job.chunks[n:]
            if not fresh:
                return
        n += len(fresh)
        yield b"".join(fresh)
