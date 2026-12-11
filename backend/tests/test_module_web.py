"""Modul-Oberflächen: web/display.js und web/admin.js aus dem Modulordner,
Widgets der Module im Layout."""
from __future__ import annotations

import importlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.modules as modules
from app.modules import ModuleSpec


@pytest.fixture
def fake_module(tmp_path, monkeypatch):
    """Ein Modul 'demo' mit web/display.js (ohne admin.js) und einem Widget."""
    pkg = tmp_path / "demo"
    (pkg / "web").mkdir(parents=True)
    (pkg / "web" / "display.js").write_text("ErikaDisplay.registerWidget('demo', {});", encoding="utf-8")
    (pkg / "secret.py").write_text("X = 1", encoding="utf-8")
    spec = ModuleSpec(id="demo", name="Demo", widgets=(("demo", "Demo-Widget"),))
    monkeypatch.setattr(modules, "_modules", [spec])
    monkeypatch.setattr(modules, "_dirs", {"demo": pkg})
    return spec


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(importlib.import_module("app.api.routers.module_web").router)
    return TestClient(app)


def test_lists_modules_with_web_files_and_widgets(fake_module):
    data = _client().get("/modules/web").json()
    assert data == {"modules": [{"id": "demo", "name": "Demo", "files": ["display.js"],
                                 "widgets": [{"id": "demo", "label": "Demo-Widget"}]}]}


def test_serves_only_allowed_files(fake_module):
    c = _client()
    r = c.get("/modules/web/demo/display.js")
    assert r.status_code == 200 and "registerWidget" in r.text
    assert r.headers["content-type"].startswith("text/javascript")
    assert c.get("/modules/web/demo/admin.js").status_code == 404        # nicht vorhanden
    assert c.get("/modules/web/demo/secret.py").status_code == 404       # nicht erlaubt
    assert c.get("/modules/web/demo/..%2Fsecret.py").status_code == 404
    assert c.get("/modules/web/unbekannt/display.js").status_code == 404


def test_layout_accepts_module_widgets(temp_db, fake_module):
    from app.services.layout_service import LayoutService
    saved = LayoutService().save_layout({"left": [{"widget": "demo", "size": 1}, {"widget": "gibtsnicht"}],
                                         "right": [{"widget": "calendar", "size": 2}]})
    assert saved == {"left": [{"widget": "demo", "size": 1}], "right": [{"widget": "calendar", "size": 2}]}


def test_real_modules_have_no_stray_web_files():
    """Echte Module: nur erlaubte Dateien unter web/ (sonst würden sie still ignoriert)."""
    modules._modules = None
    for m in modules.all_modules():
        web = modules.module_dir(m.id) / "web"
        if web.is_dir():
            extra = {p.name for p in web.iterdir() if p.is_file()} - set(modules.WEB_FILES)
            assert not extra, f"{m.id}: {extra}"
