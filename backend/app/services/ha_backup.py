"""Home Assistant mitsichern: Geräte, Integrationen, Automationen, Add-ons und Zugänge, ohne die Verlaufsdaten.

Home Assistant erstellt die Sicherung selbst und verschlüsselt sie mit einem Schlüssel, den Erika aus dem Lizenzschlüssel ableitet. Sie geht
auf den eigenen Sync-Server und verschwindet danach wieder aus Home Assistant, damit dort kein Platz verloren geht. Die Sicherungen, die
Home Assistant von sich aus anlegt, bleiben unberührt. Zurück kommt sie auf zwei Wegen: per Knopf in ein laufendes Home Assistant oder als
Datei mit Schlüssel für die Ersteinrichtung eines neuen."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

NAME = "Erika-Sicherung"
AGENTS = ("hassio.local", "backup.local")
KEY = "ha_backup"
NIGHT_HOUR = 2                          # vor Erikas Update um 3, Erikas eigener Sicherung um 4 und der von Home Assistant ab etwa 4:45 Uhr
EVERY = timedelta(days=7)
WAIT_S = 30 * 60
_SALT = b"erika/robot-core/ha-backup/v1"
_lock = threading.Lock()
_job: dict[str, Any] = {"running": False, "what": "", "step": "", "error": "", "done": ""}


class BackupError(RuntimeError):
    """Mit einem Satz für den Menschen."""


# ── Schlüssel, Gerät, Zustand ───────────────────────────────────────────────

def password() -> str:
    """Immer derselbe zu einem Lizenzschlüssel, damit die Sicherung auch auf einem neuen Gerät aufgeht."""
    from app.services.backup_service import _license_key
    if not (lic := _license_key()):
        raise BackupError("Dafür muss ein Lizenzschlüssel eingetragen sein. Aus ihm entsteht der Schlüssel der Sicherung.")
    raw = base64.b32encode(hashlib.pbkdf2_hmac("sha256", lic.encode(), _SALT, 200_000)).decode()[:28]
    return "-".join(raw[i:i + 4] for i in range(0, 28, 4))


def device() -> str:
    from app.services.license_service import LicenseService
    return hashlib.sha256(f"ha-backup:{LicenseService.device_id()}".encode()).hexdigest()[:16]


def _state(**new: Any) -> dict[str, Any]:
    from app.database.db import get_connection, read_state, write_state
    with get_connection() as conn:
        st = dict(read_state(conn, KEY, None) or {})
        if new:
            st.update(new)
            write_state(conn, KEY, st)
    return st


def _tmp() -> Path:
    from app.services.backup_service import _db_path
    return _db_path().parent / "ha_backup.tmp"


def _say(step: str) -> None:
    _job["step"] = step


# ── Home Assistant ──────────────────────────────────────────────────────────

def _ws(cmd: dict[str, Any]) -> Any:
    from app.services.ha_flow_service import FlowError
    from app.services.ha_setup_service import _ws_result
    try:
        return _ws_result(cmd, "Dieses Home Assistant ist zu alt dafür. Bitte erst aktualisieren.")
    except FlowError as exc:
        raise BackupError(str(exc)) from None


def _ha_request(path: str, **kw: Any) -> urllib.request.Request:
    from app.services.ha_flow_service import _provider
    p = _provider()
    return urllib.request.Request(p._base_url.rstrip("/") + path, headers={"Authorization": f"Bearer {p._token}", **kw.pop("headers", {})}, **kw)


def agent() -> str:
    there = {str(a.get("agent_id")) for a in (_ws({"type": "backup/agents/info"}) or {}).get("agents") or []}
    found = next((a for a in AGENTS if a in there), "")
    if not found:
        raise BackupError("Home Assistant kann auf diesem Gerät keine Sicherung ablegen.")
    return found


def _idle() -> None:
    if (_ws({"type": "backup/info"}) or {}).get("state", "idle") != "idle":
        raise BackupError("Home Assistant sichert oder stellt gerade selbst etwas wieder her. Versuch es bitte später noch einmal.")


def _generate(where: str) -> str:
    """Kennung der fertigen Sicherung. Nur Home Assistant OS kennt Add-ons."""
    name = f"{NAME} {datetime.now():%Y-%m-%d %H:%M:%S}"
    cmd = {"type": "backup/generate", "agent_ids": [where], "name": name, "password": password(), "include_homeassistant": True, "include_database": False}
    if where == "hassio.local":
        cmd["include_all_addons"] = True
    _ws(cmd)
    end, quiet = time.monotonic() + WAIT_S, 0
    while time.monotonic() < end:
        time.sleep(3)
        info = _ws({"type": "backup/info"}) or {}
        if hit := next((b for b in info.get("backups") or [] if b.get("name") == name), None):
            if info.get("state") == "idle":
                return str(hit["backup_id"])
        elif info.get("state") == "idle":
            quiet += 1
            if quiet >= 5:
                raise BackupError("Home Assistant konnte die Sicherung nicht erstellen. Mehr steht dort im Protokoll.")
    raise BackupError("Home Assistant ist nach einer halben Stunde nicht fertig geworden.")


def _drop(backup_id: str) -> None:
    """Nur die eigene Sicherung aus Home Assistant nehmen."""
    found = ((_ws({"type": "backup/details", "backup_id": backup_id}) or {}).get("backup")) or {}
    if str(found.get("name") or "").startswith(NAME):
        _ws({"type": "backup/delete", "backup_id": backup_id})


def _save(resp: Any, path: Path) -> int:
    size = 0
    with open(path, "wb") as f:
        while chunk := resp.read(1 << 20):
            f.write(chunk)
            size += len(chunk)
    return size


# ── Sync-Server ─────────────────────────────────────────────────────────────

def _server(path: str, method: str = "GET", data: Any = None, headers: dict[str, str] | None = None, timeout: int = 60) -> Any:
    from app.services.sync_service import _SSL_CTX, get_credentials
    url, token = get_credentials()
    if not (url and token):
        raise BackupError("Diese Erika ist nicht mit dem Sync-Server verbunden.")
    req = urllib.request.Request(url.rstrip("/") + path, data=data, method=method, headers={"Authorization": f"Bearer {token}", **(headers or {})})
    try:
        return urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX)
    except urllib.error.HTTPError as exc:
        try:
            said = str(json.loads(exc.read()).get("detail") or "")
        except Exception:  # noqa: BLE001
            said = ""
        raise BackupError(said or f"Der Sync-Server antwortet mit Fehler {exc.code}.") from None
    except OSError:
        raise BackupError("Der Sync-Server ist gerade nicht erreichbar.") from None


def saved() -> dict[str, Any]:
    with _server("/backup/ha/info", timeout=15) as r:
        return json.loads(r.read())


def info() -> dict[str, Any]:
    """Für den Admin. ``other``: Die Sicherung stammt von einem anderen Gerät."""
    from app.services.backup_service import auto_on, backup_info
    got = saved()
    st = _state()
    return {**{k: got.get(k) for k in ("exists", "created_at", "size_bytes", "version")}, "other": _foreign(got, st),
            "auto": bool(st["on"]) if "on" in st else auto_on(backup_info()), "job": dict(_job), "last_error": st.get("error") or ""}


def _foreign(got: dict[str, Any], st: dict[str, Any]) -> bool:
    return bool(got.get("exists") and got.get("device") != device() and st.get("adopted") != got.get("created_at"))


# ── Sichern und zurückspielen ───────────────────────────────────────────────

def create() -> int:
    """Erstellen, hochladen, aus Home Assistant wieder entfernen. Größe in Bytes."""
    password()
    where, tmp = agent(), _tmp()
    if old := _state().get("mine"):                     # beim letzten Mal unterbrochen
        try:
            _drop(old)
        except BackupError:
            pass
    _idle()
    _say("Home Assistant erstellt die Sicherung")
    backup_id = _generate(where)
    _state(mine=backup_id)
    try:
        _say("Die Sicherung wird geholt")
        try:
            with urllib.request.urlopen(_ha_request(f"/api/backup/download/{backup_id}?agent_id={where}"), timeout=300) as r:
                size = _save(r, tmp)
        except OSError as exc:
            raise BackupError(f"Die Sicherung ließ sich nicht aus Home Assistant holen ({type(exc).__name__}).") from None
        if size < 1024:
            raise BackupError("Home Assistant hat eine leere Sicherung geliefert.")
        _say("Die Sicherung wird hochgeladen")
        version = str(((_ws({"type": "backup/details", "backup_id": backup_id}) or {}).get("backup") or {}).get("homeassistant_version") or "")
        with open(tmp, "rb") as f, _server(f"/backup/ha?device={device()}&version={urllib.request.quote(version)}", "POST", f,
                                           {"Content-Type": "application/x-tar", "Content-Length": str(size)}, timeout=900) as r:
            if json.loads(r.read()).get("size_bytes") != size:
                raise BackupError("Die Sicherung kam unvollständig auf dem Server an.")
    finally:
        tmp.unlink(missing_ok=True)
        try:
            _drop(backup_id)
            _state(mine="")
        except BackupError:
            pass                                        # nächstes Mal
    from app.services.backup_service import _now
    _state(error="", last=_now().isoformat())
    _audit("admin.backup.ha.create", f"Home Assistant gesichert ({round(size / 2**20)} MB)")
    return size


def fetch(path: Path) -> dict[str, Any]:
    """Gespeicherte Sicherung holen und prüfen."""
    meta = saved()
    if not meta.get("exists"):
        raise BackupError("Es gibt noch keine Sicherung von Home Assistant.")
    with _server("/backup/ha", timeout=300) as r:
        _save(r, path)
    with open(path, "rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != meta.get("sha256"):
            path.unlink(missing_ok=True)
            raise BackupError("Die Sicherung ist beim Laden beschädigt worden. Versuch es bitte noch einmal.")
    return meta


class _Form:
    """Datei als Formularfeld, ohne sie in den Speicher zu laden."""

    def __init__(self, path: Path, name: str) -> None:
        self.mark = f"erika{os.urandom(12).hex()}"
        self._head = f'--{self.mark}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\nContent-Type: application/x-tar\r\n\r\n'.encode()
        self._tail = f"\r\n--{self.mark}--\r\n".encode()
        self.size = len(self._head) + path.stat().st_size + len(self._tail)
        self._file = open(path, "rb")

    def read(self, n: int = -1) -> bytes:
        for name in ("_head", "_file", "_tail"):
            part = getattr(self, name)
            if name == "_file":
                if data := part.read(n if n and n > 0 else 1 << 20):
                    return data
            elif part:
                setattr(self, name, b"")
                return part
        return b""

    def close(self) -> None:
        self._file.close()


def put_back(path: Path, where: str) -> str:
    """Datei in Home Assistant ablegen, Kennung zurück. Ändert dort noch nichts."""
    form = _Form(path, "erika-sicherung.tar")
    try:
        with urllib.request.urlopen(_ha_request(f"/api/backup/upload?agent_id={where}", data=form, method="POST",
                                                headers={"Content-Type": f"multipart/form-data; boundary={form.mark}", "Content-Length": str(form.size)}), timeout=900) as r:
            return str(json.loads(r.read())["backup_id"])
    except (OSError, ValueError, KeyError) as exc:
        raise BackupError(f"Home Assistant hat die Sicherung nicht angenommen ({type(exc).__name__}).") from None
    finally:
        form.close()


def restore_command(backup_id: str, where: str) -> dict[str, Any]:
    """Genau das zurückspielen, was in der Sicherung steckt."""
    b = (_ws({"type": "backup/details", "backup_id": backup_id}) or {}).get("backup") or {}
    if not b.get("homeassistant_included", True):
        raise BackupError("In dieser Sicherung fehlt Home Assistant.")
    cmd: dict[str, Any] = {"type": "backup/restore", "backup_id": backup_id, "agent_id": where, "password": password(),
                           "restore_homeassistant": True, "restore_database": bool(b.get("database_included"))}
    if where == "hassio.local":
        cmd["restore_addons"] = [str(a["slug"]) for a in b.get("addons") or [] if a.get("slug")]
        cmd["restore_folders"] = [str(f) for f in b.get("folders") or []]
    return cmd


def restore() -> None:
    where, tmp = agent(), _tmp()
    _idle()
    try:
        _say("Die Sicherung wird vom Server geholt")
        meta = fetch(tmp)
        _say("Die Sicherung kommt zu Home Assistant")
        backup_id = put_back(tmp, where)
    finally:
        tmp.unlink(missing_ok=True)
    cmd = restore_command(backup_id, where)
    _state(mine=backup_id)
    _audit("admin.backup.ha.restore", "Home Assistant wird aus der Sicherung wiederhergestellt")
    _say("Home Assistant spielt die Sicherung ein und startet neu")
    try:
        _ws(cmd)
    except BackupError as exc:
        if "nicht erreichbar" not in str(exc):          # beim Neustart reißt die Verbindung ab, das gehört dazu
            raise
    _state(adopted=meta.get("created_at"))


def start(what: str) -> None:
    """Im Hintergrund, der Admin fragt den Stand ab."""
    with _lock:
        if _job["running"]:
            raise BackupError("Es läuft schon eine Sicherung.")
        _job.update(running=True, what=what, step="Es geht los", error="", done="")
    threading.Thread(target=_run, args=(what,), daemon=True, name="ha-backup").start()


def _run(what: str) -> None:
    try:
        if what == "create":
            _job["done"] = f"Home Assistant ist gesichert ({round(create() / 2**20)} MB)."
        else:
            restore()
            _job["done"] = "Die Sicherung ist eingespielt. Home Assistant startet neu, das dauert einige Minuten."
    except Exception as exc:  # noqa: BLE001 — der Grund steht im Admin und im Protokoll
        said = str(exc) if isinstance(exc, BackupError) else f"Unerwarteter Fehler ({type(exc).__name__})."
        _job["error"] = said
        if what == "create":
            _state(error=said)
        _audit("admin.backup.error", f"Home Assistant {'nicht gesichert' if what == 'create' else 'nicht wiederhergestellt'}: {said}")
    finally:
        _job.update(running=False, step="")


def set_auto(on: bool) -> None:
    _state(on=on)
    _audit("admin.backup.auto", f"Wöchentliche Sicherung von Home Assistant {'ein' if on else 'aus'}geschaltet")


def auto(now: datetime | None = None) -> bool:
    """Einmal in der Woche nachts, sonst nachgeholt. Eine Sicherung von einem anderen Gerät wird nie von allein ersetzt."""
    from app.services.backup_service import _at, _license_key, _now, auto_on, backup_info
    from app.services.feature_service import FeatureService
    now = now or _now()
    st = _state()
    if st.get("on") is False or _job["running"] or not FeatureService().has_feature("backup") or not _license_key():
        return False
    if (tried := _at(st.get("tried"))) and now - tried < timedelta(hours=20):
        return False
    from app.services.situation_service import local_tz
    night = now.astimezone(local_tz()).hour == NIGHT_HOUR
    due = EVERY - timedelta(hours=6) if night else EVERY + timedelta(days=2)
    if (last := _at(st.get("last"))) and now - last < due:
        return False
    got = saved()
    if _foreign(got, st) or "on" not in st and not auto_on(backup_info()):
        return False
    if got.get("exists") and (at := _at(got.get("created_at"))) and now - at < due:
        _state(last=got["created_at"])
        return False
    if not got.get("exists") and not night:
        return False                                    # die erste kommt in der Nacht, nicht mitten am Tag
    _state(tried=now.isoformat())
    start("create")
    return True


def _audit(action: str, summary: str) -> None:
    from app.services.backup_service import _audit as log
    log(action, summary)
