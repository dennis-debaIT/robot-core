"""Backup/Restore über die SQLite-Backup-API, Aufräumen, Lizenz, PIN-Bremse."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from app.services import backup_service


def _make_db(path: Path, value: str) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE IF NOT EXISTS t (v TEXT)")
    conn.execute("DELETE FROM t")
    conn.execute("INSERT INTO t VALUES (?)", (value,))
    conn.commit()
    conn.close()


def test_snapshot_contains_uncheckpointed_wal(tmp_path):
    db = tmp_path / "live.db"
    _make_db(db, "a")
    # offene Verbindung mit Änderung, die nur im WAL steht
    keep = sqlite3.connect(str(db))
    keep.execute("PRAGMA wal_autocheckpoint=0")
    keep.execute("INSERT INTO t VALUES ('wal-only')")
    keep.commit()
    snap = backup_service.snapshot_db(db)
    keep.close()
    out = tmp_path / "snap.db"
    out.write_bytes(snap)
    rows = {r[0] for r in sqlite3.connect(str(out)).execute("SELECT v FROM t")}
    assert "wal-only" in rows


def test_restore_db_replaces_content_while_connection_open(tmp_path):
    live = tmp_path / "live.db"
    _make_db(live, "alt")
    other = tmp_path / "other.db"
    _make_db(other, "neu")
    reader = sqlite3.connect(str(live))
    backup_service.restore_db(other.read_bytes(), live)
    assert [r[0] for r in reader.execute("SELECT v FROM t")] == ["neu"]
    reader.close()
    assert sqlite3.connect(str(live)).execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_restore_db_rejects_garbage(tmp_path):
    live = tmp_path / "live.db"
    _make_db(live, "alt")
    with pytest.raises(Exception):
        backup_service.restore_db(b"kein sqlite" * 100, live)
    assert [r[0] for r in sqlite3.connect(str(live)).execute("SELECT v FROM t")] == ["alt"]


def test_request_restart_writes_requested_at(tmp_path, monkeypatch):
    flag = tmp_path / "update.flag"
    real_path = backup_service.Path
    monkeypatch.setattr(backup_service, "Path", lambda p: flag if p == "/update.flag" else real_path(p))
    backup_service.request_restart()
    assert "requested_at" in json.loads(flag.read_text())


def test_write_restore_env_refuses_directory(tmp_path, monkeypatch):
    d = tmp_path / "restore.env"
    d.mkdir()
    monkeypatch.setattr(backup_service, "_restore_env_path", lambda: d)
    assert backup_service.write_restore_env(b"A=1") is False
    d.rmdir()
    assert backup_service.write_restore_env(b"A=1") is True
    assert d.read_bytes() == b"A=1"


def test_prune_keeps_newest_auto_backups_only(tmp_path):
    from app.api.routers.system import _prune_pre_update_backups
    for i in range(14):
        (tmp_path / f"pre_update_20261201_{i:06d}.zip").write_bytes(b"x")
    (tmp_path / "erika_backup_20200101_000000.zip").write_bytes(b"manual")
    _prune_pre_update_backups(tmp_path, keep=10)
    left = sorted(p.name for p in tmp_path.glob("pre_update_*.zip"))
    assert len(left) == 10
    assert left[0] == "pre_update_20261201_000004.zip"
    assert (tmp_path / "erika_backup_20200101_000000.zip").exists()


def test_license_install_keeps_local_pairing(tmp_path, monkeypatch):
    from app.services import license_service as ls
    f = tmp_path / "license.json"
    f.write_text(json.dumps({"license_key": "K", "sync_device_token": "dev", "sync_email": "a@b"}))
    monkeypatch.setattr(ls, "_LICENSE_FILE", f)
    svc = ls.LicenseService()
    monkeypatch.setattr(svc, "verify", lambda lic: {"valid": True, "plan": "family"})
    svc.install({"license_key": "K", "plan": "family", "device_id": ""})
    saved = json.loads(f.read_text())
    assert saved["sync_device_token"] == "dev"
    assert saved["sync_email"] == "a@b"
    assert saved["plan"] == "family"


def test_pin_verify_locks_after_repeated_failures(monkeypatch):
    from app.api.routers import admin_pin
    monkeypatch.setattr(admin_pin, "_get_stored_hash", lambda conn: admin_pin._hash("1234"))
    monkeypatch.setattr(admin_pin, "_audit", lambda *a, **k: None)
    monkeypatch.setattr(admin_pin, "_fail_count", 0)
    monkeypatch.setattr(admin_pin, "_locked_until", 0.0)
    t = [1000.0]
    monkeypatch.setattr(admin_pin.time, "time", lambda: t[0])
    for _ in range(admin_pin._FAIL_FREE):
        assert admin_pin.verify_pin(admin_pin.PinBody(pin="0000")) == {"ok": False}
    # jetzt gesperrt – auch die richtige PIN wird nicht geprüft
    res = admin_pin.verify_pin(admin_pin.PinBody(pin="1234"))
    assert res["ok"] is False and res["locked"] is True and res["retry_after"] > 0
    t[0] += 31
    ok = admin_pin.verify_pin(admin_pin.PinBody(pin="1234"))
    assert ok["ok"] is True and ok.get("token")  # Erfolg liefert ein Sitzungs-Token
    assert admin_pin._fail_count == 0


def test_delete_person_removes_face_data():
    from app.database.db import get_connection, init_db
    from app.profile.service import PersonProfileService as ProfileService
    init_db()
    svc = ProfileService()
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO persons (name, created_at, updated_at) VALUES ('Testperson Gesicht', '2026-01-01', '2026-01-01')"
        )
        pid = cur.lastrowid
        conn.execute(
            "INSERT INTO person_face_descriptors (person_id, descriptor, created_at) VALUES (?, '[]', '2026-01-01')",
            (pid,),
        )
    assert svc.delete_person(pid)
    with get_connection() as conn:
        n = conn.execute("SELECT COUNT(*) FROM person_face_descriptors WHERE person_id = ?", (pid,)).fetchone()[0]
    assert n == 0
