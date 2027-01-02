"""Aus anderen Apps teilen: Erika erkennt Rezept, Beleg oder Termin und speichert dabei nichts."""
import base64
from datetime import date

import pytest

from app.modules.plus import photo_note, receipts, share

PIC = base64.b64encode(b"\xff\xd8\xffbild").decode()
TODAY = date(2027, 1, 4)


@pytest.fixture()
def pc(monkeypatch, temp_db):
    from app.brain import home_llm
    from app.modules.kitchen import ideas
    box = {"kind": "anderes", "on": True, "recipe": {"title": "Linsensuppe"}, "asked": []}
    monkeypatch.setattr(home_llm, "load", lambda: {"enabled": True, "model": "m", "url": "http://x"})
    monkeypatch.setattr(home_llm, "status", lambda *a, **k: (box["on"], ""))
    monkeypatch.setattr(photo_note, "slices", lambda image: [image] * 4)

    def ask(image, prompt, tokens, parts=None):
        box["asked"].append(len(parts or [1]))
        return '{"art":"%s"}' % box["kind"]
    monkeypatch.setattr(photo_note, "ask_model", ask)

    def recipe(data):
        if not box["recipe"]:
            raise photo_note.PhotoError("kein Rezept")
        return box["recipe"]
    monkeypatch.setattr(ideas, "from_photo", recipe)
    monkeypatch.setattr(receipts, "draft", lambda data, person: {"token": "t", "read": box.get("readable", True), "fields": {}, "items": []})
    monkeypatch.setattr(photo_note, "read", lambda data: {"kind": "termin", "title": "Elternabend", "amount": "", "note": "", "entries": []})
    return box


@pytest.mark.parametrize("kind,want", [("rezept", "recipe"), ("beleg", "receipt"), ("anderes", "note"), ("quatsch", "note")])
def test_erika_finds_out_what_it_is(pc, kind, want):
    pc["kind"] = kind
    got = share.read(PIC, "Tobias")
    assert got["type"] == want and pc["asked"] == [2]            # zum Erkennen reichen zwei Stücke


def test_wrong_guess_still_gives_something(pc):
    pc.update(kind="rezept", recipe=None)
    assert share.read(PIC, None)["type"] == "note"
    pc.update(kind="beleg", readable=False)
    assert share.read(PIC, None)["type"] == "note"


def test_nothing_is_stored(pc):
    from app.modules.kitchen import store
    pc["kind"] = "rezept"
    share.read(PIC, None)
    assert not store.docs("draft")


def test_pc_off_is_said(pc):
    pc["on"] = False
    with pytest.raises(photo_note.PhotoError, match="antwortet gerade nicht"):
        share.read(PIC, None)


def test_text_without_model(pc):
    pc["on"] = False
    got = share.read_text("Hallo zusammen!\nElternabend am 12.1. um 19:30 Uhr in der Schule\nAnmeldung bis zum 8. Januar\nWeihnachtsfeier war am 20.12.2026", TODAY)
    assert got["type"] == "note" and got["whole"] and got["note"].startswith("Hallo zusammen!")
    assert [(e["date"], e["start"], e["deadline"]) for e in got["entries"]] == [("2027-01-12", "19:30", False), ("2027-01-08", "", True)]
    assert "Elternabend" in got["entries"][0]["title"] and "19" not in got["entries"][0]["title"]
    assert share.read_text("Denk an die Milch", TODAY)["entries"] == []
    with pytest.raises(photo_note.PhotoError):
        share.read_text("  ", TODAY)


def test_text_with_model_keeps_the_original(pc, monkeypatch):
    monkeypatch.setattr(photo_note, "from_text", lambda text, today: {"kind": "termin", "title": "Grillen", "amount": "", "note": "kurz", "entries": [{"title": "Grillen"}]})
    got = share.read_text("Wir grillen Freitag ab sechs bei Kim", TODAY)
    assert got["title"] == "Grillen" and got["note"] == "Wir grillen Freitag ab sechs bei Kim"

    def broken(text, today):
        raise TimeoutError
    monkeypatch.setattr(photo_note, "from_text", broken)
    assert share.read_text("Grillen am 8.1. um 18 Uhr", TODAY)["entries"][0]["start"] == "18:00"


def test_ways_from_the_app(pc, monkeypatch):
    from importlib import import_module
    router = import_module("app.modules.sync.router")
    assert router.app_photo({"share": True, "text": "Grillen am 8.1."})["type"] == "note"
    pc["kind"] = "beleg"
    assert router.app_photo({"share": True, "image": PIC})["type"] == "receipt"


def test_from_outside(pc, monkeypatch):
    from app.modules.sync import erika_relay as relay
    from app.services import sync_service
    for raw, want in (("Grillen am 8.1. um 18 Uhr".encode(), "note"), (b"\xff\xd8\xffbild", "receipt")):
        pc["kind"] = "beleg"
        monkeypatch.setattr(sync_service, "_sync_request_bytes", lambda *a, raw=raw, **k: (raw, "x"))
        relay._read_photo("c1", True, share=True)
        got = relay._executed.pop("c1")[1]
        assert got["ok"] and got["type"] == want
