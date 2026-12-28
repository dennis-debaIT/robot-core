"""Fotos von Briefen (nur eigenes Modell, nur mit Lizenz) und Gewohnheiten beim Licht."""
from __future__ import annotations

import base64
import json
from datetime import date, datetime, timedelta
from importlib import import_module

import pytest

from app.modules.plus import habits as H, photo_note as P

TODAY = date(2027, 5, 19)          # Mittwoch
JPG = base64.b64encode(b"\xff\xd8\xff" + b"0" * 50).decode()


@pytest.mark.parametrize("text,want", [
    ("12.01.2028", date(2028, 1, 12)), ("12.01.", date(2028, 1, 12)), ("3.6.", date(2027, 6, 3)), ("10.05.", date(2027, 5, 10)), ("1.6.27", date(2027, 6, 1)),
    ("2027-06-01", date(2027, 6, 1)), ("Dezember 2027", None), ("31.02.2027", None), ("", None), (None, None), ("29.02.", None)])
def test_dates_from_the_photo(text, want):
    assert P.parse_day(text, TODAY) == want


def test_letter_from_last_december_read_in_january():
    assert P.parse_day("20.12.", date(2027, 1, 5)) == date(2026, 12, 20)


def test_tidy_checks_everything():
    out = P.tidy({"art": "termin", "titel": "Elternbrief", "notiz": "Bitte  Geld mitgeben.", "eintraege": [
        {"was": "Elternabend", "wochentag": "Dienstag", "datum": "01.06.2027", "von": "19:30 Uhr", "bis": "18:00", "ort": "Aula", "frist": False},
        {"was": "Zettel abgeben", "wochentag": "Montag", "datum": "28.05.2027", "von": "", "frist": True},
        {"was": "Ferien", "datum": "Dezember 2027"}, {"was": "", "datum": "01.06.2027"}, "Unsinn",
        {"was": "Ausflug", "datum": "01.05.2027", "von": "25:00"}]}, TODAY)
    assert [(e["title"], e["date"], e["start"], e["end"], e["past"]) for e in out["entries"]] == [
        ("Frist: Zettel abgeben", "2027-05-28", "", "", False), ("Elternabend", "2027-06-01", "19:30", "", False), ("Ausflug", "2027-05-01", "", "", True)]
    assert "Montag" in out["entries"][0]["hint"] and "Freitag" in out["entries"][0]["hint"] and out["entries"][1]["hint"] == ""
    assert out["note"] == "Bitte Geld mitgeben."


@pytest.mark.parametrize("extra,day", [
    ({"zahlbar_bis": "02.06.2027"}, "2027-06-02"), ({"zahlbar_bis": "", "briefdatum": "12.05.2027", "zahlbar_tage": "14 Tage"}, "2027-05-26"),
    ({"eintraege": [{"was": "Fällig", "datum": "02.06.2027", "frist": True}]}, "2027-06-02"), ({"zahlbar_tage": 14}, None), ({"eintraege": 5, "zahlbar_bis": "bald"}, None)])
def test_invoice_becomes_a_payment(extra, day):
    out = P.tidy({"art": "rechnung", "titel": "Stadtwerke", "betrag": "205,28 €", "eintraege": [{"was": "Wartung", "datum": "10.05.2027"}], **extra}, TODAY)["entries"]
    assert [(e["title"], e["date"], e["deadline"]) for e in out] == ([("Stadtwerke bezahlen (205,28 €)", day, True)] if day else [])


@pytest.fixture()
def pc(monkeypatch, temp_db):
    from app.brain import home_llm
    box = {"on": True, "ready": (True, ""), "answer": '```json\n{"art":"termin","titel":"T","eintraege":[{"was":"Fest","datum":"03.06."}],"notiz":"x"}\n```', "asked": 0}
    monkeypatch.setattr(home_llm, "load", lambda: {"enabled": box["on"], "url": "http://pc", "model": "m"})
    monkeypatch.setattr(home_llm, "status", lambda *a, **k: box["ready"])

    def ask(*_a):
        box["asked"] += 1
        return box["answer"]
    monkeypatch.setattr(P, "_ask", ask)
    return box


def test_read_and_every_way_it_can_fail(pc):
    assert P.read(JPG, TODAY)["entries"][0]["date"] == "2027-06-03"
    for data in (None, "kein base64!", base64.b64encode(b"GIF89a").decode(), "A" * (P.MAX_BYTES * 2)):
        with pytest.raises(P.PhotoError):
            P.read(data, TODAY)
    assert pc["asked"] == 1
    for answer in ("kaputt", "{", "[1]", '{"eintraege": []}', '{"eintraege": 5}'):
        pc["answer"] = answer
        with pytest.raises(P.PhotoError, match="Brauchbares"):
            P.read(JPG, TODAY)
    pc["ready"] = (False, "aus")
    with pytest.raises(P.PhotoError, match="antwortet gerade nicht"):
        P.read(JPG, TODAY)
    pc["on"] = False
    with pytest.raises(P.PhotoError, match="nicht eingerichtet"):
        P.read(JPG, TODAY)


def test_photo_needs_the_licence(pc, free_tier):
    with pytest.raises(P.PhotoError, match="Erika Plus"):
        P.read(JPG, TODAY)
    assert pc["asked"] == 0


# ── Gewohnheiten ────────────────────────────────────────────────────

def rows(entity, state, times, days=14, only=lambda d: True, today=TODAY):
    out = []
    for i in range(1, days + 1):
        d = today - timedelta(days=i)
        if only(d):
            out += [(entity, entity.split(".")[1].title(), state, f"{d.isoformat()}T{t}:00") for t in (times(i) if callable(times) else times)]
    return out


def test_finds_a_steady_time_and_nothing_else():
    steady = rows("light.flur", "off", lambda i: [f"22:{40 + i % 15:02}"])
    found = H.find(steady, TODAY)
    assert [(h["entity"], h["state"], h["days"]) for h in found] == [("light.flur", "off", [0, 1, 2, 3, 4, 5, 6])] and "22:40" <= found[0]["at"] <= "22:55"
    scattered = rows("light.bad", "on", lambda i: [f"{8 + i % 14:02}:10"])
    motion = rows("light.tresen", "on", lambda i: [f"{h:02}:{m:02}" for h in range(7, 23) for m in (5, 35)])
    often = rows("light.kind", "on", lambda i: [f"{h:02}:{(i * 7 + h * 11) % 60:02}" for h in range(14, 22)])
    assert H.find(scattered + motion + often, TODAY) == []
    assert H.find(steady[:6], TODAY) == []                      # zu wenige Tage


def test_weekdays_only():
    other = rows("light.x", "on", lambda i: [f"{6 + i % 15:02}:00"], days=21)
    found = H.find(rows("light.kueche", "on", ["06:30"], days=21, only=lambda d: d.weekday() < 5) + other, TODAY)
    assert [(h["entity"], h["days"], h["at"]) for h in found] == [("light.kueche", [0, 1, 2, 3, 4], "06:30")]


@pytest.fixture()
def home(monkeypatch, temp_db):
    from app.modules.lights import service as L
    from app.services import equipment, situation_service
    box = {"now": datetime(2027, 5, 19, 18, 0).astimezone(), "calls": [], "state": "on", "said": [], "cfg": {"plus": {}, "lights": {"selected_entities": ["light.flur"]}}}

    class Fake:
        def __init__(self):
            self.ha = type("HA", (), {"get_state": lambda _s, _e: {"state": box["state"]}})()

        def list_lights(self, _cfg):
            return [{"entity_id": "light.flur", "name": "Flur", "members": []}]

        def control_light(self, payload):
            box["calls"].append(payload)
            return {"success": True}
    monkeypatch.setattr(L, "LightService", Fake)
    monkeypatch.setattr(equipment, "config", lambda: box["cfg"])
    monkeypatch.setattr(situation_service, "now_local", lambda: box["now"])
    monkeypatch.setattr(H, "collect", lambda *_a: True)
    with H._conn() as conn:
        H._table(conn)
        conn.executemany("INSERT INTO habit_log VALUES (?,?,?,?)", rows("light.flur", "off", ["22:45"]))
    return box


def tick(box):
    H.tick(box["cfg"], box["now"], box["said"].append)


def test_offer_accept_and_run_once_a_day(home):
    from app.modules.watches import service as ws
    tick(home), tick(home)
    assert len(home["said"]) == 1 and "„Flur“" in home["said"][0] and "22:45" in home["said"][0]
    assert "Flur" in H.handle("Welche Gewohnheiten hast du bemerkt?", None)
    assert "schalte ich „Flur“" in H.handle("Ja, übernimm das bitte", "Tobias")
    assert "schon geklärt" in H.handle("Übernimm das", "Tobias") and len(ws.active()) == 1
    w = ws.active()[0]
    assert w["kind"] == "habit" and "22:45" in ws.list_for_app()[0]["condition"]
    late = home["now"].replace(hour=22, minute=44)
    assert H.check(ws.active()[0], late) == 0 and home["calls"] == []
    assert H.check(ws.active()[0], late.replace(minute=46)) == 1 and home["calls"] == [{"entity_id": "light.flur", "service": "turn_off"}]
    assert H.check(ws.active()[0], late.replace(minute=47)) == 0 and len(home["calls"]) == 1
    home["now"] += timedelta(days=8)
    tick(home)
    assert len(home["said"]) == 1                               # Übernommenes nicht noch einmal anbieten
    assert "nicht mehr von selbst" in H.handle("Vergiss die Gewohnheit Flur", None) and ws.active() == []


def test_already_off_or_nobody_home(home, monkeypatch):
    tick(home), H.accept(home["now"], None)
    from app.modules.watches import service as ws
    home["state"] = "off"
    assert H.check(ws.active()[0], home["now"].replace(hour=22, minute=45)) == 0 and home["calls"] == []
    monkeypatch.setattr("app.modules.presence.service.people", lambda: {"Tobias": False})
    assert H._nobody_home()
    monkeypatch.setattr("app.modules.presence.service.people", lambda: {"Tobias": False, "Lina": None})
    assert not H._nobody_home()


def evenings(entity, levels, days=12):
    """levels: Tag -> {Minute: (Stand, Hellstes)}"""
    return [(entity, entity.split(".")[1].title(), (TODAY - timedelta(days=i)).isoformat(), m, lv, pk) for i in range(1, days + 1) for m, (lv, pk) in levels(i).items()]


SLOTS = range(17 * 60, 23 * 60 + 31, 30)


def test_dark_in_the_evening():
    """Flur: bis 22 Uhr oft hell, danach aus oder auf 1 %."""
    flur = evenings("light.flur", lambda i: {m: ((100, 100) if m < 22 * 60 and i % 3 else (i % 2, i % 2)) for m in SLOTS})
    h = H.find_levels(flur, TODAY)
    assert [(x["key"], x["at"]) for x in h] == [("light.flur:off", "22:00")] and h[0]["level"] in (0, 1)
    mostly_one = evenings("light.flur", lambda i: {m: ((100, 100) if m < 22 * 60 else (1, 1)) for m in SLOTS})
    assert H.find_levels(mostly_one, TODAY)[0]["level"] == 1 and "nur auf 1 %" in H.sentence(H.find_levels(mostly_one, TODAY)[0])
    from_history = evenings("light.flur", lambda i: {m: ((-1, -1) if m < 22 * 60 and i % 3 else (0, 0)) for m in SLOTS})
    assert H.find_levels(from_history, TODAY)[0]["level"] == 0
    assert H.find_levels(evenings("light.x", lambda i: {m: (0, 0) for m in SLOTS}), TODAY) == []           # ohnehin immer aus
    assert H.find_levels(flur, TODAY, {"light.flur"}) == [] and H.find_levels(flur[:40], TODAY) == []


def test_dimmed_in_the_evening():
    room = evenings("light.wohnzimmer", lambda i: {m: ((90, 90) if m < 20 * 60 else (28 + i % 5, 28 + i % 5)) for m in SLOTS} if i % 6 else {m: (0, 0) for m in SLOTS})
    h = [x for x in H.find_levels(room, TODAY) if x["state"] == "dim"]
    assert [(x["at"], x["level"]) for x in h] == [("20:00", 30)] and "rund 30 %" in H.sentence(h[0])
    always_dim = evenings("light.w", lambda i: {m: (30, 30) for m in SLOTS})
    unknown = evenings("light.w", lambda i: {m: (-1, -1) for m in SLOTS})
    changing = evenings("light.w", lambda i: {m: ((95, 95) if m < 1200 else (i * 8 % 100 + 1,) * 2) for m in SLOTS})
    assert H.find_levels(always_dim, TODAY) == [] and H.find_levels(unknown, TODAY) == [] and not [x for x in H.find_levels(changing, TODAY) if x["state"] == "dim"]


def test_dimming_waits_for_the_light_and_acts_once(home, monkeypatch):
    from app.modules.lights import service as L
    from app.modules.watches import service as ws
    box = {"state": "off", "attributes": {}}
    old = L.LightService

    class Dim(old):
        def __init__(self):
            super().__init__()
            self.ha = type("HA", (), {"get_state": lambda _s, _e: box})()
    monkeypatch.setattr(L, "LightService", Dim)
    ws.create("habit", {"entity": "light.w", "name": "W", "state": "dim", "level": 30, "at": "20:00", "days": list(range(7))}, "W auf 30 % dimmen", None, days=365, repeat=True)
    at = home["now"].replace(hour=21, minute=10)
    assert H.check(ws.active()[0], at) == 0 and H.check(ws.active()[0], at.replace(hour=19)) == 0
    box.update(state="on", attributes={"brightness": 255})
    assert H.check(ws.active()[0], at) == 1 and home["calls"] == [{"entity_id": "light.w", "service": "turn_on", "brightness_pct": 30}]
    assert H.check(ws.active()[0], at.replace(minute=20)) == 0 and len(home["calls"]) == 1                 # wieder heller gestellt: bleibt so


def test_sampling_keeps_the_first_and_the_brightest(home, monkeypatch):
    lamp = {"entity_id": "light.flur", "name": "Flur", "members": [], "state": "on", "brightness_pct": 40, "supports_brightness": True}
    monkeypatch.setattr(H, "_lamps", lambda _c: [lamp])
    for minute, pct in ((1, 40), (6, 90), (11, 10)):
        lamp["brightness_pct"] = pct
        H.sample({}, home["now"].replace(minute=minute))
    with H._conn() as conn:
        assert [tuple(r) for r in conn.execute("SELECT minute, level, peak FROM habit_level")] == [(18 * 60, 40, 90)]


def test_buttons_reach_app_push_and_display(home, monkeypatch):
    from app.services import push_service, push_target
    from app.services.chat_feed_service import history
    from app.services.notification_service import NotificationService
    sent = []
    monkeypatch.setattr(push_service, "send_notification", lambda **k: sent.append(k) or 1)
    H.tick(home["cfg"], home["now"])
    item = history(None)["items"][-1]
    assert [(a["type"], a["label"], a["say"]) for a in item["actions"]] == [("say", "Ja", H.TAKE), ("say", "Nein", H.REFUSE)]
    assert [b["label"] for b in json.loads(sent[0]["data"]["say"])] == ["Ja", "Nein"] and sent[0]["data"]["open"] == "chat" and "area" not in sent[0]["data"]
    assert [b["say"] for b in NotificationService().list_notifications()[0]["buttons"]] == [H.TAKE, H.REFUSE]
    assert "nicht mehr" in H.handle(H.REFUSE, None) and "schon geklärt" in H.handle(H.TAKE, None)
    assert push_target.data("x", [{"type": "say", "label": "Ja"}]) == {"open": "chat"}


def test_plain_yes_right_after_the_message(home):
    tick(home)
    assert H.handle("Ja", None, "Es ist 18 Uhr.") is None
    assert "schalte ich" in H.handle("Ja", None, "")


def test_no_means_no(home):
    tick(home)
    assert "frage ich nicht mehr" in H.handle("Nein", None, H.QUESTION)
    home["now"] += timedelta(days=8)
    with H._conn() as conn:
        conn.executemany("INSERT OR IGNORE INTO habit_log VALUES (?,?,?,?)", rows("light.flur", "off", ["22:45"], today=home["now"].date()))
    tick(home)
    assert len(home["said"]) == 1


def test_plain_yes_belongs_to_others(home):
    tick(home)
    for text in ("Ja", "Nein", "Lass uns essen", "Übernimm die Kosten", "Mach das Licht an"):
        assert H.handle(text, None, "Soll ich die Musik anmachen?") is None


def test_switched_off_or_without_licence(home, free_tier):
    tick(home)
    assert home["said"] == [] and "Erika Plus" in H.handle("Welche Gewohnheiten hast du bemerkt?", None)
    assert H.handle("Übernimm das", None) is None


def test_switched_off(home):
    home["cfg"]["plus"]["habits"] = False
    tick(home)
    assert home["said"] == []


@pytest.mark.parametrize("text", ["Kannst du Briefe lesen?", "Kannst du einen Brief lesen?", "Lies den Brief vor", "Kannst du mir diese Rechnung vorlesen?"])
def test_asked_about_letters(home, text):
    from app.skills.base import SkillContext
    said = import_module("app.skills.027_habits")._handle(SkillContext(message=text, captured=text, person_name=None, core=None))[0]
    assert "eigenen PC" in said or "App" in said


def test_automations_do_not_count():
    assert H.by_automation({"context_event_type": "automation_triggered"}) and H.by_automation({"context_entity_id": "automation.x"})
    assert not H.by_automation({"context_event_type": "call_service", "context_domain": "light"}) and not H.by_automation({})
