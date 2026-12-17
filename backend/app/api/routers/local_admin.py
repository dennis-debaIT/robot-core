from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import FileResponse

from app.api.admin_auth import is_admin, mask_secrets, require_admin, restore_masked
from app.api.deps import LOCAL_ADMIN_CSS, LOCAL_ADMIN_INDEX
from app.services.integration_config_service import IntegrationConfigService
from app.services.homeassistant_runtime_config_service import HomeAssistantRuntimeConfigService


router = APIRouter()


@router.get("/local-admin", response_class=FileResponse)
def local_admin_page() -> Any:
    return FileResponse(
        LOCAL_ADMIN_INDEX,
        headers={"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache"},
    )


@router.get("/local-admin.css", response_class=FileResponse)
def local_admin_css() -> Any:
    return FileResponse(
        LOCAL_ADMIN_CSS,
        media_type="text/css",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache"},
    )


@router.get("/local-admin/integrations/catalog", dependencies=[Depends(require_admin)])
def get_local_admin_catalog() -> dict[str, Any]:
    service = IntegrationConfigService()
    return {
        "catalog": service.get_catalog(),
        "config": mask_secrets(service.get_config()),
    }


# Teil der Konfiguration, den das Display ohne PIN braucht (Wake-Word,
# Gesichtserkennung, …). Enthält keine Geheimnisse.
_PUBLIC_SECTIONS = ("attention", "meta")


@router.get("/display/attention-config")
def get_display_attention_config() -> dict[str, Any]:
    """Offen, ohne Geheimnisse: Wake-Word-/Gesichtserkennungs-Einstellungen für
    das Display. Gleiche Form wie /local-admin/integrations/config, damit
    display.html nur die URL tauschen muss."""
    config = IntegrationConfigService().get_config()
    return {"config": {k: config.get(k, {}) for k in _PUBLIC_SECTIONS}}


@router.get("/local-admin/integrations/config")
def get_local_admin_config(request: Request, response: Response) -> dict[str, Any]:
    config = IntegrationConfigService().get_config()
    if not is_admin(request):
        # Display (display.html liest hier attention.*) soll ohne PIN weiter
        # funktionieren — es bekommt nur die öffentlichen Abschnitte. Der
        # Header lässt die Admin-Oberfläche erkennen, dass die PIN fehlt.
        response.headers["X-Admin-Restricted"] = "1"
        return {"config": {k: config.get(k, {}) for k in _PUBLIC_SECTIONS}, "restricted": True}
    return {"config": mask_secrets(config)}


@router.patch("/local-admin/integrations/config", dependencies=[Depends(require_admin)])
def patch_local_admin_config(payload: dict[str, Any]) -> dict[str, Any]:
    service = IntegrationConfigService()
    # Maskierte Geheimnisse (z.B. "••••abcd") kommen unverändert zurück —
    # dann den gespeicherten Wert behalten statt die Maske zu speichern.
    payload = restore_masked(payload, service.get_config())
    updated = service.update_config(payload)
    return {"config": mask_secrets(updated)}


@router.post("/local-admin/system/home-assistant/test", dependencies=[Depends(require_admin)])
def test_home_assistant_connection(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    config = payload.get("home_assistant") if payload else None
    if isinstance(config, dict):
        config = restore_masked(config, HomeAssistantRuntimeConfigService.get_config())
    result = HomeAssistantRuntimeConfigService.test_connection(config)
    return {"result": mask_secrets(result) if isinstance(result, dict) else result}
