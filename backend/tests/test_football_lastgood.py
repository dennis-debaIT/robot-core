"""OpenLigaDB-Ausfall: Erika nennt den zuletzt abgerufenen Stand mit Uhrzeit,
statt gar nichts zu wissen."""
from __future__ import annotations

import io
import json
import urllib.request

import pytest

from app.search.providers import football as fb
from app.search.providers.football import FootballProvider

TABLE = [
    {"teamName": "1. FC Nürnberg", "shortName": "Nürnberg", "points": 30, "won": 9, "draw": 3,
     "lost": 4, "goals": 28, "opponentGoals": 18, "matches": 16},
    {"teamName": "Hertha BSC", "shortName": "Hertha", "points": 25, "won": 7, "draw": 4,
     "lost": 5, "goals": 22, "opponentGoals": 20, "matches": 16},
]


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    monkeypatch.setattr(FootballProvider, "_down_until", 0.0)
    monkeypatch.setattr(FootballProvider, "FRESH_S", 0)


def _ok(payload):
    def fake(req, timeout=0):
        return io.BytesIO(json.dumps(payload).encode())
    return fake


def _down(req, timeout=0):
    raise TimeoutError("timed out")


def test_table_question_uses_last_good_state_when_offline(temp_db, monkeypatch):
    fp = FootballProvider()
    monkeypatch.setattr(fp, "_resolve_season_year", lambda: 2026)
    monkeypatch.setattr(fp, "detect_team_in_query", lambda q: None)
    monkeypatch.setattr(urllib.request, "urlopen", _ok(TABLE))
    assert fp._fetch_table("bl2", 2026) == TABLE      # merkt sich den Stand

    monkeypatch.setattr(urllib.request, "urlopen", _down)
    res = fp.search("Wie ist die Tabelle der 2. Bundesliga?")
    assert res is not None
    assert "Nürnberg" in res["snippet"]
    assert "Stand von" in res["snippet"] and "nicht abrufbar" in res["snippet"]
    assert "Stand von" in res["card"]["title"]
    assert res.get("stale_at")


def test_fresh_data_has_no_stale_note(temp_db, monkeypatch):
    fp = FootballProvider()
    monkeypatch.setattr(fp, "_resolve_season_year", lambda: 2026)
    monkeypatch.setattr(fp, "detect_team_in_query", lambda q: None)
    monkeypatch.setattr(urllib.request, "urlopen", _ok(TABLE))
    res = fp.search("Wie ist die Tabelle der 2. Bundesliga?")
    assert "Stand von" not in res["snippet"]
    assert "stale_at" not in res


def test_offline_without_any_saved_state_returns_none(temp_db, monkeypatch):
    fp = FootballProvider()
    monkeypatch.setattr(fp, "_resolve_season_year", lambda: 2026)
    monkeypatch.setattr(fp, "detect_team_in_query", lambda q: None)
    monkeypatch.setattr(urllib.request, "urlopen", _down)
    assert fp.search("Wie ist die Tabelle der 2. Bundesliga?") is None


def test_teams_cache_not_overwritten_with_empty_on_outage(temp_db, monkeypatch):
    from app.database.db import get_connection, read_state, write_state
    with get_connection() as conn:
        write_state(conn, fb._TEAMS_CACHE_KEY, {
            "season": 2025, "cached_at": "2025-08-01T00:00:00+00:00",
            "keywords": {"nürnberg": {"name": "1. FC Nürnberg", "short": "Nürnberg",
                                      "league_id": "bl2", "league_name": "2. Bundesliga"}},
        })
    fp = FootballProvider()
    monkeypatch.setattr(fp, "_resolve_season_year", lambda: 2026)
    monkeypatch.setattr(urllib.request, "urlopen", _down)
    team = fp.detect_team_in_query("wie hat nürnberg gespielt")
    assert team and team["short"] == "Nürnberg"
    with get_connection() as conn:
        assert read_state(conn, fb._TEAMS_CACHE_KEY)["keywords"]   # nicht geleert


def test_matchdata_saved_slim():
    m = {"team1": {"teamName": "A", "shortName": "a", "teamIconUrl": "x"},
         "team2": {"teamName": "B", "shortName": "b"}, "matchIsFinished": True,
         "matchDateTimeUTC": "2026-12-12T12:00:00Z", "matchResults": [], "goals": [1, 2, 3],
         "location": {"x": 1}}
    slim = fb._slim_match(m)
    assert "goals" not in slim and "location" not in slim
    assert slim["team1"] == {"teamName": "A", "shortName": "a"}
