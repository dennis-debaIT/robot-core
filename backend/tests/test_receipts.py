"""Belege und Garantien: aufheben aus dem Gespräch und der App, wiederfinden, erinnern."""
from __future__ import annotations

import base64
from datetime import date, datetime, timedelta, timezone

import pytest

from app.modules.plus import photo_note, photo_talk, receipts as R

TODAY = date(2027, 3, 4)
JPG = b"\xff\xd8\xff" + b"0" * 50
MACHINE = {"artikel": "kaffeemaschine Modell 5", "preis": "89,99", "art": "haushaltsgeraet", "garantie_monate": ""}
RAW = {"laden": "Elektro Muster", "kaufdatum": "02.03.2027", "betrag": "95,48", "dinge": [MACHINE], "daten": ["02.03.27", "2027-03-02T17:03:31.000Z"]}


def _things(*rows):
    return [{"artikel": n, "preis": p, "art": a, "garantie_monate": g} for n, p, a, g in rows]


MANY = {**RAW, "laden": "Markti", "dinge": _things(("PARKSIDE Akkuschr.12V", "39,99", "werkzeug", ""), ("SILVERCREST Toaster", "24,99", "haushaltsgeraet", "36"), ("Stirnlampe LED", "7,99", "elektro", ""))}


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
    monkeypatch.setattr(photo_note, "ask_model", lambda image, prompt, n, parts=None: __import__("json").dumps(box["raw"]))
    monkeypatch.setattr(photo_note, "slices", lambda image: [image])
    monkeypatch.setattr(R, "default_months", lambda: box.get("months", 24))
    monkeypatch.setattr(NotificationService, "create_manual_notification", lambda self, t, **k: box["sent"].append((t, k)))
    monkeypatch.setattr(CalendarWriteService, "resolve_entity", lambda self, *a, **k: "calendar.x")
    monkeypatch.setattr(photo_talk, "_lookup", lambda *a: None)
    photo_talk._open.clear(), R._drafts.clear(), R._told.update(day="")
    return box


def _bon(kind="beleg", entries=()):
    return photo_talk.offer({"kind": kind, "title": "Kassenbon", "note": "Kaffeemaschine", "amount": "89,99 €", "entries": list(entries)}, "Tobias", JPG)


@pytest.mark.parametrize("raw,until,note", [
    ({}, "2029-03-02", True), ({"dinge": [{**MACHINE, "garantie_monate": "60 Monate"}]}, "2032-03-02", False), ({"kaufdatum": "02.03.2031"}, "2029-03-02", True), ({"daten": []}, "", True)])
def test_end_of_the_warranty_is_calculated_by_code(house, raw, until, note):
    raw = {**RAW, **raw}
    got = R.entries(R.tidy(raw, raw["daten"], TODAY))[0]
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


@pytest.mark.parametrize("main,dates,want", [
    ("26.10.2023", ["2026-10-03T17:43:31.000Z", "03.10.26"], "2026-10-03"),                       # das Modell hatte sich das erste ausgedacht
    ("", ["28.12.26", "2026-12-28T17:03:31.000Z", "2026-12-28T17:04:16.000Z", "27.12.2028"], "2026-12-28"),      # Verfall der Punkte
    ("", ["21.12.26", "2026-12-27T19:11:25.000Z", "2026-12-21T19:12:10.000Z", "20:11"], "2026-12-21"),            # eine Signaturzeile verlesen
    ("05.12.2026", ["01.12.2026", "05.12.2026", "01.12.2026"], "2026-12-05"), ("05.12.2026", [], ""), ("", None, "")])
def test_date_comes_from_what_is_printed(main, dates, want):
    day = R._bought(main, dates, date(2026, 12, 29))
    assert (day.isoformat() if day else "") == want


def test_food_and_small_stuff_have_no_warranty(house):
    house["raw"] = {**RAW, "laden": "Lidl", "betrag": "39,63", "dinge": _things(("Broccoli", "1,49", "lebensmittel", ""), ("Tischdekorat", "1,00", "moebel", ""), ("Entkalker", "9,99", "", ""),
                                                                               ("Socken 5er", "4,99", "kleidung", ""), ("Batterien", "6,99", "verbrauch", ""))}
    got = _bon()
    assert "Broccoli" not in got["reply"] and "Einkauf bei Lidl" in got["reply"] and "trotzdem aufheben?" in got["reply"] and [a["label"] for a in got["actions"]] == ["Trotzdem aufheben", "Nein"]
    photo_talk.handle("ja", "Tobias")
    assert (R.rows()[0]["title"], R.rows()[0]["until"], R.rows()[0]["amount"]) == ("Einkauf bei Lidl", "", "39,63 €")


def test_a_thing_erika_missed_can_be_named(house):
    house["raw"] = {**RAW, "dinge": []}
    _bon()
    assert "Kaffeemaschine" in photo_talk.handle("Das ist für die Kaffeemaschine", "Tobias")
    photo_talk.handle("ja", "Tobias")
    assert (R.rows()[0]["title"], R.rows()[0]["until"]) == ("Kaffeemaschine", "2029-03-02")


def test_several_things_get_their_own_entry_and_share_the_photo(house):
    house["raw"] = MANY
    got = _bon()
    assert "1. PARKSIDE Akkuschr.12V, 39,99 €" in got["reply"] and "2. SILVERCREST Toaster" in got["reply"] and got["actions"][0]["label"] == "Alles aufheben"
    assert photo_talk.handle("ja, alles", "Tobias").startswith("Aufgehoben: PARKSIDE")
    rows = {r["title"].split()[0]: r for r in R.rows()}
    assert [rows[n]["until"] for n in ("PARKSIDE", "SILVERCREST", "Stirnlampe")] == ["2029-03-02", "2030-03-02", "2029-03-02"]
    first = rows["PARKSIDE"]["id"]
    assert {r["picture"] for r in rows.values()} == {first}
    R.delete(first)                                      # das Foto wandert zum nächsten Teil
    left = {r["picture"] for r in R.rows()}
    assert len(left) == 1 and R.picture(R.PICTURE_BASE + left.pop(), False) == b"\xff\xd8gross"
    for r in R.rows():
        R.delete(r["id"])
    assert R.rows() == []


@pytest.mark.parametrize("said,want", [
    ("nur den Akkuschrauber", {"PARKSIDE": 24}), ("Nur 1 und 3", {"PARKSIDE": 24, "Stirnlampe": 24}), ("alles außer dem Toaster", {"PARKSIDE": 24, "Stirnlampe": 24}), ("die Stirnlampe nicht", {"PARKSIDE": 24, "SILVERCREST": 36}),
    ("Fünf Jahre Garantie auf den Akkuschrauber", {"PARKSIDE": 60, "SILVERCREST": 36, "Stirnlampe": 24}), ("3 Jahre auf den zweiten", {"PARKSIDE": 24, "SILVERCREST": 36, "Stirnlampe": 24}),
    ("ohne Garantie", {"PARKSIDE": 0, "SILVERCREST": 0, "Stirnlampe": 0}), ("Die Stirnlampe ohne Garantie", {"PARKSIDE": 24, "SILVERCREST": 36, "Stirnlampe": 0})])
def test_choosing_and_changing_among_several(house, said, want):
    house["raw"] = MANY
    _bon()
    assert "aufheben?" in photo_talk.handle(said, "Tobias")
    photo_talk.handle("ja", "Tobias")
    assert {r["title"].split()[0]: r["until"] for r in R.rows()} == {k: R.add_months(date(2027, 3, 2), n).isoformat() if n else "" for k, n in want.items()}


def test_app_saves_the_chosen_things(house):
    house["raw"], house["months"] = MANY, 36
    d = R.draft(base64.b64encode(JPG).decode(), "Tobias")
    assert len(d["items"]) == 3 and d["months"] == 36 and d["bought"] == "2027-03-02" and "Toaster" in d["fields"]["title"]
    assert d["items"][0]["until"] == "2030-03-02" and d["items"][0]["note"] == "Eure Vorgabe, 3 Jahre"
    import json
    keep = [{**d["items"][0], "until": "2032-03-02"}, d["items"][2]]
    seen = R.action("receipt_save", "Tobias", {"token": d["token"], "shop": d["shop"], "bought": d["bought"], **{f"item{n}": json.dumps(x) for n, x in enumerate(keep, 1)}})
    assert {i["title"]: i["until"] for i in seen["items"]} == {"PARKSIDE Akkuschr.12V": "2032-03-02", "Stirnlampe LED": "2030-03-02"} and all(i["picture"] and i["shop"] == "Markti" for i in seen["items"])


def test_old_table_gets_the_new_column(house):
    with R._conn() as conn:
        conn.execute("CREATE TABLE receipts (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, shop TEXT NOT NULL, bought TEXT NOT NULL, amount TEXT NOT NULL, until TEXT NOT NULL, note TEXT NOT NULL, "
                     "person TEXT NOT NULL, created_at TEXT NOT NULL, told INTEGER NOT NULL DEFAULT 0, big BLOB, small BLOB)")
        conn.execute("INSERT INTO receipts(title, shop, bought, amount, until, note, person, created_at, big, small) VALUES ('Alt','','','','','','','',x'01',x'02')")
    assert R.rows()[0]["picture"] == R.rows()[0]["id"]


def test_warranty_can_be_changed_by_voice(full):
    assert "2031" in R.talk("Die Kaffeemaschine hat 5 Jahre Garantie") or "Dezember" in R.talk("Die Kaffeemaschine hat 5 Jahre Garantie")
    assert next(r for r in R.rows() if r["title"] == "Kaffeemaschine")["until"] == "2031-12-01"
    for other in ("Der Toaster hat 5 Jahre Garantie", "Erinnere mich in 2 Jahren an die Garantie der Kaffeemaschine", "Früher hatte die Kaffeemaschine 3 Jahre Garantie"):
        assert R.talk(other) is None


@pytest.mark.parametrize("value,want", [(24, 24), (0, 0), ("36", 36), (500, 24), (None, 24)])
def test_default_warranty_is_a_setting(value, want):
    from app.modules import plus
    assert plus.normalize_config({"warranty_months": value})["warranty_months"] == want and plus.normalize_config({})["warranty_months"] == 24


@pytest.mark.parametrize("size,parts", [("1200,1700", 1), ("360,2000", 5), ("600,4797", 7), ("1000,20000", 8)])
def test_long_receipts_are_cut(monkeypatch, size, parts):
    from types import SimpleNamespace
    monkeypatch.setattr(photo_note.subprocess, "run", lambda cmd, **k: SimpleNamespace(stdout=size.encode() if "ffprobe" in cmd else b"\xff\xd8" + cmd[cmd.index("-vf") + 1].encode()))
    got = photo_note.slices(JPG)
    assert len(got) == parts
    if parts > 1:                                         # lückenlos bis zum unteren Rand
        cuts = [tuple(map(int, x[2:].decode().split(",")[0][5:].split(":"))) for x in got]
        assert cuts[0][3] == 0 and cuts[-1][1] + cuts[-1][3] == int(size.split(",")[1]) and all(b[3] < a[1] + a[3] for a, b in zip(cuts, cuts[1:]))


def test_broken_answers_of_the_model_are_repaired(house, monkeypatch):
    said = ['{"laden":"Lidl","kaufdatum":"","betrag":"52,10","dinge[]}', '{"daten":["21.12.26"]}']
    monkeypatch.setattr(photo_note, "ask_model", lambda *a: said.pop(0))
    got = R.extract(JPG, date(2026, 12, 29))
    assert (got["shop"], got["bought"], got["total"], got["items"]) == ("Lidl", "2026-12-21", "52,10 €", [])
    said[:] = ['{"laden":"Li', '{"laden":"Lidl","dinge":[}', '{"laden":"Lidl","betrag":"1,00","dinge":[]}', '{"daten":[]}']
    assert R.extract(JPG, date(2026, 12, 29))["shop"] in ("Lidl", "")
