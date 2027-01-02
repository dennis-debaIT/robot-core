"""Home Assistant mitsichern, gegen ein nachgebautes Home Assistant und einen nachgebauten Sync-Server."""
from __future__ import annotations

import hashlib
import json
import re
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.services import backup_service, ha_backup as B

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
TAR = b"\x00\x01tar-inhalt\r\n" * 90_000


class World:
    """Beide Gegenstellen an einem Port."""

    def __init__(self):
        self.backups = {"alt": {"backup_id": "alt", "name": "Automatic backup"}}
        self.agents, self.sent, self.stored, self.meta, self.fail_upload = ["hassio.local"], [], None, None, False

    def ws(self, cmd):
        self.sent.append(cmd)
        what = cmd["type"]
        if what == "backup/agents/info":
            return {"agents": [{"agent_id": a} for a in self.agents]}
        if what == "backup/info":
            return {"state": "idle", "backups": list(self.backups.values())}
        if what == "backup/generate":
            self.backups["neu"] = {"backup_id": "neu", "name": cmd["name"], "homeassistant_version": "2026.12.2", "homeassistant_included": True,
                                   "database_included": False, "addons": [{"slug": "core_mosquitto"}], "folders": ["ssl"]}
            return {"backup_job_id": "x"}
        if what == "backup/details":
            return {"backup": self.backups.get(cmd["backup_id"])}
        if what == "backup/delete":
            self.backups.pop(cmd["backup_id"])


@pytest.fixture
def world(temp_db, tmp_path, monkeypatch):
    w = World()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def answer(self, code, body):
            body = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

        def do_GET(self):
            if self.path.startswith("/api/backup/download/neu?agent_id="):
                return self.answer(200, TAR)
            if self.path == "/backup/ha/info":
                return self.answer(200, {"exists": True, **w.meta} if w.meta else {"exists": False})
            return self.answer(200, w.stored) if self.path == "/backup/ha" and w.stored else self.answer(404, {"detail": "Keine Sicherung vorhanden"})

        def do_POST(self):
            data = self.rfile.read(int(self.headers["Content-Length"]))
            if self.path.startswith("/api/backup/upload"):
                mark = re.search("boundary=(.+)", self.headers["Content-Type"])[1].encode()
                w.uploaded = data.split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n--" + mark + b"--", 1)[0]
                w.backups["zurueck"] = {**w.backups.get("neu", {}), "backup_id": "zurueck", "name": "Erika-Sicherung 1", "homeassistant_included": True,
                                        "database_included": False, "addons": [{"slug": "core_mosquitto"}], "folders": ["ssl"]}
                return self.answer(201, {"backup_id": "zurueck"})
            if w.fail_upload:
                return self.answer(507, {"detail": "Auf dem Server ist gerade zu wenig Platz"})
            w.stored = data
            w.meta = {"created_at": datetime.now(timezone.utc).isoformat(), "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                      "device": re.search(r"device=(\w+)", self.path)[1], "version": "2026.12.2"}
            self.answer(200, {"ok": True, "size_bytes": len(data)})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}"
    import urllib.request
    from app.services import sync_service
    monkeypatch.setattr(sync_service, "get_credentials", lambda: (url, "t"))
    monkeypatch.setattr(sync_service, "_SSL_CTX", None)
    monkeypatch.setattr(B, "_ws", w.ws)
    monkeypatch.setattr(B, "_ha_request", lambda path, **kw: urllib.request.Request(url + path, **kw))
    monkeypatch.setattr(B, "_tmp", lambda: tmp_path / "ha.tmp")
    monkeypatch.setattr(B.time, "sleep", lambda s: None)
    monkeypatch.setattr(backup_service, "_license_key", lambda: "ERIKA-TEST")
    w.tmp = tmp_path / "ha.tmp"
    yield w
    srv.shutdown()


def test_create_uploads_and_leaves_home_assistant_as_it_was(world):
    assert B.create() == len(TAR) and world.stored == TAR
    made = next(c for c in world.sent if c["type"] == "backup/generate")
    assert made["password"] == B.password() and made["include_all_addons"] and not made["include_database"]
    assert list(world.backups) == ["alt"] and not world.tmp.exists()
    assert B._state()["mine"] == "" and B._state()["last"]


def test_without_supervisor_no_addons(world):
    world.agents = ["backup.local", "cloud.cloud"]
    B.create()
    assert "include_all_addons" not in next(c for c in world.sent if c["type"] == "backup/generate")
    world.agents = []
    with pytest.raises(B.BackupError):
        B.create()


def test_failed_upload_is_told_and_cleaned_up(world):
    world.fail_upload = True
    B._job.update(running=True)
    B._run("create")
    assert "zu wenig Platz" in B._job["error"] and B._state()["error"] and list(world.backups) == ["alt"] and not world.tmp.exists() and not B._job["running"]


def test_restore_brings_back_exactly_what_is_inside(world):
    B.create()
    B.restore()
    assert world.uploaded == TAR
    cmd = world.sent[-1]
    assert cmd == {"type": "backup/restore", "backup_id": "zurueck", "agent_id": "hassio.local", "password": B.password(), "restore_homeassistant": True,
                   "restore_database": False, "restore_addons": ["core_mosquitto"], "restore_folders": ["ssl"]}
    world.meta["sha256"] = "falsch"
    with pytest.raises(B.BackupError, match="beschädigt"):
        B.restore()
    assert world.sent[-1]["type"] != "backup/restore" and not world.tmp.exists()


def test_key_depends_only_on_the_licence(world, monkeypatch):
    first = B.password()
    assert re.fullmatch(r"(?:[A-Z2-7]{4}-){6}[A-Z2-7]{4}", first) and first == B.password()
    monkeypatch.setattr(backup_service, "_license_key", lambda: "ANDERE")
    assert B.password() != first
    monkeypatch.setattr(backup_service, "_license_key", lambda: "")
    with pytest.raises(B.BackupError):
        B.password()


@pytest.fixture
def weekly(world, monkeypatch):
    from app.services.feature_service import FeatureService
    started = []
    monkeypatch.setattr(FeatureService, "has_feature", lambda self, f: True)
    monkeypatch.setattr(B, "start", started.append)
    world.started = started
    B._state(on=True)
    return world


def night(now=NOW):
    from app.services.situation_service import local_tz
    return now.astimezone(local_tz()).replace(hour=B.NIGHT_HOUR, minute=10)


def test_weekly_at_night(weekly):
    assert not B.auto(NOW)                                            # die erste Sicherung nicht mitten am Tag
    assert B.auto(night()) and weekly.started == ["create"]
    assert not B.auto(night() + timedelta(minutes=30))                # höchstens ein Versuch am Tag
    weekly.meta = {"created_at": night().isoformat(), "size_bytes": 1, "device": B.device()}
    assert not B.auto(night() + timedelta(days=3)) and B.auto(night() + timedelta(days=7))
    B._state(on=False, tried="", last="")
    assert not B.auto(night() + timedelta(days=30))


def test_never_replaces_the_backup_of_another_device(weekly):
    weekly.meta = {"created_at": "2026-10-01T00:00:00+00:00", "size_bytes": 1, "device": "anderes"}
    assert not B.auto(night()) and weekly.started == []
    B._state(adopted="2026-10-01T00:00:00+00:00")                     # hier zurückgespielt: jetzt gehört sie zu diesem Gerät
    assert B.auto(night())


def test_fault_only_after_three_weeks(world):
    from app.modules.faults import service as F
    from app.services import premium
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(premium, "has", lambda f: True)
        B._state(error="Der Sync-Server ist gerade nicht erreichbar.", last=(NOW - timedelta(days=10)).isoformat())
        assert F._backup({}, [], NOW) == []
        B._state(last=(NOW - timedelta(days=30)).isoformat())
        assert "Sync-Server" in F._backup({}, [], NOW)[0]["text"]
