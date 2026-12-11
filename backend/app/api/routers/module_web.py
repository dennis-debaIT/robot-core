"""Oberflächen der Module: Display und Admin laden ``web/display.js`` bzw.
``web/admin.js`` jedes Moduls automatisch.

* ``GET /modules/web`` – Liste der Module mit Oberflächen-Dateien und Widgets
* ``GET /modules/web/{id}/{datei}`` – liefert nur ``display.js``/``admin.js``
  aus dem Ordner ``app/modules/<ordner>/web/`` des geladenen Moduls
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.modules import WEB_FILES, all_modules, web_file

router = APIRouter()


@router.get("/modules/web")
def list_module_web() -> dict[str, Any]:
    items = []
    for m in all_modules():
        files = [name for name in WEB_FILES if web_file(m.id, name)]
        if not files and not m.widgets:
            continue
        items.append({
            "id": m.id,
            "name": m.name,
            "files": files,
            "widgets": [{"id": wid, "label": label} for wid, label in m.widgets],
        })
    return {"modules": items}


@router.get("/modules/web/{module_id}/{name}")
def get_module_web_file(module_id: str, name: str) -> FileResponse:
    path = web_file(module_id, name)
    if path is None:
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    return FileResponse(path, media_type="text/javascript; charset=utf-8",
                        headers={"Cache-Control": "no-cache"})
