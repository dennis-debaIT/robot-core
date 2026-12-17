"""Hintergrund-Loops des Lichter-Moduls (Abgleich mit der Erika-App über den Sync Server)."""
from __future__ import annotations

import asyncio


async def light_command_poll_loop(interval_seconds: int = 1) -> None:
    """Pollt Licht-Befehle jede Sekunde für schnelle Reaktion auf App-Befehle."""
    from app.services import sync_service as _sync
    from app.services.integration_config_service import IntegrationConfigService as _ICS
    from app.audit.service import AuditService
    _audit = AuditService()
    await asyncio.sleep(38)

    def _poll() -> int:
        url, tok = _sync.get_credentials()
        if not (url and tok):
            return 0
        cfg = _ICS().get_config()
        if not (cfg.get("sync") or {}).get("modules", {}).get("lights", False):
            return 0
        # Läuft das Erika-Relay, holt es die Lichtbefehle mit ab — sonst
        # würden beide Loops dieselben Befehle doppelt ausführen.
        from app.modules.sync import erika_relay as _relay
        if _relay.active_areas(cfg):
            return 0
        return _sync.poll_light_commands()

    while True:
        try:
            executed = await asyncio.to_thread(_poll)
            if executed:
                # Sofort nach Befehlsausführung Status pushen — nicht auf HA-WS warten
                await asyncio.sleep(0.3)
                await asyncio.to_thread(_sync.push_lights)
        except Exception as exc:
            _audit.log_warn(source="light_command_poll_loop", message=f"Licht-Befehl-Polling fehlgeschlagen: {type(exc).__name__}: {exc}")
        await asyncio.sleep(interval_seconds)


async def ha_lights_ws_loop() -> None:
    """Abonniert HA WebSocket für state_changed auf Licht-Entitäten und pusht
    sofort zum Sync Server — kein Polling-Intervall nötig."""
    import json as _json
    from app.services import sync_service as _sync
    from app.services.integration_config_service import IntegrationConfigService as _ICS
    from app.audit.service import AuditService
    _audit = AuditService()

    await asyncio.sleep(40)

    while True:
        try:
            # get_credentials kann einen Login am Sync Server auslösen — im Thread
            url, tok = await asyncio.to_thread(_sync.get_credentials)
            if not (url and tok):
                await asyncio.sleep(60)
                continue

            # Konfig liegt in SQLite — im Thread lesen
            cfg = await asyncio.to_thread(lambda: _ICS().get_config())
            if not (cfg.get("sync") or {}).get("modules", {}).get("lights", False):
                await asyncio.sleep(60)
                continue

            from app.services.homeassistant_runtime_config_service import HomeAssistantRuntimeConfigService as _HARCS
            runtime = await asyncio.to_thread(_HARCS.to_public_payload)
            base_url = str(runtime.get("base_url") or "")
            ha_token = str(runtime.get("token") or "")
            if not (base_url and ha_token):
                await asyncio.sleep(60)
                continue

            ws_url = base_url.replace("https://", "wss://").replace("http://", "ws://") + "/api/websocket"

            import websockets
            async with websockets.connect(ws_url) as ws:
                # Authentifizierung
                msg = _json.loads(await ws.recv())
                if msg.get("type") != "auth_required":
                    await asyncio.sleep(30)
                    continue
                await ws.send(_json.dumps({"type": "auth", "access_token": ha_token}))
                msg = _json.loads(await ws.recv())
                if msg.get("type") != "auth_ok":
                    await asyncio.sleep(60)
                    continue

                # state_changed abonnieren
                await ws.send(_json.dumps({"id": 1, "type": "subscribe_events", "event_type": "state_changed"}))
                await ws.recv()  # result-Bestätigung

                async for raw in ws:
                    try:
                        event = _json.loads(raw)
                        if event.get("type") != "event":
                            continue
                        data = (event.get("event") or {}).get("data") or {}
                        entity_id = str(data.get("entity_id") or "")
                        if not (entity_id.startswith("light.") or entity_id.startswith("switch.")):
                            continue
                        await asyncio.to_thread(_sync.push_lights)
                    except Exception as exc:
                        _audit.log_warn(source="ha_lights_ws_loop", message=f"Licht-Event konnte nicht an Sync Server gepusht werden: {type(exc).__name__}: {exc}")
        except Exception as exc:
            _audit.log_warn(source="ha_lights_ws_loop", message=f"HA-Lichter-WebSocket-Verbindung fehlgeschlagen: {type(exc).__name__}: {exc}")
        await asyncio.sleep(10)  # Reconnect-Pause bei Verbindungsabbruch
