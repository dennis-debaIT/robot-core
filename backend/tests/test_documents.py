"""Dokumentenmappe: behalten, Monate später fragen, privat oder für alle, an die Kündigung erinnern, zwei Fassungen vergleichen."""
import time
from datetime import date, datetime
from importlib import import_module
from types import SimpleNamespace

import pytest

from app.modules.plus import compare as C, document as D, documents as M, photo_note, photo_talk as F
from app.skills.base import SkillContext
from tests.test_document import pc  # noqa: F401
from tests.test_long_read import _pack, _wait, book  # noqa: F401

S = import_module("app.skills.003_documents")
RENT = "Mietvertrag Gartenweg 5\n\nDie Miete beträgt 780 Euro. Haustiere sind erlaubt.\n\nDie Kündigungsfrist beträgt drei Monate."


@pytest.fixture()
def box(pc, monkeypatch, tmp_path):  # noqa: F811
    (tmp_path / "mappe").mkdir()
    monkeypatch.setattr(M, "_dir", lambda: tmp_path / "mappe")
    monkeypatch.setattr(M, "later", lambda n: pc.setdefault("later", []).append(n))
    monkeypatch.setattr(M, "_today", lambda: date(2027, 1, 4))
    monkeypatch.setitem(M._told, "day", "")
    F._open.clear()
    return pc


def doc(text=RENT, title="Mietvertrag Gartenweg", person="Tobias", shared=False, **more):
    o = {"at": time.monotonic(), "title": title, "note": "Ein Vertrag.", "amount": "", "all": [], "entries": [], "left": [], "entity": "", "aside": False, "file": True, "qa": [], "pieces": D.text_pieces(text), **more}
    said = M.keep(o, person, shared)
    assert said.startswith(M.KEPT), said
    return o["kept"]


def say(text, person="Tobias"):
    return S.SKILL.handle(SkillContext(message=text, captured=text, person_name=person, core=None, client_id=None))[0]


def test_button_keeps_the_file(box):
    out = F.read_text(RENT, "Tobias")
    assert "In die Mappe" in [a["label"] for a in out["actions"]] and out["reply"].endswith(F.ASK_KEEP)
    said = F.handle(M.KEEP, "Tobias")
    assert said.startswith(M.KEPT) and "siehst nur du" in said
    row = M.rows("Tobias")[0]
    assert M._body(row["id"])[0] == RENT and box["later"] == [row["id"]]
    assert "liegt schon" in F.handle("Leg das bitte in die Mappe", "Tobias") and len(M.rows("Tobias")) == 1
    assert "alle im Haushalt" in F.handle("Ja, für alle", "Tobias") and M.rows(None)


@pytest.mark.parametrize("text", ["ja", "Ja bitte", "Pack das in die Mappe", "Heb den Vertrag bitte auf", "Speicher das Dokument", "Kommt in die Mappe"])
def test_ways_to_keep(box, text):
    F.read_text(RENT, "Tobias")
    assert say(text) is None
    assert F.handle(text, "Tobias").startswith(M.KEPT), text


def test_note_stays_a_note(box):
    F.read_text(RENT, "Tobias")
    assert "Als Notiz gespeichert" in F.handle(F.NOTE, "Tobias") and not M.rows("Tobias")


def test_private_until_shared(box):
    n = doc()
    assert not M.rows("Lina") and not M.rows(None) and M.rows("tobias")
    for act in (lambda: M.file(n, "Lina"), lambda: M.action("document_delete", "Lina", {"id": n}), lambda: M.action("document_save", None, {"id": n, "shared": True})):
        with pytest.raises(M.DocumentError):
            act()
    M.action("document_save", "Tobias", {"id": n, "shared": True, "title": "  Unser   Mietvertrag "})
    assert M.rows("Lina")[0]["title"] == "Unser Mietvertrag" and not M.view("Lina")["items"][0]["mine"]
    with pytest.raises(M.DocumentError, match="Tobias"):
        M.action("document_delete", "Lina", {"id": n})
    M.action("document_delete", "Tobias", {"id": n})
    assert not M.rows("Tobias")


def test_question_months_later(box):
    doc()
    box["reply"] = lambda p, b: "Drei Monate." if "Kündigungsfrist" in b else "NEIN"
    for text in ("Was stand im Mietvertrag zur Kündigung?", "Wie lange ist die Kündigungsfrist im Mietvertrag?", "Was steht in der Mappe zur Kündigungsfrist?"):
        F._open.clear()
        assert say(text) == "Drei Monate. (Aus: Mietvertrag Gartenweg)", text
    assert say("Was steht im Mietvertrag zur Kündigung?", "Lina") is None      # fremdes Dokument: kein Wort davon
    assert say("Was steht im Mietvertrag zur Kündigung?", None) is None


@pytest.mark.parametrize("text", ["Wie wird das Wetter morgen?", "Schalte das Licht an", "Wie spät ist es?", "Wann kommt der Müll?", "Was steht heute an?",
                                   "Setz Milch auf die Einkaufsliste", "Was gibt es Neues?", "Was ist neu im Kalender?", "Hat sich das Wetter geändert?"])
def test_other_talk_is_left_alone(box, text):
    doc()
    assert say(text) is None, text


def test_lists_and_finds(box):
    assert "liegt noch nichts" in say("Was liegt in der Mappe?")
    doc()
    doc("Anleitung\n\nEntkalken alle drei Monate.", "Anleitung Kaffeemaschine")
    assert "Anleitung Kaffeemaschine; Mietvertrag Gartenweg" in say("Was liegt alles in der Mappe?")
    assert "unter Dokumente" in say("Wo ist der Mietvertrag?")


def test_other_word_for_the_same(box):
    doc("Mobilfunk. 24,99 Euro.", "Mobilfunkvertrag Nordfunk")
    doc()
    box["reply"] = lambda p, b: "24,99 Euro." if "Mobilfunk" in b else "NEIN"
    assert say("Was kostet der Handyvertrag?") == "24,99 Euro. (Aus: Mobilfunkvertrag Nordfunk)"
    assert say("Was steht im Arbeitsvertrag zum Urlaub?") is None


def test_nothing_found_leaves_the_question_to_others(box):
    doc("Police. Beitrag 300 Euro.", "Kfz-Versicherung")
    assert say("Wann läuft die Autoversicherung ab?") is None
    assert say("Steht in der Kfz-Versicherung etwas über Marder?").startswith("Dazu finde ich")


def test_fresh_file_goes_first(box):
    doc()
    F.read_text("Arbeitsvertrag\n\nDie Probezeit beträgt sechs Monate.", "Tobias")
    assert say("Wie lange ist die Probezeit laut Vertrag?") is None                # beantwortet photo_ask aus der neuen Datei


def test_cancel_day():
    t = {"begin": "2026-03-01", "months": 24, "again": 12, "notice": 1, "unit": "mon"}
    assert M.cancel_day(t, date(2027, 1, 4)) == date(2028, 1, 31)
    assert M.cancel_day(t, date(2028, 2, 1)) == date(2029, 1, 31)
    assert M.cancel_day({"end": "2027-06-30", "notice": 6, "unit": "woc"}, date(2027, 1, 4)) == date(2027, 5, 19)
    assert M.cancel_day({"end": "2027-01-10", "notice": 1, "unit": "mon"}, date(2027, 1, 4)) is None
    assert M.cancel_day({"notice": 3, "unit": "mon"}, date(2027, 1, 4)) is None                # unbefristet: kein Stichtag


def test_term_only_from_the_text(box):
    text = "Mobilfunkvertrag. Beginn 1.3.2026. Mindestlaufzeit 24 Monate, danach Verlängerung um 12 Monate. Kündigungsfrist ein Monat."
    box["reply"] = lambda p, b: "VERTRAG: ja\nBEGINN: 01.03.2026\nENDE:\nLAUFZEIT: 24\nVERLÄNGERUNG: 12\nFRIST: 1\nEINHEIT: Monate"
    assert M.read_term([text]) == {"begin": "2026-03-01", "months": 24, "again": 12, "notice": 1, "unit": "mon"}
    box["reply"] = lambda p, b: "VERTRAG: ja\nBEGINN:\nENDE: 30.06.2027\nLAUFZEIT: 18\nFRIST: 9\nEINHEIT: Wochen"
    assert M.read_term([text]) == {"end": "2027-06-30"}                            # 18 und 9 stehen nirgends
    box["reply"] = lambda p, b: "VERTRAG: nein\nENDE: 30.06.2027"
    assert M.read_term([text]) == {}


def test_reminds_twice_and_privately(box, monkeypatch):
    from app.services import chat_feed_service, push_service
    push = []
    monkeypatch.setattr(push_service, "send_notification", lambda *a, **k: push.append((a, k)))
    n = doc(title="Handyvertrag")
    M._set(n, cancel_by="2027-01-31", ready=1)
    at = lambda d: datetime(2027, 1, d, 11)  # noqa: E731

    def tick(d):
        M._told["day"] = ""
        return M.tick(at(d))
    assert [tick(d) for d in (2, 3, 4, 20, 24, 25, 31)] == [0, 1, 0, 0, 1, 0, 0]
    assert len(push) == 2 and all(k["person"] == "Tobias" and k["only_own"] for _, k in push)
    assert "bis zum 31.1.2027" in push[0][0][1]
    assert any("Handyvertrag" in i["text"] for i in chat_feed_service.history("Tobias")["items"]) and not any("Handyvertrag" in i["text"] for i in chat_feed_service.history("Lina")["items"])
    assert "31.1.2027" in say("Bis wann kann ich den Handyvertrag kündigen?") and "Handyvertrag, 31.1.2027" in say("Welche Verträge kann ich bald kündigen?")
    M.action("document_save", "Tobias", {"id": n, "cancel_by": "2027-05-01"})
    assert M.rows("Tobias")[0]["cancel_by"] == "2027-05-01" and M.rows("Tobias")[0]["told"] == ""
    with pytest.raises(M.DocumentError):
        M.action("document_save", "Tobias", {"id": n, "cancel_by": "morgen"})


JPG = b"\xff\xd8\xff\xc0\x00\x11\x08\x00\x0a\x00\x05\x03" + b"\x00" * 20


def test_scan_keeps_pages_and_gives_a_pdf(box, monkeypatch):
    n = doc(pieces=[[JPG], [JPG]], pages=[JPG, JPG], words=["miete", "hund"])
    assert M.scan_pages(n) == [JPG, JPG]
    data, mime, name = M.file(n, "Tobias")
    assert mime == "application/pdf" and data.startswith(b"%PDF-") and data.count(JPG) == 2 and b"/Width 5 /Height 10" in data and name == "Mietvertrag Gartenweg.pdf"
    monkeypatch.setattr(D, "image_pieces", lambda i: [[b"a", b"b"]])
    halves = iter(["Die Miete beträgt 780 Euro im", "Miete beträgt 780 Euro im Monat.", "Seite zwei", "LEER"])
    monkeypatch.setattr(D, "call", lambda p, piece, t: next(halves) if p.startswith("Schreibe den Text") else "VERTRAG: nein")
    M._work(n)
    assert M._body(n)[0] == ["Die Miete beträgt 780 Euro im Monat.", "Seite zwei"] and M.rows("Tobias")[0]["ready"]
    M._scan(n).unlink()                                                              # wie nach einem zurückgespielten Backup
    assert b"780 Euro" in M.file(n, "Tobias")[0] and "780" in M.open_(n, "Tobias")["pieces"][0]


def test_halves_join_without_double_lines():
    top = "Die Miete beträgt 780 Euro.\nDer Vermieter sorgt für die Wartung der Heizung und der Rauchw"
    low = "ung der Heizung und der Rauchwarnmelder.\nHaustiere sind erlaubt."
    assert M._joined([top, low]) == "Die Miete beträgt 780 Euro.\nDer Vermieter sorgt für die Wartung der Heizung und der Rauchwarnmelder.\nHaustiere sind erlaubt."
    assert M._joined(["Oben steht das eine.", "Unten steht etwas anderes."]) == "Oben steht das eine.\nUnten steht etwas anderes."


def test_original_belongs_to_the_last_document(box):
    n = doc()
    assert M.action("document_last", "Tobias", {})["id"] == n and M.action("document_last", "Lina", {})["id"] == 0
    with pytest.raises(M.DocumentError):
        M.attach(n, "Tobias", b"quatsch", "application/pdf")
    with pytest.raises(M.DocumentError):
        M.attach(n, "Lina", b"%PDF-1", "application/pdf")
    M.attach(n, "Tobias", b"%PDF-1", "application/pdf")
    assert M.file(n, "Tobias")[:2] == (b"%PDF-1", "application/pdf") and M.action("document_last", "Tobias", {})["id"] == 0
    M.action("document_delete", "Tobias", {"id": n})
    assert not list(M._dir().iterdir())


def test_kept_while_reading(box, book):  # noqa: F811
    from tests.test_long_read import BOOK
    book["slow"] = True
    out = F.read_text(BOOK, "Tobias")
    assert out["actions"][0]["label"] == "In die Mappe"
    assert F.handle(M.KEEP, "Tobias").startswith(M.KEPT)
    _wait()
    row = M.rows("Tobias")
    assert len(row) == 1 and row[0]["title"] == "Hausordnung 1" and box["later"] == [row[0]["id"]] and len(M._body(row[0]["id"])[2]) > 20
    assert F.current("Tobias")["kept"] == row[0]["id"]


def test_without_plus(box, monkeypatch):
    from app.services import premium
    n = doc()
    monkeypatch.setattr(premium, "has", lambda f: f != "documents")
    assert say("Was stand im Mietvertrag zur Kündigung?") is None and M.view("Tobias")["message"] and M.view("Tobias")["items"]
    out = F.read_text(RENT, "Tobias")
    assert "In die Mappe" not in [a["label"] for a in out["actions"]] and "Erika Plus" in F.handle(M.KEEP, "Tobias")
    M.action("document_delete", "Tobias", {"id": n})


def test_full_disk(box, monkeypatch):
    monkeypatch.setattr(M.shutil, "disk_usage", lambda p: SimpleNamespace(free=10))
    F.read_text(RENT, "Tobias")
    assert "zu wenig Platz" in F.handle(M.KEEP, "Tobias") and not M.rows("Tobias")


# ── Vergleichen ─────────────────────────────────────────────────────────────

OLD = "1. Miete\nDie Miete beträgt 780 Euro im Monat.\n2. Tiere\nHaustiere sind erlaubt.\n3. Garten\nDen Garten pflegt der Vermieter.\n4. Ende\nDie Kündigungsfrist beträgt drei Monate. Alles Weitere regelt das Gesetz."
NEW = "1. Miete\nDie Miete beträgt\n820 Euro im Monat.\n2. Tiere\nHaustiere sind nicht erlaubt.\n3. Ende\nDie Kündigungs-\nfrist beträgt drei Monate. Alles Weitere regelt das Gesetz.\n4. Garage\nDie Garage kostet 60 Euro zusätzlich."


def test_differences_are_exact():
    got, share = C.differences(OLD, NEW)
    text = "\n".join(map(str, got))
    assert "780" in text and "820" in text and "nicht erlaubt" in text and "Vermieter" in text and "Garage kostet" in text
    assert "Kündigungsfrist" not in text and "Gesetz" not in text and share > 0.4
    assert C.differences(OLD, OLD.replace("\n", " "))[0] == []


def test_moved_paragraph_is_no_change():
    a, b = "Der Garten gehört dazu. ", "Die Heizung wird jedes Jahr gewartet. "
    assert C.differences(a + b + "Ende der Liste.", b + a + "Ende der Liste.")[0] == []


def test_scan_misreadings_do_not_count_but_numbers_do():
    a = "Der Vermieter sorgt für die Wartung der Rauchwarnmelder im Haus."
    assert C.differences(a, a.replace("Rauchwarnmelder", "Rauchmelder"), True)[0] == []
    assert len(C.differences("Die Kaution beträgt 1.560 Euro.", "Die Kaution beträgt 1.650 Euro.", True)[0]) == 1
    assert len(C.differences("Tiere sind in der Wohnung erlaubt.", "Tiere sind in der Wohnung nicht erlaubt.", True)[0]) == 1


def test_invented_numbers_fall_back_to_the_wording(box):
    box["reply"] = lambda p, b: "1 | wichtig | Miete | 780 Euro | 999 Euro\n2 | klein | Tiere | erlaubt | nicht erlaubt"
    got = C.describe([("Die Miete beträgt 780 Euro.", "Die Miete beträgt 820 Euro."), ("Haustiere sind erlaubt.", "Haustiere sind nicht erlaubt.")])
    assert got[0] == (True, "Vorher: Die Miete beträgt 780 Euro. Jetzt: Die Miete beträgt 820 Euro.") and got[1] == (True, "Tiere: vorher erlaubt, jetzt nicht erlaubt.")
    box["reply"] = lambda p, b: "1 | wichtig | Garage |  | 60 Euro im Monat"
    assert C.describe([("", "Die Garage kostet 60 Euro im Monat.")]) == [(True, "Garage: neu ist 60 Euro im Monat.")]


def test_new_file_against_the_folder(box):
    doc(OLD)
    F.read_text("Mietvertrag Gartenweg neu\n" + NEW, "Tobias")
    F.current("Tobias")["title"] = "Mietvertrag Gartenweg neu"
    box["reply"] = lambda p, b: ""
    for text in ("Was ist am neuen Vertrag anders?", "Vergleich das mit dem Mietvertrag", "Was hat sich im Mietvertrag geändert?", "Was ist anders als vorher im Vertrag?"):
        said = say(text)
        assert said and "780" in said and "820" in said, text


def test_two_files_in_a_row_and_two_from_the_folder(box):
    box["reply"] = lambda p, b: ""
    F.read_text(OLD, "Tobias")
    F.read_text(NEW, "Tobias")
    assert "820" in say("Vergleiche die beiden Dateien")
    F._open.clear()
    assert "brauche ich zwei" in say("Vergleiche die beiden Fassungen")
    a, b = doc(OLD, "Mietvertrag 2024"), doc(NEW, "Mietvertrag 2027")
    F._open.clear()
    assert "„Mietvertrag 2024“ und „Mietvertrag 2027“" in say("Was ist der Unterschied zwischen dem Mietvertrag 2024 und dem Mietvertrag 2027?")
    assert "780 Euro im Monat. Jetzt" in M.action("document_compare", "Tobias", {"a": b, "b": a})["text"]
    with pytest.raises(M.DocumentError):
        M.action("document_compare", "Tobias", {"a": a, "b": a})


def test_slow_compare_reports_later(box, monkeypatch):
    from app.modules.plus import long_read
    told = []
    monkeypatch.setattr(C, "WAIT_S", 0.05)
    monkeypatch.setattr(C, "compare", lambda a, b: time.sleep(0.3) or "fertig")
    monkeypatch.setattr(long_read, "tell", lambda *a: told.append(a))
    assert "melde mich" in C.run({}, {}, "Tobias")
    time.sleep(0.6)
    assert told and told[0][:2] == ("Tobias", "fertig") and "fertig" in told[0][2]


def test_from_outside_over_the_server(box, monkeypatch):
    from app.modules.sync import erika_relay as relay
    from app.services import person_resolve, sync_service
    sent = []
    n = doc()
    monkeypatch.setattr(person_resolve, "person_for_sync_user", lambda u: "Tobias" if u == "u1" else "Lina")
    monkeypatch.setattr(sync_service, "_sync_request_bytes", lambda m, p, *a, **k: sent.append((m, p, a[0] if a else None)) or (b"%PDF-1", "application/pdf"))
    relay._document_original("m1", True, n, "u2")
    assert not relay._executed["m1"][1]["ok"]
    relay._document_original("m2", True, n, "u1")
    relay._document_file("m3", True, {"id": n}, "u1")
    relay._document_file("m4", True, {"id": n}, "u2")
    relay._document_file("m5", False, {"id": n}, "u1")
    assert relay._executed["m2"][1]["ok"] and relay._executed["m3"][1] == {"ok": True, "mime": "application/pdf", "name": "Mietvertrag Gartenweg.pdf"}
    assert not relay._executed["m4"][1]["ok"] and relay._executed["m5"][1]["error"] == "Bereich aus"
    assert [s for s in sent if s[0] == "PUT"] == [("PUT", "/erika/pictures/m3", b"%PDF-1")]


def test_app_ways(box):
    from app.services import app_info
    with pytest.raises(app_info.AppInfoError):
        app_info.view("documents", None)
    with pytest.raises(app_info.AppInfoError):
        app_info.action("document_keep", "Tobias", {})
    F.read_text(RENT, "Tobias")
    got = app_info.action("document_keep", "Tobias", {})
    assert got["id"] and app_info.view("documents", "Tobias", cloud=True)["items"][0]["id"] == got["id"]
    assert {"document_save", "document_delete", "document_keep", "document_last", "document_compare"} <= set(app_info.VERIFIED) & set(app_info.ACTIONS)
