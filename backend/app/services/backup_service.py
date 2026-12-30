"""Cloud-Backup Service.

Erstellt ein verschlüsseltes ZIP (robot_core.db + .env + license.json) und
lädt es zum Sync Server hoch (Schlüssel: siehe ``_stable_key``). Restore lädt
das ZIP herunter, entschlüsselt es, stellt die DB direkt wieder her und legt
restore.env für den update.sh-Watcher ab.
"""
from __future__ import annotations

import base64
import hashlib
import io
import os
import zipfile
from pathlib import Path


# ── Schlüssel ──────────────────────────────────────────────────────────────
#
# Format v1 (alt): Fernet-Token, Schlüssel = SHA-256(Sync-Token). Der Sync-Token
# ist bei E-Mail-Login ein stündlich wechselndes JWT und nach einer Neu-
# Kopplung ein neuer Geräte-Token — gerade auf einem NEUEN Gerät ließ sich das
# Backup damit nicht mehr entschlüsseln.
#
# Format v2: ``_V2_MAGIC`` + Fernet-Token, Schlüssel = PBKDF2-SHA256 über den
# Lizenzschlüssel (bleibt über Geräte, Logins und Kopplungen gleich) mit festem
# App-Salt. Kein Eingriff am Sync-Server nötig. Restore erkennt das Format am
# Präfix (Fernet-Token beginnen immer mit "gAAAAA", nie mit "ERKB").

_V2_MAGIC = b"ERKB2:"
_V2_SALT = b"erika/robot-core/cloud-backup/v2"
_V2_ITERATIONS = 200_000


def _fernet_key(token: str) -> bytes:
    """Alter (v1) Schlüssel aus dem Sync-Token — nur noch zum Entschlüsseln."""
    raw = hashlib.sha256(token.encode()).digest()
    return base64.urlsafe_b64encode(raw)


def _stable_key(license_key: str) -> bytes:
    """Stabiler (v2) Schlüssel aus dem Lizenzschlüssel."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=_V2_SALT, iterations=_V2_ITERATIONS)
    return base64.urlsafe_b64encode(kdf.derive(license_key.strip().encode()))


def _encrypt(data: bytes, token: str) -> bytes:
    """v1-Verschlüsselung (Sync-Token) — Fallback ohne Lizenzschlüssel."""
    from cryptography.fernet import Fernet
    return Fernet(_fernet_key(token)).encrypt(data)


def _decrypt(data: bytes, token: str) -> bytes:
    from cryptography.fernet import Fernet
    return Fernet(_fernet_key(token)).decrypt(data)


def encrypt_backup(data: bytes, license_key: str) -> bytes:
    from cryptography.fernet import Fernet
    return _V2_MAGIC + Fernet(_stable_key(license_key)).encrypt(data)


def is_v2(payload: bytes) -> bool:
    return payload.startswith(_V2_MAGIC)


def decrypt_backup(payload: bytes, license_key: str, legacy_tokens: list[str]) -> bytes:
    """Entschlüsselt v2 mit dem Lizenzschlüssel, v1 mit den bekannten
    Sync-Tokens (aktueller Token, Geräte-Token, sync_jwt, SYNC_SERVER_TOKEN).
    Wirft ValueError, wenn kein Schlüssel passt."""
    from cryptography.fernet import Fernet, InvalidToken
    if is_v2(payload):
        if license_key:
            try:
                return Fernet(_stable_key(license_key)).decrypt(payload[len(_V2_MAGIC):])
            except InvalidToken:
                pass
        raise ValueError("v2-Backup passt nicht zum Lizenzschlüssel")
    for tok in legacy_tokens:
        try:
            return Fernet(_fernet_key(tok)).decrypt(payload)
        except InvalidToken:
            continue
    raise ValueError("v1-Backup passt zu keinem bekannten Sync-Token")


def _get_sync_token() -> str:
    from app.services.sync_service import get_credentials
    _, token = get_credentials()
    return token or ""


def _license_data() -> dict:
    import json
    try:
        data = json.loads(_license_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _license_key() -> str:
    return str(_license_data().get("license_key") or "").strip()


def _legacy_tokens(current: str) -> list[str]:
    """Alle Tokens, mit denen ein altes (v1) Backup verschlüsselt sein kann."""
    lic = _license_data()
    cands = [
        current,
        str(lic.get("sync_device_token") or "").strip(),
        str(lic.get("sync_jwt") or ""),
        os.getenv("SYNC_SERVER_TOKEN", ""),
    ]
    return [t for t in dict.fromkeys(cands) if t]


def _db_path() -> Path:
    return Path(os.getenv("ROBOT_CORE_DB_PATH", "/data/robot_core.db"))


def _env_path() -> Path:
    candidates = [
        Path("/restore-env-source/.env"),  # gemounteter Host-Pfad
        Path(os.getenv("ROBOT_ENV_PATH", "")),
    ]
    for p in candidates:
        if p.exists():
            return p
    return Path("/restore-env-source/.env")


def _restore_env_path() -> Path:
    return Path("/restore.env")


def _license_path() -> Path:
    return Path("/data/license.json")


def snapshot_db(db_path: Path | str) -> bytes | None:
    """Konsistente Kopie der laufenden DB (inkl. WAL-Inhalt) als Bytes.

    Ein rohes Kopieren der Datei verpasst im WAL-Modus alles, was noch nicht
    in die Hauptdatei übernommen wurde, und kann eine halbe Seite erwischen.
    """
    import sqlite3
    import tempfile
    db_path = Path(db_path)
    if not db_path.exists():
        return None
    with tempfile.TemporaryDirectory() as tmp:
        dst_path = Path(tmp) / "snap.db"
        src = sqlite3.connect(str(db_path), timeout=30)
        dst = sqlite3.connect(str(dst_path))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        return dst_path.read_bytes()


def restore_db(db_bytes: bytes, db_path: Path | str) -> None:
    """Spielt eine DB-Kopie in die laufende DB ein (über die SQLite-Backup-API).

    Früher wurde die Datei per write_bytes überschrieben, während andere
    Verbindungen offen waren und eine alte -wal-Datei daneben lag – die wurde
    danach auf die neue DB angewendet und konnte sie beschädigen.
    """
    import sqlite3
    import tempfile
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        src_path = Path(tmp) / "restore.db"
        src_path.write_bytes(db_bytes)
        src = sqlite3.connect(str(src_path))
        try:
            ok = src.execute("PRAGMA integrity_check").fetchone()
            if not ok or ok[0] != "ok":
                raise ValueError("Backup-Datenbank ist beschädigt")
            dst = sqlite3.connect(str(db_path), timeout=30)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()


def request_restart() -> None:
    """Neustart über den Cron-Wächter anfordern (reagiert nur auf requested_at)."""
    import json
    from datetime import datetime, timezone
    flag = Path("/update.flag")
    try:
        flag.write_text(json.dumps({"requested_at": datetime.now(timezone.utc).isoformat(), "reason": "restore"}))
    except OSError:
        pass


def restart_self(delay: float = 3.0) -> None:
    """Erika sofort neu starten. ``update.sh`` tauscht den Container nur, wenn sich Fassung oder .env geändert haben. Beim Zurückspielen
    auf dasselbe Gerät lief sonst der alte Prozess weiter: Zwischenspeicher vom alten Stand, und einer älteren Datenbank fehlten Tabellen."""
    import sys
    import threading
    if not Path("/.dockerenv").exists() or "pytest" in sys.modules:
        return
    t = threading.Timer(delay, lambda: os._exit(0))        # Docker startet ihn wieder (restart: unless-stopped)
    t.daemon = True
    t.start()


def write_restore_env(data: bytes) -> bool:
    """Schreibt restore.env für update.sh. False, wenn der Mount kaputt ist
    (Docker hat statt der Datei ein Verzeichnis angelegt)."""
    p = _restore_env_path()
    if p.is_dir():
        return False
    p.write_bytes(data)
    return True


def _audit(action: str, summary: str, details: dict | None = None) -> None:
    try:
        from app.audit.service import AuditService
        AuditService().log(action=action, target_type="backup", actor_type="local_admin", summary=summary, details=details)
    except Exception:
        pass


def create_backup() -> int:
    """Erstellt Backup und lädt es hoch. Gibt Größe in Bytes zurück."""
    token = _get_sync_token()
    if not token:
        raise RuntimeError("Kein Sync-Token konfiguriert — Backup nicht möglich")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        snap = snapshot_db(_db_path())
        if snap is not None:
            if not _sound(snap):                 # es gibt nur eine Sicherung: nie eine gute durch eine kaputte ersetzen
                _audit("admin.backup.error", "Backup abgebrochen: Die Datenbank ist beschädigt. Die vorige Sicherung bleibt.")
                raise RuntimeError("Die Datenbank ist beschädigt. Die vorige Sicherung bleibt erhalten.")
            zf.writestr("robot_core.db", snap)
        env = _env_path()
        if env.exists():
            zf.write(env, ".env")
        # license.json NUR hier (Cloud-Backup) — verschlüsselt, im Gegensatz
        # zum unverschlüsselten lokalen "Backup herunterladen"-ZIP (system.py),
        # das enthält es bewusst nicht, da license.json den sync_device_token trägt.
        lic = _license_path()
        if lic.exists():
            zf.write(lic, "license.json")

    license_key = _license_key()
    if license_key:
        payload = encrypt_backup(buf.getvalue(), license_key)
    else:
        # Ohne Lizenzschlüssel (Self-Hosted mit SYNC_SERVER_TOKEN) bleibt nur
        # der alte, tokengebundene Schlüssel
        payload = _encrypt(buf.getvalue(), token)
    try:
        _upload(payload)
    except Exception as exc:
        _audit("admin.backup.error", f"Backup fehlgeschlagen: {exc}")
        raise
    _state(last=_now().isoformat())
    size_kb = round(len(payload) / 1024)
    _audit("admin.backup.create", f"Cloud-Backup erstellt ({size_kb} KB)")
    return len(payload)


def restore_backup() -> None:
    """Lädt Backup herunter, stellt DB wieder her, schreibt restore.env."""
    token = _get_sync_token()
    if not token:
        raise RuntimeError("Kein Sync-Token konfiguriert — Restore nicht möglich")

    try:
        payload = _download()
    except Exception as exc:
        _audit("admin.backup.error", f"Backup-Download fehlgeschlagen: {exc}")
        raise
    try:
        raw = decrypt_backup(payload, _license_key(), _legacy_tokens(token))
    except Exception as exc:
        _audit("admin.backup.error", "Backup lässt sich mit dem aktuellen Schlüssel nicht entschlüsseln",
               {"format": "v2" if is_v2(payload) else "v1"})
        if is_v2(payload):
            raise RuntimeError(
                "Das Cloud-Backup lässt sich nicht entschlüsseln: es wurde mit einem anderen Lizenzschlüssel erstellt."
            ) from exc
        raise RuntimeError(
            "Das Cloud-Backup lässt sich nicht entschlüsseln: es wurde mit einer anderen Anmeldung erstellt."
        ) from exc

    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        names = zf.namelist()
        if "robot_core.db" in names:
            before = snapshot_db(_db_path())     # wie beim Zurückspielen einer Datei: der bisherige Stand bleibt daneben liegen
            if before is not None:
                Path(f"{_db_path()}.pre_restore").write_bytes(before)
            restore_db(zf.read("robot_core.db"), _db_path())
        env_ok = True
        if ".env" in names:
            env_ok = write_restore_env(zf.read(".env"))
        # license.json direkt zurückschreiben (kein Rebuild-Umweg nötig wie
        # bei .env) — aber nur auf derselben Hardware bzw. wenn hier noch
        # keine Lizenz liegt. Auf einem NEUEN Gerät würde die alte Datei die
        # hier gültige Lizenz samt Kopplung (sync_device_token) durch die des
        # alten Geräts ersetzen; dort gilt die neu aktivierte Lizenz weiter.
        if "license.json" in names and _should_restore_license(zf.read("license.json")):
            lic_path = _license_path()
            lic_path.parent.mkdir(parents=True, exist_ok=True)
            lic_path.write_bytes(zf.read("license.json"))

    # Neustart anfordern → update.sh baut neu und übernimmt restore.env
    request_restart()
    restart_self()
    if not env_ok:
        _audit("admin.backup.error", "Backup wiederhergestellt, Einstellungen (.env) konnten nicht abgelegt werden: restore.env ist ein Verzeichnis")
    _audit("admin.backup.restore", "Backup wiederhergestellt — Neustart eingeleitet")


def _should_restore_license(data: bytes) -> bool:
    import json
    if not _license_path().exists():
        return True
    try:
        backed_up = json.loads(data.decode("utf-8"))
    except Exception:
        return False
    device = str(backed_up.get("device_id") or "").strip() if isinstance(backed_up, dict) else ""
    if not device:
        return True
    from app.services.license_service import LicenseService
    return device == LicenseService.device_id()


def backup_info() -> dict:
    """Gibt Metadaten des letzten Backups zurück oder {"exists": False}."""
    from app.services.sync_service import _sync_request
    result = _sync_request("GET", "/backup/info")
    if not result:
        return {"exists": False}
    return result


# ── Von allein sichern ──────────────────────────────────────────────────────
#
# Bis zum 30.12.2026 gab es nur den Knopf. Die Sicherungen waren Wochen alt, als es jemandem auffiel.

_AUTO_KEY = "backup_auto"
_NIGHT_HOUR = 4                         # nach dem Update um 3 Uhr


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)


def _state(**new) -> dict:
    """``on``: Schalter im Admin (fehlt = nie angefasst), ``last``: letzte Sicherung, ``tried``: letzter Versuch."""
    from app.database.db import get_connection, read_state, write_state
    try:
        with get_connection() as conn:
            st = dict(read_state(conn, _AUTO_KEY, None) or {})
            if new:
                st.update(new)
                write_state(conn, _AUTO_KEY, st)
        return st
    except Exception:  # noqa: BLE001 — die Sicherung selbst darf daran nicht scheitern
        return {}


def set_auto(on: bool) -> None:
    _state(on=on)
    _audit("admin.backup.auto", f"Nächtliche Sicherung {'ein' if on else 'aus'}geschaltet")


def _sound(db_bytes: bytes) -> bool:
    import sqlite3
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "check.db"
        p.write_bytes(db_bytes)
        conn = sqlite3.connect(str(p))
        try:
            return conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        except sqlite3.DatabaseError:
            return False
        finally:
            conn.close()


def _at(value):
    from datetime import datetime, timezone
    try:
        d = datetime.fromisoformat(str(value))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def auto_on(info: dict) -> bool:
    """Ohne Entscheidung im Admin: an, wenn der Haushalt die Cloud-Sicherung schon benutzt. Aber nur auf dem Gerät, das dazugehört.
    Ein frisch aufgestelltes ist jünger als die Sicherung und würde sie sonst nachts mit seiner leeren Datenbank überschreiben."""
    if (on := _state().get("on")) is not None:
        return bool(on)
    saved = _at(info.get("created_at")) if info.get("exists") else None
    if saved is None:
        return False
    from app.database.db import get_connection
    with get_connection() as conn:
        first = _at(conn.execute("SELECT min(created_at) AS at FROM persons").fetchone()["at"])
    return first is not None and first < saved


def auto_backup(now=None) -> bool:
    """Alle halbe Stunde gefragt. Sichert nachts, und tagsüber nach, wenn das Gerät nachts aus war."""
    from datetime import timedelta
    from app.services.feature_service import FeatureService
    now = now or _now()
    st = _state()
    if st.get("on") is False or not FeatureService().has_feature("backup") or not _license_key() or not _get_sync_token():
        return False                    # ohne Lizenzschlüssel ließe sich die Sicherung auf einem neuen Gerät nicht öffnen
    if (tried := _at(st.get("tried"))) and now - tried < timedelta(hours=3):
        return False
    night = now.astimezone().hour == _NIGHT_HOUR
    last = _at(st.get("last"))
    if last and now - last < timedelta(hours=20 if night else 47):
        return False
    info = backup_info()
    if not auto_on(info):
        return False
    saved = _at(info.get("created_at")) if info.get("exists") else None
    if saved and now - saved < timedelta(hours=20 if night else 47):
        return False
    _state(tried=now.isoformat())
    create_backup()
    return True


def _upload(data: bytes) -> None:
    from app.services.sync_service import get_credentials, _SSL_CTX
    import urllib.request
    url, token = get_credentials()
    if not (url and token):
        raise RuntimeError("Sync Server nicht konfiguriert")
    req = urllib.request.Request(
        url.rstrip("/") + "/backup/upload",
        data=data,
        method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/octet-stream"},
    )
    with urllib.request.urlopen(req, timeout=60, context=_SSL_CTX) as resp:
        if resp.status >= 400:
            raise RuntimeError(f"Upload fehlgeschlagen: HTTP {resp.status}")


def _download() -> bytes:
    from app.services.sync_service import get_credentials, _SSL_CTX
    import urllib.request
    url, token = get_credentials()
    if not (url and token):
        raise RuntimeError("Sync Server nicht konfiguriert")
    req = urllib.request.Request(
        url.rstrip("/") + "/backup/download",
        headers={"Authorization": f"Bearer {token}"},
    )
    with urllib.request.urlopen(req, timeout=60, context=_SSL_CTX) as resp:
        return resp.read()
