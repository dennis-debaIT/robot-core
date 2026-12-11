"""Vereinsauswahl: fehlt eine Liga kurzzeitig, bleibt die letzte Liste."""
from __future__ import annotations

import importlib

liga_router = importlib.import_module("app.modules.liga.router")
from app.services import openligadb_liga


def _team(code, name, tid):
    return {"id": tid, "name": name, "league_code": code, "league_name": code}


def test_missing_league_uses_last_good_list(temp_db, monkeypatch):
    monkeypatch.setattr(liga_router, "_get_cfg", lambda: {"enabled": True})
    full = {"BL1": [_team("BL1", "Köln", 1)], "BL2": [_team("BL2", "Darmstadt", 118)],
            "BL3": [_team("BL3", "Aue", 300)]}
    monkeypatch.setattr(openligadb_liga, "get_teams", lambda code: list(full.get(code, [])))
    first = liga_router.get_liga_teams()["teams"]
    assert {t["id"] for t in first} == {1, 118, 300}
    # Nach Neustart: 2. und 3. Liga gerade nicht erreichbar
    monkeypatch.setattr(openligadb_liga, "get_teams", lambda code: list(full["BL1"]) if code == "BL1" else [])
    again = liga_router.get_liga_teams()["teams"]
    assert [t["id"] for t in again] == [1, 118, 300]
