"""Cloud-Backup: stabiler Schlüssel aus dem Lizenzschlüssel (Format v2) und
Fallback auf die alten, tokengebundenen Backups (v1)."""
from __future__ import annotations

import io
import json
import sqlite3
import zipfile

import pytest

from app.services import backup_service as b

LK = "TEST-LIC-0001"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """Lizenzdatei, DB, Up-/Download und Token als Attrappen."""
    lic = tmp_path / "license.json"
    lic.write_text(json.dumps({"license_key": LK, "sync_device_token": "dev-old"}))
    db = tmp_path / "robot_core.db"
    c = sqlite3.connect(str(db))
    c.execute("CREATE TABLE t (v TEXT)")
    c.execute("INSERT INTO t VALUES ('original')")
    c.commit()
    c.close()
    store: dict[str, bytes] = {}
    token = {"v": "jwt-hour-1"}
    monkeypatch.setattr(b, "_license_path", lambda: lic)
    monkeypatch.setattr(b, "_db_path", lambda: db)
    monkeypatch.setattr(b, "_env_path", lambda: tmp_path / "missing.env")
    monkeypatch.setattr(b, "_upload", lambda data: store.__setitem__("blob", data))
    monkeypatch.setattr(b, "_download", lambda: store["blob"])
    monkeypatch.setattr(b, "_get_sync_token", lambda: token["v"])
    monkeypatch.setattr(b, "request_restart", lambda: None)
    monkeypatch.setattr(b, "_audit", lambda *a, **k: None)
    monkeypatch.delenv("SYNC_SERVER_TOKEN", raising=False)
    return {"lic": lic, "db": db, "store": store, "token": token}


def _db_value(db) -> str:
    c = sqlite3.connect(str(db))
    try:
        return c.execute("SELECT v FROM t").fetchone()[0]
    finally:
        c.close()


def _set_db_value(db, v: str) -> None:
    c = sqlite3.connect(str(db))
    c.execute("UPDATE t SET v=?", (v,))
    c.commit()
    c.close()


def test_v2_roundtrip_and_format_marker():
    payload = b.encrypt_backup(b"hallo", LK)
    assert payload.startswith(b"ERKB2:") and b.is_v2(payload)
    assert b.decrypt_backup(payload, LK, []) == b"hallo"
    assert b.decrypt_backup(payload, f"  {LK} ", []) == b"hallo"   # Leerzeichen egal
    with pytest.raises(ValueError):
        b.decrypt_backup(payload, "ANDERER-KEY", ["jwt-hour-1"])


def test_v1_payload_is_never_mistaken_for_v2():
    legacy = b._encrypt(b"alt", "tok")
    assert not b.is_v2(legacy)
    assert b.decrypt_backup(legacy, LK, ["falsch", "tok"]) == b"alt"
    with pytest.raises(ValueError):
        b.decrypt_backup(legacy, LK, ["falsch"])


def test_restore_after_token_change_uses_stable_key(env):
    """E-Mail-Login: JWT wechselt stündlich / neuer Geräte-Token nach Neu-Kopplung."""
    b.create_backup()
    assert env["store"]["blob"].startswith(b"ERKB2:")
    _set_db_value(env["db"], "kaputt")
    env["token"]["v"] = "jwt-hour-7"
    lic = json.loads(env["lic"].read_text())
    lic["sync_device_token"] = "dev-new"
    env["lic"].write_text(json.dumps(lic))
    b.restore_backup()
    assert _db_value(env["db"]) == "original"


def test_restore_legacy_backup_via_device_token(env):
    """Altes v1-Backup (mit Geräte-Token verschlüsselt), aktueller Token ist ein anderer."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("robot_core.db", b.snapshot_db(env["db"]))
    env["store"]["blob"] = b._encrypt(buf.getvalue(), "dev-old")
    _set_db_value(env["db"], "kaputt")
    env["token"]["v"] = "jwt-hour-3"
    b.restore_backup()
    assert _db_value(env["db"]) == "original"


def test_restore_wrong_license_key_keeps_readable_message(env):
    b.create_backup()
    lic = json.loads(env["lic"].read_text())
    lic["license_key"] = "FREMDE-LIZENZ"
    env["lic"].write_text(json.dumps(lic))
    with pytest.raises(RuntimeError, match="nicht entschlüsseln"):
        b.restore_backup()


def test_restore_legacy_unknown_token_keeps_old_message(env):
    env["store"]["blob"] = b._encrypt(b"x", "token-von-damals")
    with pytest.raises(RuntimeError, match="anderen Anmeldung"):
        b.restore_backup()


def test_without_license_key_falls_back_to_v1(env):
    env["lic"].write_text(json.dumps({"sync_device_token": "dev-old"}))
    b.create_backup()
    blob = env["store"]["blob"]
    assert not b.is_v2(blob)
    _set_db_value(env["db"], "kaputt")
    b.restore_backup()
    assert _db_value(env["db"]) == "original"


def test_license_json_not_restored_onto_other_hardware(env, monkeypatch):
    from app.services.license_service import LicenseService
    monkeypatch.setattr(LicenseService, "device_id", staticmethod(lambda: "pi-neu"))
    old = json.dumps({"license_key": LK, "device_id": "pi-alt", "sync_device_token": "dev-old"}).encode()
    assert b._should_restore_license(old) is False
    same = json.dumps({"license_key": LK, "device_id": "pi-neu"}).encode()
    assert b._should_restore_license(same) is True
    unbound = json.dumps({"license_key": LK, "device_id": ""}).encode()
    assert b._should_restore_license(unbound) is True
    env["lic"].unlink()
    assert b._should_restore_license(old) is True     # noch keine Lizenz hier
