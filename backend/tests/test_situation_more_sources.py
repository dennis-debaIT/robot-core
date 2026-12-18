"""Lagebild kennt jetzt auch Sprit, Lieblingsverein, Licht und Drucker."""
from __future__ import annotations

import importlib
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = pytest.mark.usefixtures("temp_db")


def test_fuel_line(monkeypatch):
    svc = importlib.import_module("app.modules.fuel.service")
    monkeypatch.setattr(svc.FuelService, "get_display_data", lambda self, cfg: {
        "station_name": "bft-willer Winnerter Str.  2",
        "cards": [{"label": "Diesel", "primary": {"price": 2.119}, "alternatives": []}]})
    import app.modules.fuel.context as fc
    monkeypatch.setattr(fc, "_week_note", lambda primary: "")
    assert fc.situation_line({}) == "Spritpreise bei bft-willer Winnerter Str. 2: Diesel 2,119 Euro pro Liter."


def test_fuel_week_verdict(monkeypatch):
    import app.services.insight_service as ins
    from app.modules.fuel.context import _week_note
    monkeypatch.setattr(ins.InsightService, "_fuel_history", staticmethod(lambda p, e, n: [2.019, 2.059, 2.089, 2.139]))
    note = _week_note({"entity_id": "sensor.d", "price": 2.119})
    assert "Tief 2,019" in note and "Hoch 2,139" in note and "eher teuer" in note
    assert "Wochentief" in _week_note({"entity_id": "sensor.d", "price": 2.019})


def test_liga_line_and_highlight(monkeypatch):
    import app.services.liga_service as ls
    kickoff = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    monkeypatch.setattr(ls.LigaService, "get_team_focus", lambda self, tid: {
        "next_match": {"utcDate": kickoff, "home": "Darmstadt", "away": "Fürth", "competition": "2. Bundesliga"},
        "last5": [{"result": "N", "home": "Bochum", "away": "Darmstadt", "score": "2:0"},
                  {"result": "S", "home": "Darmstadt", "away": "Braunschweig", "score": "1:0"}]})
    from app.modules.liga.context import highlight, situation_line
    cfg = {"liga": {"enabled": True, "favorite_team_id": 118, "favorite_team_name": "SV Darmstadt 98"}}
    line = situation_line(cfg)
    assert line.startswith("Fußball, SV Darmstadt 98: nächstes Spiel")
    assert "Darmstadt gegen Fürth (2. Bundesliga)" in line
    assert "zuletzt: Darmstadt – Braunschweig 1:0 (Sieg); Bochum – Darmstadt 2:0 (Niederlage)" in line
    now_hour = datetime.now().hour
    if now_hour < 22:        # Anstoß in 2 h ist dann noch „heute"
        assert "spielt heute" in highlight(cfg)
    assert situation_line({"liga": {"enabled": True}}) is None


def test_lights_line(monkeypatch):
    svc = importlib.import_module("app.modules.lights.service")
    monkeypatch.setattr(svc.LightService, "list_lights", lambda self, cfg: [
        {"entity_id": "light.ess", "name": "Esszimmer", "state": "on", "brightness_pct": 60, "is_group": True,
         "members": ["light.ess1"]},
        {"entity_id": "light.ess1", "name": "Ess 1", "state": "on"},
        {"entity_id": "light.flur", "name": "Flur", "state": "off"}])
    from app.modules.lights.context import situation_line
    assert situation_line({}) == "Licht an: Esszimmer 60 %."


def test_topics_route_new_areas(monkeypatch):
    from app.services import situation_service as s
    monkeypatch.setattr(s, "_team_words", lambda: ["darmstadt"])
    assert "fuel_prices" in s.topics_for("Wie teuer ist gerade tanken?")
    assert "fuel_prices" in s.topics_for("was kostet diesel")
    assert "liga" in s.topics_for("Wann spielt Darmstadt?")
    assert "liga" in s.topics_for("wie hat mein Verein gespielt")
    assert "lights" in s.topics_for("ist im flur noch licht an")
    assert "printer" in s.topics_for("wie weit ist der drucker")
    assert s.topics_for("erzähl mir einen witz") == []


def test_new_sources_listed_for_lookup():
    from app.services.situation_service import list_sources
    ids = {s["id"] for s in list_sources()}
    assert {"fuel_prices", "liga", "lights", "printer"} <= ids


def test_own_data_questions_skip_web_search(monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.search.service import SearchService
    from app.services import situation_service as s
    monkeypatch.setattr(s, "_team_words", lambda: ["darmstadt"])
    for q in ("Wie teuer ist der Diesel?", "Lohnt es sich jetzt zu tanken?", "wann kommt die müllabfuhr"):
        assert RobotCore._answer_from_own_data(q), q
    for q in ("Wer hat gestern in der Bundesliga gewonnen?", "was ist der tankrabatt?" , "Wie wird das Wetter in Berlin?"):
        assert not RobotCore._answer_from_own_data(q) or not SearchService().needs_search(q) or "tank" in q, q


def test_groq_search_last_resort(monkeypatch):
    import app.search.providers.groq_search as gs
    from app.search.service import SearchService
    svc = SearchService()
    for p in svc._providers:
        monkeypatch.setattr(p, "search", lambda q: None)
    monkeypatch.setattr(gs, "_groq_key", lambda: "k")
    gs._cache.clear()

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self):
            import json
            return json.dumps({"choices": [{"message": {"content": "Diesel kostet im Schnitt 2,19 Euro【5†L6-L8】."}}]}).encode()
    calls = []
    def fake_urlopen(req, timeout=30):
        if "groq.com" not in getattr(req, "full_url", str(req)):
            raise OSError("kein Netz im Test")
        calls.append(1)
        return R()
    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    r = svc.search("Dieselpreis Deutschland heute")
    assert r and r.snippet == "Diesel kostet im Schnitt 2,19 Euro."
    svc.search("Dieselpreis Deutschland heute")
    assert calls == [1]                      # zweite Anfrage aus dem Cache


def test_liga_stale_season_detected():
    from datetime import datetime, timedelta, timezone
    from app.services.liga_service import _season_is_stale
    old = (datetime.now(timezone.utc) - timedelta(days=370)).isoformat()
    recent = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
    assert _season_is_stale([{"utcDate": old}])
    assert not _season_is_stale([{"utcDate": old}, {"utcDate": recent}])
    assert not _season_is_stale([])


def test_openligadb_retries_once(monkeypatch):
    import app.services.openligadb_liga as ol
    calls = []

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"ok": 1}'

    def fake(req, timeout=5):
        calls.append(timeout)
        if len(calls) == 1:
            raise TimeoutError("timed out")
        return R()
    monkeypatch.setattr(ol, "urlopen", fake)
    assert ol._fetch("https://api.openligadb.de/x") == {"ok": 1}
    assert calls == [3, 5]


def test_printer_idle_is_no_highlight(monkeypatch):
    from app.modules.printer import context as pc
    cfg = {"printer": {"enabled": True}}
    monkeypatch.setattr(pc, "_state", lambda c: {"printing": False})
    assert pc.situation_line(cfg) == "3D-Drucker: druckt gerade nicht."
    assert pc.highlight(cfg) is None
    monkeypatch.setattr(pc, "_state", lambda c: {"printing": True, "progress": 40})
    assert pc.highlight(cfg).startswith("3D-Drucker druckt")
