from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from app.api.admin_auth import require_admin

from . import service

router = APIRouter()


# ── Verwaltung (Admin) ───────────────────────────────────────
@router.get("/webhooks", dependencies=[Depends(require_admin)])
def list_webhooks() -> dict[str, Any]:
    return {"hooks": service.list_hooks()}


@router.post("/webhooks", dependencies=[Depends(require_admin)])
def create_webhook(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        hook, token = service.create(str(payload.get("name") or ""), str(payload.get("action") or "announce"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"hook": hook, "token": token}  # Schlüssel nur jetzt im Klartext


@router.patch("/webhooks/{hook_id}", dependencies=[Depends(require_admin)])
def update_webhook(hook_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    hook = service.update(hook_id, payload)
    if not hook:
        raise HTTPException(status_code=404, detail="Webhook nicht gefunden")
    return {"hook": hook}


@router.delete("/webhooks/{hook_id}", dependencies=[Depends(require_admin)])
def delete_webhook(hook_id: str) -> dict[str, Any]:
    if not service.delete(hook_id):
        raise HTTPException(status_code=404, detail="Webhook nicht gefunden")
    return {"ok": True}


# ── Eingang ──────────────────────────────────────────────────
@router.post("/hook")
async def receive_hook(request: Request) -> dict[str, Any]:
    from app.audit.service import AuditService
    token = request.headers.get("x-erika-token") or ""
    auth = request.headers.get("authorization") or ""
    if not token and auth.lower().startswith("bearer "):
        token = auth[7:]
    hook = service.find_by_token(token)
    if not hook:
        raise HTTPException(status_code=401, detail="Ungültiger oder fehlender Schlüssel (Header X-Erika-Token)")
    if not hook.get("enabled", True):
        raise HTTPException(status_code=403, detail="Webhook ist deaktiviert")
    if not service.rate_ok(hook["id"]):
        AuditService().log_warn(source="webhook", message=f"Webhook „{hook['name']}“: Ratenlimit erreicht")
        raise HTTPException(status_code=429, detail=f"Höchstens {service.RATE_PER_MINUTE} Meldungen pro Minute")

    raw = (await request.body())[:8192].decode("utf-8", errors="replace").strip()
    message, title = raw, None
    if raw.startswith("{"):
        try:
            data = json.loads(raw)
        except ValueError:
            raise HTTPException(status_code=400, detail="Ungültiges JSON")
        message = str(data.get("message") or data.get("text") or "").strip()
        title = str(data["title"]).strip() if data.get("title") else None
    if not message:
        raise HTTPException(status_code=400, detail="message fehlt")
    nid = service.deliver(hook, message, title)
    AuditService().log_info(source="webhook", message=f"Webhook „{hook['name']}“: {message[:120]}")
    return {"ok": True, "notification_id": nid}
