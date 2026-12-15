import importlib
import os
import sys
from pathlib import Path

import pytest


BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


@pytest.fixture()
def temp_db(monkeypatch, tmp_path):
    db_path = tmp_path / "test_robot_core.db"
    monkeypatch.setenv("ROBOT_CORE_DB_PATH", str(db_path))

    import app.database.db as db_module

    importlib.reload(db_module)
    db_module.init_db()
    return db_path


@pytest.fixture(autouse=True)
def _reset_audit_throttle():
    """Die Drosselung gleicher Warnungen ist prozessweit — pro Test zurücksetzen,
    damit kein Test Meldungen eines vorherigen Tests "erbt"."""
    from app.audit.service import reset_throttle
    reset_throttle()
    yield
    reset_throttle()


@pytest.fixture(autouse=True)
def _no_live_situation(monkeypatch, request):
    """Das Lagebild (Wetter, HA, Kalender …) würde in Gesprächs-Tests echte
    Dienste abfragen. Standardmäßig leer; test_situation.py prüft es gezielt."""
    if "test_situation" in request.node.nodeid:
        yield
        return
    from app.services import situation_service
    monkeypatch.setattr(situation_service, "collect_lines", lambda *a, **k: [])
    situation_service.clear_cache()
    yield
    situation_service.clear_cache()
