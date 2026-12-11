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


# ── Liga & PV im Modul-System ────────────────────────────────
def test_liga_and_pv_are_modules_with_routes_and_loops():
    ids = {m.id: m for m in modules.all_modules()}
    assert {"liga", "pv"} <= set(ids)
    assert ids["liga"].loops and ids["pv"].loops
    paths = {r.path for m in (ids["liga"], ids["pv"]) for rt in m.routers for r in rt.routes}
    assert any(p.startswith("/liga") for p in paths) and any(p.startswith("/ha/pv") for p in paths)


def test_liga_pv_defaults_and_normalize(temp_db):
    from app.services.integration_config_service import IntegrationConfigService
    svc = IntegrationConfigService()
    cfg = svc.get_config()
    assert cfg["liga"] == {"enabled": False, "api_key": "", "leagues": [], "favorite_team_id": None,
                           "favorite_team_name": ""}
    assert cfg["pv"]["provider"] == "solarman"
    assert cfg["pv"]["sensors"]["power"] == "sensor.solarman_total_ac_output_power_active"
    assert cfg["pv"]["sensors"]["grid"] == ""
    assert cfg["pv"]["widget_fields"]["temperature"] is False
    svc.update_config({"liga": {"enabled": "1", "api_key": " k ", "leagues": ["BL1", "XX"], "favorite_team_id": "5"},
                       "pv": {"tariffs": {"feed_in_ct": "8,2"}, "sensors": {"grid": " sensor.g "}}})
    cfg = svc.get_config()
    assert cfg["liga"]["leagues"] == ["BL1"] and cfg["liga"]["favorite_team_id"] == 5 and cfg["liga"]["api_key"] == "k"
    assert cfg["pv"]["sensors"]["grid"] == "sensor.g"
    assert isinstance(cfg["pv"]["tariffs"]["feed_in_ct"], float)


def test_liga_display_flag_needs_key_and_leagues():
    flag = lambda c: modules.display_flags({"liga": c})["liga"]
    assert flag({"enabled": True, "api_key": "k", "leagues": ["BL1"]}) is True
    assert flag({"enabled": True, "api_key": "", "leagues": ["BL1"]}) is False
    assert flag({"enabled": True, "api_key": "k", "leagues": []}) is False
    assert modules.display_flags({"pv": {"enabled": True}})["pv"] is True


def test_energy_migration_still_reads_pv_grid(temp_db):
    from app.database.db import get_connection, write_state
    from app.services.integration_config_service import IntegrationConfigService
    svc = IntegrationConfigService()
    with get_connection() as conn:
        write_state(conn, svc.state_key, {"pv": {"sensors": {"grid": "sensor.netz"}, "tariffs": {"grid_price_ct": 31}}})
    energy = svc.get_config()["energy"]
    assert energy["enabled"] is True
    assert energy["sensors"][0]["entity_id"] == "sensor.netz"
    assert energy["tariffs"]["grid_price_ct"] == 31


# ── Drucker, Turnier, Roboter im Modul-System ────────────────
def test_printer_tournament_robots_are_modules():
    ids = {m.id: m for m in modules.all_modules()}
    assert {"printer", "tournament", "robots"} <= set(ids)
    assert ids["robots"].loops
    paths = {r.path for i in ("printer", "tournament", "robots") for rt in ids[i].routers for r in rt.routes}
    assert any(p.startswith("/ha/printer") for p in paths)
    assert any(p.startswith("/tournament") for p in paths)
    assert any(p.startswith("/ha/robots") for p in paths)


def test_printer_tournament_robots_defaults_and_normalize(temp_db):
    from app.services.integration_config_service import IntegrationConfigService
    svc = IntegrationConfigService()
    cfg = svc.get_config()
    assert cfg["printer"]["entity_prefix"] == "anycubic_kobra_s1" and cfg["printer"]["enabled"] is False
    assert cfg["tournament"]["competition_code"] == "WC"
    assert cfg["robots"] == {"enabled": True, "selected_entities": [], "state_mappings": {}, "vacuum_configs": {}}
    svc.update_config({"printer": {"printer_ip": " 10.0.0.5 ", "entity_prefix": ""},
                       "tournament": {"enabled": 1, "competition_code": "", "next_start_date": "kein-datum"},
                       "robots": {"selected_entities": ["vacuum.a", "", "vacuum.a"]}})
    cfg = svc.get_config()
    assert cfg["printer"]["printer_ip"] == "10.0.0.5" and cfg["printer"]["entity_prefix"] == "anycubic_kobra_s1"
    assert cfg["tournament"]["competition_code"] == "WC" and cfg["tournament"]["next_start_date"] == ""
    assert "vacuum.a" in cfg["robots"]["selected_entities"] and "" not in cfg["robots"]["selected_entities"]


def test_new_module_display_flags():
    f = modules.display_flags
    assert f({"printer": {"enabled": True}})["printer"] is True
    assert f({"tournament": {"enabled": True, "api_key": ""}})["tournament"] is False
    assert f({"tournament": {"enabled": True, "api_key": "k"}})["tournament"] is True
    assert f({})["robots"] is False
    assert f({"robots": {"selected_entities": ["vacuum.x"]}})["robots"] is True


def test_tournament_hidden_without_match_data(monkeypatch):
    import importlib
    trn = importlib.import_module("app.modules.tournament.router")
    from app.services import tournament_service
    cfg = {"enabled": True, "api_key": "x", "competition_code": "WC"}
    monkeypatch.setattr(tournament_service.TournamentService, "get_current",
                        lambda self: {"live": [], "matchday": [], "matchday_nr": None, "error": True})
    assert trn._effective_competition(cfg) == ("WC", False)
    monkeypatch.setattr(tournament_service.TournamentService, "get_current",
                        lambda self: {"live": [], "matchday": [{"id": 1}], "matchday_nr": 2})
    monkeypatch.setattr(trn, "_final_concluded_since", lambda data: None)
    assert trn._effective_competition(cfg) == ("WC", True)
