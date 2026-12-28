"""Was auf den Kamerabildern passiert: Beschreibung, Pakete und Tagesrückblick."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.modules.cameras import app_view, events as E, pictures as P, push, story as S, vision

HOF, GARTEN = "camera.hof_live_ansicht", "camera.garten_live_ansicht"
CFG = {"cameras": {"selected_entities": [HOF, GARTEN], "pictures": True}}
NOW = datetime.now(timezone.utc).replace(microsecond=0)
NOON = datetime(2027, 3, 4, 12, 0, tzinfo=timezone(timedelta(hours=1)))
FIRST = NOON.replace(hour=0)


@pytest.fixture()
def house(temp_db, monkeypatch):
    from app.brain import home_llm
    from app.services import door_events, equipment, integration_config_service as ics, premium, push_service, situation_service
    box = {"said": [], "parcel": [], "sent": [], "plus": True, "cfg": {"cameras": dict(CFG["cameras"])}, "asked": 0}
    st = lambda e, n: {"entity_id": e, "state": "off", "attributes": {"friendly_name": n}}  # noqa: E731
    monkeypatch.setattr(ics.IntegrationConfigService, "get_config", lambda self: box["cfg"])
    monkeypatch.setattr(equipment, "config", lambda: box["cfg"])
    monkeypatch.setattr(door_events, "states", lambda: [st(HOF, "Hof"), st(GARTEN, "Garten"), st("binary_sensor.hof_motion", "x"), st("binary_sensor.hof_ding", "x"), st("binary_sensor.garten_motion", "x")])
    monkeypatch.setattr(premium, "has", lambda f: box["plus"])
    monkeypatch.setattr(home_llm, "load", lambda: {"enabled": True})
    monkeypatch.setattr(vision, "ready", lambda: True)
    monkeypatch.setattr(situation_service, "now_local", lambda: NOON.replace(hour=20))
    monkeypatch.setattr(push_service, "send_notification", lambda t, b, **k: box["sent"].append((t, b, k.get("person"))) or 1)

    def ask(parts, question, n):
        box["asked"] += 1
        if question == S._SURE:
            return box.get("sure", "Karton.")
        return box["said"].pop(0) if len(parts) > 1 or "Paket" not in question else box["parcel"].pop(0)
    monkeypatch.setattr(vision, "ask", ask)
    push._sent.clear(), P._busy.clear()
    return box


def visit(at=NOW, camera=HOF, kinds=("person",), shots=2, note=None):
    for k in kinds:
        event = E.add(camera, k, at)[0]
    if shots:
        P.save(event, "clip", [(at + timedelta(seconds=i), b"\xff\xd8%d" % i, b"\xff\xd8", i == 0) for i in range(shots)])
    if note is not None:
        E.describe(event, note)
    return event


@pytest.mark.parametrize("raw,want", [
    ("Eine Person schiebt eine gelbe Tonne.", "Eine Person schiebt eine gelbe Tonne."), ("„Eine Person geht vorbei“\n", "Eine Person geht vorbei."),
    ("Es ist niemand zu sehen und es passiert nichts.", ""), ("Es sind keine Personen zu sehen.", ""), ('{"satz": 1}', ""), ("Ein Auto mit HH-AB 123 parkt.", ""), ("x" * 200, ""), ("", "")])
def test_only_a_short_safe_sentence_is_kept(raw, want):
    assert S.clean(raw) == want


@pytest.mark.parametrize("answers,rung,want", [
    (["hand", "hand"], False, True), (["nein", "Hand."], False, False), (["nein", "hand"], True, True), (["nein", "boden"], False, True), (["nein", "nein"], True, False)])
def test_when_a_parcel_counts(house, answers, rung, want):
    house["said"], house["parcel"] = ["Eine Person steht am Tor."], answers
    if rung:
        E.add(HOF, "ring", NOW - timedelta(seconds=40))
    push.change("Tobias", HOF, "package", True)
    event = visit()
    assert S.look(event) is True
    got = E.one(event)
    assert ("package" in got["kinds"]) is want and got["note"] == "Eine Person steht am Tor."
    assert [s[1] for s in house["sent"]] == (["Jemand ist mit einem Paket da."] if want else [])


def test_the_same_parcel_on_the_ground_is_told_once(house):
    house["said"], house["parcel"] = ["Eine Person geht."] * 2, ["boden", "nein", "boden", "nein"]
    first, later = visit(NOW - timedelta(hours=1)), visit()
    S.look(first), S.look(later)
    assert "package" in E.one(first)["kinds"] and "package" not in E.one(later)["kinds"]


def test_catch_up_waits_for_the_pc_and_skips_mere_motion(house, monkeypatch):
    old = NOW - timedelta(minutes=20)
    person, wind, bare = visit(old), visit(old, GARTEN, ("motion",)), visit(NOW - timedelta(hours=2), shots=0)
    monkeypatch.setattr(vision, "ready", lambda: False)
    S.catch_up()
    assert E.one(person)["note"] is None and house["asked"] == 0
    monkeypatch.setattr(vision, "ready", lambda: True)
    house["said"], house["parcel"] = ["Eine Person winkt."], ["hand", "hand"]
    push.change("Tobias", HOF, "package", True)
    S.catch_up()
    assert E.one(person)["note"] == "Eine Person winkt." and E.one(wind)["note"] == "" and E.one(bare)["note"] is None
    assert house["asked"] == 5 and house["sent"] == []              # Satz, je Bild einmal, je Treffer noch einmal. 20 Minuten später klingelt kein Handy mehr
    S.catch_up()
    assert house["asked"] == 5


def test_model_failure_leaves_the_entry_for_later(house, monkeypatch):
    def broken(*a):
        raise OSError("weg")
    monkeypatch.setattr(vision, "ask", broken)
    event = visit()
    assert S.look(event) is False and E.one(event)["note"] is None
    monkeypatch.setitem(vision._pause, "until", 0.0)


def test_nothing_is_looked_at_without_plus_or_pictures(house):
    event = visit()
    house["plus"] = False
    assert S.look(event) is False
    house["plus"], house["cfg"]["cameras"]["pictures"] = True, False
    assert S.look(event) is False and S.catch_up() == 0 and house["asked"] == 0


def test_recap_of_a_day(house):
    cams = S._cameras(house["cfg"])
    assert S.recap(house["cfg"], cams, FIRST) == "Heute war niemand zu sehen."
    visit(NOON.replace(hour=9), GARTEN, ("motion",), 0)
    assert "ohne erkennbaren Grund gab es einmal" in S.recap(house["cfg"], cams, FIRST)
    E.add(HOF, "ring", NOON.replace(hour=10, minute=1))
    visit(NOON.replace(hour=10, minute=2), HOF, ("person", "package"), 0, "Eine Person steht am Tor.")
    visit(NOON.replace(hour=11), GARTEN, note="Eine Person harkt Laub.")
    visit(NOON.replace(hour=12), GARTEN, shots=0)
    said = S.recap(house["cfg"], cams, FIRST)
    assert said == ("Heute hat es einmal geklingelt, um 10:01 Uhr. Außerdem war dreimal jemand zu sehen: Hof einmal und Garten zweimal. 10:02 Uhr, Hof: Jemand war mit einem Paket da. "
                    "11:00 Uhr, Garten: Eine Person harkt Laub. Ein weiterer Eintrag steht im Kameraprotokoll.")
    assert "Gestern war niemand" in S.recap(house["cfg"], cams, FIRST - timedelta(days=1), "Gestern")
    view = S.for_app(house["cfg"], cams, FIRST)
    assert [(i["time"], i["rung"], bool(i["preview"])) for i in view["items"]] == [("12:00", False, False), ("11:00", False, True), ("10:02", True, False)] and view["rings"] == ["10:01"]


def test_evening_push_only_for_those_who_want_it_and_once(house):
    assert app_view.change("Tobias", {"recap": True})["recap_push"] is True
    assert app_view.view("Martina")["recap_push"] is False
    assert S.tick(NOON) == 0 and S.tick(NOON.replace(hour=20)) == 0 and house["sent"] == []     # nichts los: keine Meldung
    visit(NOON.replace(hour=11) + timedelta(days=1), GARTEN, note="Eine Person harkt Laub.")
    assert S.tick(NOON.replace(hour=20) + timedelta(days=1)) == 1 and S.tick(NOON.replace(hour=20, minute=5) + timedelta(days=1)) == 0
    assert house["sent"][0][2] == "Tobias" and "harkt Laub" in house["sent"][0][1]


def test_parcel_choice_only_where_pictures_are_looked_at(house):
    kinds = lambda: [p["kind"] for p in app_view.view("Tobias", HOF)["cameras"][0]["push"]]  # noqa: E731
    assert "package" in kinds()
    house["cfg"]["cameras"]["pictures"] = False
    assert "package" not in kinds()


def _say(text):
    from importlib import import_module
    from types import SimpleNamespace
    return import_module("app.skills.161_door_and_cameras")._handle(SimpleNamespace(message=text, person_name="Tobias"))[0]


@pytest.mark.parametrize("text", ["Was war heute vor der Tür los?", "Was haben die Kameras heute gesehen?", "Wer war heute alles an der Tür?", "Wer war heute da?", "War heute jemand an der Haustür?",
                                  "Erzähl mir, was heute vor der Tür los war", "Kamera-Rückblick", "Gib mir den Kamerarückblick", "Was war vor der Tür heute los?"])
def test_asking_for_the_recap(house, text):
    visit(NOON.replace(hour=11), GARTEN, note="Eine Person harkt Laub.")
    assert "harkt Laub" in _say(text)
    house["plus"] = False
    assert "Erika Plus" in _say(text)


def test_asking_for_parcels(house):
    assert "kein Paket gesehen" in _say("Ist heute ein Paket gekommen?") and "außerhalb des Bildes" in _say("War heute ein Paket da?")
    visit(NOON.replace(hour=10), HOF, ("person", "package"), 0)
    assert _say("Kam heute ein Paket?") == "Ja, heute war jemand mit einem Paket da: um 10:00 Uhr, Hof."
    assert "kein Paket" in _say("Wurde gestern ein Paket gebracht?")
    house["cfg"]["cameras"]["pictures"] = False
    assert "eigenen PC" in _say("Ist ein Paket gekommen?")


@pytest.mark.parametrize("text", ["Wann kommt mein Paket?", "Wo ist mein Paket von DHL?", "Setz Pakete auf die Liste", "Bring das Paket zur Post", "Was war heute los?", "Wer war gestern Bundeskanzler?",
                                  "Wer war heute Morgen Einkaufen da oder nicht mein Freund?"])
def test_other_questions_go_elsewhere(house, text):
    assert _say(text) is None


@pytest.mark.parametrize("sure,parcel", [("jacke", False), ("Tasche", False), ("nichts", False), ("Karton.", True), ("versandtasche", True)])
def test_jacket_is_no_parcel(house, sure, parcel):
    house["said"], house["parcel"], house["sure"] = ["Eine Person steht da."], ["hand", "hand"], sure
    event = visit()
    assert S.look(event) and ("package" in E.one(event)["kinds"]) is parcel
