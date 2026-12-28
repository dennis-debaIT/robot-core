from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter

from app.services import last_good, premium
from app.services.integration_config_service import IntegrationConfigService

from .service import WasteService, format_waste_date

router = APIRouter()


# Home Assistant liefert den Abfallkalender gelegentlich kurz leer (Timeout,
# Kalender lädt gerade neu). Dann gilt der letzte gute Stand — mit neu
# berechneten Tagen und ohne Termine, die inzwischen vorbei sind.
_WASTE_KEY = "waste"
_WASTE_MAX_AGE_S = 3 * 24 * 3600


def _waste_from_last_good() -> dict[str, Any] | None:
    stale = last_good.recall(_WASTE_KEY, max_age_s=_WASTE_MAX_AGE_S)
    if not isinstance(stale, dict):
        return None
    today = date.today()
    bins = []
    for b in stale.get("bins") or []:
        try:
            d = date.fromisoformat(str(b.get("date") or ""))
        except ValueError:
            continue
        if d < today:
            continue
        bins.append({**b, "days": (d - today).days})
    if not bins:
        return None
    bins.sort(key=lambda b: b["days"])
    return {"bins": bins, "entity": stale.get("entity"), "stale": True, "as_of": stale.get("as_of")}


@router.get("/ha/waste")
def get_waste() -> dict[str, Any]:
    if not premium.has("waste"):
        return {"bins": []}                 # auch nicht der gemerkte Stand
    config = IntegrationConfigService().get_config()
    data = WasteService().get_display_data(config)
    if data.get("bins"):
        last_good.remember(_WASTE_KEY, {"bins": data["bins"], "entity": data.get("entity")})
        return data
    return _waste_from_last_good() or data


@router.post("/ha/waste/push-test")
def test_waste_push(real: bool = False) -> dict[str, Any]:
    """Sendet eine Test-Push-Benachrichtigung und gibt Diagnose-Info zurück.

    real=false (Standard): generische Test-Nachricht
    real=true: echte HA-Mülltonnen-Daten, nächster fälliger Termin
    """
    from app.services import push_service

    try:
        push_service._get_firebase_app()
    except RuntimeError as exc:
        return {"ok": False, "sent": 0, "total_tokens": 0, "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "sent": 0, "total_tokens": 0, "error": f"Firebase-Initialisierung fehlgeschlagen: {exc}"}

    try:
        tokens = push_service._get_device_tokens()
    except Exception as exc:
        return {"ok": False, "sent": 0, "total_tokens": 0, "error": f"Sync Server nicht erreichbar: {exc}"}

    if not tokens:
        return {
            "ok": False, "sent": 0, "total_tokens": 0,
            "error": "Keine Geräte registriert. Companion App verbinden und Push-Benachrichtigungen in der App erlauben.",
        }

    if real:
        try:
            cfg = IntegrationConfigService().get_config()
            waste_data = WasteService().get_display_data(cfg)
            bins = waste_data.get("bins", [])
        except Exception as exc:
            return {"ok": False, "sent": 0, "total_tokens": len(tokens), "error": f"HA-Kalenderdaten nicht abrufbar: {exc}"}

        if not bins:
            return {"ok": False, "sent": 0, "total_tokens": len(tokens), "error": "Keine Mülltonnen-Termine im HA-Kalender gefunden."}

        next_bin = bins[0]
        next_date = next_bin.get("date", "")
        labels = ", ".join(b["label"] for b in bins if b.get("date") == next_date)
        title = "🗑️ Müllabfuhr (Test)"
        body = f"{format_waste_date(next_date)} – {labels}" if next_date else labels
    else:
        title = "🗑 Test-Benachrichtigung"
        body = "Wenn du das liest, funktionieren Push-Benachrichtigungen!"

    sent = push_service.send_notification(title=title, body=body, channel="waste", data={"open": "chat", "area": "waste"})

    if sent == 0:
        return {
            "ok": False, "sent": 0, "total_tokens": len(tokens),
            "error": f"FCM-Zustellung an {len(tokens)} Gerät(e) fehlgeschlagen. Prüfe ob die App Push-Benachrichtigungen erlaubt.",
        }

    return {"ok": True, "sent": sent, "total_tokens": len(tokens), "error": None}
