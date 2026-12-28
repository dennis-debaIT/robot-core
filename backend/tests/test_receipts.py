"""Belege und Garantien: aufheben aus dem Gespräch und der App, wiederfinden, erinnern."""
from __future__ import annotations

import base64
from datetime import date, datetime, timedelta, timezone

import pytest

from app.modules.plus import photo_note, photo_talk, receipts as R

TODAY = date(2027, 3, 4)
JPG = b"\xff\xd8\xff" + b"0" * 50
RAW = {"laden": "Elektro Muster", "kaufdatum": "02.03.2027", "artikel": "kaffeemaschine Modell 5", "betrag": "89,99 €", "garantie_monate": "", "langlebig": True}


@pytest.fixture()
def house(temp_db, monkeypatch):
    from app.brain import home_llm
    from app.modules.calendar.service import CalendarWriteService
    from app.services import premium, situation_service
    from app.services.notification_service import NotificationService
    box = {"plus": True, "raw": dict(RAW), "sent": [], "model": True}
    now = datetime(2027, 3, 4, 12, 0, tzinfo=timezone(timedelta(hours=1)))
    monkeypatch.setattr(situation_service, "now_local", lambda: now)
    monkeypatch.setattr(premium, "has", lambda f: box["plus"])
    monkeypatch.setattr(home_llm, "load", lambda: {"enabled": box["model"]})
    monkeypatch.setattr(home_llm, "status", lambda *a: (True, ""))
    monkeypatch.setattr(R, "_shrink", lambda image: (b"\xff\xd8gross", b"\xff\xd8klein"))
    monkeypatch.setattr(photo_note, "ask_model", lambda image, prompt, n: __import__("json").dumps(box["raw"]))
    monkeypatch.setattr(NotificationService, "create_manual_notification", lambda self, t, **k: box["sent"].append((t, k)))
    monkeypatch.setattr(CalendarWriteService, "resolve_entity", lambda self, *a, **k: "calendar.x")
    monkeypatch.setattr(photo_talk, "_lookup", lambda *a: None)
    photo_talk._open.clear(), R._drafts.clear(), R._told.update(day="")
    return box


def _bon(kind="beleg", entries=()):
    return photo_talk.offer({"kind": kind, "title": "Kassenbon", "note": "Kaffeemaschine", "amount": "89,99 €", "entries": list(entries)}, "Tobias", JPG)


@pytest.mark.parametrize("raw,until,note", [
    ({}, "2029-03-02", True), ({"garantie_monate": "60 Monate"}, "2032-03-02", False), ({"langlebig": False}, "", False), ({"kaufdatum": "02.03.2031"}, "", True), ({"kaufdatum": ""}, "", True)])
def test_end_of_the_warranty_is_calculated_by_code(raw, until, note):
    got = R.tidy({**RAW, **raw}, TODAY)
    assert got["until"] == until and got["note"].startswith("Gesetzliche") is note and got["title"] == "Kaffeemaschine Modell 5"


def test_months_across_years():
    assert [R.add_months(date(2024, 2, 29), 24), R.add_months(date(2027, 12, 31), 2), R.add_months(date(2027, 1, 31), 11)] == [date(2026, 2, 28), date(2028, 2, 29), date(2027, 12, 31)]


def test_receipt_from_the_chat(house):
    got = _bon()
    assert "Elektro Muster" in got["reply"] and "2. März 2029" in got["reply"].replace("zweiten März", "2. März") or "2029" in got["reply"]
    assert [a["label"] for a in got["actions"]] == ["Aufheben", "Nein"] and R.rows() == []
    assert photo_talk.handle("ja bitte", "Tobias").startswith("Aufgehoben: Kaffeemaschine Modell 5, Elektro Muster")
    row = R.rows()[0]
    assert (row["until"], row["person"], row["picture"]) == ("2029-03-02", "Tobias", 1) and R.picture(R.PICTURE_BASE + row["id"], True) == b"\xff\xd8klein"
    assert photo_talk.handle("ja", "Tobias") is None or len(R.rows()) == 1


@pytest.mark.parametrize("said,field,want", [
    ("Fünf Jahre Garantie", "until", "2032-03-02"), ("Da sind 36 Monate drauf", "until", "2030-03-02"), ("ohne Garantie", "until", ""), ("Nenn es Espressomaschine", "title", "Espressomaschine"),
    ("Das ist die Maschine fürs Büro", "title", "Maschine fürs Büro"), ("gekauft am 1. Februar", "bought", "2027-02-01"), ("gekauft am 1. Februar", "until", "2029-02-01")])
def test_corrections_before_saving(house, said, field, want):
    _bon()
    assert "aufheben?" in photo_talk.handle(said, "Tobias")
    photo_talk.handle(R.KEEP, "Tobias")
    assert R.rows()[0][field] == want


def test_no_means_nothing_is_kept(house):
    _bon()
    assert photo_talk.handle(photo_talk.NONE, "Tobias") and R.rows() == []
    assert photo_talk._open.get("tobias", {}).get("image") is None


def test_bill_can_be_entered_and_kept(house, monkeypatch):
    due = {"title": "Rechnung bezahlen", "date": "2027-03-20", "start": "", "end": "", "location": "", "deadline": True, "past": False, "hint": ""}
    got = _bon("rechnung", [due])
    assert "Als Beleg aufheben" in [a["label"] for a in got["actions"]]
    reply = photo_talk.handle(R.KEEP, "Tobias")
    assert reply.startswith("Aufgehoben") and reply.endswith(photo_talk.ASK_ONE) and len(R.rows()) == 1
    monkeypatch.setattr(photo_talk, "_enter", lambda o, which, person: "Eingetragen: x.")
    assert photo_talk.handle("ja", "Tobias").startswith("Eingetragen")


def test_letters_do_not_offer_to_keep(house):
    assert not any(a["say"] == R.KEEP for a in _bon("termin")["actions"])
    house["plus"] = False
    assert not any(a["say"] == R.KEEP for a in _bon("beleg")["actions"])


def test_app_form(house):
    data = base64.b64encode(JPG).decode()
    d = R.draft(data, "Tobias")
    assert d["read"] and d["fields"]["title"] == "Kaffeemaschine Modell 5" and R.rows() == []
    seen = R.action("receipt_save", "Tobias", {"token": d["token"], **d["fields"], "title": "Kaffee"})
    item = seen["items"][0]
    assert (item["title"], item["state"], item["left"], item["bought_text"]) == ("Kaffee", "ok", "noch 23 Monate", "2.3.2027") and item["picture"] == R.PICTURE_BASE + item["id"]
    assert R.action("receipt_save", "Tobias", {"id": item["id"], "title": "Tee", "until": "2027-03-20"})["items"][0]["state"] == "soon"
    with pytest.raises(R.ReceiptError):
        R.action("receipt_save", "Tobias", {"token": d["token"], "title": "Noch einmal"})
    with pytest.raises(R.ReceiptError):
        R.action("receipt_save", "Tobias", {"title": " "})
    with pytest.raises(R.ReceiptError):
        R.action("receipt_save", "Tobias", {"title": "x", "bought": "2027-03-01", "until": "2027-02-01"})
    assert R.action("receipt_delete", "Tobias", {"id": item["id"]})["items"] == []


def test_without_a_model_the_form_stays_empty_but_works(house):
    house["model"] = False
    d = R.draft(base64.b64encode(JPG).decode(), "Tobias")
    assert d["read"] is False and d["fields"]["title"] == ""
    assert R.action("receipt_save", "Tobias", {"token": d["token"], "title": "Bohrer"})["items"][0]["picture"]


def test_without_plus_old_receipts_stay_readable_but_nothing_new(house):
    R.store({"title": "Bohrer"}, "Tobias", JPG)
    house["plus"] = False
    with pytest.raises(photo_note.PhotoError):
        R.draft(base64.b64encode(JPG).decode(), "Tobias")
    with pytest.raises(R.ReceiptError):
        R.action("receipt_save", "Tobias", {"title": "Neu"})
    seen = R.view()
    assert len(seen["items"]) == 1 and "Erika Plus" in seen["message"] and R.tick() == 0
    assert R.action("receipt_delete", "Tobias", {"id": seen["items"][0]["id"]})["items"] == []
    assert "Erika Plus" in R.talk("Welche Garantien laufen bald ab?")


def test_full_folder_and_way_to_the_app(house, monkeypatch):
    from app.modules.cameras import pictures
    n = R.store({"title": "Bohrer"}, "Tobias", JPG)["id"]
    assert list(pictures.bundle(str(R.PICTURE_BASE + n), True)["pictures"]) == [str(R.PICTURE_BASE + n)]
    assert pictures.bundle(str(R.PICTURE_BASE + 99), True) == {"pictures": {}}
    monkeypatch.setattr(R, "MAX_BYTES", 20)
    with pytest.raises(R.ReceiptError):
        R.store({"title": "Säge"}, "Tobias", JPG)


def test_reminder_comes_once_and_again_after_a_change(house):
    n = R.store({"title": "Trockner", "shop": "Elektro Muster", "bought": "2025-03-20", "until": "2027-03-20"}, "Tobias", None)["id"]
    R.store({"title": "Sofa", "until": "2029-01-01"}, "Tobias", None), R.store({"title": "Altes", "until": "2026-01-01"}, "Tobias", None)
    assert R.tick() == 1 and R.tick() == 0
    text, extra = house["sent"][0]
    assert "20.3.2027 ab: Trockner" in text and "Elektro Muster" in text and extra["entity_id"] == "receipts"
    R._told.update(day="")
    assert R.tick() == 0
    R.change(n, {"title": "Trockner", "until": "2027-03-25"}), R._told.update(day="")
    assert R.tick() == 1


@pytest.fixture()
def full(house):
    R.store({"title": "Kaffeemaschine", "shop": "Elektro Muster", "bought": "2026-12-01", "amount": "89 €", "until": "2028-12-01"}, "Tobias", JPG)
    R.store({"title": "Wäschetrockner", "shop": "Möbelhaus", "bought": "2024-01-10", "until": "2026-01-10"}, "Tobias", None)
    return house


@pytest.mark.parametrize("text,want", [
    ("Wo ist der Beleg für die Kaffeemaschine?", "Notizen, Belege"), ("Wie lange haben wir noch Garantie auf die Kaffeemaschine?", "noch 20 Monate"), ("Ist auf dem Trockner noch Garantie?", "lief am"),
    ("Wann haben wir die Kaffeemaschine gekauft?", "gekauft am"), ("Was hat die Kaffeemaschine gekostet?", "89 €"), ("Welche Garantien laufen bald ab?", "Kaffeemaschine am"),
    ("Welche Belege hast du?", "2 Belege"), ("Haben wir einen Beleg für den Toaster?", "keinen Beleg"), ("Was habe ich bei Elektro Muster gekauft?", "Kaffeemaschine")])
def test_finding_receipts(full, text, want):
    assert want in R.talk(text)


@pytest.mark.parametrize("text", ["Wann muss ich die Stromrechnung bezahlen?", "Was habe ich gestern gekauft?", "Wie hoch ist die Rechnung vom Strom?", "Schreib Kaffeemaschine auf die Einkaufsliste", "Das ist garantiert richtig",
                                  "Was hat das Tanken gekostet?", "Mach die Kaffeemaschine an", "Wann kommt die Rechnung?", "Wo ist die Kaffeemaschine?", "Was hat Lena gekauft?"])
def test_other_questions_go_elsewhere(full, text):
    assert R.talk(text) is None


def test_without_receipts_it_explains_how(house):
    assert "Foto vom Kassenbon" in R.talk("Welche Garantien laufen bald ab?")
