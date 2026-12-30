from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends, File, HTTPException, UploadFile
from app.api.admin_auth import require_admin, require_admin_download
from fastapi.responses import FileResponse, StreamingResponse

from app.api.deps import FRONTEND_INDEX, get_core, get_settings_service
from app.api.schemas import ConfigPatchRequest, DevicePatchRequest
from app.database.db import get_connection, read_state, write_state

router = APIRouter()

_GIT_DIR = "/app"


def _detect_network() -> dict[str, Any]:
    import re
    try:
        out = subprocess.run(
            ["ip", "route", "get", "1.1.1.1"],
            capture_output=True, text=True, timeout=2,
        ).stdout
        m = re.search(r"\bdev\s+(\S+)", out)
        if m:
            iface = m.group(1)
            if iface.startswith(("eth", "enp", "ens", "eno", "enx")):
                return {"type": "lan", "connected": True, "interface": iface}
            if iface.startswith(("wlan", "wlp", "wlx")):
                return {"type": "wifi", "connected": True, "interface": iface}
            return {"type": "unknown", "connected": True, "interface": iface}
    except Exception:
        pass
    # Fallback: /sys/class/net carrier
    try:
        for iface in sorted(os.listdir("/sys/class/net")):
            if iface == "lo":
                continue
            try:
                carrier = Path(f"/sys/class/net/{iface}/carrier").read_text().strip()
                if carrier == "1":
                    if iface.startswith(("eth", "enp", "ens", "eno")):
                        return {"type": "lan", "connected": True, "interface": iface}
                    if iface.startswith(("wlan", "wlp")):
                        return {"type": "wifi", "connected": True, "interface": iface}
            except Exception:
                continue
    except Exception:
        pass
    return {"type": "unknown", "connected": False, "interface": ""}
_UPDATE_FLAG = "/update.flag"
_REBOOT_FLAG = "/reboot.flag"
_VERSION_FILE = "/app/VERSION"
# Öffentliches Repo — Fetch im Container läuft über HTTPS, kein SSH-Key nötig
# (im Gegensatz zu update.sh auf dem Host, das den eigentlichen Rebuild macht).
_REPO_URL = "https://github.com/dennis-debaIT/robot-core.git"


def _git(*args: str, timeout: int = 30) -> str:
    r = subprocess.run(
        ["git", "-c", "safe.directory=/app"] + list(args),
        cwd=_GIT_DIR, capture_output=True, text=True, timeout=timeout,
    )
    return r.stdout.strip()


def _fetch(refspec: str) -> None:
    """Holt einen Zweig; scheitert laut, sonst hieße es ohne Internet „Alles aktuell“."""
    r = subprocess.run(["git", "-c", "safe.directory=*", "fetch", _REPO_URL, refspec], cwd=_GIT_DIR, capture_output=True, text=True, timeout=20)
    if r.returncode:
        raise RuntimeError("Der Update-Server ist gerade nicht erreichbar.")


def _version_from_count(commit_ref: str = "HEAD") -> str:
    try:
        with open(_VERSION_FILE) as f:
            base = f.read().strip()
    except Exception:
        base = "0.1"
    try:
        count = _git("rev-list", "--count", commit_ref)
        return f"{base}.{count}"
    except Exception:
        return base


def _channel() -> str:
    """„stabil“ (nur Freigegebenes) oder „main“ (jeder Stand), wie in update.sh."""
    try:
        name = _git("config", "--get", "erika.channel")
    except Exception:  # noqa: BLE001
        name = ""
    return name if name in ("main", "stabil") else "stabil"


def _source() -> str:
    """„server“ = unterschriebene Pakete von unserem Update-Dienst, sonst „github“ (wie in update.sh)."""
    try:
        return "server" if _git("config", "--get", "erika.quelle") == "server" else "github"
    except Exception:  # noqa: BLE001
        return "github"


def _rolled_back() -> dict[str, Any] | None:
    """Hat dieses Gerät das letzte Update selbst zurückgenommen?"""
    try:
        bad = _git("config", "--get", "erika.badcommit")
        if not bad or bad == _built_hash():
            return None
        return {"version": _version_from_count(bad), "at": _git("config", "--get", "erika.badat"), "tries": int(_git("config", "--get", "erika.badcount") or 1)}
    except Exception:  # noqa: BLE001
        return None


def _built_hash() -> str:
    """Hash der laufenden Container-Build — gebacken bei docker build."""
    h = os.environ.get("GIT_HASH", "").strip()
    return h if h and h != "unknown" else ""


def _current_version() -> str:
    """Version des laufenden Containers (aus Build-Hash, nicht HEAD)."""
    h = _built_hash()
    if h:
        return _version_from_count(h)
    return _version_from_count("HEAD")


@router.get("/", response_class=FileResponse)
def index() -> Any:
    return FileResponse(FRONTEND_INDEX)


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/status")
def status() -> dict[str, Any]:
    result = get_core().get_status()
    with get_connection() as conn:
        upd = read_state(conn, "git_update_status", {}) or {}
    result["update_available"] = bool(upd.get("update_available", False))
    result["network"] = _detect_network()
    return result


@router.get("/system/update/status")
def get_update_status() -> dict[str, Any]:
    with get_connection() as conn:
        cached = read_state(conn, "git_update_status", {}) or {}
    cached["current_version"] = _current_version()
    cached["channel"], cached["rolled_back"] = _channel(), _rolled_back()
    return cached


@router.post("/system/update/check", dependencies=[Depends(require_admin)])
def check_for_update() -> dict[str, Any]:
    try:
        # Laufender Build-Hash (gebacken beim docker build)
        built = _built_hash() or _git("rev-parse", "HEAD")
        if _source() == "server":
            from app.modules.remote.agent import offered_update
            offer = offered_update(built)
            latest_hash, latest_version = offer.get("commit", "") or built, offer.get("version", "") or _current_version()
        else:
            ref = f"origin/{(channel := _channel())}"
            _fetch(f"+{channel}:refs/remotes/{ref}")
            latest_hash = _git("rev-parse", "--verify", "--quiet", ref)
            latest_version = _version_from_count(ref) if latest_hash else _current_version()
        # Ist dieses Gerät schon weiter als die Freigabe, gibt es nichts zu holen
        available = bool(latest_hash) and built[:12] != latest_hash[:12] and _git("merge-base", built, latest_hash) != latest_hash
        result: dict[str, Any] = {
            "update_available": available,
            "current_version": _current_version(),
            "latest_version":  latest_version,
            "current_hash": built[:12],
            "latest_hash":  latest_hash[:12],
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "error": None,
        }
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="system", message=f"Update-Check fehlgeschlagen: {type(exc).__name__}: {exc}")
        result = {
            "update_available": False,
            "current_version": _current_version(),
            "latest_hash": None,
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "error": str(exc),
        }
    with get_connection() as conn:
        write_state(conn, "git_update_status", result)
    result["channel"], result["rolled_back"] = _channel(), _rolled_back()
    return result


@router.get("/system/update/log", dependencies=[Depends(require_admin)])
def get_update_log() -> dict[str, Any]:
    log_path = "/update.log"
    try:
        with open(log_path) as f:
            lines = f.readlines()
        return {"lines": [l.rstrip() for l in lines[-40:]], "error": None}
    except FileNotFoundError:
        return {"lines": [], "error": None}
    except Exception as exc:
        return {"lines": [], "error": str(exc)}


@router.post("/system/update/install", dependencies=[Depends(require_admin)])
def trigger_install() -> dict[str, Any]:
    try:
        # Auto-Backup vor dem Update
        try:
            backup_data = _create_backup_zip()
            backup_dir = Path("/data/backups")
            backup_dir.mkdir(parents=True, exist_ok=True)
            ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            (backup_dir / f"pre_update_{ts}.zip").write_bytes(backup_data)
            _prune_pre_update_backups(backup_dir)
        except Exception:
            pass  # Backup-Fehler blockiert das Update nicht
        with open(_UPDATE_FLAG, "w") as f:
            json.dump({"requested_at": datetime.now(timezone.utc).isoformat()}, f)
        # Update-Status sofort auf "läuft" setzen → Display zeigt nicht mehr "verfügbar"
        with get_connection() as conn:
            cached = read_state(conn, "git_update_status", {}) or {}
            cached["update_available"] = False
            cached["installing"] = True
            write_state(conn, "git_update_status", cached)
        get_core().audit.log(
            action="system.update_install",
            target_type="system",
            summary="Update-Installation wurde angefordert.",
            details={"current_hash": cached.get("current_hash"), "latest_hash": cached.get("latest_hash")},
        )
        return {"ok": True}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ── AUTO-UPDATE SETTINGS ──────────────────────────────────────

def update_settings() -> dict[str, Any]:
    """Der Haken wirkte früher nicht: Nachts wurde immer installiert. Ein alter Wert (ohne ``v``) sagt deshalb nichts
    aus und gilt als „an“, sonst bliebe ein Gerät unbemerkt ohne Updates."""
    with get_connection() as conn:
        settings = read_state(conn, "update_settings", {}) or {}
    return {
        "interval": settings.get("interval", "daily"),
        "auto_install": bool(settings.get("auto_install", True)) if settings.get("v") == 2 else True,
    }


def publish_auto_install() -> None:
    """Teilt dem nächtlichen Lauf auf dem Gerät mit, ob er installieren darf (``update.sh`` liest die Datei)."""
    want = "{}" if update_settings()["auto_install"] else json.dumps({"auto": False})
    try:
        have = Path(_UPDATE_FLAG).read_text(encoding="utf-8").strip()
        if "requested_at" in have or have == want or (not have and want == "{}"):
            return                                    # ein angefordertes Update nicht wegwischen
        with open(_UPDATE_FLAG, "w", encoding="utf-8") as f:
            f.write(want + "\n")
    except OSError:
        pass                                          # dann wird installiert


@router.get("/system/update/settings")
def get_update_settings() -> dict[str, Any]:
    return update_settings()


@router.post("/system/update/settings", dependencies=[Depends(require_admin)])
def save_update_settings(payload: dict[str, Any]) -> dict[str, Any]:
    interval = payload.get("interval", "daily")
    if interval not in ("never", "daily", "6h", "hourly"):
        interval = "daily"
    settings = {
        "interval": interval,
        "auto_install": bool(payload.get("auto_install", True)),
        "v": 2,
    }
    with get_connection() as conn:
        write_state(conn, "update_settings", settings)
    publish_auto_install()
    return settings


# ── BACKUP & RESTORE ──────────────────────────────────────────

def _db_path() -> str:
    from app.database.db import get_db_path
    return get_db_path()


_PRE_UPDATE_KEEP = 10  # so viele automatische Sicherungen vor Updates behalten


def _prune_pre_update_backups(backup_dir: Path, keep: int = _PRE_UPDATE_KEEP) -> None:
    """Alte automatische Sicherungen entfernen. Manuelle (erika_backup_*) bleiben."""
    old = sorted(backup_dir.glob("pre_update_*.zip"))[:-keep] if keep > 0 else []
    for p in old:
        try:
            p.unlink()
        except OSError:
            pass


def _create_backup_zip() -> bytes:
    from app.services.backup_service import _env_path, snapshot_db
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        snap = snapshot_db(_db_path())
        if snap is not None:
            zf.writestr("robot_core.db", snap)
        env = _env_path()
        if env.exists():
            zf.write(env, ".env")
    return buf.getvalue()


@router.post("/system/backup/create", dependencies=[Depends(require_admin)])
def create_backup() -> dict[str, Any]:
    try:
        data = _create_backup_zip()
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        filename = f"erika_backup_{ts}.zip"
        backup_dir = Path("/data/backups")
        backup_dir.mkdir(parents=True, exist_ok=True)
        (backup_dir / filename).write_bytes(data)
        get_core().audit.log(
            action="system.backup_created",
            target_type="backup",
            target_id=filename,
            summary="Backup wurde erstellt.",
            details={"size": len(data)},
        )
        return {"ok": True, "filename": filename, "size": len(data)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/system/backup/download", dependencies=[Depends(require_admin_download)])
def download_backup() -> StreamingResponse:
    try:
        data = _create_backup_zip()
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        filename = f"erika_backup_{ts}.zip"
        get_core().audit.log(
            action="system.backup_downloaded",
            target_type="backup",
            target_id=filename,
            summary="Backup wurde heruntergeladen.",
            details={"size": len(data)},
        )
        return StreamingResponse(
            io.BytesIO(data),
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/system/backup/restore", dependencies=[Depends(require_admin)])
async def restore_backup(file: UploadFile = File(...)) -> dict[str, Any]:
    if not file.filename or not file.filename.endswith(".zip"):
        raise HTTPException(status_code=400, detail="Nur ZIP-Dateien erlaubt")
    try:
        data = await file.read()
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = zf.namelist()
            if "robot_core.db" not in names:
                raise HTTPException(status_code=400, detail="Kein gültiges Backup (robot_core.db fehlt)")
            from app.services.backup_service import (
                request_restart, restart_self, restore_db, snapshot_db, write_restore_env,
            )
            db_path = _db_path()
            # Sicherheitskopie vor Restore (konsistent inkl. WAL)
            snap = snapshot_db(db_path)
            if snap is not None:
                Path(db_path + ".pre_restore").write_bytes(snap)
            # Nur die DB gezielt lesen (kein extractall) — verhindert Zip-Slip.
            # Eingespielt über die SQLite-Backup-API, nicht per Datei-Überschreiben.
            restore_db(zf.read("robot_core.db"), db_path)
            # .env nicht direkt überschreiben — nach /restore.env schreiben,
            # update.sh übernimmt sie kontrolliert beim nächsten Rebuild.
            env_ok = True
            if ".env" in names:
                env_ok = write_restore_env(zf.read(".env"))
            # Neustart anfordern (Cron reagiert nur auf requested_at)
            request_restart()
            restart_self()
            if not env_ok:
                raise HTTPException(
                    status_code=500,
                    detail="Datenbank wiederhergestellt, Einstellungen (.env) aber nicht: restore.env ist auf dem Gerät ein Verzeichnis.",
                )
        get_core().audit.log(
            action="system.backup_restored",
            target_type="backup",
            target_id=file.filename,
            summary="Backup wurde wiederhergestellt.",
            details={"restored_files": names},
        )
        return {"ok": True, "restored_files": names}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/system/printer/start", dependencies=[Depends(require_admin)])
def start_printer_bridge() -> dict[str, Any]:
    """Startet den Anycubic MQTT-Bridge-Container (Profil 'printer')."""
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.homeassistant_runtime_config_service import HomeAssistantRuntimeConfigService
    try:
        cfg     = IntegrationConfigService().get_config()
        printer = cfg.get("printer") or {}
        ha_cfg  = HomeAssistantRuntimeConfigService.get_config()
        payload = {
            "requested_at": datetime.now(timezone.utc).isoformat(),
            "printer_ip":   printer.get("printer_ip", ""),
            "mqtt_host":    ha_cfg.get("host", ""),
            "mqtt_port":    1883,
            "mqtt_user":    printer.get("mqtt_user", ""),
            "mqtt_pass":    printer.get("mqtt_pass", ""),
        }
        flag_path = Path("/printer-start.flag")
        flag_path.write_text(json.dumps(payload))
        return {"ok": True}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# Bereits getestete deutsche Piper/Sherpa-ONNX-Stimmen (siehe Memory
# project_tts_deployment.md) — URL-Muster bei k2-fsa/sherpa-onnx GitHub
# Releases: vits-piper-de_DE-{id}.tar.bz2. Erweiterbar durch neue Einträge,
# solange dort ein passendes Release existiert.
_TTS_MODELS: dict[str, dict[str, Any]] = {
    "kerstin-low": {"label": "Kerstin", "gender": "weiblich", "quality": "niedrig", "size_mb": 61},
    "thorsten_emotional-medium": {"label": "Thorsten Emotional", "gender": "männlich", "quality": "mittel", "size_mb": 74},
    "thorsten-high": {"label": "Thorsten", "gender": "männlich", "quality": "hoch", "size_mb": 109},
    "eva_k-x_low": {"label": "Eva K", "gender": "weiblich", "quality": "niedrig", "size_mb": 28},
    "ramona-low": {"label": "Ramona", "gender": "weiblich", "quality": "niedrig", "size_mb": None},
    # OpenVoiceOS-Stimmen (sherpa-onnx tts-models), 22 kHz, auf erika ~0,03 s für einen kurzen Satz
    "dii-high": {"label": "Dii", "gender": "weiblich", "quality": "hoch", "size_mb": 64},
    "miro-high": {"label": "Miro", "gender": "männlich", "quality": "hoch", "size_mb": 64},
    # Supertonic 3, Sprecher 1 — von Tobias am 16.12.2026 als Erikas Stimme ausgesucht
    "erika": {"label": "Erika", "gender": "weiblich", "quality": "sehr hoch", "size_mb": 123},
}


@router.get("/system/tts/available-models")
def get_available_tts_models() -> dict[str, Any]:
    return {"models": [{"id": model_id, **info} for model_id, info in _TTS_MODELS.items()]}


@router.post("/system/tts/install-model", dependencies=[Depends(require_admin)])
def install_tts_model(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Stößt Download + Aktivierung eines Sherpa-ONNX-Modells an. Läuft über
    setup-watcher.sh auf dem Host, da /models read-only in den Container
    gemountet ist (siehe tts-model.flag-Block dort)."""
    model_id = str(payload.get("model_id") or "").strip()
    if model_id not in _TTS_MODELS:
        raise HTTPException(status_code=400, detail="Unbekanntes Modell")
    try:
        flag_payload = {"model_id": model_id, "requested_at": datetime.now(timezone.utc).isoformat()}
        Path("/tts-model.flag").write_text(json.dumps(flag_payload))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    # Nach der Installation soll die lokale Stimme auch sprechen: eine im Admin
    # gespeicherte Auswahl (z.B. Edge TTS) hätte sonst Vorrang vor der neuen Stimme.
    try:
        from app.database.db import get_connection, read_state, write_state
        from app.core.settings import SettingsService
        SettingsService().update_runtime_overrides({"tts_provider": "sherpa_onnx"})
        with get_connection() as conn:
            cfg = dict(read_state(conn, "tts_runtime_config", {}) or {})
            cfg["provider"] = "sherpa_onnx"
            write_state(conn, "tts_runtime_config", cfg)
    except Exception:
        pass
    return {"ok": True}


@router.get("/system/resources")
def get_system_resources() -> dict[str, Any]:
    result: dict[str, Any] = {}
    # CPU (1s blocking sample — akzeptabel für Admin-Poll)
    try:
        cpu_times1 = Path("/proc/stat").read_text().splitlines()[0].split()
        import time as _time
        _time.sleep(0.5)
        cpu_times2 = Path("/proc/stat").read_text().splitlines()[0].split()
        idle1, total1 = int(cpu_times1[4]), sum(int(x) for x in cpu_times1[1:])
        idle2, total2 = int(cpu_times2[4]), sum(int(x) for x in cpu_times2[1:])
        dtotal = total2 - total1
        result["cpu_percent"] = round((1 - (idle2 - idle1) / dtotal) * 100, 1) if dtotal else 0.0
    except Exception:
        result["cpu_percent"] = None
    # RAM
    try:
        meminfo = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, v = line.split(":", 1)
            meminfo[k.strip()] = int(v.strip().split()[0])
        total_kb = meminfo.get("MemTotal", 0)
        avail_kb = meminfo.get("MemAvailable", meminfo.get("MemFree", 0))
        used_kb  = total_kb - avail_kb
        result["ram"] = {
            "total_mb": round(total_kb / 1024, 1),
            "used_mb":  round(used_kb / 1024, 1),
            "percent":  round(used_kb / total_kb * 100, 1) if total_kb else 0.0,
        }
    except Exception:
        result["ram"] = None
    # Disk (/data)
    try:
        st = os.statvfs("/data")
        total = st.f_frsize * st.f_blocks
        free  = st.f_frsize * st.f_bfree
        used  = total - free
        result["disk"] = {
            "total_gb": round(total / 1024**3, 1),
            "used_gb":  round(used / 1024**3, 1),
            "percent":  round(used / total * 100, 1) if total else 0.0,
        }
    except Exception:
        result["disk"] = None
    return result


@router.post("/system/reboot", dependencies=[Depends(require_admin)])
def trigger_reboot() -> dict[str, Any]:
    try:
        with open(_REBOOT_FLAG, "w") as f:
            json.dump({"requested_at": datetime.now(timezone.utc).isoformat()}, f)
        get_core().audit.log(
            action="system.reboot",
            target_type="system",
            summary="Neustart wurde angefordert.",
        )
        return {"ok": True}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ── LLM KONFIGURATION ────────────────────────────────────────

_LLM_PROVIDERS: dict[str, dict[str, Any]] = {
    "groq":    {"url": "https://api.groq.com/openai/v1/chat/completions",                             "models": ["qwen/qwen3.8-27b", "openai/gpt-oss-20b", "openai/gpt-oss-120b"]},
    "openai":  {"url": "https://api.openai.com/v1/chat/completions",                                  "models": ["gpt-4o-mini", "gpt-4o", "gpt-4-turbo"]},
    "gemini":  {"url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",    "models": ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-pro-preview"]},
    "mistral": {"url": "https://api.mistral.ai/v1/chat/completions",                                  "models": ["mistral-small-latest", "open-mistral-nemo", "mistral-large-latest"]},
    "custom":  {"url": "", "models": []},
}


def _mask_key(key: str) -> str:
    return ("•" * (len(key) - 4) + key[-4:]) if len(key) > 4 else ("•" * len(key))


def _provider_keys(cfg: dict[str, Any]) -> dict[str, str]:
    """Schlüssel je Anbieter. Altbestand: der einzelne api_key gehört zum
    gespeicherten api_provider."""
    keys = dict(cfg.get("api_keys") or {})
    prov = (cfg.get("api_provider") or "").strip()
    if cfg.get("api_key") and prov and prov not in keys:
        keys[prov] = cfg["api_key"]
    return {k: v for k, v in keys.items() if v}


def _clean_key(raw: Any) -> str:
    key = str(raw or "").strip()
    if "•" in key:
        return ""   # maskierter Platzhalter = unverändert
    if key and (any(ch.isspace() for ch in key) or not key.isascii()):
        raise HTTPException(
            status_code=400,
            detail="Der API-Schlüssel enthält Leerzeichen oder Sonderzeichen. Bitte nur den Schlüssel selbst einfügen.",
        )
    return key


@router.get("/llm/config", dependencies=[Depends(require_admin)])
def get_llm_config() -> dict[str, Any]:
    with get_connection() as conn:
        cfg = read_state(conn, "llm_config", {}) or {}
    key = cfg.get("api_key", "")
    masked = _mask_key(key)
    keys = _provider_keys(cfg)
    return {
        "keys_set":       {p: _mask_key(k) for p, k in keys.items()},
        "api_provider":   cfg.get("api_provider", ""),
        "api_url":        cfg.get("api_url", ""),
        "api_key_masked": masked,
        "api_key_set":    bool(key),
        "model":          cfg.get("model", ""),
        "fallback_model": cfg.get("fallback_model", ""),
        "max_tokens":     cfg.get("max_tokens", 320),
        "temperature":    cfg.get("temperature", 0.4),
        "enabled":        bool(cfg.get("api_url")),
        "providers":      _LLM_PROVIDERS,
    }


@router.post("/llm/config", dependencies=[Depends(require_admin)])
def save_llm_config(payload: dict[str, Any]) -> dict[str, Any]:
    with get_connection() as conn:
        existing = read_state(conn, "llm_config", {}) or {}
    provider = str(payload.get("api_provider", "custom")).strip()
    keys = _provider_keys(existing)
    new_key = _clean_key(payload.get("api_key"))
    if new_key:
        keys[provider] = new_key
    # Beim Anbieterwechsel bleibt jeder Schlüssel unter seinem Anbieter erhalten.
    api_key = keys.get(provider, "")
    if not api_key and provider == (existing.get("api_provider") or ""):
        api_key = existing.get("api_key", "")
    try:
        max_tokens = max(50, min(4096, int(payload.get("max_tokens", 320))))
    except (TypeError, ValueError):
        max_tokens = 320
    try:
        temperature = max(0.0, min(2.0, float(payload.get("temperature", 0.4))))
    except (TypeError, ValueError):
        temperature = 0.4
    cfg = {
        "api_provider":   provider,
        "api_url":        str(payload.get("api_url", "")).strip(),
        "api_key":        api_key,
        "api_keys":       keys,
        "model":          str(payload.get("model", "")).strip(),
        "fallback_model": str(payload.get("fallback_model", "")).strip(),
        "max_tokens":     max_tokens,
        "temperature":    temperature,
    }
    with get_connection() as conn:
        write_state(conn, "llm_config", cfg)

    # Sofort testen statt erst beim nächsten echten Gespräch zu merken, dass die
    # neue Konfiguration nicht funktioniert (z.B. falscher Modellname, kein API-Key).
    test_result = _run_llm_test()

    get_core().audit.log(
        action="llm.config_updated",
        target_type="llm_config",
        summary="LLM-Konfiguration wurde geändert." if test_result["ok"] else "LLM-Konfiguration geändert — Verbindungstest fehlgeschlagen!",
        level="info" if test_result["ok"] else "warning",
        details={
            "api_provider": cfg["api_provider"],
            "api_url": cfg["api_url"],
            "model": cfg["model"],
            "fallback_model": cfg["fallback_model"],
            "max_tokens": cfg["max_tokens"],
            "temperature": cfg["temperature"],
            "api_key_set": bool(cfg["api_key"]),
            "test_result": test_result,
        },
    )
    return {"ok": True, "test": test_result}


@router.get("/llm/local", dependencies=[Depends(require_admin)])
def get_llm_local() -> dict[str, Any]:
    """Lokales Sprachmodell auf dem Gerät: Betriebsart, Modelle, Dienst-Zustand."""
    from app.brain import local_llm
    cfg = local_llm.load()
    installed = set(local_llm.installed_models())
    return {
        "mode": local_llm.mode(),
        "model": cfg.get("model") if cfg.get("model") in local_llm.MODELS else local_llm.DEFAULT_MODEL,
        "models": [{"id": k, **v, "installed": k in installed} for k, v in local_llm.MODELS.items()],
        "server": local_llm.server_status(),
        "install": local_llm.install_status(),
        "can_install": local_llm.flag_path().is_file(),
    }


@router.get("/llm/home", dependencies=[Depends(require_admin)])
def get_llm_home() -> dict[str, Any]:
    """Sprachmodell auf dem eigenen PC (LM Studio), siehe app/brain/home_llm.py."""
    from app.brain import home_llm
    cfg = home_llm.load()
    url = cfg.get("url") or home_llm.DEFAULT_URL
    try:
        found = home_llm.models(url)
    except (OSError, ValueError):
        found = []
    ok, reason = home_llm.status(cfg, start_load=False) if cfg.get("enabled") else (False, "")
    return {"enabled": bool(cfg.get("enabled")), "url": url, "model": cfg.get("model") or "",
            "models": found, "reachable": bool(found), "ready": ok, "reason": reason}


@router.put("/llm/home", dependencies=[Depends(require_admin)])
def save_llm_home(payload: dict[str, Any]) -> dict[str, Any]:
    from app.brain import home_llm
    try:
        cfg = home_llm.save(bool(payload.get("enabled")), str(payload.get("url") or ""), str(payload.get("model") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    get_core().audit.log(action="llm.home_updated", target_type="llm_config",
                         summary=f"Sprachmodell auf eigenem PC: {'an' if cfg['enabled'] else 'aus'} ({cfg['model'] or '-'}).",
                         level="info", details=cfg)
    return get_llm_home()


@router.get("/llm/shared", dependencies=[Depends(require_admin)])
def get_llm_shared() -> dict[str, Any]:
    """Sprachmodell als Dienst des Sync-Servers, siehe app/brain/shared_llm.py."""
    from app.brain import shared_llm
    cfg = shared_llm.load()
    return {**cfg, "server": shared_llm.server_status() if cfg["use"] != "aus" else {}}


@router.put("/llm/shared", dependencies=[Depends(require_admin)])
def save_llm_shared(payload: dict[str, Any]) -> dict[str, Any]:
    from app.brain import shared_llm
    try:
        cfg = shared_llm.save(payload.get("use"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if cfg["use"] != "aus":
        shared_llm.server_status(want=True)             # erscheint beim Betreiber als Anfrage
    get_core().audit.log(action="llm.shared_updated", target_type="llm_config", level="info", details=cfg,
                         summary=f"Geteiltes Sprachmodell: nutzen {cfg['use']}.")
    return get_llm_shared()


@router.put("/llm/local", dependencies=[Depends(require_admin)])
def save_llm_local(payload: dict[str, Any]) -> dict[str, Any]:
    from app.brain import local_llm
    try:
        cfg = local_llm.save(str(payload.get("mode") or "fallback"), str(payload.get("model") or local_llm.DEFAULT_MODEL))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    names = {"fallback": "nur als Ersatz", "off": "aus", "first": "zuerst lokal", "only": "nur lokal"}
    get_core().audit.log(action="llm.local_updated", target_type="llm_config",
                         summary=f"Lokales Sprachmodell: {names[cfg['mode']]} ({cfg['model']}).",
                         level="info", details=cfg)
    return get_llm_local()


@router.post("/llm/local/install", dependencies=[Depends(require_admin)])
def install_llm_local(payload: dict[str, Any]) -> dict[str, Any]:
    """Lässt den Setup-Wächter auf dem Gerät die Modelle laden (mit Prüfsumme) und
    den Dienst starten. Mit {"stop": true}: Dienst beenden (Dateien bleiben)."""
    from app.brain import local_llm
    try:
        if payload.get("stop"):
            local_llm.request_stop()
        else:
            local_llm.request_install([str(m) for m in payload.get("models") or []])
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.post("/llm/local/test", dependencies=[Depends(require_admin)])
def test_llm_local(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Eine Testfrage ans lokale Modell (auch wenn die Betriebsart noch aus ist)."""
    import time as _time
    from app.brain import local_llm
    client = local_llm.client(force=True)
    if payload and payload.get("model") in local_llm.MODELS:
        client.model = payload["model"]
    question = str((payload or {}).get("question") or "Erzähl mir in einem Satz, was du kannst.")[:300]
    t0 = _time.monotonic()
    try:
        result = client.generate({"messages": [
            {"role": "system", "content": "Du bist Erika, ein freundlicher Haushaltsroboter. Antworte kurz auf Deutsch."},
            {"role": "user", "content": question}]}, timeout_seconds=local_llm.TIMEOUT_SECONDS)
        return {"ok": True, "reply": (result.get("reply") or "")[:400], "model": client.model,
                "ms": int((_time.monotonic() - t0) * 1000)}
    except RuntimeError as exc:
        return {"ok": False, "error": str(exc)[:200], "model": client.model}


@router.get("/llm/secondary", dependencies=[Depends(require_admin)])
def get_llm_secondary() -> dict[str, Any]:
    """Zweiter KI-Anbieter für Vergleich und Rückfall. Der Schlüssel liegt im
    gemeinsamen Schlüsselspeicher je Anbieter (llm_config.api_keys)."""
    from app.brain.llm_client import load_secondary_config
    with get_connection() as conn:
        main = read_state(conn, "llm_config", {}) or {}
    sec = load_secondary_config()
    prov = sec.get("api_provider", "")
    key = _provider_keys(main).get(prov, "")
    return {
        "api_provider":    prov,
        "api_url":         sec.get("api_url", ""),
        "model":           sec.get("model", ""),
        "use_as_fallback": bool(sec.get("use_as_fallback")),
        "api_key_set":     bool(key),
        "api_key_masked":  _mask_key(key) if key else "",
        "providers":       _LLM_PROVIDERS,
    }


@router.post("/llm/secondary", dependencies=[Depends(require_admin)])
def save_llm_secondary(payload: dict[str, Any]) -> dict[str, Any]:
    from app.brain.llm_client import SECONDARY_STATE_KEY
    prov = str(payload.get("api_provider", "")).strip()
    url = str(payload.get("api_url", "")).strip() or (_LLM_PROVIDERS.get(prov, {}).get("url") or "")
    new_key = _clean_key(payload.get("api_key"))
    with get_connection() as conn:
        main = read_state(conn, "llm_config", {}) or {}
        if new_key and prov:
            keys = _provider_keys(main)
            keys[prov] = new_key
            main["api_keys"] = keys
            if prov == main.get("api_provider"):
                main["api_key"] = new_key
            write_state(conn, "llm_config", main)
        sec = {
            "api_provider":    prov,
            "api_url":         url,
            "model":           str(payload.get("model", "")).strip(),
            "use_as_fallback": bool(payload.get("use_as_fallback")),
        }
        write_state(conn, SECONDARY_STATE_KEY, sec)
    test = _run_secondary_test()
    get_core().audit.log(
        action="llm.secondary_updated",
        target_type="llm_config",
        summary="Zweiter KI-Anbieter geändert." if test["ok"] else "Zweiter KI-Anbieter geändert — Verbindungstest fehlgeschlagen!",
        level="info" if test["ok"] else "warning",
        details={**sec, "test_result": test},
    )
    return {"ok": True, "test": test}


@router.post("/llm/secondary/test", dependencies=[Depends(require_admin)])
def test_llm_secondary(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Ohne Inhalt: gespeicherte Einstellung testen. Mit Formularwerten: genau
    diese testen, ohne zu speichern (Schlüssel leer → gespeicherter des Anbieters)."""
    if payload and payload.get("api_provider"):
        from app.brain.llm_client import ExternalLLMClient
        with get_connection() as conn:
            main = read_state(conn, "llm_config", {}) or {}
        prov = str(payload.get("api_provider", "")).strip()
        key = _clean_key(payload.get("api_key")) or _provider_keys(main).get(prov, "")
        url = str(payload.get("api_url", "")).strip() or (_LLM_PROVIDERS.get(prov, {}).get("url") or "")
        model = str(payload.get("model", "")).strip()
        if not (url and key and model):
            return {"ok": False, "error": "Anbieter, Modell oder Schlüssel fehlt"}
        cfg = {"api_url": url, "api_key": key, "model": model,
               "max_tokens": main.get("max_tokens"), "temperature": main.get("temperature")}
        return _run_secondary_test(ExternalLLMClient(config={k: v for k, v in cfg.items() if v is not None}))
    return _run_secondary_test()


def _run_secondary_test(client: Any = None) -> dict[str, Any]:
    import time as _time
    from app.brain.llm_client import secondary_client
    client = client or secondary_client()
    if client is None:
        return {"ok": False, "error": "Anbieter, Modell oder Schlüssel fehlt"}
    t0 = _time.monotonic()
    try:
        result = client.generate({
            "message": "Antworte mit genau einem Wort: Hallo",
            "messages": [
                {"role": "system", "content": "Du bist ein Testassistent. Antworte kurz."},
                {"role": "user",   "content": "Antworte mit genau einem Wort: Hallo"},
            ],
        }, timeout_seconds=30)
        return {"ok": True, "reply": (result.get("reply") or "")[:200], "model": client.model,
                "ms": int((_time.monotonic() - t0) * 1000)}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:300]}"}


_models_cache_by: dict[str, dict[str, Any]] = {}   # je Anbieter ("_main" = Hauptanbieter)
_MODELS_TTL = 3600  # 1 Stunde

# Modelle die für Konversations-KI ungeeignet sind
_NON_CHAT_IDS = frozenset({"whisper", "guard", "safeguard", "embedding", "tts", "moderation",
                           "imagen", "veo", "image", "audio", "transcribe", "realtime", "dall-e", "aqa",
                           "orpheus", "computer-use", "deep-research", "antigravity", "robotics", "lyria"})


def _models_url(api_url: str) -> str:
    """Modellliste liegt neben /chat/completions (OpenAI-kompatibel):
    …/openai/v1/models (Groq), …/v1/models (OpenAI, Mistral),
    …/v1beta/openai/models (Gemini)."""
    url = (api_url or "").strip().rstrip("/")
    if url.endswith("/chat/completions"):
        return url[: -len("/chat/completions")] + "/models"
    if "/v1/" in url:
        return url.split("/v1/")[0] + "/v1/models"
    return ""


@router.get("/llm/models", dependencies=[Depends(require_admin)])
def get_llm_models(provider: str | None = None) -> dict[str, Any]:
    """Aktuelle Modellliste direkt vom Anbieter (1 h zwischengespeichert).
    Ohne provider: der eingestellte Hauptanbieter; mit provider: dessen
    gespeicherter Schlüssel und Standard-URL (z.B. für das Zweitmodell)."""
    import json as _json
    import time as _time
    import urllib.request as _req
    from app.brain.llm_client import ExternalLLMClient

    if provider:
        prov = provider.strip()
        if prov not in _LLM_PROVIDERS or prov == "custom":
            return {"models": [], "error": "Unbekannter Anbieter"}
        with get_connection() as conn:
            main = read_state(conn, "llm_config", {}) or {}
        api_key = _provider_keys(main).get(prov, "")
        api_url = _LLM_PROVIDERS[prov]["url"]
        fallback = list(_LLM_PROVIDERS[prov]["models"])
    else:
        client = ExternalLLMClient()
        prov = "_main"
        api_key, api_url, fallback = client.api_key, client.api_url, []

    now = _time.time()
    hit = _models_cache_by.get(prov)
    if hit and now - hit["fetched_at"] < _MODELS_TTL and hit["models"]:
        return {"models": hit["models"], "cached": True}
    as_list = lambda ids: [{"id": m, "owned_by": ""} for m in ids]  # noqa: E731
    if not api_key:
        return {"models": as_list(fallback), "error": "Kein API-Key konfiguriert"}
    url = _models_url(api_url)
    if not url:
        return {"models": as_list(fallback), "error": "API-URL ungültig"}
    try:
        req = _req.Request(url, headers={"Authorization": f"Bearer {api_key}", "User-Agent": "Mozilla/5.0"})
        with _req.urlopen(req, timeout=8) as resp:
            data = _json.loads(resp.read().decode())
        models = [
            {"id": str(m["id"]).removeprefix("models/"), "owned_by": m.get("owned_by", "")}
            for m in data.get("data", [])
            if m.get("id") and not any(kw in str(m["id"]).lower() for kw in _NON_CHAT_IDS)
        ]
        models.sort(key=lambda m: m["id"])
        _models_cache_by[prov] = {"models": models, "fetched_at": now}
        return {"models": models, "cached": False}
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="llm", message=f"LLM-Modellliste konnte nicht von {url} geladen werden: {type(exc).__name__}: {exc}")
        old = (_models_cache_by.get(prov) or {}).get("models") or as_list(fallback)
        return {"models": old, "error": str(exc)}


def _run_llm_test() -> dict[str, Any]:
    """Schickt eine minimale Testanfrage an die aktuell konfigurierte LLM.
    Wirft nie — gibt {"ok": False, "error": ...} statt einer Exception zurück,
    damit save_llm_config() das Ergebnis einfach mitliefern kann."""
    from app.brain.llm_client import ExternalLLMClient
    client = ExternalLLMClient()
    if not client.is_configured():
        return {"ok": False, "error": "Keine LLM-URL konfiguriert"}
    try:
        result = client.generate({
            "message": "Antworte mit genau einem Wort: Hallo",
            "messages": [
                {"role": "system", "content": "Du bist ein Testassistent. Antworte kurz."},
                {"role": "user",   "content": "Antworte mit genau einem Wort: Hallo"},
            ],
            "personality": {"directness": 0.8, "humor": 0.0},
            "llm_max_tokens": 10,
        }, timeout_seconds=10)
        return {"ok": True, "reply": result.get("reply", ""), "model": client.model}
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="llm", message=f"LLM-Verbindungstest fehlgeschlagen (Modell {client.model}): {type(exc).__name__}: {exc}")
        return {"ok": False, "error": str(exc), "model": client.model}


@router.post("/llm/test", dependencies=[Depends(require_admin)])
def test_llm_config() -> dict[str, Any]:
    result = _run_llm_test()
    if not result["ok"]:
        status = 400 if result["error"] == "Keine LLM-URL konfiguriert" else 502
        raise HTTPException(status_code=status, detail=result["error"])
    return result


@router.get("/llm/usage")
def get_llm_usage() -> dict[str, Any]:
    from app.brain import llm_usage
    with get_connection() as conn:
        data = read_state(conn, "llm_rate_limit", {}) or {}
    # Zählung je Tag (Anfragen, Tokens, Limit-Treffer), siehe app/brain/llm_usage.py
    return {**data, "daily": llm_usage.summary()}


@router.get("/llm/costs", dependencies=[Depends(require_admin)])
def get_llm_costs() -> dict[str, Any]:
    """Was die gezählten Anfragen bei bezahlten Anbietern kosten würden."""
    from app.brain import llm_usage
    return llm_usage.costs()


@router.put("/llm/costs/prices", dependencies=[Depends(require_admin)])
def put_llm_prices(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from app.brain import llm_usage
    try:
        llm_usage.save_prices(payload)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return llm_usage.costs()


@router.post("/llm/usage/refresh", dependencies=[Depends(require_admin)])
def refresh_llm_usage() -> dict[str, Any]:
    """Macht einen Minimal-Request um aktuelle Rate-Limit-Header zu lesen."""
    from app.brain.llm_client import ExternalLLMClient
    client = ExternalLLMClient()
    if not client.is_configured():
        raise HTTPException(status_code=400, detail="Kein LLM konfiguriert")
    try:
        client.generate({
            "message": "1",
            "messages": [{"role": "user", "content": "1"}],
            "personality": {"directness": 1.0, "humor": 0.0},
            "llm_max_tokens": 1,
        }, timeout_seconds=8)
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="llm", message=f"LLM-Minimal-Request für Rate-Limit-Refresh fehlgeschlagen (Modell {client.model}): {type(exc).__name__}: {exc}")
        # Headers wurden trotzdem gespeichert (falls die Antwort teilweise ankam)
    with get_connection() as conn:
        data = read_state(conn, "llm_rate_limit", {}) or {}
    return data


@router.get("/device/identity")
def get_device_identity() -> dict[str, Any]:
    return get_core().get_device_identity()


@router.get("/sync/contract")
def get_sync_contract() -> dict[str, Any]:
    return get_core().get_sync_contract()


@router.get("/device")
def get_device() -> dict[str, Any]:
    return get_core().get_device()


@router.patch("/device", dependencies=[Depends(require_admin)])
def patch_device(payload: DevicePatchRequest) -> dict[str, Any]:
    try:
        return get_core().update_device(payload.to_patch())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/config")
def get_config() -> dict[str, Any]:
    return get_settings_service().describe()


@router.patch("/config", dependencies=[Depends(require_admin)])
def patch_config(payload: ConfigPatchRequest) -> dict[str, Any]:
    patch = payload.to_patch()
    effective = get_settings_service().update_runtime_overrides(patch)
    get_core().audit.log(
        action="config.updated",
        target_type="config",
        target_id="runtime_config",
        summary="Laufzeit-Konfiguration wurde geändert.",
        details={"patch": patch},
    )
    return {
        "effective": effective.model_dump(),
        "runtime_overrides": get_settings_service().get_runtime_overrides(),
    }



@router.get("/audit-log", dependencies=[Depends(require_admin)])
def get_audit_log(
    limit: int = 100,
    level: str | None = None,
    action: str | None = None,
) -> dict[str, Any]:
    from app.audit.service import AuditService
    return {"entries": AuditService().list_entries(limit=limit, level=level, action=action)}


@router.get("/debug/light-schedule")
def debug_light_schedule() -> dict[str, Any]:
    """Letztes Ergebnis eines zeitgesteuerten Lichtbefehls + bekannte HA-Licht-Entities + DB-Reminders."""
    from app.database.db import get_connection, read_state
    from app.search.providers.homeassistant import HomeAssistantProvider
    from datetime import datetime, timezone
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        last = read_state(conn, "last_light_schedule_result")
        all_light_reminders = [
            dict(r)
            for r in conn.execute(
                "SELECT id, fire_at, light_command, notified, dismissed, created_at "
                "FROM reminders WHERE light_command IS NOT NULL ORDER BY id DESC LIMIT 20"
            ).fetchall()
        ]
        pending_light_reminders = [
            dict(r)
            for r in conn.execute(
                "SELECT id, fire_at, light_command, notified, dismissed "
                "FROM reminders WHERE light_command IS NOT NULL AND notified=0 AND dismissed=0"
            ).fetchall()
        ]
    try:
        lights = [
            {"entity_id": l["entity_id"], "name": l["name"], "is_group": l["is_group"]}
            for l in HomeAssistantProvider().get_lights()
        ]
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="homeassistant", message=f"Licht-Liste von Home Assistant konnte nicht geladen werden (Debug-Ansicht): {type(exc).__name__}: {exc}")
        lights = [{"error": str(exc)}]
    return {
        "server_time_utc": now_iso,
        "last_execution": last,
        "all_light_reminders": all_light_reminders,
        "pending_light_reminders": pending_light_reminders,
        "known_lights": lights,
    }


@router.get("/ha/zone-home")
def get_ha_zone_home() -> dict:
    """Liest zone.home aus HA und gibt lat/lon/name zurück."""
    from app.services.homeassistant_service import HomeAssistantService
    try:
        state = HomeAssistantService().get_state("zone.home")
        if not state:
            return {"ok": False, "error": "zone.home nicht gefunden"}
        attrs = state.get("attributes") or {}
        lat = attrs.get("latitude")
        lon = attrs.get("longitude")
        if lat is None or lon is None:
            return {"ok": False, "error": "zone.home hat keine Koordinaten"}
        name = attrs.get("friendly_name") or state.get("state") or "Zuhause"
        return {"ok": True, "latitude": float(lat), "longitude": float(lon), "name": str(name)}
    except Exception as e:
        from app.audit.service import AuditService
        AuditService().log_warn(source="homeassistant", message=f"zone.home konnte nicht von Home Assistant geladen werden: {type(e).__name__}: {e}")
        return {"ok": False, "error": str(e)}


# Integrationen, die HA selbst mitbringt bzw. bei der Ersteinrichtung anlegt —
# für den Nutzer uninteressant und würden die Liste nur verstopfen.
_HA_HIDDEN_SOURCES = {"system", "onboarding", "import"}
_HA_HIDDEN_DOMAINS = {"group", "mobile_app", "analytics", "marketplace"}
# Lesbare Namen gängiger Integrationen; sonst wird der Domänenname aufbereitet.
_HA_DOMAIN_NAMES = {
    "dreame_vacuum": "Dreame-Saugroboter", "tankerkoenig": "Tankerkönig", "tradfri": "IKEA Trådfri",
    "ring": "Ring", "mqtt": "MQTT", "feedreader": "Newsfeed", "landroid_cloud": "Worx Landroid",
    "renault": "Renault / Dacia", "huawei_solar": "Huawei Solar", "fusion_solar": "Huawei FusionSolar",
    "dwd_weather_warnings": "DWD-Wetterwarnungen", "unifi": "UniFi Netzwerk", "google": "Google-Kalender",
    "waste_collection_schedule": "Abfallkalender", "cast": "Google Cast", "matter": "Matter",
    "thread": "Thread", "blueprint_studio": "Blueprint Studio", "met": "Wetter (Met.no)",
}


def _ha_domain_name(domain: str) -> str:
    return _HA_DOMAIN_NAMES.get(domain) or domain.replace("_", " ").strip().title() or "Unbekannt"


_HA_STATE_LABELS = {
    "loaded": ("ok", "läuft"),
    "setup_error": ("error", "Fehler bei der Einrichtung"),
    "setup_retry": ("warning", "versucht erneut zu verbinden"),
    "migration_error": ("error", "Fehler beim Update"),
    "failed_unload": ("warning", "hängt"),
    "not_loaded": ("off", "nicht geladen"),
    "setup_in_progress": ("warning", "startet"),
}


@router.get("/ha/integrations", dependencies=[Depends(require_admin)])
def get_ha_integrations() -> dict[str, Any]:
    """Platzhalter-Bereich "Home Assistant → Integrationen": zeigt, was in HA
    eingerichtet ist und ob es läuft. Einrichten über Erika folgt später."""
    from app.services.homeassistant_service import HomeAssistantService
    entries = HomeAssistantService().get_config_entries()
    if entries is None:
        return {"ok": False, "error": "Home Assistant ist nicht erreichbar oder der Zugang fehlt.", "items": [], "hidden": 0}
    items: list[dict[str, Any]] = []
    hidden = 0
    for e in entries:
        domain = str(e.get("domain") or "")
        if (e.get("source") in _HA_HIDDEN_SOURCES) or domain in _HA_HIDDEN_DOMAINS:
            hidden += 1
            continue
        state = str(e.get("state") or "")
        level, label = _HA_STATE_LABELS.get(state, ("warning", state or "unbekannt"))
        if e.get("disabled_by"):
            level, label = "off", "deaktiviert"
        items.append({
            "entry_id": str(e.get("entry_id") or ""),
            "supports_options": bool(e.get("supports_options")),
            "supports_reconfigure": bool(e.get("supports_reconfigure")),
            "domain": domain,
            "name": _ha_domain_name(domain),
            "title": str(e.get("title") or ""),
            "state": state,
            "level": level,
            "label": label,
            "reason": str(e.get("reason") or ""),
        })
    order = {"error": 0, "warning": 1, "ok": 2, "off": 3}
    items.sort(key=lambda i: (order.get(i["level"], 9), i["name"].lower(), i["title"].lower()))
    return {"ok": True, "items": items, "hidden": hidden}


# ── Integrationen über Erika einrichten (HA-Einrichtungsabläufe) ─────────

def _flow_call(fn, *args, **kwargs):
    from app.services.ha_flow_service import FlowError
    try:
        return fn(*args, **kwargs)
    except FlowError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


def _flow_audit(step: dict[str, Any]) -> None:
    """Nur Abschluss/Abbruch protokollieren — nie die Eingaben."""
    if step.get("type") not in ("create_entry", "abort"):
        return
    get_core().audit.log(
        action="ha.integration_flow",
        target_type="homeassistant",
        summary=f"{step.get('integration')}: {step.get('message')}",
        level="info" if step.get("type") == "create_entry" else "warning",
        details={"domain": step.get("domain"), "kind": step.get("kind"), "result": step.get("type"),
                 "reason": step.get("reason", "")},
    )


@router.post("/ha/flow/start", dependencies=[Depends(require_admin)])
def ha_flow_start(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from app.services import ha_flow_service as hf
    step = _flow_call(hf.start, str(payload.get("kind") or "config"),
                      domain=str(payload.get("domain") or ""), entry_id=str(payload.get("entry_id") or ""))
    _flow_audit(step)
    return step


@router.post("/ha/flow/step", dependencies=[Depends(require_admin)])
def ha_flow_step(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from app.services import ha_flow_service as hf
    data = payload.get("data")
    if data is not None and not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Ungültige Eingaben.")
    step = _flow_call(hf.submit, str(payload.get("kind") or ""), str(payload.get("flow_id") or ""),
                      str(payload.get("domain") or ""), data)
    _flow_audit(step)
    return step


@router.post("/ha/flow/cancel", dependencies=[Depends(require_admin)])
def ha_flow_cancel(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from app.services import ha_flow_service as hf
    _flow_call(hf.cancel, str(payload.get("kind") or ""), str(payload.get("flow_id") or ""))
    return {"ok": True}


# ── Integrationen finden, HACS, in Erika einbinden ──────────────────────

@router.get("/ha/catalog", dependencies=[Depends(require_admin)])
def ha_catalog(q: str = "") -> dict[str, Any]:
    from app.services import ha_setup_service as hs
    return {"items": _flow_call(hs.catalog, q[:60])}


@router.get("/ha/discovered", dependencies=[Depends(require_admin)])
def ha_discovered() -> dict[str, Any]:
    from app.services import ha_setup_service as hs
    return {"items": _flow_call(hs.discovered)}


@router.post("/ha/discovered/resume", dependencies=[Depends(require_admin)])
def ha_discovered_resume(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from app.services import ha_setup_service as hs
    step = _flow_call(hs.resume, str(payload.get("flow_id") or ""))
    _flow_audit(step)
    return step


@router.post("/ha/discovered/ignore", dependencies=[Depends(require_admin)])
def ha_discovered_ignore(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from app.services import ha_setup_service as hs
    _flow_call(hs.ignore, str(payload.get("flow_id") or ""), str(payload.get("title") or ""))
    return {"ok": True}


@router.get("/ha/hacs/status", dependencies=[Depends(require_admin)])
def ha_hacs_status() -> dict[str, Any]:
    from app.services import ha_setup_service as hs
    return _flow_call(hs.hacs_status)


@router.post("/ha/hacs/install", dependencies=[Depends(require_admin)])
def ha_hacs_install(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from app.services import ha_setup_service as hs
    res = _flow_call(hs.hacs_install, payload.get("confirm") is True)
    get_core().audit.log(action="ha.hacs_installed", target_type="homeassistant",
                         summary="HACS in Home Assistant installiert (Warnung zu fremdem Code bestätigt).",
                         level="warning", details={})
    return res


@router.get("/ha/hacs/search", dependencies=[Depends(require_admin)])
def ha_hacs_search(q: str = "") -> dict[str, Any]:
    from app.services import ha_setup_service as hs
    return {"items": _flow_call(hs.hacs_search, q[:60])}


@router.post("/ha/hacs/download", dependencies=[Depends(require_admin)])
def ha_hacs_download(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from app.services import ha_setup_service as hs
    res = _flow_call(hs.hacs_download, str(payload.get("repository") or ""), payload.get("confirm") is True)
    get_core().audit.log(action="ha.hacs_download", target_type="homeassistant",
                         summary=f"Community-Integration „{res.get('full_name')}“ installiert (fremder Code, bestätigt).",
                         level="warning", details={"repository": res.get("full_name"), "domain": res.get("domain")})
    return res


@router.post("/ha/restart", dependencies=[Depends(require_admin)])
def ha_restart() -> dict[str, Any]:
    from app.services import ha_setup_service as hs
    _flow_call(hs.restart_ha)
    get_core().audit.log(action="ha.restart", target_type="homeassistant",
                         summary="Home Assistant über den Admin neu gestartet.", level="info", details={})
    return {"ok": True}


@router.get("/ha/integrations/{entry_id}/adopt", dependencies=[Depends(require_admin)])
def ha_adopt_suggest(entry_id: str) -> dict[str, Any]:
    from app.services import ha_setup_service as hs
    return _flow_call(hs.suggest_adoption, entry_id)


@router.post("/ha/adopt", dependencies=[Depends(require_admin)])
def ha_adopt(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from app.services import ha_setup_service as hs
    picks = payload.get("items")
    if not isinstance(picks, list):
        raise HTTPException(status_code=400, detail="Ungültige Auswahl.")
    return _flow_call(hs.adopt, picks)


@router.post("/ha/integrations/{entry_id}/reload", dependencies=[Depends(require_admin)])
def ha_integration_reload(entry_id: str) -> dict[str, Any]:
    from app.services import ha_flow_service as hf
    _flow_call(hf.reload_entry, entry_id)
    return {"ok": True}


@router.post("/ha/integrations/{entry_id}/remove", dependencies=[Depends(require_admin)])
def ha_integration_remove(entry_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Entfernt eine Integration aus HA. Die Seite muss den Titel als
    Bestätigung mitschicken — Schutz vor versehentlichem Löschen."""
    from app.services import ha_flow_service as hf
    if not payload.get("confirm"):
        raise HTTPException(status_code=400, detail="Bitte das Entfernen bestätigen.")
    res = _flow_call(hf.remove_entry, entry_id)
    get_core().audit.log(
        action="ha.integration_removed",
        target_type="homeassistant",
        summary=f"Integration „{res.get('title') or res.get('domain')}“ aus Home Assistant entfernt.",
        level="warning",
        details={"domain": res.get("domain"), "title": res.get("title")},
    )
    return {"ok": True, **res}


@router.post("/face-recognition/status")
def face_recognition_status(payload: dict) -> dict:
    """Frontend meldet Kamera-Status der Gesichtserkennung."""
    from app.database.db import get_connection, write_state
    from datetime import datetime, timezone
    with get_connection() as conn:
        write_state(conn, "face_recognition_status", {
            "ok": bool(payload.get("ok", False)),
            "error": payload.get("error"),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })
    return {"ok": True}
