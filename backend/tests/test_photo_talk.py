"""Foto im Gespräch: Erika schlägt vor, fragt nach und trägt erst nach dem Ja ein."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.modules.plus import photo_talk as F

LETTER = {"kind": "termin", "title": "Elternbrief der Klasse 3b", "amount": "", "note": "Bitte Hausschuhe mitgeben.", "entries": [
    {"title": "Frist: Zettel abgeben", "date": "2027-06-01", "start": "", "end": "", "location": "", "deadline": True, "past": False, "hint": ""},
    {"title": "Elternabend", "date": "2027-06-08", "start": "19:00", "end": "20:30", "location": "Raum 12", "deadline": False, "past": False, "hint": ""},
    {"title": "Ausflug", "date": "2027-06-15", "start": "", "end": "", "location": "", "deadline": False, "past": False, "hint": ""}]}
ONE = {"kind": "termin", "title": "Zahnarzt", "amount": "", "note": "", "entries": [dict(LETTER["entries"][1], title="Zahnarzt", location="")]}
RECIPE = {"kind": "zettel", "title": "Apfelkuchen", "amount": "", "note": "Vier Äpfel, 200 g Mehl.", "entries": []}


@pytest.fixture()
def cal(monkeypatch, temp_db):
    from app.modules.calendar import change, events, overlap
    from app.modules.calendar.service import CalendarWriteService
    from app.services import situation_service, time_parse_de
    from app.database.db import get_connection
    now = datetime(2027, 5, 19, 14, 20, tzinfo=timezone(timedelta(hours=2)))
    monkeypatch.setattr(situation_service, "now_local", lambda: now)
    monkeypatch.setattr(time_parse_de, "now_local", lambda *a: now)
    box = {"made": [], "there": [], "clash": [], "entity": "calendar.familie"}
    monkeypatch.setattr(CalendarWriteService, "resolve_entity", lambda self, p: box["entity"])
    monkeypatch.setattr(CalendarWriteService, "write_entity_for_person", lambda self, p: box["entity"])
    monkeypatch.setattr(overlap, "between", lambda a, b: box["there"])
    monkeypatch.setattr(overlap, "find", lambda *a, **k: box["clash"])
    monkeypatch.setattr(events, "create", lambda data, who, *a: box["made"].append(data) or {"ok": True})
    monkeypatch.setattr(events, "push_now", lambda: None)
    monkeypatch.setattr(change, "_push", lambda: None)
    F._open.clear()
    with get_connection() as conn:
        for n in ("Tobias", "Martina"):
            conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES (?, '2027-01-01', '2027-01-01')", (n,))
    return box


def titles(box):
    return [d["title"] for d in box["made"]]


def test_offer_reads_like_a_question_and_only_the_person_sees_it(cal):
    from app.services import chat_feed_service as C
    out = F.offer(LETTER, "Tobias")
    assert out["reply"].endswith(F.ASK_ALL) and "2. Elternabend, Dienstag, 08.06.2027, 19:00 bis 20:30 Uhr, Raum 12" in out["reply"] and "am Tag vorher" in out["reply"]
    assert [a["label"] for a in out["actions"]] == ["Alles eintragen", "Als Notiz", "Nein"] and cal["made"] == []
    mine = C.history("Tobias")["items"]
    assert [(i["role"], i["kind"]) for i in mine] == [("user", "chat"), ("assistant", "proactive")] and len(mine[1]["actions"]) == 3
    assert C.history("Martina")["items"] == [] and C.recent_for_prompt(person="Tobias") == []        # nie ans Sprachmodell
    assert F.handle("Ja", "Martina") is None


@pytest.mark.parametrize("said,want", [
    ("Ja", 3), ("ja bitte", 3), ("Trag alles ein", 3), (F.ALL, 3), ("Passt genau so", 3), ("Mach das", 3),
    ("nur den ersten", ["Frist: Zettel abgeben"]), ("Ja, aber nur den Elternabend", ["Elternabend"]), ("Trag den zweiten und dritten ein", ["Elternabend", "Ausflug"]),
    ("alles außer dem Ausflug", ["Frist: Zettel abgeben", "Elternabend"]), ("nur die Termine", ["Elternabend", "Ausflug"]), ("nur die Frist", ["Frist: Zettel abgeben"]),
    ("Alle ohne den letzten", ["Frist: Zettel abgeben", "Elternabend"])])
def test_yes_and_choices(cal, said, want):
    F.offer(LETTER, "Tobias")
    reply = F.handle(said, "Tobias")
    assert reply.startswith("Eingetragen") and reply.endswith("speichern?")
    assert len(cal["made"]) == want if isinstance(want, int) else titles(cal) == want
    assert [d.get("remind") for d in cal["made"] if d["title"].startswith("Frist")] in ([], [1440])


@pytest.mark.parametrize("said", ["Nein", "nein danke", F.NONE, "Lass mal", "Nö, brauchst du nicht"])
def test_no(cal, said):
    F.offer(LETTER, "Tobias")
    assert "trage ich nichts ein" in F.handle(said, "Tobias") and cal["made"] == [] and F.handle("Ja", "Tobias") is None


@pytest.mark.parametrize("said,start,end", [
    ("Der Elternabend ist um 18 Uhr", "2027-06-08T18:00:00", "2027-06-08T19:30:00"), ("Nein, der zweite ist am 9.6.", "2027-06-09T19:00:00", "2027-06-09T20:30:00"),
    ("Elternabend von 18 bis 20 Uhr", "2027-06-08T18:00:00", "2027-06-08T20:00:00")])
def test_corrections_change_the_offer_first(cal, said, start, end):
    F.offer(LETTER, "Tobias")
    again = F.handle(said, "Tobias")
    assert again.endswith(F.ASK_ALL) and cal["made"] == []
    F.handle("ja", "Tobias")
    assert (cal["made"][1]["start"], cal["made"][1]["end"]) == (start, end)


def test_one_entry_and_new_name(cal):
    assert F.offer(ONE, "Tobias")["reply"].endswith(F.ASK_ONE)
    assert "17:00" in F.handle("Nein, um 17 Uhr", "Tobias")
    assert "Zahnarzt mit Lina" in F.handle("Nenn ihn Zahnarzt mit Lina", "Tobias")
    assert F.handle("Ja", "Tobias").startswith("Eingetragen: Zahnarzt mit Lina, Dienstag, 08.06.2027, 17:00") and titles(cal) == ["Zahnarzt mit Lina"]


@pytest.mark.parametrize("said", ["Trag morgen um 9 Friseur ein", "Mach das Licht im Flur aus", "Wie wird das Wetter?", "Schalte alles aus", "Ja, mach das Licht aus", "Was steht morgen an?",
                                  "Erinnere mich um 18 Uhr an die Wäsche", "Stell einen Timer auf 10 Minuten", "Saug die Küche"])
def test_other_orders_pass_and_a_later_yes_is_not_for_the_photo(cal, said):
    F.offer(LETTER, "Tobias")
    assert F.handle(said, "Tobias") is None and F.handle("Ja", "Tobias") is None and cal["made"] == []
    assert F.handle("Trag die Termine vom Foto ein", "Tobias").startswith("Eingetragen")


def test_notes(cal):
    from app.services.note_service import NoteService
    assert F.offer(RECIPE, "Tobias")["reply"].endswith(F.ASK_NOTE)
    assert "Als Notiz gespeichert: Apfelkuchen" in F.handle("Ja", "Tobias")
    F.offer(LETTER, "Tobias")
    assert F.handle(F.NOTE, "Tobias").endswith(F.ASK_ALL)
    assert F.handle("Ja", "Tobias").startswith("Eingetragen") and len(cal["made"]) == 3
    notes = NoteService().list_notes(person_id=None) or []
    assert any("Hausschuhe" in n["content"] and "Elternabend" in n["content"] for n in notes)


def test_rest_as_a_note_after_entering(cal):
    F.offer(LETTER, "Tobias")
    F.handle("ja", "Tobias")
    assert "Als Notiz gespeichert" in F.handle("ja", "Tobias") and len(cal["made"]) == 3


def test_known_past_and_clashing(cal):
    cal["there"] = [{"summary": "Elternabend 3b", "start": {"dateTime": "2027-06-08T19:00:00+02:00"}, "end": {"dateTime": "2027-06-08T20:00:00+02:00"}}]
    letter = {**LETTER, "entries": [*LETTER["entries"], dict(LETTER["entries"][2], title="Fest", date="2027-05-01", past=True)]}
    text = F.offer(letter, "Tobias")["reply"]
    assert "Raum 12: steht schon im Kalender" in text and "Fest, Samstag, 01.05.2027: ist schon vorbei" in text
    F.handle("ja", "Tobias")
    assert titles(cal) == ["Frist: Zettel abgeben", "Ausflug"]
    cal.update(there=[], clash=[{"title": "Chorprobe", "when": "19:00 bis 21:00 Uhr"}])
    assert "Da steht schon Chorprobe" in F.offer(ONE, "Tobias")["reply"]


def test_nothing_open_expired_or_without_calendar(cal):
    assert F.handle("Ja", "Tobias") is None and F.handle(F.ALL, "Tobias") == F._GONE
    F.offer(ONE, "Tobias")
    F._open["tobias"]["at"] -= F.TTL_S + 1
    assert F.handle("Ja", "Tobias") is None
    cal["entity"] = None
    out = F.offer(ONE, "Tobias")
    assert "kein Kalender" in out["reply"] and out["actions"][0]["label"] == "Als Notiz"
    from app.modules.plus.photo_note import PhotoError
    with pytest.raises(PhotoError, match="wer du bist"):
        F.read("x", None)


def test_undo_takes_all_of_them_back(cal, monkeypatch):
    from app.modules.calendar import change, events
    gone = []
    monkeypatch.setattr(change, "_later", lambda ev, form: {"uid": form["title"], "_entity_id": ev["_entity_id"], "summary": form["title"], "start": {"date": "2027-06-01"}})
    monkeypatch.setattr(change, "_ref", lambda ev: {"uid": ev["uid"]})
    monkeypatch.setattr(change, "_track", lambda *a: None)
    monkeypatch.setattr(events, "delete", lambda data, who: gone.append(data["uid"]))
    F.offer(LETTER, "Tobias")
    F.handle("ja", "Tobias")
    done = [(e, "") for e in LETTER["entries"]]
    assert "Elternabend" in F._undo("calendar.familie", done, "Tobias") and len(gone) == 3


def test_both_ways_from_the_app_lead_to_the_offer(cal, monkeypatch):
    from app.modules.plus import photo_note
    from importlib import import_module
    from app.modules.sync import erika_relay as R
    router = import_module("app.modules.sync.router")
    from app.services import person_resolve, sync_service
    monkeypatch.setattr(photo_note, "read", lambda data, pieces=None: ONE)
    monkeypatch.setattr(photo_note, "available", lambda: "")
    monkeypatch.setattr(photo_note, "decode", lambda data: (b"\xff\xd8\xffx", "image/jpeg"))
    monkeypatch.setattr(sync_service, "_sync_request_bytes", lambda *a, **k: (b"x", "image/jpeg"))
    monkeypatch.setattr(person_resolve, "person_for_sync_user", lambda uid: {"7": "Tobias"}.get(uid))
    assert router.app_photo({"image": "x", "talk": True, "person_name": "Tobias"})["reply"].endswith(F.ASK_ONE)
    assert "reply" not in router.app_photo({"image": "x"})
    for cid, talk, uid in (("a", True, "7"), ("b", False, "7"), ("c", True, "8")):
        R._read_photo(cid, True, talk, uid)
    got = {c: R._executed.pop(c)[1] for c in "abc"}
    assert got["a"]["reply"].endswith(F.ASK_ONE) and "reply" not in got["b"] and "wer du bist" in got["c"]["error"]


GAME = {"kind": "termin", "title": "Neustadt - SV Musterdorf 98", "amount": "36,00 €", "note": "Zwei Stehplätze.", "entries": [
    {"title": "Fußballspiel Neustadt gegen SV Musterdorf 98", "date": "2027-06-20", "start": "13:30", "end": "", "location": "", "deadline": False, "past": False, "hint": ""}]}
ASKED = "ich habe das 18 euro ticket gekauft. gibt's dafür einen Eintrag im Kalender? wenn nein, erstelle einen für das Spiel"


def test_a_free_sentence_about_the_photo_uses_its_date(cal):
    F.offer(GAME, "Tobias")
    assert "20.06.2027, 13:30 Uhr" in F.handle(ASKED, "Tobias") and cal["made"][0]["start"] == "2027-06-20T13:30:00"
    assert "steht schon" in F.handle("Gibt es dafür einen Eintrag im Kalender?", "Tobias") and len(cal["made"]) == 1


def test_already_in_the_calendar_makes_no_second_one(cal):
    cal["there"] = [{"summary": "Neustadt vs SV Musterdorf 98", "start": {"dateTime": "2027-06-20T13:30:00+02:00"}, "end": {"dateTime": "2027-06-20T15:30:00+02:00"}}]
    assert "als „Neustadt vs SV Musterdorf 98“ um 13:30 Uhr" in F.offer(GAME, "Tobias")["reply"]
    said = F.handle(ASKED, "Tobias")
    assert "Neustadt vs SV Musterdorf 98" in said and "keinen" not in said and "zweiten lege ich nicht an" in said and cal["made"] == []
    assert "Als Notiz gespeichert" in F.handle(F.NOTE, "Tobias")
    assert "zweiten" in F.handle("Erstelle einen Termin für das Spiel", "Tobias") and cal["made"] == []
    assert F.handle("Trag das Spiel trotzdem ein", "Tobias").startswith("Eingetragen") and len(cal["made"]) == 1


def test_asking_first_then_yes(cal):
    F.offer(GAME, "Tobias")
    assert F.handle("Steht dafür schon was im Kalender?", "Tobias").endswith("?") and cal["made"] == []
    assert F.handle("Ja", "Tobias").startswith("Eingetragen")


@pytest.mark.parametrize("said", ["Trag am Freitag um 9 Friseur in den Kalender ein", "Erstelle einen Termin für morgen um 14 Uhr mit dem Titel Spiel", "Welche Termine habe ich morgen?", "Was steht im Kalender?",
                                  "Lösche den Termin Friseur", "Setz Musterdorf Schal auf die Einkaufsliste", "Lösche den Termin für das Spiel"])
def test_own_orders_are_not_about_the_photo(cal, said):
    F.offer(GAME, "Tobias")
    assert F.handle(said, "Tobias") is None and cal["made"] == []
