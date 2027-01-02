"""Eine Suche über alle Bereiche"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.services import app_info, find_all as A
from app.services.note_service import NoteService
from tests.test_document import pc  # noqa: F401
from tests.test_documents import box, doc  # noqa: F401


def event(title, days, hour=10, **more):
    at = (datetime.now(timezone.utc) + timedelta(days=days)).replace(hour=hour, minute=0, second=0, microsecond=0)
    return {"summary": title, "start": {"dateTime": at.isoformat()}, "end": {"dateTime": (at + timedelta(hours=1)).isoformat()}, "uid": title, "_entity_id": "calendar.familie", **more}


@pytest.fixture
def house(box, monkeypatch):  # noqa: F811
    from app.database.db import get_connection
    from app.modules.calendar import overlap
    from app.modules.plus import receipts
    from app.services.sync_service import create_item
    monkeypatch.setattr(A, "_calendar", {"at": 0.0, "events": None})
    box["events"] = [event("Klempner Waschmaschine", 5), event("Klempner Waschmaschine", 12), event("Zahnarzt", -30), event("Zahnarzt", -200)]
    box["asked_ha"] = 0

    def between(a, b):
        box["asked_ha"] += 1
        return box["events"]
    monkeypatch.setattr(overlap, "between", between)
    with get_connection() as conn:
        me = conn.execute("SELECT id FROM persons WHERE name='Tobias'").fetchone()["id"]
        other = conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES ('Lina', '2027-01-01', '2027-01-01')").lastrowid
        for text, who in (("Waschmaschine entkalken", "Tobias"), ("Waschmaschine für Lina", "Lina"), ("Waschmaschine allgemein", None)):
            conn.execute("INSERT INTO reminders(text, fire_at, person_name, created_at) VALUES (?, '2027-03-01T09:00:00+00:00', ?, '2027-01-01')", (text, who))
    NoteService().create("Wasserhahn", "Der Haupthahn für die Waschmaschine sitzt links im Keller", None)
    NoteService().create("Geheim", "Neue Waschmaschine als Überraschung", other)
    NoteService().create("Meins", "Waschmaschine hat 1400 Umdrehungen", me)
    receipts.store({"title": "Waschmaschine Modell 7", "shop": "Musterladen", "bought": "2026-05-03", "amount": "499", "until": "2028-05-03", "note": ""}, "Tobias", None)
    create_item("Waschmaschinenreiniger")
    return box


def areas(text, person="Tobias"):
    return {g["area"]: [e["title"] for e in g["items"]] for g in A.search(text, person)["groups"]}


def test_one_word_finds_everything(house):
    doc("Anleitung. Das Flusensieb der Waschmaschine reinigen Sie monatlich.", "Haushaltsgeräte")
    got = areas("Waschmaschine")
    assert {"receipts", "notes", "calendar", "reminders", "shopping", "documents"} <= set(got)
    assert set(got["notes"]) == {"Wasserhahn", "Meins"} and len(got["calendar"]) == 1
    assert set(got["reminders"]) == {"Waschmaschine entkalken", "Waschmaschine allgemein"}


def test_private_things_stay_private(house):
    doc("Die Waschmaschine gehört mir.", "Mein Vertrag", "Tobias")
    for who in ("Lina", None, "Unbekannt"):
        got = A.search("Waschmaschine", who)
        assert "documents" not in {g["area"] for g in got["groups"]} and "Umdrehungen" not in str(got), who
    assert "Überraschung" not in str(A.search("Waschmaschine", None)) + str(A.search("Waschmaschine", "Tobias"))
    assert "Lina" not in str(A.search("Waschmaschine", None)["groups"])


def test_all_words_must_match_and_area_words_filter(house):
    assert areas("Waschmaschine Keller") == {"notes": ["Wasserhahn"]}
    assert set(areas("Beleg für die Waschmaschine")) == {"receipts"}
    assert set(areas("Termine Waschmaschine")) == {"calendar"}
    assert A.search("für die", "Tobias")["count"] == 0 == A.search("", "Tobias")["count"]


@pytest.mark.parametrize("typed, text, hit", [
    ("schluessel", "Der Schlüssel liegt im Flur", True), ("schlussel", "Schlüssel", True), ("Strasse", "Straße fegen", True), ("Straße", "Strassenschild", True), ("Versicherungen", "Hausratversicherung", True),
    ("Reis", "Die Preisliste", False), ("Reis", "Milchreis, Reis", True), ("Auto", "Kfz-Versicherung", True), ("Auto", "Automatische Verlängerung", False), ("Handyvertrag", "Mobilfunkvertrag", True),
    ("Arzt", "Zahnarzt", True), ("Hackfleisch", "Rinderhack", True), ("Hackfleisch", "gehackte Tomaten", False), ("Reis", "Verkaufspreis", False), ("neue", "Neue Reifen", True), ("TÜV", "TÜV bis Mai", True), ("C++ (", "C", False)])
def test_words(typed, text, hit):
    pats, _ = A.words(typed)
    assert bool(A._hit(pats, text)) is hit


def test_snippet_shows_the_place(house):
    doc("Anfang. " * 400 + "Die Kündigungsfrist beträgt drei Monate zum Quartalsende. " + "Ende. " * 400, "Mietvertrag Gartenweg")
    got = [g for g in A.view("Kündigungsfrist", "Tobias")["groups"] if g["area"] == "documents"][0]["items"][0]
    assert "drei Monate" in got["text"] and len(got["text"]) < 261 and got["text"].startswith("…") and got["id"] and "say" not in got


def test_calendar_shows_next_or_last_and_asks_once(house):
    e = [g for g in A.search("Zahnarzt", "Tobias")["groups"]][0]["items"][0]
    assert e["past"] and "der letzte" in e["text"] and "vergangenen Termin" in e["say"]
    A.search("Klempner", "Tobias")
    assert house["asked_ha"] == 1


def test_one_dead_area_does_not_stop_the_rest(house):
    house["events"] = None
    got = A.view("Waschmaschine", "Tobias")
    assert got["failed"] == ["Termine"] and got["count"] >= 4
    assert "Termine konnte ich gerade nicht durchsuchen" in A.talk("Was hast du alles zur Waschmaschine?", "Tobias")


def test_recipes_freezer_and_chores(house, monkeypatch):
    from app.modules.chores.service import ChoreService
    from app.modules.kitchen import freezer
    freezer.add("Hackfleisch", 500, "g")
    ChoreService().create_task("Waschmaschine ausräumen")
    got = areas("Hackfleisch")
    assert got["freezer"] and got["kitchen"] and list(got)[0] == "freezer"
    assert areas("Waschmaschine ausräumen") == {"chores": ["Waschmaschine ausräumen"]}


def test_free_version_keeps_documents_closed(house, monkeypatch):
    from app.services import premium
    doc("Das Flusensieb reinigen Sie monatlich.", "Anleitung Trockner")
    monkeypatch.setattr(premium, "has", lambda f: False)
    assert "documents" not in areas("Flusensieb") and areas("Trockner") == {"documents": ["Anleitung Trockner"]}


@pytest.mark.parametrize("text", ["Was hast du alles zur Waschmaschine?", "Erika, such überall nach der Waschmaschine", "Such mal alles zur Waschmaschine raus", "Kannst du mir alles über die Waschmaschine zeigen",
                                  "Wo steht etwas über die Waschmaschine?", "Was haben wir alles über die Waschmaschine gespeichert?", "Zeig mir alles zur Waschmaschine, was du hast", "Was hast du zur Waschmaschine?",
                                  "Wo habe ich etwas zur Waschmaschine aufgeschrieben?", "Hast du was zur Waschmaschine?"])
def test_said(house, text):
    said = A.talk(text, "Tobias")
    if text.startswith("Kannst"):
        assert said is None or "Waschmaschine" in said
        return
    assert said and "Treffer" in said and "den Beleg für Waschmaschine Modell 7" in said, text


@pytest.mark.parametrize("text", ["Was hast du über den Eiffelturm?", "Was weißt du über Lina?", "Was hast du alles über Lina?", "Was hast du für mich?", "Was hast du zu essen gefunden", "Such nach Musik", "Was hast du vor?",
                                  "Hast du Lust auf ein Spiel?", "Wie geht es der Waschmaschine?", "Mach das Licht an", "Was hast du für heute?"])
def test_leaves_other_sentences_alone(house, text):
    assert A.talk(text, "Tobias") is None


def test_sure_question_without_result(house):
    assert A.talk("Such überall nach dem Trampolin", "Tobias") == "Zu „Trampolin“ habe ich nichts gefunden."


def test_way_of_the_app(house):
    got = app_info.view("search", "Tobias", {"query": "Waschmaschine"}, cloud=True)
    assert got["count"] and not got["hint"] and {"area", "label", "icon", "items", "more"} == set(got["groups"][0])
    assert app_info.view("search", None, {"query": "Waschmaschine"})["hint"]
