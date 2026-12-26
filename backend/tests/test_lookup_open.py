"""„Wie lange hat der Weihnachtsmarkt noch auf?“: nachsehen statt raten (26.12.2026)."""
from datetime import datetime, timezone

import pytest

from app.services import lookup_open as lo
from tests.test_followups import talk  # noqa: F401
from tests.test_households import home  # noqa: F401

Q = "wie lange hat der Weihnachtsmarkt in Lübeck noch auf? bis zu welchem Datum?"
WANT = "Weihnachtsmarkt Lübeck 2026 Dauer bis Öffnungszeiten"


@pytest.fixture(autouse=True)
def _now(monkeypatch):
    from app.services import situation_service
    monkeypatch.setattr(situation_service, "now_local", lambda: datetime(2026, 12, 26, 18, tzinfo=timezone.utc))


@pytest.mark.parametrize("text,want", [
    (Q, WANT), ("Bis wann geht der Weihnachtsmarkt in Lübeck?", WANT), ("Wie lange läuft die Ausstellung im Buddenbrookhaus noch?", "Ausstellung Buddenbrookhaus 2026 Dauer bis Öffnungszeiten"),
    ("Wie lange hat Edeka heute auf?", "Edeka Öffnungszeiten heute"), ("Bis wann hat der Supermarkt Meyer offen?", "Supermarkt Meyer Öffnungszeiten"),
    ("Wie lange läuft der Timer noch?", None), ("Wie lange läuft die Waschmaschine noch?", None), ("Wie lange ist das Fenster schon auf?", None),
    ("Wie lange fahre ich zum Weihnachtsmarkt?", None), ("Wie lange sind noch Ferien?", None), ("Wie lange reicht der Akku noch?", None), ("Wie lange hat er noch auf?", None),
    ("Wie lange ist das Licht im Flur schon an?", None), ("Bis wann muss ich auf dem Fest sein?", None)])
def test_question_becomes_a_search(text, want):
    assert lo.open_query(text) == want


@pytest.mark.parametrize("before,text,want", [
    (Q, "er hatte aber noch auf", WANT), (Q, "Suche im Internet danach", WANT), (Q, "das stimmt nicht", WANT), (Q, "google das mal", WANT),
    ("Wer hat das Telefon erfunden?", "Such mal im Internet", "Wer hat das Telefon erfunden"),
    ("Wie viel Strom habe ich verbraucht?", "das stimmt nicht", None), ("Mach das Licht im Flur an", "Suche im Internet danach", None), ("Wie spät ist es?", "er ist noch da", None)])
def test_refers_to_the_question_before(talk, before, text, want):  # noqa: F811
    assert talk(before, "Der ist schon zu.", text) == (f"Suche im Internet nach {want}" if want else None)


def test_goes_back_over_the_objection():
    assert lo.from_before("Suche im Internet danach", ["Suche im Internet danach", "er hatte aber noch auf", Q]) == WANT


@pytest.mark.parametrize("text,has,not_has", [
    ("Weihnachtsmarkt 2026: Vom 16. November bis 27. Dezember am Brunnen", "Der letzte Tag ist der 27. Dezember 2026, das ist morgen", None),
    ("2026: 16. November bis 24. Dezember 2026", "schon vorbei", None),
    ("Der Markt ist bis zum 28. Dezember 2024 geöffnet", "nicht sicher gefunden", "Der letzte Tag ist"),
    ("Vom 18. November bis 28. Dezember 2024. Termine 2026 folgen", "nicht sicher gefunden", "Der letzte Tag ist")])
def test_only_this_year_counts(text, has, not_has):
    out = lo.hint(WANT, text)
    assert has in out and "26.12.2026" in out and (not not_has or not_has not in out)
    assert lo.hint("Edeka Öffnungszeiten", text) == ""


def test_search_understands_it(temp_db):
    from app.search.service import SearchService
    s = SearchService()
    assert s.needs_search(f"Suche im Internet nach {WANT}") and s.extract_query(f"Suche im Internet nach {WANT}") == WANT
