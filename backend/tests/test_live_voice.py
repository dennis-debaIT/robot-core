"""Die Stimme läuft an, bevor alles fertig ist; gleiche Sätze kommen aus dem Speicher."""
from __future__ import annotations

import importlib
import threading

import pytest
from fastapi.testclient import TestClient

from app.voice import live


@pytest.fixture(autouse=True)
def clean():
    live._jobs.clear()
    live._cache.clear()


class Voice:
    def __init__(self, parts=(b"a", b"b"), gate=None, fail=False):
        self.parts, self.gate, self.fail, self.calls, self.voice = parts, gate, fail, 0, "Tanja"

    def voice_key(self):
        return ("edge_tts", self.voice)

    def media_type(self):
        return "audio/mpeg"

    def pieces(self, text):
        self.calls += 1
        for i, p in enumerate(self.parts):
            if i and self.gate:
                self.gate.wait(5)
            yield p
        if self.fail:
            raise RuntimeError("Leitung weg")


def test_first_piece_plays_before_the_rest_is_there():
    gate = threading.Event()
    job = live.get(live.start(Voice(gate=gate), "Guten Morgen."))
    sound = live.read(job)
    assert next(sound) == b"a" and not job.done
    gate.set()
    assert b"".join(sound) == b"b" and job.done


def test_same_sentence_comes_from_memory_but_not_with_another_voice():
    v = Voice()
    assert b"".join(live.read(live.get(live.start(v, "Licht an.")))) == b"ab"
    for _ in range(50):
        if live._cache:
            break
        threading.Event().wait(0.02)
    assert b"".join(live.read(live.get(live.start(v, "Licht an.")))) == b"ab" and v.calls == 1
    v.voice = "Katja"
    list(live.read(live.get(live.start(v, "Licht an."))))
    assert v.calls == 2


def test_failure_is_not_remembered(monkeypatch):
    monkeypatch.setattr("app.audit.service.AuditService.log_warn", lambda self, **k: None)
    assert live.get(live.start(Voice(parts=(), fail=True), "x")) is None
    assert live.get("gibtsnicht") is None and not live._cache
    job = live.get(live.start(Voice(parts=(b"a",), fail=True), "y"))
    assert b"".join(live.read(job)) == b"a" and not live._cache


def test_old_jobs_are_dropped():
    v = Voice()
    for i in range(60):
        live.start(v, f"Satz {i}")
    assert len(live._jobs) <= live._MAX_JOBS


def test_prepare_and_play_over_http(temp_db, monkeypatch):
    monkeypatch.setenv("ROBOT_TTS_PROVIDER", "mock")
    import app.database.db as db_module
    import app.main as main_module
    importlib.reload(db_module)
    importlib.reload(main_module)
    with TestClient(main_module.app) as client:
        made = client.post("/tts/prepare", json={"text": "Hallo Tobias"}).json()["id"]
        got = client.get(f"/tts/audio/{made}")
        assert got.status_code == 200 and got.content[:4] == b"RIFF" and got.headers["content-type"] == "audio/wav"
        assert client.get("/tts/audio/unbekannt").status_code == 404


def test_message_with_dass_speaks_to_the_person():
    T = importlib.import_module("app.skills.017_tell_person")
    assert T.parse("Sag Lina, dass sie den Tisch decken soll", ["Lina"]) == ("Lina", "Du sollst den Tisch decken.")
