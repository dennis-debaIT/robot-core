"""Gefrierschrank: eintragen, entnehmen, fragen, erinnern, Hinweis beim Einkaufen und beim Ausfall der Steckdose."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.modules.kitchen import freezer, freezer_talk, service
from app.services import premium

TODAY = date(2026, 11, 20)


@pytest.fixture
def box(temp_db, monkeypatch):
    monkeypatch.setattr(service, "today", lambda: TODAY)
    monkeypatch.setattr(premium, "has", lambda f: True)
    plugs: list[str] = []
    monkeypatch.setattr(freezer, "_plugs", lambda: plugs)
    monkeypatch.setattr("app.modules.kitchen.talk._on", lambda: True)
    return SimpleNamespace(plugs=plugs, say=lambda t: freezer_talk.talk(t, "Lina"), names=lambda: [freezer.label(i) for i in freezer.rows()])


@pytest.mark.parametrize("said, want", [
    ("2 kg Hack", "2 kg Hack"), ("zwei Kilo Hack", "2 kg Hack"), ("ein halbes Kilo Hack", "500 g Hack"), ("500g Lachs", "500 g Lachs"), ("ein Pfund Mett", "500 g Mett"),
    ("drei Portionen Gulasch", "3 Portionen Gulasch"), ("eine Packung Erbsen", "1 Packung Erbsen"), ("vier Pizzen", "4 Pizzen"), ("Brot", "Brot"), ("noch zwei Beutel Brühe", "2 Beutel Brühe"),
    ("anderthalb Kilo Rindfleisch", "1,5 kg Rindfleisch"), ("Beutel Beeren", "1 Beutel Beeren")])
def test_amounts(said, want):
    p = freezer.parse(said)
    assert freezer.label({**p}) == want


@pytest.mark.parametrize("said, want", [
    ("Wir haben zwei Kilo Hack eingefroren", ["2 kg Hack"]),
    ("Ich habe gerade drei Pizzen eingefroren.", ["3 Pizzen"]),
    ("Erika, ich habe Brot und zwei Portionen Gulasch eingefroren", ["2 Portionen Gulasch", "Brot"]),
    ("Ich habe 500 g Lachs in den Gefrierschrank gelegt", ["500 g Lachs"]),
    ("Leg bitte ein Kilo Erbsen in die Tiefkühltruhe", ["1 kg Erbsen"]),
    ("Trag zwei Brote in die Gefrierliste ein", ["2 Brote"]),
    ("Im Gefrierschrank sind jetzt vier Burger", ["4 Burger"]),
    ("Zwei Kilo Hack eingefroren", ["2 kg Hack"]),
    ("Die Hähnchenbrust ist jetzt in der TK", ["Hähnchenbrust"]),
    ("Schreib Himbeeren auf die Tiefkühlliste", ["Himbeeren"])])
def test_put_in(box, said, want):
    answer = box.say(said)
    assert answer and answer.startswith("Notiert"), answer
    assert sorted(box.names()) == sorted(want)


@pytest.mark.parametrize("said", [
    "Mein Konto wurde eingefroren", "Der Bildschirm ist eingefroren", "Ich habe die Leitung eingefroren", "Ist der Gefrierschrank kaputt?", "Der Gefrierschrank steht offen", "Ist der Gefrierschrank noch an?",
    "Was verbraucht der Gefrierschrank an Strom?", "Erinnere mich morgen an die Tiefkühlpizza", "Kauf Tiefkühlpizza", "Setz Tiefkühlerbsen auf die Einkaufsliste", "Was kostet ein Gefrierschrank?",
    "Wie kalt muss ein Gefrierschrank sein?", "Ist der See eingefroren?", "Wie taue ich den Gefrierschrank ab?", "Haben wir noch Milch?", "Wie geht es dir?", "An der Steckdose hängt der Gefrierschrank",
    "Ich habe den Gefrierschrank abgetaut", "Die Waschmaschine ist fertig", "Wie lange läuft der Gefrierschrank schon?", "Wie friere ich Brot ein?"])
def test_other_sentences_stay_away(box, said):
    freezer.add("Brot")
    before = box.names()
    assert box.say(said) is None and box.names() == before


def test_take_out(box):
    freezer.add("Hack", 2, "kg", frozen="2026-09-01")
    freezer.add("Pizza", 3)
    assert box.say("Ich habe 500 Gramm Hack aus dem Gefrierschrank genommen") == "Ausgetragen. Es bleiben noch 1,5 kg Hack."
    assert box.say("Nimm eine Pizza aus der Tiefkühltruhe").startswith("Ausgetragen. Es bleiben noch 2 Pizz")
    assert box.say("Ich habe das Hack aufgetaut") == "Hack ist ausgetragen."
    assert box.say("Ich habe den Lachs aus dem Gefrierschrank geholt") == "Lachs steht nicht auf der Gefrierliste."
    assert box.say("Ich habe etwas von der Pizza aus dem Gefrierschrank genommen").startswith("Alles klar. Wie viel Pizza")
    assert len(box.names()) == 1


def test_oldest_goes_first_and_unclear_is_asked(box):
    freezer.add("Hack", 500, "g", frozen="2026-10-01")
    freezer.add("Hack", 400, "g", frozen="2026-11-01")
    assert box.say("Ich habe Hack aufgetaut") == "500 g Hack ist ausgetragen. Es liegt noch 400 g Hack da."
    freezer.add("Hähnchenbrust")
    freezer.add("Hähnchenschenkel")
    assert box.say("Ich habe das Hähnchen aus der TK genommen") == "Was davon: Hähnchenbrust oder Hähnchenschenkel?"
    assert len(box.names()) == 3


def test_ask(box):
    assert box.say("Was ist im Gefrierschrank?") == freezer_talk.EMPTY
    freezer.add("Hack", 2, "kg", frozen="2026-08-25")
    freezer.add("Erbsen", 1, "Packung", frozen="2026-11-10")
    for q in ("Was ist noch im Gefrierschrank?", "Was haben wir alles eingefroren?", "Was liegt in der TK?", "Zeig mir die Gefrierliste", "Was ist denn so im Gefrierschrank?"):
        a = box.say(q)
        assert a and "2 kg Hack und 1 Packung Erbsen" in a and "Bald weg sollte Hack." in a, (q, a)
    for q in ("Haben wir noch Hack eingefroren?", "Ist noch Hack im Gefrierschrank?", "Wie viel Hack ist noch in der TK?", "Haben wir noch Hack in der Tiefkühltruhe?"):
        assert box.say(q).startswith("Ja, 2 kg Hack im Gefrierschrank, seit 3 Monaten"), q
    assert box.say("Haben wir noch Lachs eingefroren?") == "Lachs steht nicht auf der Gefrierliste."
    assert "seit 10 Tagen" in box.say("Seit wann sind die Erbsen eingefroren?")
    assert box.say("Was muss bald aus dem Gefrierschrank weg?") == "Bald weg sollte: 2 kg Hack (seit 3 Monaten)."
    assert box.say("Wie lange kann man Hack einfrieren?").startswith("Etwa 3 Monate")
    assert box.say("Wie lange hält sich eingefrorenes Einhorn?") is None


def test_two_freezers(box):
    box.plugs.append("Alte TK")
    freezer.add("Brot", place="Gefrierschrank")
    assert "in der alten TK" in box.say("Ich habe zwei Kilo Hack in die alte TK gelegt")
    assert freezer.places() == ["Alte TK", "Gefrierschrank"]
    a = box.say("Was ist noch eingefroren?")
    assert "In der alten TK liegt 2 kg Hack." in a and "Im Gefrierschrank liegt Brot." in a
    assert box.say("Was ist in der alten TK?") == "In der alten TK liegt 2 kg Hack."
    assert freezer.contents("Alte TK") == " Darin: 2 kg Hack."
    assert freezer.contents("Waschmaschine") == ""


def test_new_place_by_voice(box):
    freezer.add("Brot", place="Gefrierschrank")
    box.say("Ich habe Lachs in die neue Truhe gelegt")                # ohne Gefrierwort: nicht unsere Sache
    assert box.names() == ["Brot"]
    box.say("Ich habe Lachs in die große Gefriertruhe im Keller gelegt")
    assert "Große Gefriertruhe im Keller" in freezer.places()


def test_form(box):
    service.action("freezer_save", {"name": "Hack", "amount": "2 kg", "place": "Alte TK", "frozen": "2026-11-01"})
    row = service.action("freezer_save", {"name": "Pizza", "amount": "3"})["items"]
    hack, pizza = next(i for i in row if i["name"] == "Hack"), next(i for i in row if i["name"] == "Pizza")
    assert (hack["amount"], hack["until"], hack["one"], pizza["one"]) == ("2 kg", "2027-02-01", False, True)
    # Datum geändert, Ende unberührt: der Richtwert zieht mit; ein selbst gewähltes Ende bleibt
    row = service.action("freezer_save", {"id": hack["id"], "name": "Hack", "amount": "2 kg", "place": "Alte TK", "frozen": "2026-10-01", "until": hack["until"]})["items"]
    assert next(i for i in row if i["id"] == hack["id"])["until"] == "2027-01-01"
    row = service.action("freezer_save", {"id": hack["id"], "name": "Hack", "amount": "1 kg", "place": "Alte TK", "frozen": "2026-10-01", "until": "2026-12-24"})["items"]
    assert next(i for i in row if i["id"] == hack["id"])["until"] == "2026-12-24"
    assert next(i for i in service.action("freezer_take", {"id": pizza["id"], "one": True})["items"] if i["id"] == pizza["id"])["amount"] == "2"
    assert len(service.action("freezer_take", {"id": pizza["id"]})["items"]) == 1
    for bad in ({"name": ""}, {"name": "Brot", "frozen": "2026-12-24"}, {"name": "Brot", "frozen": "quatsch"}, {"id": 999, "name": "Brot"}):
        with pytest.raises(service.KitchenError):
            service.action("freezer_save", bad)
    with pytest.raises(service.KitchenError):
        service.action("freezer_take", {"id": 999})


def test_reminder_once_by_day_and_only_with_plus(box, monkeypatch):
    freezer.add("Hack", 2, "kg", frozen="2026-08-25")
    freezer.add("Brot", frozen="2026-11-10")
    sent = []
    send = lambda t, b: sent.append((t, b))  # noqa: E731
    assert not freezer.tick(datetime(2026, 11, 20, 22), send)
    monkeypatch.setattr(premium, "has", lambda f: False)
    assert not freezer.tick(datetime(2026, 11, 20, 12), send) and freezer.view()["items"][0]["recipe"] is None
    monkeypatch.setattr(premium, "has", lambda f: True)
    assert freezer.tick(datetime(2026, 11, 20, 12), send) and not freezer.tick(datetime(2026, 11, 20, 13), send)
    assert len(sent) == 1 and "2 kg Hack (seit 3 Monaten)" in sent[0][1] and "Brot" not in sent[0][1] and "Dazu passt: " in sent[0][1]


def test_cooking_from_the_freezer(box):
    freezer.add("Hack", 2, "kg")
    assert "Hack" in box.say("Was können wir aus dem Gefrierschrank kochen?")


def test_shopping_hint(box):
    freezer.add("Rinderhack", 500, "g")
    assert freezer.stocked("Hack") == "eingefroren: 500 g" and freezer.stocked("Milch") == ""


def test_months_end():
    assert freezer.until_for("Hack", date(2026, 11, 30)) == date(2027, 2, 28) and freezer.months("Schraube") is None
    assert freezer.until_for("Hack", TODAY) - TODAY > timedelta(days=80)
