"""Lange Dateien: sofort antworten, im Hintergrund alles lesen, Fragen an der richtigen Stelle suchen. Nur die Dateigröße ist begrenzt."""
import struct
import time

import pytest

from app.modules.plus import document as D, long_read as L, photo_note, photo_talk as F
from tests.test_document import pc  # noqa: F401

PAGE = b"\xff\xd8\xffseite"
BOOK = "\n".join(f"[Seite {i}]\nDie Regel {i} gilt im ganzen Haus. " + "Es folgt ein längerer Absatz ohne Bedeutung. " * 40 for i in range(1, 161))


@pytest.fixture()
def book(pc, monkeypatch):  # noqa: F811
    from app.services import push_service
    pc["push"], pc["read"] = [], []
    monkeypatch.setattr(push_service, "send_notification", lambda *a, **k: pc["push"].append((a, k)))
    monkeypatch.setattr(L, "WAIT_S", 0.01)
    monkeypatch.setitem(L._talk, "at", -99.0)

    def part(piece, today):
        pc["read"].append(piece)
        if pc.get("slow"):
            time.sleep(0.02)
        return {"kind": "beleg" if len(pc["read"]) == 2 else "anderes", "title": f"Hausordnung {len(pc['read'])}", "amount": "", "note": "Regeln.", "entries": []}
    monkeypatch.setattr(L, "read_part", part)
    return pc


def _wait():
    until = time.monotonic() + 20
    while any(o.get("reading") for o in F._open.values()) and time.monotonic() < until:
        time.sleep(0.01)
    for _ in range(100):
        if not any(t.name == "long-read" for t in __import__("threading").enumerate()):
            return
        time.sleep(0.02)


def _pack(pages):
    return b"".join(struct.pack(">I", len(p)) + p for p in pages)


def test_answers_at_once_and_reports_later(book):
    from app.services import chat_feed_service as C
    out = F.read_text(BOOK, "Tobias")
    assert "lese alles durch" in out["reply"] and "Minuten" in out["reply"] and out["actions"][-1]["say"] == F.STOP
    _wait()
    assert "".join(book["read"]) == BOOK.strip() and len(book["read"]) > 20
    last = C.history("Tobias")["items"][-1]
    assert last["text"].startswith("Gelesen: Hausordnung 1.") and len([i for i in C.history("Tobias")["items"] if i["role"] == "user"]) == 1
    (title, body), kw = book["push"][0]
    assert "Hausordnung" not in title + body and kw["person"] == "Tobias" and kw["only_own"]        # der Inhalt geht nicht über Google


def test_question_goes_to_the_best_places_only(book):
    F.read_text(BOOK.replace("Die Regel 97 gilt", "Tierhaltung: ein Hund ist erlaubt. Die Regel 97 gilt"), "Tobias")
    _wait()
    book["asked"].clear()
    book["reply"] = lambda prompt, piece: "Hund, Tierhaltung, Katze" if "Synonyme" in prompt else "Ein Hund ist erlaubt (Seite 97)." if piece and "Tierhaltung" in piece else "NEIN"
    assert "Seite 97" in F.question("Darf ich laut Datei einen Hund halten?", "Tobias")
    assert len([1 for p, piece in book["asked"] if piece]) == 5


def test_question_without_naming_the_file(book):
    F.read_text(BOOK.replace("Die Regel 97 gilt", "Der Code der Schranke wird geändert. Die Regel 97 gilt"), "Tobias")
    _wait()
    book["reply"] = lambda prompt, piece: "Am 4.11.2026." if piece and "Schranke" in piece else "NEIN"
    assert F.question("Wann wurde der Code der Schranke geändert?", "Tobias") == "Am 4.11.2026."
    assert F.question("Wie hoch ist der Eiffelturm?", "Tobias") is None


def test_time_is_up_is_not_the_same_as_not_there(book, monkeypatch):
    F.read_text(BOOK, "Tobias")
    _wait()
    assert F.question("Was steht in der Datei zu Raketen?", "Tobias") == "Dazu finde ich in der Datei nichts."
    monkeypatch.setattr(D, "BUDGET_S", -1)
    assert F.question("Was steht in der Datei zu Raketen?", "Tobias") == D.NOT_YET


def test_while_reading(book):
    book["slow"] = True
    F.read_text(BOOK, "Tobias")
    for said in ("Wie weit bist du mit der Datei?", "Bist du schon fertig?"):
        assert F.question(said, "Tobias") is None and "Prozent" in F.handle(said, "Tobias")
    assert F.handle("Ja", "Tobias") is None and "melde mich" in F.handle("Speichere das als Notiz", "Tobias")
    assert "nicht weiter" in F.handle(F.STOP, "Tobias")
    _wait()
    assert len(book["read"]) < 24 and not book["push"] and "gerade keine" in F.handle(F.STOP, "Tobias")


def test_pc_away_for_a_moment(book, monkeypatch):
    good, broken = L.read_part, {3: 2, 5: 99}
    seen = {"n": 0}

    def shaky(piece, today):
        at = F._open["tobias"]["done"] + 1
        if broken.get(at, 0) > 0:
            broken[at] -= 1
            seen["n"] += 1
            raise OSError("weg")
        return good(piece, today)
    monkeypatch.setattr(L, "read_part", shaky)
    F.read_text(BOOK, "Tobias")
    _wait()
    from app.services import chat_feed_service as C
    assert "Ein Teil der Datei ließ sich nicht lesen" in C.history("Tobias")["items"][-1]["text"] and seen["n"] == 2 + L.TRIES


def test_scan_pages(book, monkeypatch):
    monkeypatch.setattr(D, "image_pieces", lambda image: [[image + b"a", image + b"b"]])
    book["reply"] = lambda prompt, piece: "Garage, Tor" if "Stichwörter" in prompt and piece else "Tor" if "Synonyme" in prompt else "Ja, Stellplatz 7." if piece and piece[0].endswith(b"31a") else "NEIN"
    out = L.read_file(_pack([PAGE + str(i).encode() for i in range(1, 41)]), "application/x-erika-pages", "Tobias")
    assert "40 eingescannte Seiten" in out["reply"]
    _wait()
    assert len(book["read"]) == 40 and all(len(p) == 2 for p in book["read"])
    monkeypatch.setitem(F._open["tobias"], "words", ["garage" if i == 30 else "regeln" for i in range(40)])
    assert "Stellplatz 7" in F.question("Was steht in der Datei zur Garage?", "Tobias")


def test_lines_from_the_model(pc):  # noqa: F811
    from datetime import date
    pc["reply"] = lambda *_: ("TITEL: Hausordnung\nNOTIZ: Regeln für das Haus.\nTERMIN: Versammlung | 18.03.2027 | 18:30 | | Gemeindehaus | termin\n"
                              "TERMIN: Vollmachten | 10.03.2027 | | | | frist\nTERMIN: ohne Tag | irgendwann\nTERMIN: abgeriss")
    got = L.read_part("Text", date(2027, 1, 2))
    assert got["title"] == "Hausordnung" and [(e["title"], e["date"], e["start"], e["deadline"]) for e in got["entries"]] == [
        ("Frist: Vollmachten", "2027-03-10", "", True), ("Versammlung", "2027-03-18", "18:30", False)]
    pc["reply"] = lambda *_: "NOTIZ: x\n" + "\n".join(f"TERMIN: Spiel {n} | {n:02}.05.2027 | | | | termin" for n in range(1, 31))
    assert len(L.read_part("Text", date(2027, 1, 2))["entries"]) == 30


def test_people_come_first(book, monkeypatch):
    import importlib
    monkeypatch.setattr(L, "REST_S", 0.5)
    book["slow"] = True
    F.read_text(BOOK, "Tobias")
    importlib.import_module("app.skills.003_photo_ask")._handle(type("C", (), {"message": "Mach das Licht an", "person_name": "Martina"})())
    time.sleep(0.05)
    before = len(book["read"])
    time.sleep(0.3)
    assert len(book["read"]) <= before + 1 and F._open["tobias"]["reading"]
    _wait()
    assert "".join(book["read"]) == BOOK.strip()


@pytest.mark.parametrize("data", [b"", b"\x00\x00\x00\x09" + PAGE, _pack([PAGE]) + b"x", _pack([b"GIF89a"])])
def test_broken_pages_are_refused(book, data):
    with pytest.raises(photo_note.PhotoError, match="nicht vollständig"):
        L.read_file(data, "application/x-erika-pages", "Tobias")


def test_only_the_size_counts(book):
    with pytest.raises(photo_note.PhotoError, match="20 MB"):
        L.read_file(b"x" * (D.MAX_BYTES + 1), "text/plain", "Tobias")


def test_many_dates_in_one_piece(monkeypatch):
    from datetime import date
    asked = []
    monkeypatch.setattr(photo_note, "_from_text", lambda text, today: asked.append(len(text)) or (None if len(text) > 3000 else {"kind": "termin", "title": "Plan", "amount": "", "note": "", "entries": []}))
    assert photo_note.read_piece("Zeile mit Datum\n" * 300, date(2027, 1, 2))["title"] == "Plan" and len(asked) == 3


def test_summary_of_a_long_file_uses_what_was_read(book):
    F.read_text(BOOK, "Tobias")
    _wait()
    book["asked"].clear()
    book["reply"] = lambda *_: "Eine Hausordnung."
    assert F.question("Fass mir die Datei zusammen", "Tobias") == "Eine Hausordnung." and len(book["asked"]) == 1


def test_way_from_the_app(book, monkeypatch):
    from importlib import import_module
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.modules.sync import erika_relay as relay
    from app.services import person_resolve, sync_service
    app = FastAPI()
    app.include_router(import_module("app.modules.sync.router").router)
    path = next(r.path for r in app.routes if getattr(r, "path", "").endswith("/app/document"))
    client = TestClient(app)
    r = client.post(path, params={"person_name": "Tobias"}, content=BOOK.encode(), headers={"Content-Type": "text/plain"})
    assert r.status_code == 200 and "lese alles durch" in r.json()["reply"]
    assert client.post(path, params={"person_name": "Tobias"}, content=b"x" * (D.MAX_BYTES + 1), headers={"Content-Type": "text/plain"}).status_code == 413
    monkeypatch.setattr(person_resolve, "person_for_sync_user", lambda uid: "Tobias")
    monkeypatch.setattr(sync_service, "_sync_request_bytes", lambda *a, **k: (_pack([PAGE] * 12), "application/x-erika-pages"))
    monkeypatch.setattr(D, "image_pieces", lambda image: [[image]])
    relay._read_photo("c9", True, talk=True, user_id=1, doc=True)
    assert "12 eingescannte Seiten" in relay._executed["c9"][1]["reply"]
    _wait()
