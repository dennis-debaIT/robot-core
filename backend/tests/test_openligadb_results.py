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


def _fd_match(status, minutes_ago, ft=(None, None)):
    kickoff = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return {
        "status": status,
        "utcDate": kickoff.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "homeTeam": {"name": "FC Bayern München", "shortName": "Bayern", "tla": "FCB"},
        "awayTeam": {"name": "SV Werder Bremen", "shortName": "Bremen", "tla": "SVW"},
        "score": {"fullTime": {"home": ft[0], "away": ft[1]}},
        "goals": [],
    }


def test_stale_halftime_becomes_in_play(monkeypatch):
    from app.services import openligadb_service as svc
    monkeypatch.setattr(svc, "_get_oldb_matches", lambda code: [])
    late = _fd_match("PAUSED", 75)
    svc.enrich_goals(late, "BL1")
    assert late["status"] == "IN_PLAY"
    pause = _fd_match("PAUSED", 55)
    svc.enrich_goals(pause, "BL1")
    assert pause["status"] == "PAUSED"
    # Turnier: Pause vor der Verlängerung bleibt stehen
    extra = _fd_match("PAUSED", 100)
    svc.enrich_goals(extra, "WC")
    assert extra["status"] == "PAUSED"


def test_openligadb_score_and_finish_win(monkeypatch):
    from app.services import openligadb_service as svc
    oldb = [{
        "team1": {"teamName": "SV Werder Bremen", "shortName": "SVW"},
        "team2": {"teamName": "FC Bayern München", "shortName": "FCB"},
        "matchIsFinished": True,
        "matchResults": [{"resultTypeID": 2, "pointsTeam1": 1, "pointsTeam2": 3}],
        "goals": [],
    }]
    monkeypatch.setattr(svc, "_get_oldb_matches", lambda code: oldb)
    m = _fd_match("IN_PLAY", 115, ft=(1, 0))
    svc.enrich_goals(m, "BL1")
    assert m["status"] == "FINISHED"
    assert m["score"]["fullTime"] == {"home": 3, "away": 1}


def test_fdorg_timed_matches_get_live_and_final_status(monkeypatch):
    from app.services import liga_service, openligadb_service
    now = datetime.now(timezone.utc)

    def fd(mid, minutes_ago, home, away, tla_h, tla_a):
        return {
            "id": mid, "status": "TIMED", "matchday": 14,
            "utcDate": (now - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "homeTeam": {"name": home, "shortName": home, "tla": tla_h},
            "awayTeam": {"name": away, "shortName": away, "tla": tla_a},
            "score": {"fullTime": {"home": None, "away": None}},
        }

    data = {
        "competition": {"currentSeason": {"currentMatchday": 14}},
        "matches": [fd(1, 79, "Bayern", "Bremen", "FCB", "SVW"),
                    fd(2, 200, "Leipzig", "Dortmund", "RBL", "BVB")],
    }
    oldb = [{
        "team1": {"teamName": "Leipzig", "shortName": "RBL"},
        "team2": {"teamName": "Dortmund", "shortName": "BVB"},
        "matchIsFinished": True,
        "matchResults": [{"resultTypeID": 2, "pointsTeam1": 2, "pointsTeam2": 1}],
        "goals": [],
    }]
    monkeypatch.setattr(liga_service.LigaService, "_fetch", lambda self, path: {} if "/matches/" in path else data)
    monkeypatch.setattr(openligadb_service, "_get_oldb_matches", lambda code: oldb)
    liga_service.LigaService._state_cache.clear()

    state = liga_service.LigaService("k").get_state(["BL1"])[0]
    by_id = {m["id"]: m for m in state["matches"]}
    assert by_id[1]["status"] == "IN_PLAY"
    assert by_id[2]["status"] == "FINISHED"
    assert by_id[2]["score"]["fullTime"] == {"home": 2, "away": 1}


def test_failed_fetch_keeps_last_good_matchday(monkeypatch):
    import time as _time
    from app.services import openligadb_liga, openligadb_service as svc
    good = [{"matchID": 1}]
    svc._MATCHDAY_CACHE["bl1"] = (_time.time() - 120, good)  # abgelaufen, aber frisch genug
    monkeypatch.setattr(openligadb_liga, "_get_current_matches", lambda code: [])
    assert svc._get_oldb_matches("bl1") == good
    svc._MATCHDAY_CACHE["bl1"] = (_time.time() - 3600, good)  # zu alt
    assert svc._get_oldb_matches("bl1") == []
    svc._MATCHDAY_CACHE.clear()
