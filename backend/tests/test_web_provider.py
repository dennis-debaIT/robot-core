from app.search.providers.web import WebProvider


class _FakeDDGS:
    """Simuliert ddgs.DDGS — pro Suchanfrage konfigurierbare
    Ergebnislisten, damit search() ohne echten Netzwerkzugriff getestet
    werden kann."""

    responses: dict[str, list[dict]] = {}
    calls: list[str] = []
    engines: list[str] = []
    blocked: set[str] = set()

    def __init__(self, timeout=None):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def text(self, query, region=None, safesearch=None, max_results=4, backend="auto"):
        self.engines.append(backend)
        if backend in self.blocked:
            raise RuntimeError("Ratelimit")
        self.calls.append(query)
        return self.responses.get(query, [])


def _install_fake_ddgs(monkeypatch, responses: dict[str, list[dict]]):
    import sys
    import types

    from app.search.providers import web
    monkeypatch.setattr(web, "ENGINES", ("google", "bing"))
    monkeypatch.setattr(web, "_state", {})
    _FakeDDGS.engines, _FakeDDGS.blocked = [], set()
    _FakeDDGS.responses = responses
    _FakeDDGS.calls = []
    monkeypatch.setitem(sys.modules, "ddgs", types.SimpleNamespace(DDGS=_FakeDDGS))
    return _FakeDDGS


def test_is_sports_query_detects_league_and_rank_and_table_words():
    provider = WebProvider()
    assert provider._is_sports_query("Wer steht in der 1. Bundesliga auf Platz 3?")
    assert provider._is_sports_query("Bundesliga Tabelle heute")
    assert provider._is_sports_query("Champions League Spielstand")
    assert not provider._is_sports_query("Aus was besteht ein Papier?")
    assert not provider._is_sports_query("Wer hat den Eiffelturm gebaut?")


def test_general_knowledge_query_searches_only_once_without_year_bias(monkeypatch, temp_db):
    """Regression: 'Aus was besteht ein Papier?' lieferte einen irrelevanten
    Treffer (Branchenbericht 'PAPIER 2026'), weil die Jahres-Erweiterung und
    die 'aktuelles Jahr gewinnt'-Priorisierung auf jede Anfrage angewendet
    wurden, nicht nur auf Fußball-Anfragen."""
    fake = _install_fake_ddgs(monkeypatch, {
        # DuckDuckGo liefert die thematisch passende Wikipedia-Antwort an
        # erster Stelle (wie in der Realität für so eine Faktenfrage zu
        # erwarten) — der Branchenbericht mit der Jahreszahl kommt erst
        # danach. Die alte year-biased Logik hätte trotzdem den
        # Branchenbericht bevorzugt, nur weil er "2026" enthält.
        "Zusammensetzung und Rohstoffe von Papier": [
            {
                "title": "Papier – Wikipedia",
                "href": "https://de.wikipedia.org/wiki/Papier",
                "body": "Papier besteht überwiegend aus Zellstofffasern, die aus Holz gewonnen werden.",
            },
            {
                "title": "PAPIER 2026 – Leistungsbericht der Branche",
                "href": "https://example.com/papier-2026",
                "body": "Der Leistungsbericht beschreibt Fortschritte der Branche in Sachen Nachhaltigkeit 2026.",
            },
        ],
    })

    provider = WebProvider()
    result = provider.search("Zusammensetzung und Rohstoffe von Papier")

    # nur EIN DDGS-Aufruf (kein Jahres-/"aktuell"-Suffix angehängt)
    assert fake.calls == ["Zusammensetzung und Rohstoffe von Papier"]
    # der erste, thematisch brauchbare Treffer gewinnt (Wikipedia), nicht
    # der PR-Bericht, nur weil er die Jahreszahl enthält
    assert result is not None
    assert "Zellstofffasern" in result["snippet"]


def test_sports_query_still_expands_with_year_and_prefers_current_league_hit(monkeypatch, temp_db):
    """Bestehendes Verhalten für Fußball-Anfragen darf sich nicht ändern."""
    import datetime as _dt
    current_year = str(_dt.datetime.now().year)

    fake = _install_fake_ddgs(monkeypatch, {
        f"Tabelle 1. Bundesliga {current_year}": [
            {
                "title": "Alte Tabelle",
                "href": "https://example.com/alt",
                "body": "Veraltete Tabelle ohne Jahresangabe, aber mit ausreichend Text für den Snippet-Test.",
            },
        ],
        f"Tabelle 1. Bundesliga aktuell {current_year}": [],
        "Tabelle 1. Bundesliga": [
            {
                "title": "Aktuelle Tabelle",
                "href": "https://example.com/aktuell",
                "body": f"1. Bundesliga Tabelle {current_year}: Bayern München auf 1. Platz.",
            },
        ],
    })

    provider = WebProvider()
    result = provider.search("Tabelle 1. Bundesliga")

    assert list(dict.fromkeys(fake.calls)) == list(fake.responses)
    assert result is not None
    assert "Bayern München" in result["snippet"]


def test_pick_first_substantial_skips_short_snippets():
    provider = WebProvider()
    results = [
        {"href": "https://a", "body": "kurz"},
        {"href": "https://b", "body": "Dies ist ein ausreichend langer und brauchbarer Such-Snippet."},
    ]

    best = provider._pick_first_substantial(results)

    assert best["href"] == "https://b"


def test_pick_first_substantial_falls_back_to_first_result_when_all_short():
    provider = WebProvider()
    results = [{"href": "https://a", "body": "kurz"}]

    best = provider._pick_first_substantial(results)

    assert best["href"] == "https://a"


def test_blocked_engine_falls_through_and_pauses(monkeypatch, temp_db):
    hit = [{"title": "T", "href": "https://x", "body": "Ein ausreichend langer Treffer von der zweiten Suchseite."}]
    fake = _install_fake_ddgs(monkeypatch, {"Grünkohl": hit})
    fake.blocked = {"google"}
    for _ in range(3):
        assert "zweiten Suchseite" in WebProvider().search("Grünkohl")["snippet"]
    # nach zwei Fehlschlägen wird Google eine Weile übersprungen
    assert fake.engines == ["google", "bing", "google", "bing", "bing"]


def test_slow_engine_does_not_block(monkeypatch, temp_db):
    import time

    from app.search.providers import web
    monkeypatch.setattr(web, "ENGINES", ("google", "bing"))
    monkeypatch.setattr(web, "_state", {})
    monkeypatch.setattr(web, "HEDGE_S", 0.1)

    def ask(engine, query):
        if engine == "google":
            time.sleep(1)
        return [{"title": engine, "href": f"https://{engine}", "body": f"Ein ausreichend langer Treffer von {engine} zum Thema."}]
    monkeypatch.setattr(web, "_ask", ask)
    t = time.monotonic()
    hits = web._search_engines("Tesla", time.monotonic() + 3)
    assert hits[0]["title"] == "bing" and time.monotonic() - t < 0.8
