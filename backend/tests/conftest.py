import importlib
import os
import sys
from pathlib import Path

import pytest

try:
    import numpy  # noqa: F401 — vorab: Lädt es ein Hintergrundfaden gerade halb, bricht pytest.approx ab
except ImportError:
    pass


BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


@pytest.fixture(scope="session", autouse=True)
def _base_db(tmp_path_factory):
    """Tests ohne ``temp_db`` brauchen auch Tabellen. Sonst hängt es davon ab, welcher Test vorher lief."""
    before = os.environ.get("ROBOT_CORE_DB_PATH")
    os.environ["ROBOT_CORE_DB_PATH"] = str(tmp_path_factory.mktemp("base") / "base.db")
    import app.database.db as db_module
    importlib.reload(db_module)
    db_module.init_db()
    yield
    if before is None:
        os.environ.pop("ROBOT_CORE_DB_PATH", None)
    else:
        os.environ["ROBOT_CORE_DB_PATH"] = before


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
def _reset_football_pause():
    """Die Pause nach „zu viele Anfragen“ gilt für alle Fußball-Abfragen im Prozess."""
    from app.services import openligadb_liga
    openligadb_liga._pause.clear()
    openligadb_liga._pause["until"] = 0.0
    yield


@pytest.fixture(autouse=True)
def _reset_llm_limits():
    """Gemerkte Kontingent-Sperren der Sprachmodelle sind prozessweit."""
    from app.brain import llm_client
    llm_client._limited.clear()
    yield
    llm_client._limited.clear()


@pytest.fixture(autouse=True)
def _licensed(monkeypatch, request):
    """Die meisten Tests prüfen das volle Haus. Was ohne Lizenz gilt, prüft die Fixture ``free_tier``."""
    if "free_tier" in request.fixturenames or "test_sync_service_fixes" in request.node.nodeid:
        return
    from app.services import premium
    monkeypatch.setattr(premium, "has", lambda feature: True)


@pytest.fixture()
def free_tier(monkeypatch):
    from app.services import premium
    monkeypatch.setattr(premium, "has", lambda feature: False)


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


@pytest.fixture(autouse=True)
def _no_device_local_llm(monkeypatch, tmp_path):
    """Die Tests laufen auch im echten Container — dort liegt ggf. das lokale
    Sprachmodell (/models/llm), wodurch „zuerst lokal“ automatisch an wäre.
    Standardmäßig: kein Modell, kein Flag. test_local_llm.py setzt eigene Pfade."""
    monkeypatch.setenv("LOCAL_LLM_DIR", str(tmp_path / "no-local-llm"))
    monkeypatch.setenv("LOCAL_LLM_FLAG", str(tmp_path / "no-local-llm.flag"))


@pytest.fixture(autouse=True)
def _no_live_push_or_sync(monkeypatch, tmp_path):
    """Kein Test darf echte Push-Nachrichten verschicken oder den echten Sync-
    Account benutzen. Die Tests laufen auch im echten Container (gleiche
    Umgebung, gleiches /data) — ohne diese Sperre landeten Test-Benachrichtigungen
    ("Testnachricht", "Robert: gewechselt zu Blockiert") auf den Handys des Kunden.
    Tests, die das gezielt prüfen, setzen ihre eigenen Attrappen darüber."""
    for var in ("FIREBASE_CREDENTIALS_B64", "FIREBASE_CREDENTIALS_FILE", "SYNC_SERVER_URL",
                "SYNC_SERVER_TOKEN", "SYNC_EMAIL", "SYNC_PASSWORD"):
        monkeypatch.delenv(var, raising=False)
    from app.services import push_service, sync_service
    monkeypatch.setattr(push_service, "_app", None)
    monkeypatch.setattr(sync_service, "_LICENSE_FILE", tmp_path / "keine-license.json")
    # ebenso die echte Lizenzdatei (Lizenz-Endpunkte schreiben/löschen sie)
    from app.services import license_service
    monkeypatch.setattr(license_service, "_LICENSE_FILE", tmp_path / "keine-license.json")
    try:
        from app.api.routers import license as license_router
        monkeypatch.setattr(license_router, "_LICENSE_FILE", tmp_path / "keine-license.json")
    except Exception:
        pass
