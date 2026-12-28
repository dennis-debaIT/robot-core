from __future__ import annotations

import json
import os
import ssl
import urllib.error
import urllib.request
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from app.api.admin_auth import require_admin

from app.audit.service import AuditService
from app.services.feature_service import FeatureService
from app.services.license_service import LicenseService, _LICENSE_FILE
from app.services import sync_service as svc

router = APIRouter()

# Online-Lizenzserver (signiert Lizenzen). Überschreibbar via Umgebung.
# Custom-Port 8989, selbstsigniertes TLS (kein Let's Encrypt ohne Port 80/443).
_LICENSE_SERVER = os.environ.get("LICENSE_SERVER_URL", "https://lic.wdk-it.de:8989")

# Selbstsigniertes Server-Zertifikat akzeptieren: die Fälschungssicherheit
# liegt in der Ed25519-Signatur der Lizenz, nicht im Transport-TLS. Ein MITM
# kann ohne den privaten Schlüssel keine gültige Lizenz unterschieben.
_TLS_CTX = ssl.create_default_context()
_TLS_CTX.check_hostname = False
_TLS_CTX.verify_mode = ssl.CERT_NONE


def _server_activate(code: str, device_id: str) -> dict:
    """Ruft den Lizenzserver und gibt das signierte Lizenz-Dokument zurück.
    Wirft urllib-Fehler (HTTPError/URLError) bzw. ValueError weiter."""
    body = json.dumps({"code": code, "device_id": device_id}).encode("utf-8")
    req = urllib.request.Request(
        f"{_LICENSE_SERVER}/activate",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15, context=_TLS_CTX) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    lic = data.get("license")
    if not lic:
        raise ValueError("Keine Lizenz in der Serverantwort")
    return lic


def _install_and_apply(lic: dict) -> dict:
    """Lizenz installieren und bei Gültigkeit die Edition setzen."""
    result = LicenseService().install(lic)
    if result.get("valid"):
        FeatureService().set_edition(result.get("plan", "community"))
    return result


def _other_device(lic: dict, own: str) -> str:
    """Kennung, auf die eine gültige Lizenz ausgestellt ist, falls es nicht die dieses Geräts ist, sonst leer."""
    bound = str(lic.get("device_id") or "").strip()
    return bound if bound and bound != own and LicenseService().verify(lic).get("valid") else ""


def _correct_device(lic: dict) -> bool:
    """Lizenz auf eine frühere Kennung dieses Geräts → mit demselben Code neu ausstellen lassen.

    Die Erika selbst läuft damit weiter, der Sync-Server erkennt so eine Lizenz aber nicht an. Übernommen wird die
    neue nur, wenn sie sonst der alten entspricht. Das Gerätelimit prüft der Lizenzserver."""
    svc = LicenseService()
    own = svc.device_id()
    bound, code = _other_device(lic, own), str(lic.get("license_key") or "").strip()
    if not bound or not code:
        return False
    try:
        new = _server_activate(code, own)
        check = svc.verify(new)
        if not check.get("valid") or new.get("device_id") != own or new.get("license_key") != code or check.get("plan") != lic.get("plan") \
                or (lic.get("sync_url") and new.get("sync_url") != lic.get("sync_url")):
            raise ValueError("Die neue Lizenz passt nicht zur bisherigen")
        svc.install(new)
    except urllib.error.HTTPError as exc:
        why = "Gerätelimit erreicht, die alte Kennung belegt noch einen Platz" if exc.code == 409 else f"HTTP {exc.code}"
        AuditService().log_warn(source="license", message=f"Lizenz ist auf {bound} ausgestellt, dieses Gerät ist {own}. Neu ausstellen ging nicht: {why}.")
        return False
    except Exception as exc:  # noqa: BLE001 — die bisherige Lizenz bleibt, morgen wieder
        AuditService().log_warn(source="license", message=f"Lizenz ist auf {bound} ausgestellt, dieses Gerät ist {own}. Neu ausstellen ging nicht: {type(exc).__name__}: {exc}")
        return False
    AuditService().log(action="license.device_corrected", target_type="license", summary=f"Lizenz von der alten Kennung {bound} auf {own} umgestellt.")
    return True


def renew_license() -> str | None:
    """Periodisches Renewal + Edition-Abgleich (vom Hintergrund-Loop aufgerufen).

    1. Abo-Lizenz: beim Server verlängern (frische, länger gültige Lizenz).
    2. Danach Edition an den TATSÄCHLICHEN Lizenzstatus angleichen:
       gültig → Plan, abgelaufen/gesperrt/ungültig → community.
       set_edition() löst bei Änderung den Rebuild aus → entfernt den Paid-Code
       physisch aus dem Image (bzw. bringt ihn rein). Damit werden Features bei
       Ablauf nicht nur im Frontend, sondern auch im Image deaktiviert.

    Grace Period bleibt erhalten: Server kurz offline + Lizenz noch nicht
    abgelaufen → Edition bleibt plan (kein Rebuild). Erst wenn valid_until
    überschritten ist → community + Rebuild.
    """
    svc = LicenseService()
    lic = svc.load()
    if not lic:
        return None  # keine Lizenz (Community-Gerät) — nichts zu tun

    # Abo (kein Lifetime): beim Server zu verlängern versuchen
    if lic.get("valid_until"):
        code = str(lic.get("license_key") or "").strip()
        if code:
            try:
                return _install_and_apply(_server_activate(code, svc.device_id())).get("plan")
            except Exception as exc:
                AuditService().log_warn(source="license", message=f"Lizenz-Renewal beim Lizenzserver fehlgeschlagen (Grace Period greift): {type(exc).__name__}: {exc}")
                # offline/gesperrt → unten Edition mit Ablaufstatus abgleichen

    if not lic.get("valid_until") and _correct_device(lic):
        lic = svc.load() or lic

    # Lifetime ohne sync_jwt: einmalig erneuern damit Sync-Credentials nachgetragen werden
    if not lic.get("valid_until") and not lic.get("sync_jwt"):
        code = str(lic.get("license_key") or "").strip()
        if code:
            try:
                _install_and_apply(_server_activate(code, svc.device_id()))
            except Exception as exc:
                AuditService().log_warn(source="license", message=f"Einmaliges Lizenz-Renewal für Sync-Credentials-Nachtrag fehlgeschlagen: {type(exc).__name__}: {exc}")

    # Edition an den effektiven Lizenzstatus angleichen (Live-Ablaufprüfung).
    # Bei Änderung triggert set_edition den Rebuild (Paid-Code rein/raus).
    effective = svc.current_edition()
    FeatureService().set_edition(effective)
    return effective if effective != "community" else None


@router.get("/license/status")
def license_status() -> dict:
    svc = LicenseService()
    result = svc.status()
    result["device_id"] = LicenseService.device_id()
    result["bound_to"] = _other_device(svc.load() or {}, result["device_id"]) if result.get("valid") else ""
    return result


@router.post("/license/activate", dependencies=[Depends(require_admin)])
def activate_license(payload: dict) -> dict:
    """Kunde gibt nur den Code ein → Server signiert eine an dieses Gerät
    gebundene Lizenz → wird lokal installiert."""
    code = str(payload.get("code") or "").strip().upper()
    if not code:
        raise HTTPException(400, "Lizenzcode erforderlich")
    try:
        lic = _server_activate(code, LicenseService.device_id())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode("utf-8")).get("detail", "")
        except Exception:
            detail = ""
        raise HTTPException(400 if e.code == 401 else e.code, detail or f"Aktivierung fehlgeschlagen (HTTP {e.code})")
    except urllib.error.URLError:
        raise HTTPException(503, "Lizenzserver nicht erreichbar — Internetverbindung prüfen")
    except ValueError:
        raise HTTPException(502, "Ungültige Antwort vom Lizenzserver")
    result = _install_and_apply(lic)
    AuditService().log(
        action="license.activated",
        target_type="license",
        summary="Lizenz wurde aktiviert.",
        details={"valid": result.get("valid"), "plan": result.get("plan"), "reason": result.get("reason")},
    )
    return result


@router.post("/license", dependencies=[Depends(require_admin)])
def install_license(payload: dict) -> dict:
    """Signierte license.json direkt hochladen (Fallback ohne Server)."""
    result = _install_and_apply(payload)
    AuditService().log(
        action="license.installed",
        target_type="license",
        summary="Lizenz wurde manuell installiert.",
        details={"valid": result.get("valid"), "plan": result.get("plan"), "reason": result.get("reason")},
    )
    return result


@router.post("/license/pair-device", dependencies=[Depends(require_admin)])
def pair_device(payload: dict) -> dict:
    """Koppelt dieses Gerät mit einer eigenständigen Geräte-Identität beim
    Sync Server, statt sich weiterhin als die Person hinter email/password
    auszugeben (nötig damit z.B. das Display Nachrichten an die eigenen
    Haushaltsmitglieder senden kann). email/password werden bewusst aus dem
    Request gelesen statt aus license.json — erzwingt aktive Bestätigung bei
    jeder (Re-)Kopplung."""
    email = str(payload.get("email") or "").strip()
    password = str(payload.get("password") or "").strip()
    if not email or not password:
        raise HTTPException(400, "email und password sind erforderlich")

    lic: dict = {}
    if _LICENSE_FILE.exists():
        try:
            lic = json.loads(_LICENSE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    url = str(lic.get("sync_url") or "").rstrip("/")
    if not url:
        raise HTTPException(400, "Kein Sync-Server konfiguriert")

    login_result = svc._do_login(url, email, password)
    if not login_result:
        why = svc.check_login(url, email, password)
        raise HTTPException(502 if why in ("", "-") else 400, "Der Sync-Server antwortet gerade nicht. Versuch es gleich noch einmal." if why in ("", "-") else why)
    access_token, _refresh = login_result

    device_token = svc._do_issue_device_token(url, access_token)
    if not device_token:
        raise HTTPException(502, "Gerätekopplung beim Sync Server fehlgeschlagen")

    lic["sync_device_token"] = device_token
    lic.pop("sync_password", None)
    lic["sync_email"] = email
    _LICENSE_FILE.write_text(json.dumps(lic, indent=2), encoding="utf-8")
    svc.reset_token_cache()

    AuditService().log(
        action="license.device_paired",
        target_type="license",
        summary="Gerät wurde mit eigenständiger Geräte-Identität gekoppelt.",
    )
    return {"ok": True}


@router.delete("/license", dependencies=[Depends(require_admin)])
def remove_license() -> dict:
    """Lizenz entfernen → zurück auf Community."""
    try:
        Path(_LICENSE_FILE).unlink(missing_ok=True)
    except OSError:
        pass
    FeatureService().set_edition("community")
    AuditService().log(
        action="license.removed",
        target_type="license",
        summary="Lizenz wurde entfernt — zurück auf Community.",
    )
    return {"removed": True, "plan": "community"}
