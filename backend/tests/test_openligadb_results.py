"""Liga-Ergebnisse aus OpenLigaDB: richtige Abfrage und richtiger Spielstatus."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.services import openligadb_liga


def _raw(mid, kickoff, finished=False, ft=None, goals=None):
    results = [{"resultTypeID": 2, "pointsTeam1": ft[0], "pointsTeam2": ft[1]}] if ft else []
    return {
        "matchID": mid,
        "matchDateTimeUTC": kickoff.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "matchIsFinished": finished,
        "group": {"groupOrderID": 14},
        "team1": {"teamId": 1, "teamName": f"Heim {mid}", "shortName": f"H{mid}"},
        "team2": {"teamId": 2, "teamName": f"Gast {mid}", "shortName": f"G{mid}"},
        "matchResults": results,
        "goals": goals or [],
    }


def test_current_matches_prefers_season_and_matchday(monkeypatch):
    calls = []

    def fake_fetch(url):
        calls.append(url)
        if url.endswith("/getcurrentgroup/bl1"):
            return {"groupOrderID": 14}
        if "/getmatchdata/bl1/" in url:
            return [{"matchID": 1, "fresh": True}]
        return [{"matchID": 1, "fresh": False}]

    monkeypatch.setattr(openligadb_liga, "_fetch", fake_fetch)
    got = openligadb_liga._get_current_matches("bl1")
    assert got[0]["fresh"] is True
    assert not any(u.endswith("/getmatchdata/bl1") for u in calls)


def test_current_matches_never_uses_stale_short_endpoint(monkeypatch):
    def fake_fetch(url):
        if url.endswith("/getmatchdata/bl1"):
            return [{"matchID": 1, "fresh": False}]
        return None  # genaue Abfrage schlägt fehl

    monkeypatch.setattr(openligadb_liga, "_fetch", fake_fetch)
    assert openligadb_liga._get_current_matches("bl1") == []


def test_state_marks_live_and_finished(monkeypatch):
    now = datetime.now(timezone.utc)
    raw = [
        _raw(1, now - timedelta(hours=3), finished=True, ft=(2, 2)),
        _raw(2, now - timedelta(hours=3), finished=False, ft=(1, 0)),   # OpenLigaDB hinkt hinterher
        _raw(3, now - timedelta(minutes=50), finished=False, ft=(1, 0)),  # läuft gerade
        _raw(4, now + timedelta(hours=20)),
    ]
    monkeypatch.setattr(openligadb_liga, "_get_current_matches", lambda code: raw)
    openligadb_liga._state_cache.clear()

    state = openligadb_liga.get_state("BL1")
    by_id = {m["id"]: m for m in state["matches"]}
    assert by_id[1]["status"] == "FINISHED"
    assert by_id[2]["status"] == "FINISHED"
    assert by_id[3]["status"] == "IN_PLAY"
    assert by_id[3]["score"]["fullTime"] == {"home": 1, "away": 0}
    assert by_id[4]["status"] == "SCHEDULED"
    assert [m["id"] for m in state["live"]] == [3]
