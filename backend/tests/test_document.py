"""Dateien im Gespräch: lange Unterlagen in Stücken lesen, Fragen dazu beantworten, nichts davon ins Gesprächsgedächtnis."""
import base64

import pytest

from app.modules.plus import document as D
from app.modules.plus import photo_note, photo_talk as F

PIC = base64.b64encode(b"\xff\xd8\xffbild").decode()
LONG = "\n".join(f"Absatz {i}: Der Mieter behandelt die Wohnung pfleglich." for i in range(700))


@pytest.fixture()
def pc(monkeypatch, temp_db):
    from app.brain import home_llm
    from app.database.db import get_connection
    from app.modules.calendar.service import CalendarWriteService
    box = {"on": True, "asked": [], "reply": lambda prompt, piece: "NEIN"}
    monkeypatch.setattr(home_llm, "load", lambda: {"enabled": True, "model": "m", "url": "http://x"})
    monkeypatch.setattr(home_llm, "status", lambda *a, **k: (box["on"], ""))
    monkeypatch.setattr(CalendarWriteService, "resolve_entity", lambda self, p: None)

    def call(prompt, piece, tokens):
        box["asked"].append((prompt, piece))
        return box["reply"](prompt, piece)
    monkeypatch.setattr(D, "call", call)
    F._open.clear()
    with get_connection() as conn:
        conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES ('Tobias', '2027-01-01', '2027-01-01')")
    return box


def sent(pc, text="Mietvertrag. Die Kündigungsfrist beträgt drei Monate.", **more):
    result = {"kind": "anderes", "title": "Mietvertrag", "amount": "", "note": "Ein Mietvertrag.", "entries": [], **more}
    out = F.offer(result, "Tobias", None, D.text_pieces(text), True)
    pc["asked"].clear()
    return out


def test_pieces_lose_nothing_and_stay_small():
    got = D.text_pieces(LONG)
    assert "".join(got) == LONG and len(got) == 3 and all(len(p) <= D.CHUNK for p in got) and got[1].startswith("\nAbsatz")
    assert "".join(D.text_pieces("x" * 30_000)) == "x" * 30_000 and D.text_pieces("kurz") == ["kurz"]
    assert sum(map(len, D.text_pieces("x" * 2_000_000))) == 2_000_000          # keine Grenze bei den Seiten


def test_pages_are_cut_in_halves(tmp_path):
    import subprocess
    def picture(size):
        return subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=white:s={size}", "-frames:v", "1", "-f", "mjpeg", "pipe:1"], capture_output=True, check=True).stdout
    assert [len(p) for p in D.image_pieces(picture("1240x7016"))] == [2, 2, 2, 2]           # vier Seiten
    assert [len(p) for p in D.image_pieces(picture("1240x1754"))] == [2]
    assert [len(p) for p in D.image_pieces(picture("1600x1200"))] == [1]                     # quer fotografiert
    assert D.image_pieces(b"kaputt") == [[b"kaputt"]]


def test_same_date_on_two_pages_is_one_entry(pc):
    e = lambda title, day, start="": {"title": title, "date": day, "start": start, "end": "", "location": "", "deadline": False, "past": False, "hint": ""}  # noqa: E731
    part = lambda *entries, kind="anderes", note="": {"kind": kind, "title": "V", "amount": "", "note": note, "entries": list(entries)}  # noqa: E731
    pc["reply"] = lambda prompt, piece: "Zusammen."
    got = D.merge([part(e("Übergabe der Wohnung", "2027-02-27", "10:30"), note="a"), part(e("Wohnung Übergabe", "2027-02-27"), e("Schlüssel", "2027-02-27"), kind="termin", note="b")])
    assert [x["title"] for x in got["entries"]] == ["Schlüssel", "Übergabe der Wohnung"] and got["kind"] == "termin" and got["note"] == "Zusammen."


def test_question_finds_the_right_piece(pc):
    sent(pc, LONG)
    pc["reply"] = lambda prompt, piece: "Drei Monate zum Monatsende." if piece and "Absatz 699" in piece else "NEIN"
    assert F.question("Wie lange ist die Kündigungsfrist im Vertrag?", "Tobias") == "Drei Monate zum Monatsende." and len(pc["asked"]) == 3
    pc["reply"] = lambda prompt, piece: "JA" if "sehr wahrscheinlich" in prompt else "Ja, mit Absprache." if "Vorher gefragt" in prompt and "Drei Monate" in prompt else "NEIN"
    assert "Absprache" in F.question("Und darf ich einen Hund halten?", "Tobias")


def test_nothing_found_is_said_and_never_guessed(pc):
    sent(pc)
    assert F.question("Was steht in der Datei zur Garage?", "Tobias") == "Dazu finde ich in der Datei nichts."


@pytest.mark.parametrize("said", ["Wie wird das Wetter morgen?", "Wie spät ist es?", "Ist das Licht im Flur an?", "Mach das Licht aus", "Ja", "Erinnere mich morgen an den Müll", "Speichere das als Notiz"])
def test_other_things_go_their_own_way_at_once(pc, said):
    sent(pc)
    assert F.question(said, "Tobias") is None and not pc["asked"]


def test_model_decides_when_it_is_unclear(pc):
    sent(pc)
    assert F.question("Wie hoch ist der Eiffelturm?", "Tobias") is None and len(pc["asked"]) == 1
    assert F.question("Wie hoch ist die Kaution?", "Martina") is None


def test_after_another_topic_only_clear_questions(pc):
    sent(pc)
    F.handle("Wie wird das Wetter?", "Tobias")
    assert F.question("Wie hoch ist die Kaution?", "Tobias") is None and not pc["asked"]
    pc["reply"] = lambda *_: "780 Euro."
    assert F.question("Wie hoch ist die Kaution im Vertrag?", "Tobias") == "780 Euro."


def test_pc_off_is_said(pc):
    sent(pc)
    pc["on"] = False
    assert "antwortet gerade nicht" in F.question("Was steht im Vertrag zur Kaution?", "Tobias")


def test_answer_stays_out_of_the_memory(pc):
    import json
    from app.database.db import get_connection
    from app.integrations.robot_core import RobotCore
    from app.services import chat_feed_service as C
    sent(pc)
    pc["reply"] = lambda *_: "Die Kaution beträgt 2.340,00 €."
    core = RobotCore()
    assert "2.340" in core.chat("Wie hoch ist die Kaution im Vertrag?", "Tobias")["reply"]
    events = "".join(core.stream_chat("Wie hoch ist die Kaution im Vertrag?", "Tobias"))
    assert "2.340" in json.loads(events.split("event: done")[1].split("data: ", 1)[1].split("\n")[0])["reply"]
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM conversation_messages").fetchone()["n"] == 0
    items = C.history("Tobias")["items"]
    assert [(i["role"], i["kind"]) for i in items[-2:]] == [("user", "chat"), ("assistant", "chat")] and "2.340" in items[-1]["text"]
    assert C.recent_for_prompt(person="Tobias", max_items=9) == [] and C.history("Martina")["items"] == []


def test_recipe_is_offered_and_saved_only_after_yes(pc, monkeypatch):
    from app.modules.kitchen import ideas, service
    recipe = {"title": "Linsensuppe", "ingredients": ["500 g Linsen", "2 Möhren"], "steps": ["Kochen."]}
    kept = []
    monkeypatch.setattr(ideas, "from_text", lambda text: recipe)
    monkeypatch.setattr(service, "save_recipe", lambda raw, person=None: kept.append(raw["title"]) or "r1")
    pc["reply"] = lambda *_: '{"art":"rezept"}'
    out = F.read_text("Linsensuppe\n500 g Linsen\n2 EL Öl\nAlles kochen.", "Tobias")
    assert out["reply"].endswith(F.ASK_RECIPE) and out["actions"][0]["say"] == F.RECIPE and not kept
    assert "Linsensuppe steht jetzt" in F.handle("Ja", "Tobias") and kept == ["Linsensuppe"]
    F.read_text("Linsensuppe\n500 g Linsen\n2 EL Öl\nAlles kochen.", "Tobias")
    F.handle("Nein", "Tobias")
    assert len(kept) == 1


def test_photo_of_a_recipe_in_the_chat(pc, monkeypatch):
    from app.modules.kitchen import ideas
    from app.modules.plus import share
    monkeypatch.setattr(photo_note, "read", lambda data, pieces=None: {"kind": "zettel", "title": "Suppe", "amount": "", "note": "x", "entries": []})
    monkeypatch.setattr(share, "kind_of", lambda image: "recipe")
    monkeypatch.setattr(ideas, "from_photo", lambda data: {"title": "Suppe", "ingredients": ["1 Zwiebel", "Salz"], "steps": ["Kochen."]})
    assert F.read(PIC, "Tobias")["reply"].endswith(F.ASK_RECIPE)


def test_receipt_as_pdf_asks_for_the_picture(pc, monkeypatch):
    monkeypatch.setattr(photo_note, "from_text", lambda text, today: {"kind": "beleg", "title": "Toaster", "amount": "40 €", "note": "n", "entries": []})
    assert F.read_text("Rechnung Toaster 40 €", "Tobias", True) == {"need": "image"}
    assert "reply" in F.read_text("Rechnung Toaster 40 €", "Tobias")


def test_text_ways_from_the_app(pc, monkeypatch):
    from importlib import import_module
    from app.modules.sync import erika_relay as relay
    from app.services import person_resolve, sync_service
    seen = []
    monkeypatch.setattr(F, "read_text", lambda text, who, pictures=False: seen.append(("text", text, who, pictures)) or {"reply": "ok"})
    monkeypatch.setattr(F, "read", lambda data, who, file=False: seen.append(("bild", data, who, file)) or {"reply": "ok"})
    monkeypatch.setattr(person_resolve, "person_for_sync_user", lambda uid: "Tobias")
    router = import_module("app.modules.sync.router")
    router.app_photo({"talk": True, "text": "Vertrag", "doc": True, "person_name": "Tobias"})
    router.app_photo({"talk": True, "image": PIC, "person_name": "Tobias"})
    for raw, mime in ((b"Vertrag", "text/plain; charset=utf-8"), (b"\xff\xd8\xffbild", "image/jpeg")):
        monkeypatch.setattr(sync_service, "_sync_request_bytes", lambda *a, raw=raw, mime=mime, **k: (raw, mime))
        relay._read_photo("d1", True, talk=True, user_id="7", doc=True)
        assert relay._executed.pop("d1")[1]["reply"] == "ok"
    assert seen == [("text", "Vertrag", "Tobias", True), ("bild", PIC, "Tobias", False), ("text", "Vertrag", "Tobias", True), ("bild", PIC, "Tobias", True)]
