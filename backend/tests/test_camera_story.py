"""Was auf den Kamerabildern passiert: Beschreibung, Pakete und Tagesrückblick."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.modules.cameras import app_view, closer, events as E, pictures as P, push, story as S, vision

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

    monkeypatch.setattr(closer, "looks", lambda event, every, shots: box.get("crops") or [[] for _ in shots])

    def ask(parts, question, n):
        box["asked"] += 1
        if question in (S._MIRROR, S._EACH, S._HIGHER):
            got = box.get({S._MIRROR: "mirror", S._EACH: "each", S._HIGHER: "higher"}[question], {S._MIRROR: "nein", S._EACH: "links\nrechts\n2"}.get(question, "unklar"))
            return got.pop(0) if isinstance(got, list) else got
        if question in (S._WHICH, S._EARS, S._TAIL):
            return box.get("beast", {}).get({S._WHICH: "which", S._EARS: "ears", S._TAIL: "tail"}[question], "unklar")
        if question == S._WINDOW:
            return box["window"].pop(0) if box.get("window") else "draußen"
        if question == S._PANE:
            return box.get("pane", "ja")
        if question in (S._WHAT, S._WHERE, vision._ALIVE):
            return box[{S._WHAT: "what", S._WHERE: "where"}.get(question, "alive")]
        if question in (S._SURE, S._FIRM):
            return box.get(*(("sure", "Karton.") if question == S._SURE else ("firm", "unklar")))
        if question == S._PEOPLE:
            return box["people"].pop(0) if box.get("people") else "1"
        if question == S._ANYONE:
            return box.get("anyone", "nein")
        if question == S._MOVED:
            return box["moved"].pop(0) if box.get("moved") else "gleich"
        if question.startswith("Siehst du bei dem"):
            box["side_asked"] = question
            return box.get("side", "unklar")
        if question == S._CARS:
            return box["cars"].pop(0) if box.get("cars") else "gleich"
        return box["parcel"].pop(0) if question == S._PARCEL else box["said"].pop(0)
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
    house["said"], house["parcel"] = ["Eine Person steht am Tor."], list(answers)
    if rung:
        E.add(HOF, "ring", NOW - timedelta(seconds=40))
    push.change("Tobias", HOF, "package", True)
    event = visit()
    assert S.look(event) is True
    got = E.one(event)
    told = "Ein Paket liegt da." if "boden" in answers else "Jemand ist mit einem Paket da."
    assert ("package" in got["kinds"]) is want and got["note"] == (f"{told} " if want else "") + "Eine Person steht am Tor."
    assert [s[1] for s in house["sent"]] == ([told] if want else [])


@pytest.mark.parametrize("firm,want", [("Amazon.", "Jemand ist mit einem Amazon-Paket da."), ("dhl", "Jemand ist mit einem DHL-Paket da."), ("unklar", ""), ("Firma Böse", "")])
def test_firm_on_the_parcel(house, firm, want):
    """Ein Bild mit lesbarer Firma genügt."""
    house["said"], house["parcel"], house["firm"] = ["Eine Person bringt ein Paket."], ["nein", "hand"], firm
    event = visit()
    assert S.look(event) and E.one(event)["note"] == (want or "Eine Person war da.") and ("package" in E.one(event)["kinds"]) is bool(want)


@pytest.mark.parametrize("cars,people,want", [
    (["neu: silber", "weg: silber"], ["0", "1"], "Ein silbernes Auto ist angekommen."), (["weg: Weiß.", "neu: weiß"], ["1", "0"], "Ein weißes Auto ist weggefahren."),
    (["weg: hell", "neu: dunkel"], ["1", "0"], "Ein Auto ist weggefahren."), (["weg: hell", "gleich"], ["1", "0"], ""),
    (["weg: hell", "neu: hell"], ["0", "1"], ""), (["neu: rot", "weg: rot"], ["1", "0"], ""), (["gleich"], ["0", "0"], "")])
def test_car_that_comes_or_goes(house, cars, people, want):
    """Steht jemand vor der Stelle, ist das Auto vielleicht nur verdeckt."""
    house["cars"], house["people"], house["parcel"], house["said"] = cars, people, ["nein", "nein"], ["Die Person geht vorbei."]
    push.change("Tobias", HOF, "vehicle", True)
    event = visit()
    assert S.look(event)
    got = E.one(event)
    assert want in got["note"] and got["note"].endswith("weggefahren.") is ("weggefahren" in want) and ("vehicle" in got["kinds"]) is bool(want) and [s[1] for s in house["sent"]] == ([want] if want else [])


@pytest.mark.parametrize("people,said,want", [
    (["1", "2"], "Die Personen gehen vorbei.", "Zwei Personen gehen vorbei."), (["2", "2"], "Eine Person geht vorbei.", "Zwei Personen waren da."), (["1", "0"], "Die Person schiebt eine gelbe Tonne.", "Eine Person schiebt eine gelbe Tonne."),
    (["2", "2"], "Eine Person geht zum Auto und eine andere steht daneben.", "Eine Person geht zum Auto und eine andere steht daneben."),
    (["viele", "0"], "Auf keinem der Bilder ist eine Person zu sehen.", ""), (["1", "1"], "Eine Person bringt ein Paket ins Haus.", "Eine Person war da.")])
def test_sentence_must_fit_the_count(house, people, said, want):
    house["people"], house["said"], house["parcel"] = people, [said], ["nein", "nein"]
    event = visit()
    assert S.look(event) and E.one(event)["note"] == want


def test_pictures_are_spread_over_the_visit():
    assert S.spread(list(range(10)), 4) == [0, 3, 6, 9] and S.spread([1, 2], 4) == [1, 2]


def test_the_same_parcel_on_the_ground_is_told_once(house):
    house["said"], house["parcel"] = ["Eine Person geht."] * 2, ["nein", "boden", "nein", "boden", "boden"]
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
    house["people"], house["said"], house["parcel"] = ["0", "0"], ["Eine Person winkt."], ["hand", "hand"]
    push.change("Tobias", HOF, "package", True)
    S.catch_up()
    assert E.one(person)["note"].endswith("Eine Person winkt.") and E.one(wind)["note"] == "" and E.one(bare)["note"] is None
    assert house["asked"] == 15 and house["sent"] == []              # je Bild Personen und Paket, je Treffer noch einmal, Fenster, Firma, Auto, Satz. 20 Minuten später klingelt kein Handy mehr
    S.catch_up()
    assert house["asked"] == 15


@pytest.mark.parametrize("moved,side,want", [
    (["näher: silber, gleich: weiß", "weiter: silber, näher: weiß"], "hinten", "Ein silbernes Auto kommt rückwärts angefahren."),
    (["näher: silber", "weiter: silber"], "vorne", "Ein silbernes Auto kommt angefahren."), (["weiter: rot", "näher: rot"], "hinten", "Ein rotes Auto fährt weg."),
    (["weiter: Schwarz.", "näher: Schwarz."], "vorne", "Ein schwarzes Auto fährt rückwärts weg."),
    (["näher: weiß", "gleich"], "hinten", ""), (["näher: weiß", "weiter: silber"], "hinten", ""), (["keins"], "hinten", "")])
def test_car_that_is_driving(house, moved, side, want):
    """Bewegung ohne Person: Das Auto war auf allen Bildern, also weder „neu“ noch „weg“."""
    push.change("Tobias", HOF, "vehicle", True)
    house["people"], house["moved"], house["side"] = ["0", "0"], moved, side
    event = visit(kinds=("motion",))
    assert S.look(event) and E.one(event)["note"] == want
    assert E.one(event)["kinds"] == (["vehicle", "motion"] if want else ["motion"])
    assert [b for _, b, _ in house["sent"]] == ([want] if want else [])
    assert not want or "Vorderseite" in house["side_asked"] and " dem " + want.split()[1].removesuffix("s") + "n Auto" in house["side_asked"]


@pytest.mark.parametrize("seen,sure,found", [("11", "nein", True), ("10", "Ja.", True), ("10", "nein", False), ("00", "ja", False)])
def test_person_the_camera_did_not_recognise(house, seen, sure, found):
    """Mit Kisten auf dem Arm meldet Ring nur Bewegung. Ein einzelner Treffer wird nachgefragt."""
    push.change("Tobias", HOF, "person", True)
    house["people"], house["anyone"], house["said"], house["parcel"] = list(seen), sure, ["Die Person trägt Kisten ins Haus."], ["nein", "nein"]
    event = visit(kinds=("motion",))
    assert S.look(event)
    assert ("person" in E.one(event)["kinds"]) == found and E.one(event)["note"] == ("Eine Person trägt Kisten ins Haus." if found else "")
    assert [b for _, b, _ in house["sent"]] == ["Person erkannt."] * found


@pytest.mark.parametrize("what,alive,where,anyone,kinds,want", [
    ("tier", "Ja.", "", "", ["animal", "motion"], "Ein Tier ist im Bild."), ("tier", "nein", "", "", ["motion"], ""), ("auto", "ja", "", "", ["motion"], ""),
    ("Mensch.", "", "draußen", "ja", ["person", "motion"], "Eine Person steht im Garten."),
    ("mensch", "", "drinnen", "ja", ["motion"], ""), ("mensch", "", "draußen", "nein", ["motion"], ""),                 # Bewohner hinter der Scheibe, Spiegelung
    ("mensch, tier", "ja", "draußen", "ja", ["person", "animal", "motion"], "Eine Person steht im Garten. Ein Tier ist im Bild.")])
def test_small_things_are_seen_enlarged(house, what, alive, where, anyone, kinds, want):
    house.update(people=["0", "0"], crops=[[b"gross"], []], what=what, alive=alive, where=where, anyone=anyone, said=["Die Person steht im Garten."], parcel=["nein", "nein"])
    push.change("Tobias", GARTEN, "animal", True)
    event = visit(camera=GARTEN, kinds=("motion",))
    assert S.look(event) and E.one(event)["kinds"] == kinds and E.one(event)["note"] == want
    assert len(house["sent"]) == ("animal" in kinds)


@pytest.mark.parametrize("kinds,people,window,kept,want", [
    (("person", "motion"), "11", ["Fenster.", "fenster"], ["person", "motion"], S._INSIDE), (("motion",), "11", ["fenster", "fenster"], ["motion"], S._INSIDE),
    (("motion",), "11", ["fenster", "draußen"], ["person", "motion"], "Eine Person geht vorbei."),        # einmal draußen genügt
    (("person", "motion"), "00", ["keiner", "fenster"], ["person", "motion"], ""),                         # nichts erfinden
    (("person", "motion"), "00", ["keiner", "keiner"], ["person", "motion"], "Eine Person geht vorbei.")])
def test_people_behind_the_window_are_no_visit(house, kinds, people, window, kept, want):
    house.update(people=list(people), window=window, said=["Eine Person geht vorbei."], parcel=["nein", "nein"], anyone="ja" if people == "00" else "nein")
    push.change("Tobias", GARTEN, "person", True)
    event = visit(NOW, GARTEN, kinds)
    assert S.look(event) and E.one(event)["note"] == want and E.one(event)["kinds"] == kept
    assert len(house["sent"]) == (kinds == ("motion",) and "person" in kept)
    first = NOW - timedelta(hours=1)
    assert len(S.day(S._cameras(house["cfg"]), first)["items"]) == ("person" in kept and want != S._INSIDE)


def test_window_needs_the_second_question(house):
    """Drei Leute unter dem Fenster und Besuch im Treppenhaus galten als Bewohner."""
    house.update(people=["1", "1"], window=["fenster", "fenster"], pane="nein", said=["Eine Person geht vorbei."], parcel=["nein", "nein"])
    event = visit()
    assert S.look(event) and E.one(event)["note"] == "Eine Person geht vorbei."


def test_nobody_is_invented_on_an_empty_balcony(house):
    house.update(people=["0", "0"], said=["Eine Person steht in der Tür."], parcel=["nein", "nein"])
    event = visit()
    assert S.look(event) and E.one(event)["note"] == "" and house["said"]


def test_second_stage_looks_only_at_the_doubtful_ones(house):
    from app.database.db import get_connection, read_state, write_state
    fine, door, pane, rest = (visit(NOW - timedelta(days=d), note=n) for d, n in ((1, "Eine Person geht."), (2, "Eine Person steht in der Tür."), (3, S._INSIDE), (4, "Eine Person wartet.")))
    with get_connection() as conn:
        write_state(conn, S.AGAIN, {"stand": 4, "left": [rest]})
    S._once_more()
    with get_connection() as conn:
        assert read_state(conn, S.AGAIN) == {"stand": S.AGAIN_NOW, "left": [door, pane, rest]} and fine


@pytest.mark.parametrize("beast,want", [
    ({"which": "Hund.", "tail": "gerollt"}, "Ein Hund ist im Bild."), ({"which": "Hund", "tail": "dünn", "ears": "hängend"}, "Ein Hund ist im Bild."),
    ({"which": "Hund", "ears": "spitz"}, "Ein Tier ist im Bild."), ({"which": "Katze"}, "Eine Katze ist im Bild."), ({"which": "Auto"}, "Ein Tier ist im Bild.")])
def test_dog_only_with_proof(house, beast, want):
    """Auch die Katze heißt beim Modell „Hund“."""
    house.update(people=["0", "0"], crops=[[b"gross"], []], what="tier", alive="ja", beast=beast)
    event = visit(camera=GARTEN, kinds=("motion",))
    assert S.look(event) and E.one(event)["note"] == want and E.one(event)["kinds"] == ["animal", "motion"]


@pytest.mark.parametrize("count,mirror,each,want", [
    ("2", "Ja.", "", 1), ("2", "nein", "Mitte\n1", 1), ("2", "nein", "links\nrechts\n2", 2), ("3", "ja", "", 2), ("3", "nein", "", 3), ("2", "nein", "weiß nicht", 2), ("1", "ja", "", 1)])
def test_mirror_image_is_nobody(house, count, mirror, each, want):
    house.update(people=[count], mirror=mirror, each=each)
    assert S._people(b"x") == want


@pytest.mark.parametrize("higher,said,want", [
    (["2", "1."], "Die Person geht die Treppe hinunter.", "Eine Person geht die Treppe hinauf."), (["1", "2"], "Die Person geht die Treppe hinauf.", "Eine Person geht die Treppe hinunter."),
    (["2", "2"], "Die Person geht die Treppe hinunter.", "Eine Person ist auf der Treppe."), (["2", "1"], "Die Person öffnet die Tür.", "Eine Person öffnet die Tür.")])
def test_up_or_down_the_stairs(house, higher, said, want):
    house.update(people=["1", "1"], higher=higher, said=[said], parcel=["nein", "nein"])
    event = visit()
    assert S.look(event) and E.one(event)["note"] == want


def test_box_that_always_stands_there_is_no_parcel(house):
    visit(NOW - timedelta(hours=5), note="Eine Person geht.")
    house.update(said=["Eine Person geht."] * 2, parcel=["nein", "boden", "boden"])
    event = visit()
    assert S.look(event) and "package" not in E.one(event)["kinds"] and E.one(event)["note"] == "Eine Person geht."


def test_cat_was_a_person_for_the_camera(house):
    house.update(people=["0", "0"], crops=[[b"gross"], []], what="tier", alive="ja", beast={"which": "Katze"}, parcel=["nein", "nein"])
    event = visit()
    assert S.look(event) and E.one(event)["kinds"] == ["animal", "motion"] or E.one(event)["kinds"] == ["animal"]
    assert E.one(event)["note"] == "Eine Katze ist im Bild."


def test_old_text_stays_until_the_new_one_is_there(house, monkeypatch):
    from app.database.db import get_connection, read_state, write_state
    old = visit(NOW - timedelta(days=2), kinds=("person", "package"), note="Ein Paket liegt da. Zwei Personen waren da.")
    with get_connection() as conn:
        write_state(conn, S.AGAIN, 3)
    good = vision.ask
    monkeypatch.setattr(vision, "ask", lambda *a: 1 / 0)
    S.catch_up()
    assert E.one(old)["note"].startswith("Ein Paket")                   # Modell weg
    monkeypatch.setattr(vision, "ask", good)
    house.update(people=["1", "1"], said=["Die Person geht."], parcel=["nein", "nein"])
    S.catch_up()
    assert E.one(old)["note"] == "Eine Person geht." and E.one(old)["kinds"] == ["person"]
    asked = house["asked"]
    S.catch_up()
    with get_connection() as conn:
        assert house["asked"] == asked and read_state(conn, S.AGAIN) == {"stand": S.AGAIN_NOW, "left": []}


def test_enlarged_silhouette_in_the_window_does_not_count(house):
    house.update(people=["0", "0"], crops=[[b"gross"], []], what="mensch", where="draußen", anyone="ja", window=["fenster"])
    event = visit(camera=GARTEN, kinds=("motion",))
    assert S.look(event) and E.one(event)["kinds"] == ["motion"] and E.one(event)["note"] == ""


def test_enlarged_only_where_nobody_was_counted(house):
    house.update(people=["1", "1"], said=["Die Person winkt."], parcel=["nein", "nein"], crops=[[b"gross"]] * 2)       # „what“ fehlt: eine Frage danach fiele auf
    event = visit()
    assert S.look(event) and E.one(event)["note"] == "Eine Person winkt."


def _scene(*spots, light=0):
    """320×180 mit Muster, dazu Flecken (links, oben, Breite, Höhe)."""
    px = bytearray(min(255, 60 + (x * 7 + y * 13) % 90 + light) for y in range(closer.H) for x in range(closer.W))
    for x0, y0, w, h in spots:
        for y in range(y0, y0 + h):
            for x in range(x0, x0 + w):
                px[y * closer.W + x] = 40 + (x * x + 31 * y) % 170
    return closer._tiles(bytes(px))


def test_changed_spot_is_found_and_light_is_not():
    empty = [_scene(), _scene(light=25), _scene((200, 20, 30, 30))]
    assert closer.spots(_scene(light=40), empty) == [] and closer.spots(_scene(), []) == []
    (x0, y0, x1, y1), = closer.spots(_scene((100, 100, 20, 30)), empty)
    assert x0 <= 100 < 120 <= x1 <= 140 and y0 <= 100 < 130 <= y1 <= 150
    for box in ((0, 0, 20, 10), (300, 170, 320, 180), (0, 0, 320, 180), (100, 100, 120, 130)):
        w, h, x, y = closer.frame(box)
        assert .25 <= w <= 1 and .4 <= h <= 1 and 0 <= x <= 1 - w + 1e-9 and 0 <= y <= 1 - h + 1e-9
        assert x * 320 <= box[0] and (x + w) * 320 >= box[2] and y * 180 <= box[1] and (y + h) * 180 >= box[3]


def test_day_is_compared_with_day(temp_db, monkeypatch):
    """Farbbild nur mit Farbbildern, und ohne ffmpeg bleibt es beim ganzen Bild."""
    plain = bytes(60 + (x * 7 + y * 13) % 90 for y in range(closer.H) for x in range(closer.W))
    cuts = []
    monkeypatch.setattr(closer, "_small", lambda d: (plain, d.startswith(b"tag")))
    monkeypatch.setattr(closer, "spots", lambda shot, others: cuts.append(len(others)) or [])
    other = visit(NOW - timedelta(hours=1), GARTEN)
    event = E.one(visit(camera=GARTEN))
    assert closer.looks(event, [b"tag1", b"tag2", b"nacht"], [b"tag1", b"nacht"]) == [[], []] and cuts == [1, 1] and other      # der Nachbar ist ein Nachtbild
    monkeypatch.setattr(closer, "_small", lambda d: 1 / 0)
    assert closer.looks(event, [b"tag1"], [b"tag1"]) == [[]]


def test_model_failure_leaves_the_entry_for_later(house, monkeypatch):
    def broken(*a):
        raise OSError("weg")
    monkeypatch.setattr(vision, "ask", broken)
    event = visit()
    assert S.look(event) is False and E.one(event)["note"] is None
    assert vision.ready()                       # keine Pause: der nächste Eintrag kommt gleich dran


def test_one_broken_picture_does_not_hold_up_the_others(house, monkeypatch):
    good, bad = visit(NOW - timedelta(hours=2)), visit(NOW - timedelta(hours=1), GARTEN)
    P.save(bad, "clip", [(NOW, b"\xff\xd8kaputt", b"\xff\xd8", False)])
    ask = vision.ask

    def broken(parts, *a):
        if b"\xff\xd8kaputt" in parts:
            raise vision.Unreadable("x")
        return ask(parts, *a)
    monkeypatch.setattr(vision, "ask", broken)
    house["said"], house["parcel"] = ["Eine Person winkt."], ["nein"] * 12
    S.catch_up()
    assert E.one(good)["note"] == "Eine Person winkt." and E.one(bad)["note"] is None
    S.catch_up(), S.catch_up()
    assert E.one(bad)["note"] == "" and not S._unreadable


def test_old_motion_is_looked_at_once_more(house):
    """Rückwirkend: Früher blieb bloße Bewegung ungesehen."""
    old, bare = visit(NOW - timedelta(days=5), kinds=("motion",), note=""), visit(NOW - timedelta(days=4), kinds=("motion",), shots=0, note="")
    house["people"], house["said"], house["parcel"] = ["1", "1"], ["Eine Person wartet vor der Tür."], ["nein", "nein"]
    S.catch_up()
    assert "person" in E.one(old)["kinds"] and E.one(old)["note"] == "Eine Person wartet vor der Tür." and house["sent"] == []
    claims = visit(NOW - timedelta(days=3), note="Auf keinem der Bilder ist eine Person zu sehen.")
    from app.database.db import get_connection, read_state, write_state
    with get_connection() as conn:
        write_state(conn, S.AGAIN, 1)                                      # die nächste Stufe räumt auch alte Behauptungen weg
    E.describe(old, "Eine Person wartet."), S._once_more()
    with get_connection() as conn:
        assert claims in read_state(conn, S.AGAIN)["left"]
    E.describe(claims, ""), E.describe(old, ""), S.catch_up()
    assert E.one(old)["note"] == "" == E.one(bare)["note"]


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
    from app.services import chat_feed_service
    assert [i["text"] for i in chat_feed_service.history("Tobias")["items"]] == [house["sent"][0][1]]       # später nachlesbar
    assert chat_feed_service.history("Martina")["items"] == []


def test_app_shows_yesterday_too(house):
    visit(NOW - timedelta(days=1), GARTEN, note="Eine Person harkt Laub.")
    got = app_view.view("Tobias")
    assert [i["text"] for i in got["recap_yesterday"]["items"]] == ["Eine Person harkt Laub."] and got["recap"]["items"] == []
    assert app_view.view("Tobias", HOF)["recap_yesterday"] is None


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
    assert "Admin-Bereich unter Kameras" in _say("Ist ein Paket gekommen?")


@pytest.mark.parametrize("text", ["Wann kommt mein Paket?", "Wo ist mein Paket von DHL?", "Setz Pakete auf die Liste", "Bring das Paket zur Post", "Was war heute los?", "Wer war gestern Bundeskanzler?",
                                  "Wer war heute Morgen Einkaufen da oder nicht mein Freund?"])
def test_other_questions_go_elsewhere(house, text):
    assert _say(text) is None


@pytest.mark.parametrize("sure,parcel", [("jacke", False), ("Tasche", False), ("nichts", False), ("Karton.", True), ("versandtasche", True)])
def test_jacket_is_no_parcel(house, sure, parcel):
    house["said"], house["parcel"], house["sure"] = ["Eine Person steht da."], ["hand", "hand"], sure
    event = visit()
    assert S.look(event) and ("package" in E.one(event)["kinds"]) is parcel


# ── Modell des Betreibers ───────────────────────────────────────────────────

@pytest.fixture()
def rented(house, monkeypatch):
    """Kein eigener PC, geteiltes Modell an, nur die Kamera im Hof ist erlaubt."""
    from app.brain import home_llm, shared_llm
    monkeypatch.setattr(home_llm, "load", lambda: {"enabled": False})
    monkeypatch.setattr(shared_llm, "load", lambda: {"use": house.get("use", "zuerst"), "by": ""})
    house["cfg"]["cameras"]["camera_configs"] = {HOF: {"share_pictures": True}, GARTEN: {"share_pictures": False}}
    return house


def test_shared_model_sees_only_allowed_cameras(rented):
    rented["said"], rented["parcel"] = ["Eine Person winkt.", "darf nie kommen"], ["nein", "nein"]
    yard, garden = visit(), visit(camera=GARTEN)
    assert S.look(yard) and E.one(yard)["note"] == "Eine Person winkt."
    asked = rented["asked"]
    assert S.look(garden) is False and rented["asked"] == asked and E.one(garden)["note"] is None
    assert vision.wanted(rented["cfg"], HOF) and not vision.wanted(rented["cfg"], GARTEN) and vision.wanted(rented["cfg"])
    cams = {c["entity_id"]: [p["kind"] for p in c["push"]] for c in app_view.view("Tobias")["cameras"]}
    assert "package" in cams[HOF] and "package" not in cams[GARTEN]


def test_catch_up_skips_forbidden_cameras(rented):
    rented["said"], rented["parcel"] = ["Eine Person winkt."], ["nein", "nein"]
    old = NOW - timedelta(minutes=20)
    garden, yard = visit(old, GARTEN), visit(old)
    assert S.catch_up() == 1 and E.one(yard)["note"] and E.one(garden)["note"] is None


@pytest.mark.parametrize("change", ["use", "vision", "deselected", "none"])
def test_nothing_leaves_the_house_unasked(rented, change):
    cams = rented["cfg"]["cameras"]
    if change == "use":
        rented["use"] = "aus"
    elif change == "vision":
        cams["vision"] = False
    elif change == "deselected":
        cams["selected_entities"] = [GARTEN]
    else:
        cams["camera_configs"] = {}
    assert not vision.wanted(rented["cfg"]) and S.look(visit()) is False and S.catch_up() == 0 and rented["asked"] == 0


def test_own_pc_keeps_the_pictures_at_home(monkeypatch):
    from app.brain import home_llm, shared_llm
    monkeypatch.setattr(home_llm, "load", lambda: {"enabled": True, "url": "http://127.0.0.1:9", "model": "x"})
    monkeypatch.setattr(shared_llm, "ask_pictures", lambda *a: pytest.fail("Bild ging hinaus"))
    with pytest.raises(OSError):
        vision.ask([b"x"], "Was ist da?", 5)


def test_operator_pc_off_is_no_error_and_no_pause(rented, monkeypatch):
    from app.audit.service import AuditService
    from app.brain import shared_llm
    monkeypatch.setattr(AuditService, "log_warn", lambda *a, **k: pytest.fail("kein Fehler dieser Erika"))
    for status in (503, 429):
        vision.failed(shared_llm.PictureRefused(status))
        assert vision.ready()


def test_share_is_off_until_ticked():
    from app.modules.cameras import sanitize_camera_configs
    got = sanitize_camera_configs({HOF: {}, GARTEN: {"share_pictures": "ja"}, "camera.x": {"share_pictures": True}})
    assert [c["share_pictures"] for c in got.values()] == [False, False, True]


def test_privacy_answer_names_the_pictures(rented):
    from importlib import import_module
    said = import_module("app.skills.013_privacy").pictures
    assert "Bilder von einer Kamera" in said()
    rented["use"] = "aus"
    assert said() == ""
