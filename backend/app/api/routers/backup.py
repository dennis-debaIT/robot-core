from __future__ import annotations

import traceback

from fastapi import APIRouter, Depends, HTTPException

from app.api.admin_auth import require_admin

router = APIRouter(prefix="/admin/backup", tags=["backup"], dependencies=[Depends(require_admin)])


def _require_backup() -> None:
    from app.services.feature_service import FeatureService
    if not FeatureService().has_feature("backup"):
        raise HTTPException(status_code=403, detail="Cloud-Backup erfordert Erika Plus")


@router.get("/info")
def get_backup_info() -> dict:
    _require_backup()
    from app.services.backup_service import auto_on, backup_info
    try:
        info = backup_info()
        return {**info, "auto": auto_on(info)}
    except Exception as exc:
        print(f"[BACKUP] info fehlgeschlagen: {exc}")
        traceback.print_exc()
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/create")
def create_backup() -> dict:
    _require_backup()
    from app.services.backup_service import create_backup as _create
    try:
        size = _create()
        return {"ok": True, "size_bytes": size}
    except Exception as exc:
        print(f"[BACKUP] create fehlgeschlagen: {exc}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/auto")
def set_auto(body: dict) -> dict:
    _require_backup()
    from app.services.backup_service import set_auto as _set
    _set(bool(body.get("on")))
    return {"ok": True, "auto": bool(body.get("on"))}


@router.post("/restore")
def restore_backup() -> dict:
    _require_backup()
    from app.services.backup_service import restore_backup as _restore
    try:
        _restore()
        return {"ok": True, "message": "Backup wiederhergestellt. Erika startet neu."}
    except Exception as exc:
        print(f"[BACKUP] restore fehlgeschlagen: {exc}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(exc))


# ── Home Assistant ──────────────────────────────────────────────────────────

def _ha(call, *args):
    from app.services.ha_backup import BackupError
    _require_backup()
    try:
        return call(*args)
    except BackupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.get("/ha")
def ha_backup_info() -> dict:
    from app.services import ha_backup
    return _ha(ha_backup.info)


@router.get("/ha/job")
def ha_backup_job() -> dict:
    """Stand des laufenden Auftrags, ohne den Server zu fragen."""
    from app.services import ha_backup
    return _ha(lambda: dict(ha_backup._job))


@router.post("/ha/create")
def ha_backup_create() -> dict:
    from app.services import ha_backup
    _ha(ha_backup.start, "create")
    return {"ok": True}


@router.post("/ha/restore")
def ha_backup_restore() -> dict:
    from app.services import ha_backup
    _ha(ha_backup.start, "restore")
    return {"ok": True}


@router.post("/ha/auto")
def ha_backup_auto(body: dict) -> dict:
    from app.services import ha_backup
    _ha(ha_backup.set_auto, bool(body.get("on")))
    return {"ok": True}


@router.get("/ha/key")
def ha_backup_key() -> dict:
    """Schlüssel für die Ersteinrichtung eines neuen Home Assistant."""
    from app.services import ha_backup
    return {"key": _ha(ha_backup.password)}


@router.get("/ha/file")
def ha_backup_file():
    """Die Sicherung als Datei, so wie Home Assistant sie beim Einrichten hochladen lässt."""
    from fastapi.responses import FileResponse
    from starlette.background import BackgroundTask
    from app.services import ha_backup
    path = ha_backup._tmp().with_name("ha_backup.download")
    _ha(ha_backup.fetch, path)
    return FileResponse(path, media_type="application/x-tar", filename="erika-home-assistant.tar", background=BackgroundTask(path.unlink, missing_ok=True))
