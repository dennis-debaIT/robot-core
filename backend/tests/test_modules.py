"""Modul-System (app/modules) mit dem Abfall-Modul als Pilot."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database.db import init_db  # noqa: E402
from app import modules  # noqa: E402



def _waste():
    return next(m for m in modules.all_modules() if m.id == "waste")


def test_waste_module_is_discovered(temp_db):
    m = _waste()
    assert m.name == "Abfall"
    assert m.routers and m.loops


def test_waste_route_is_registered_in_app(temp_db):
    from app.main import app
    paths = {getattr(r, "path", "") for r in app.routes}
    assert "/ha/waste" in paths
    assert "/ha/waste/push-test" in paths


def test_default_config_contains_module_defaults(temp_db):
    from app.services.integration_config_service import IntegrationConfigService
    cfg = IntegrationConfigService().default_config()
    assert cfg["waste"]["calendar_entity"] == "calendar.abfallkalender"
    assert cfg["waste"]["push_notifications"]["notify_time"] == "18:00"
    assert len(cfg["waste"]["bins"]) == 4


def test_get_config_normalizes_module_section(temp_db):
    from app.services.integration_config_service import IntegrationConfigService
    svc = IntegrationConfigService()
    svc.update_config({"waste": {"enabled": 1, "bins": [
        {"match": "gelb", "label": "", "color": "YELLOW"},
        {"match": "", "label": "kaputt", "color": "green"},
        {"match": "x", "label": "falsche Farbe", "color": "pink"},
    ]}})
    waste = svc.get_config()["waste"]
    assert waste["enabled"] is True
    assert waste["bins"] == [{"match": "gelb", "label": "gelb", "color": "yellow"}]


def test_display_flags_follow_config(temp_db):
    assert modules.display_flags({"waste": {"enabled": True}})["waste"] is True
    assert modules.display_flags({})["waste"] is False


def test_display_state_reports_waste_flag(temp_db):
    from app.api.routers.content import get_display_state
    from app.services.integration_config_service import IntegrationConfigService
    IntegrationConfigService().update_config({"waste": {"enabled": True}})
    assert get_display_state()["modules"]["waste"] is True


def test_broken_module_is_skipped(temp_db):
    """Ein Modul, das beim Import scheitert, darf den Core nicht stoppen."""
    pkg_dir = Path(modules.__file__).parent / "zz_broken_test"
    pkg_dir.mkdir(exist_ok=True)
    (pkg_dir / "__init__.py").write_text("raise RuntimeError('kaputt')\n", encoding="utf-8")
    try:
        found = modules._discover()
        assert any(m.id == "waste" for m in found)
        assert not any(m.id == "zz_broken_test" for m in found)
    finally:
        import shutil
        shutil.rmtree(pkg_dir, ignore_errors=True)


if __name__ == "__main__":
    # Immer eine frische Wegwerf-DB — NIE setdefault: im Container zeigt
    # ROBOT_CORE_DB_PATH auf die echte Datenbank (/data/robot_core.db).
    os.environ["ROBOT_CORE_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
    init_db()
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn(None)
                print("PASS", name)
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print("FAIL", name, type(exc).__name__, exc)
    sys.exit(1 if failed else 0)
