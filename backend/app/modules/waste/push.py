"""Hintergrund-Loop: Push-Benachrichtigung am Vorabend der Müllabfuhr."""
from __future__ import annotations

import asyncio
from datetime import date, datetime


async def waste_push_loop() -> None:
    """Sendet täglich zur konfigurierten Uhrzeit eine Push-Notification
    falls morgen Müllabfuhr ist. Verhindert Doppelsendungen per Tages-Flag."""
    from app.audit.service import AuditService
    audit = AuditService()
    last_notified_date: str | None = None
    await asyncio.sleep(60)

    # Abfallkalender (HA) + Push-Versand — im Thread
    def _tick() -> None:
        nonlocal last_notified_date
        try:
            from app.services.integration_config_service import IntegrationConfigService
            from app.services.push_service import send_notification

            from .service import WasteService, format_waste_date

            cfg = IntegrationConfigService().get_config()
            waste_cfg = cfg.get("waste") or {}
            push_cfg = waste_cfg.get("push_notifications") or {}
            if not push_cfg.get("enabled", True):
                return

            notify_time = str(push_cfg.get("notify_time", "18:00"))
            now_local = datetime.now()
            today_str = now_local.strftime("%Y-%m-%d")
            current_hm = now_local.strftime("%H:%M")

            if current_hm == notify_time and last_notified_date != today_str:
                tomorrow_str = date.fromordinal(date.today().toordinal() + 1).isoformat()

                waste_data = WasteService().get_display_data(cfg)
                bins_tomorrow = [
                    b["label"] for b in waste_data.get("bins", [])
                    if b.get("date") == tomorrow_str
                ]
                if bins_tomorrow:
                    labels = ", ".join(bins_tomorrow)
                    date_label = format_waste_date(tomorrow_str)
                    send_notification(
                        title="🗑️ Müllabfuhr morgen",
                        body=f"{date_label} – {labels}",
                        channel="waste",
                    )
                    audit.log_info(source="waste.push", message=f"Mülltonnen-Benachrichtigung gesendet: {labels} am {date_label}")
                    last_notified_date = today_str
        except Exception as exc:
            audit.log_error(source="waste_push_loop", message=str(exc))

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(60)
