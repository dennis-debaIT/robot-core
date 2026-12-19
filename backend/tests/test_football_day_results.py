"""Chat/Sprache: "Wie ist Fußball heute ausgegangen?" liefert die Ergebnisse des
Tages aus denselben Daten wie die Liga-Seite – nicht die rohe Tabelle."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.modules.liga import context as liga_ctx
from app.search.providers.football import FootballProvider


def _m(home, away, status, utc, h=None, a=None):
    return {"homeTeam": {"shortName": home}, "awayTeam": {"shortName": away},
            "status": status, "utcDate": utc,
            "score": {"fullTime": {"home": h, "away": a}}}


def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


CFG = {"liga": {"enabled": True, "api_key": "k", "leagues": ["BL1", "BL2"]}}


def _patch_state(monkeypatch, leagues):
    class FakeSvc:
        def __init__(self, *a, **k):
            pass

        def get_state(self, codes):
            return leagues
    monkeypatch.setattr("app.services.liga_service.LigaService", FakeSvc)


def test_results_today_lists_finished_live_and_upcoming(monkeypatch):
    from app.services.situation_service import now_local
    now = now_local().replace(hour=12, minute=0, second=0, microsecond=0)
    monkeypatch.setattr("app.services.situation_service.now_local", lambda: now)
    _patch_state(monkeypatch, [
        {"name": "1. Bundesliga", "matches": [
            _m("Bayern", "Bremen", "FINISHED", _iso(now - timedelta(hours=2)), 2, 0),
            _m("Leverkusen", "Frankfurt", "SCHEDULED", _iso(now + timedelta(hours=3, minutes=30))),
            _m("Gestern", "Spiel", "FINISHED", _iso(now - timedelta(days=1)), 1, 1),
        ]},
        {"name": "2. Bundesliga", "matches": [
            _m("Hertha", "Kiel", "IN_PLAY", _iso(now - timedelta(minutes=30)), 1, 0),
        ]},
    ])
    text = liga_ctx.results_answer(CFG, "wie ist fußball heute ausgegangen")
    assert text.startswith("Heute im Fußball:")
    assert "Bayern gegen Bremen 2:0" in text
    assert "Leverkusen gegen Frankfurt beginnt um 15:30 Uhr" in text
    assert "Hertha gegen Kiel steht gerade 1:0" in text
    assert "Gestern gegen Spiel" not in text
    assert "?" not in text


def test_results_without_games_today_fall_back_to_last_played(monkeypatch):
    from app.services.situation_service import now_local
    now = now_local().replace(hour=12, minute=0, second=0, microsecond=0)
    monkeypatch.setattr("app.services.situation_service.now_local", lambda: now)
    _patch_state(monkeypatch, [{"name": "1. Bundesliga", "matches": [
        _m("Bayern", "Bremen", "FINISHED", _iso(now - timedelta(days=2)), 3, 1),
        _m("Alt", "Spiel", "FINISHED", _iso(now - timedelta(days=3)), 0, 0),
    ]}])
    text = liga_ctx.results_answer(CFG, "fußball ergebnisse")
    assert text.startswith("Heute gibt es keine Spiele. Zuletzt gespielt:")
    assert "Bayern gegen Bremen 3:1" in text and "Alt gegen" not in text


def test_results_need_enabled_liga_module():
    assert liga_ctx.results_answer({"liga": {"enabled": False}}, "fußball heute") is None


def test_provider_routes_day_question_to_results(monkeypatch):
    fp = FootballProvider()
    monkeypatch.setattr(fp, "detect_team_in_query", lambda q: None)
    monkeypatch.setattr(FootballProvider, "_day_results",
                        staticmethod(lambda q: {"snippet": "Heute im Fußball: X", "title": "", "url": "", "is_stable": False}))
    assert fp.search("wie ist fußball heute ausgegangen?")["snippet"] == "Heute im Fußball: X"


def test_provider_table_question_skips_day_results(monkeypatch):
    fp = FootballProvider()
    monkeypatch.setattr(fp, "detect_team_in_query", lambda q: None)
    monkeypatch.setattr(fp, "_resolve_season_year", lambda: 2026)
    monkeypatch.setattr(FootballProvider, "_day_results", staticmethod(lambda q: {"snippet": "FALSCH"}))
    monkeypatch.setattr(fp, "_fetch_table", lambda lid, y: [
        {"teamName": "Hertha BSC", "points": 42, "won": 13, "draw": 3, "lost": 1}])
    res = fp.search("wie ist die tabelle heute in der 2. bundesliga")
    # Tabelle wird gezeigt, nicht vorgelesen
    assert res["snippet"] == "Hier ist die Tabelle der 2. Bundesliga. Vorne liegt Hertha BSC mit 42 Punkten."
    assert res["card"]["type"] == "table"
    assert res["card"]["title"] == "Tabelle 2. Bundesliga 2026/27"
    assert res["card"]["rows"][0][:2] == ["1", "Hertha BSC"]


def test_results_leave_team_questions_to_team_answer(monkeypatch):
    _patch_state(monkeypatch, [{"name": "2. Bundesliga", "matches": [
        {"homeTeam": {"name": "1. FC Nürnberg", "shortName": "Nürnberg"},
         "awayTeam": {"shortName": "Osnabrück"}, "status": "FINISHED",
         "utcDate": "2026-12-18T17:30:00Z", "score": {"fullTime": {"home": 2, "away": 2}}}]}])
    assert liga_ctx.results_answer(CFG, "wie hat Nürnberg gespielt") is None


def test_live_match_without_score_says_so():
    m = _m("Duisburg", "Aachen", "IN_PLAY", "2026-12-19T13:00:00Z")
    assert liga_ctx._match_text(m) == "Duisburg gegen Aachen läuft (noch kein Spielstand gemeldet)"


def test_relay_forwards_card():
    from app.modules.sync import erika_relay
    chunk = 'event: done\ndata: {"reply": "Hier ist die Tabelle.", "card": {"type": "table", "rows": []}}\n\n'
    ev = erika_relay._parse_sse(chunk)
    assert ev == [{"type": "done", "reply": "Hier ist die Tabelle.", "card": {"type": "table", "rows": []}}]
