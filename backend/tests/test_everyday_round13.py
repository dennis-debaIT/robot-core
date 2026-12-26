"""Aus dem Alltag (26.12.2026): Prognose für heute und angebotene Suche, die auch stattfindet."""
from __future__ import annotations

from importlib import import_module

import pytest

from app.brain import tool_select
from app.modules.plus import forecast as fc
from app.modules.pv import today as pv_today
from app.services import followup, lookup_offer, robot_speech
from tests.test_followups import talk  # noqa: F401
from tests.test_forecast import CFG, NOW, house  # noqa: F401
from tests.test_households import home  # noqa: F401

OFFER = "Das ist eine tolle Idee. Möchtest du, dass ich dir die genauen Öffnungszeiten für heute heraussuche?"


@pytest.mark.parametrize("text", ["wenn das geht", "wenn du das kannst", "Das wäre nett", "ja, das wäre super", "wäre lieb von dir", "kannst du gerne machen", "sehr gerne", "warum nicht", "ja bitte"])
def test_polite_yes(text):
    assert robot_speech.is_yes(text) and tool_select._YES.match(text)


@pytest.mark.parametrize("text", ["wenn das Wetter gut ist", "wäre schade", "das wäre zu teuer", "wenn es regnet", "nein danke", "wenn das geht, mach das Licht aus", "kannst du das Licht ausmachen", "warum nicht heute"])
def test_no_yes(text):
    assert not robot_speech.is_yes(text) and not tool_select._YES.match(text)


@pytest.mark.parametrize("reply,said,want", [
    (OFFER, ["vielleicht auf den Weihnachtsmarkt in Lübeck", "heute nicht"], "Öffnungszeiten Weihnachtsmarkt Lübeck heute"),
    ("Soll ich im Internet nach einem Rezept suchen?", ["Was koche ich mit Kürbis?"], "Rezept Kürbis"),
    ("Soll ich nachschauen, wann das Schwimmbad in Lübeck öffnet?", ["ja"], "Schwimmbad Lübeck Öffnungszeiten"),
    ("Soll ich mal nachschauen?", ["Wie alt wird ein Papagei?"], "alt Papagei"),
    ("Soll ich in deinem Kalender nachsehen?", ["Habe ich Zeit?"], None),
    ("Soll ich das Licht einschalten?", ["Es ist dunkel"], None),
    ("Hast du heute noch etwas vor?", ["nein"], None),
    ("Ich habe nach dem Weihnachtsmarkt gesucht.", ["Weihnachtsmarkt"], None),
])
def test_search_query(reply, said, want):
    assert lookup_offer.query(reply, said) == want


@pytest.mark.parametrize("text", ["wenn das geht", "ja bitte", "such mal", "schau mal nach"])
def test_yes_becomes_a_search(talk, text):  # noqa: F811
    assert talk("vielleicht auf den Weihnachtsmarkt in Lübeck", OFFER, text) == "Suche im Internet nach Öffnungszeiten Weihnachtsmarkt Lübeck heute"
    assert talk("Es ist dunkel", "Soll ich das Licht einschalten?", text) is None


outing = import_module("app.skills.163_outing")


@pytest.mark.parametrize("text,want,search", [
    ("vielleicht auf den Weihnachtsmarkt in Lübeck", "Soll ich nachsehen, wann der Weihnachtsmarkt in Lübeck geöffnet hat?", "Weihnachtsmarkt Lübeck Öffnungszeiten"),
    ("Ich überlege, morgen ins Schwimmbad in Lübeck zu gehen", "Soll ich nachsehen, wann das Schwimmbad in Lübeck morgen geöffnet hat?", "Schwimmbad Lübeck Öffnungszeiten morgen"),
    ("Wir wollen am Wochenende ins Multimar Wattforum", "Soll ich nachsehen, wann das Multimar Wattforum am wochenende geöffnet hat?", "Multimar Wattforum Öffnungszeiten wochenende"),
    ("Wir fahren heute in die Therme", "Soll ich nachsehen, wann die Therme heute geöffnet hat?", "Therme Öffnungszeiten heute")])
def test_outing_offers_a_search(text, want, search):
    assert outing.offer(text).lower() == want.lower() and lookup_offer.query(outing.offer(text), [text]).lower() == search.lower()


@pytest.mark.parametrize("text", ["Wir waren gestern auf dem Weihnachtsmarkt in Lübeck", "Wir gehen um 18 Uhr ins Museum", "Erinnere mich morgen an den Zoo", "Ich gehe jetzt in die Küche", "Wann hat der Zoo geöffnet?", "Wir gehen nicht ins Schwimmbad",
                                  "Trag den Zoo in den Kalender ein", "Ich fahre zur Arbeit", "Ich will auf den Parkplatz", "Wie weit ist es bis zum Zoo in Hamburg?"])
def test_no_outing(text):
    assert outing.offer(text) is None


def test_search_finds_the_query(temp_db):
    from app.search.service import SearchService
    s = SearchService()
    t = "Suche im Internet nach Öffnungszeiten Weihnachtsmarkt Lübeck heute"
    assert s.needs_search(t) and s.extract_query(t) == "Öffnungszeiten Weihnachtsmarkt Lübeck heute"


@pytest.mark.parametrize("text,want", [("und was könnte drin sein?", "heute"), ("was wäre möglich?", "heute"), ("wie viel kommt noch dazu?", "heute"), ("Was könnte es heute noch werden?", "heute"), ("Was könnte das sein?", "heute")])
def test_sun_more(talk, text, want):  # noqa: F811
    q = talk("wie viel Strom könnte ich heute produzieren", "Bei dem Wetter eher schwierig.", text)
    assert q == f"Wie viel Strom könnte die Solaranlage {want} noch produzieren?" and fc.wanted(q, []) == "solar"
    assert talk("Was ist in dem Paket?", "Das weiß ich nicht.", text) is None


@pytest.mark.parametrize("text,yes", [("wie viel Strom könnte ich heute produzieren", True), ("Wie viel Strom können wir morgen erzeugen?", True), ("Was wird die Solaranlage heute noch bringen?", True), ("Wie viel kWh erwartest du heute von der PV?", True),
                                      ("Wie viel macht die Solaranlage heute noch?", True), ("Wie viel Strom kann ich am Dienstag produzieren?", True),
                                      ("Wie viel Strom habe ich heute produziert?", False), ("Wie viel produziert die Solaranlage gerade?", False), ("Wie viel Strom werden wir heute verbrauchen?", False), ("Was kann ich heute mit Solarstrom machen?", False),
                                      ("Wie viel Strom könnte eine Anlage produzieren?", False), ("Was kann ich heute noch machen?", False), ("Wie viel Kuchen können wir heute noch produzieren?", False)])
def test_what_could_it_make(text, yes):
    assert (fc.wanted(text, []) == "solar") is yes


def test_today_so_far_and_rest(house, monkeypatch):  # noqa: F811
    monkeypatch.setattr(pv_today, "today_energy", lambda cfg: {"pv_kwh": 3.2})
    said = fc.handle("wie viel Strom könnte ich heute produzieren")
    assert said.startswith("Heute dürften insgesamt etwa") and "3,2 sind schon da" in said and "Morgen" in said
    monkeypatch.setattr(pv_today, "today_energy", lambda cfg: None)
    assert fc.handle("wie viel Strom könnte ich heute produzieren").startswith("Heute erwarte ich noch etwa")
    assert fc.handle("Wie viel Strom können wir morgen erzeugen?").startswith("Morgen erwarte ich")
    assert fc.handle("Wie viel Strom kann ich am Freitag produzieren?").startswith("Freitag erwarte ich")
    data = {"days": [{"name": "Heute", "rest": True, "kwh": 0.0, "hours": []}]}
    monkeypatch.setattr(pv_today, "today_energy", lambda cfg: {"pv_kwh": 2.0})
    assert fc.spoken_today(data, CFG, NOW) == "Heute kommt kaum noch etwas dazu. Bisher waren es 2,0 Kilowattstunden."


@pytest.mark.parametrize("text,yes", [("Wann hat der Weihnachtsmarkt in Lübeck heute auf?", True), ("Wie sind die Öffnungszeiten vom Zoo?", True), ("Wann macht das Garagentor auf?", False), ("Wann haben wir das Fenster geöffnet?", False)])
def test_opening_hours_are_looked_up(temp_db, text, yes):
    from app.search.service import SearchService
    assert SearchService().needs_search(text) is yes
    assert "Heute ist" in SearchService._open_hint("Öffnungszeiten Zoo") and not SearchService._open_hint("Papagei")


def test_closed_without_a_day_says_nothing(temp_db):
    from app.search.service import SearchResult, SearchService
    block = lambda q, s: SearchService().format_prompt_block(SearchResult(q, s, "Bad", "https://www.bad.example/zeiten/", False, None))  # noqa: E731
    text = "Öffnungszeiten in den Schulferien · Geschlossen ; Hallenbad. Öffnungszeiten · Geschlossen ; Sauna"
    head = block("Bad Öffnungszeiten morgen", text).split("(Quelle")[0]
    assert "eschlossen" not in head and "Hallenbad" in head
    dated = "Montag, Geschlossen, Vereinsschwimmen. 25. Dezember: Geschlossen."
    assert dated in block("Bad Öffnungszeiten", dated) and "nenne bad.example" in block("Bad Öffnungszeiten", dated)
    assert text in block("Geschichte vom Bad", text)


def test_day_outside_the_range(temp_db, monkeypatch):
    from datetime import datetime
    from app.search.service import SearchService
    from app.services import situation_service
    monkeypatch.setattr(situation_service, "now_local", lambda: datetime(2026, 12, 26, 10))
    text = "vom 24.-26. Dezember bleibt das Bad geschlossen"
    assert "Der 27. Dezember (Sonntag) gehört NICHT zu" in SearchService._open_hint("Bad Öffnungszeiten morgen", "", text)
    assert "Der 26. Dezember (Samstag) gehört zu" in SearchService._open_hint("Bad Öffnungszeiten heute", "", text)


def test_free_tier_gets_no_forecast(house, free_tier):  # noqa: F811
    assert "Erika Plus" in fc.handle("wie viel Strom könnte ich heute produzieren")
