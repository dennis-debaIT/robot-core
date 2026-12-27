"""Fußballfragen, die gerechnet werden (Abstand, Abstiegszone, Duell, letzte Spiele), Liganamen und der kurze Zwischenspeicher."""
from __future__ import annotations

import io
import json
import urllib.request
from datetime import datetime, timedelta, timezone

import pytest

from app.search.providers.football import FootballProvider

NAMES = ["Hertha", "Nürnberg", "Bielefeld", "Hannover", "Kiel", "Darmstadt"] + [f"Verein{i}" for i in range(7, 19)]
TABLE = [{"teamName": f"{n} FC", "shortName": n, "points": 60 - 3 * i, "won": 5, "draw": 5, "lost": 5, "goals": 20, "opponentGoals": 20, "matches": 15} for i, n in enumerate(NAMES)]
NOW = datetime.now(timezone.utc)


def game(a, b, days, score=None):
    t = lambda n: {"teamName": f"{n} FC", "shortName": n}  # noqa: E731
    return {"team1": t(a), "team2": t(b), "matchIsFinished": score is not None, "matchDateTimeUTC": f"{NOW + timedelta(days=days):%Y-%m-%dT%H:%M:%SZ}",
            "matchResults": [{"resultTypeID": 2, "pointsTeam1": score[0], "pointsTeam2": score[1]}] if score else []}


GAMES = [game("Kiel", "Darmstadt", -30, (2, 1)), game("Hertha", "Kiel", -9, (3, 0)), game("Kiel", "Bielefeld", -8, (1, 1)), game("Hannover", "Hertha", -8, (0, 2)), game("Darmstadt", "Kiel", 40)]


@pytest.fixture()
def fp(temp_db, monkeypatch):
    p = FootballProvider()
    p.asked = []

    def serve(req, timeout=0):
        p.asked.append(req.full_url)
        league = req.full_url.split("/")[4]
        data = [] if league == "bl1" else (TABLE if "getbltable" in req.full_url else GAMES) if league == "bl2" else [{**e, "teamName": f"Dritt {e['teamName'][-5:]}", "shortName": f"D{i}"} for i, e in enumerate(TABLE)]
        return io.BytesIO(json.dumps(data).encode())
    monkeypatch.setattr(urllib.request, "urlopen", serve)
    monkeypatch.setattr(FootballProvider, "_down_until", 0.0)
    monkeypatch.setattr(p, "_resolve_season_year", lambda: 2026)
    monkeypatch.setattr(p, "_own_league", lambda: p.LEAGUES[1])
    return p


@pytest.mark.parametrize("text, said", [
    ("Wie viele Punkte Rückstand hat Kiel auf Platz 3?", "Kiel ist auf Platz 5, 6 Punkte hinter Platz 3."),
    ("Wie viel Vorsprung hat Kiel auf Darmstadt?", "Kiel ist auf Platz 5, 3 Punkte vor Darmstadt."),
    ("Wie groß ist der Abstand von Kiel zum Abstiegsplatz?", "33 Punkte vor Platz 16"),
    ("Wer steigt gerade ab?", "Verein17 und Verein18, auf dem Relegationsplatz Verein16"),
    ("Wer ist Tabellenletzter?", "Verein18"),
    ("Wie waren die letzten Spiele von Kiel?", "1 Sieg, 1 Unentschieden, 1 Niederlage. Zuletzt zu Hause gegen Bielefeld 1:1; davor auswärts gegen Hertha 0:3"),
    ("Welche Spiele waren am letzten Spieltag?", "Der letzte Spieltag der 2. Bundesliga"),
    ("Wann geht die 2. Bundesliga weiter?", "Das nächste Spiel der 2. Bundesliga"),
])
def test_answers(fp, text, said):
    assert fp.can_handle(text)
    assert said in fp.search(text)["snippet"]


def test_duel(fp):
    ahead = fp.search("Wann spielt Kiel gegen Darmstadt?")["snippet"]
    assert "spielt Darmstadt gegen Kiel" in ahead and "ging Kiel gegen Darmstadt 2:1 aus" in ahead
    assert fp.search("Wie ist Kiel gegen Darmstadt ausgegangen?")["snippet"].startswith("Am ")


@pytest.mark.parametrize("text, league", [("Tabelle der dritten Liga", "bl3"), ("Tabelle 3. Liga", "bl3"), ("Tabelle der zweiten Liga", "bl2"), ("Tabelle 2.Bundesliga", "bl2"),
                                          ("Tabelle der ersten Liga", "bl1"), ("Tabelle der Bundesliga", "bl1"), ("Zeig die Tabelle", "bl2")])
def test_league_names(fp, text, league):
    assert fp._detect_league(text)[0] == league


def test_follow_up_needs_no_new_request(fp):
    fp.search("Wie waren die letzten Spiele von Kiel?")
    n = len(fp.asked)
    fp.search("Wie waren die letzten Spiele von Darmstadt?")
    assert not [u for u in fp.asked[n:] if "bl2" in u]


def test_old_state_is_kept_until_someone_plays(fp, monkeypatch):
    fp._fetch_matchdata("bl2", 2026); fp._fetch_table("bl2", 2026)
    monkeypatch.setattr(FootballProvider, "FRESH_S", 0.000001)
    n = len(fp.asked)
    assert fp._fetch_table("bl2", 2026) and len(fp.asked) == n          # letztes Spiel vor 8 Tagen
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, "football_lastgood:getmatchdata/bl2/2026", {"at": NOW.isoformat(), "data": GAMES + [game("Kiel", "Hannover", -0.05)]})
    fp._fetch_table("bl2", 2026)
    assert len(fp.asked) == n + 1                                        # gerade läuft eins


def test_no_stale_note_when_nothing_was_played_since(fp, monkeypatch):
    for league in ("bl1", "bl2", "bl3"):
        fp._fetch_matchdata(league, 2026)
        fp._fetch_table(league, 2026)
    from app.search.providers import football_facts as ff
    monkeypatch.setattr(FootballProvider, "_saved", staticmethod(lambda key: None))
    assert ff.played_since(fp, NOW) is True                 # von einer Liga fehlt der Spielplan


@pytest.mark.parametrize("text", ["Wer steigt aus dem Bus ab?", "Wann geht der Film weiter?", "Wer ist der Letzte?", "Wie groß ist der Abstand von Kiel nach Hannover?"])
def test_other_questions(fp, text):
    assert not fp.can_handle(text)
