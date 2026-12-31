"""Fahrzeugschein-Foto: zuordnen, prüfen, speichern. Gelesen wird nur mit dem eigenen Modell."""
from __future__ import annotations

from datetime import date

import pytest

from app.modules.plus import photo_note as N
from app.modules.vehicles import carfile as C
from app.modules.vehicles import registration as R
from app.services import app_info, app_settings
from tests.test_car_file import _client, garage  # noqa: F401

DAY = date(2027, 2, 10)
LEFT = """B 14.03.2012 2.1 0035 2.2 AVH000214
J M1 4 AB E W0LPD6EC9C1048213 3 7
D.1 OPEL
D.2 P-J / A00 / BA1BA
D.3 ASTRA
2 OPEL (D)"""
RIGHT = """Zulassungsbescheinigung Teil I
A MU AB 123
C.1.1 MUSTERMANN
C.1.2 ERIKA
C.1.3 HAUPTSTRASSE 12
12345 MUSTERDORF
I 03.02.2023 Nächste HU 03/27"""
ASTRA = {"vin": "W0LPD6EC9C1048213", "hsn": "0035", "tsn": "AVH", "first_reg": "2012-03-14", "plate": "MU AB 123", "make": "Opel", "model": "Astra J", "tuv": "2027-03"}


def test_fields_are_sorted_out_and_the_holder_is_left_out():
    got = R.sort_out([LEFT, RIGHT, "W0LPD6EC9C1048213"], DAY)
    assert got["fields"] == ASTRA and got["vin_sure"]
    assert "MUSTERMANN" not in str(got).upper() and "HAUPTSTR" not in str(got).upper()


def test_first_registration_is_not_the_type_approval():
    """Feld 6 (Datum zu K) ist meist älter als die Erstzulassung."""
    mid = "R SCHWARZ\nK E1*2001/116*0137*07\n6 09.07.2011\n17 K"
    assert R.sort_out([LEFT, mid, RIGHT], DAY)["fields"]["first_reg"] == "2012-03-14"
    no_label = LEFT.replace("B 14.03.2012", "14.03.2012")
    assert R.sort_out([no_label, mid, RIGHT], DAY)["fields"]["first_reg"] == "2012-03-14"
    assert R.sort_out([no_label, mid.replace("\n6 ", " "), RIGHT], DAY)["fields"]["first_reg"] == "2012-03-14"
    assert "first_reg" not in R.sort_out([mid, RIGHT], DAY)["fields"]


def test_plate_cut_off_at_the_edge():
    for texts in (["A MU AB 1", RIGHT], ["A MU AB 1", "A MU AB 1", RIGHT]):
        assert R.sort_out([LEFT, *texts], DAY)["fields"]["plate"] == "MU AB 123"


@pytest.mark.parametrize("seen,meant", [("AA0", "AAO"), ("AAO", "AAO"), ("A1A", "AIA"), ("41O", "410"), ("4I9", "419"), ("OOO", "000"), ("avh000214", "AVH")])
def test_letter_o_and_zero_in_the_type_key(seen, meant):
    from app.modules.vehicles import car_types
    assert car_types.tsn_key(seen) == meant and C.check({"tsn": seen})["tsn"] == meant


def test_letter_o_and_zero_elsewhere():
    got = R.sort_out(["B 27.08.2022 2.1 82I2 2.2 X", "2.1 O6O3 2.2 AA0000019", "A B Z0 8O"], DAY)["fields"]
    assert (got["hsn"], got["tsn"], got["plate"]) == ("0603", "AAO", "B ZO 80")
    assert C._vin("UU1DBGOO567O31842", False) == "UU1DBG00567031842"


def test_new_car_by_name_only(garage, monkeypatch):  # noqa: F811
    monkeypatch.setattr(app_settings, "allowed", lambda person, cfg=None: True)
    app_info.action("car_papers", "Kim", {"label": "Kombi"})
    assert "Kombi" in [v["label"] for v in C.items(garage.cfg())]
    with pytest.raises(app_info.AppInfoError, match="nichts drin"):
        app_info.action("car_papers", "Kim", {"vehicle_id": "golf"})


def test_frame_follows_the_turned_picture():
    box = (100.0, 200.0, 1000.0, 600.0)                                    # im Bild 2000 × 1400
    assert R.turned(box, 2000, 1400, 0) == box
    assert R.turned(box, 2000, 1400, 90) == (600.0, 100.0, 600.0, 1000.0)
    assert R.turned(box, 2000, 1400, 180) == (900.0, 600.0, 1000.0, 600.0)
    assert R.turned(R.turned(box, 2000, 1400, 90), 1400, 2000, 270) == box


def test_mixed_up_labels_and_gaps():
    """So liest das Modell, wenn die Feldnamen winzig sind: falsche Buchstaben davor, Lücken in der TSN."""
    left = "8 08.10.2015 21 0035 22 BDL 00032 4\nM1 A1 AB W0LPD6EC9F1048213 7\nD.1 OPEL\nD.2 P-J / A00\nD.3 ASTRA\nZ OPEL (D)"
    mid = "Z 1814 1510 1373 -\nE e4*2001/116*0137*07\nD.1 09.07.2012 T K"
    right = "Zulassungsbescheinigung Teil I\nHL KM 4711\nD.1 MUSTERMANN\nD.2 ERIKA\nD.3 12345 MUSTERDORF\n03.02.2023 11/26"
    got = R.sort_out([left, mid + "\nHL K 47", right], DAY)["fields"]
    assert got == {"vin": "W0LPD6EC9F1048213", "hsn": "0035", "tsn": "BDL", "first_reg": "2015-10-08", "plate": "HL KM 4711", "make": "Opel", "model": "Astra J"}
    bare = "15.06.2004        8566       419 0002 1\nM1 AB WF0DXXGAJD4K51236 7\nFORD\nDA3 / FYDB\nFOCUS\nFORD (D)"
    got = R.sort_out([bare, right], DAY)["fields"]
    assert (got["hsn"], got["tsn"], got["make"], got["model"], got["first_reg"]) == ("8566", "419", "Ford", "Focus", "2004-06-15")
    assert "MUSTER" not in str(R.sort_out([mid, right], DAY)).upper()


def test_body_digit_of_an_opel():
    assert R._vins("E W0LPDGEC9C1048213 3 7") == ["W0LPD6EC9C1048213"]


def test_make_comes_from_the_vin_when_misread():
    assert R.sort_out([LEFT.replace("OPEL", "OPEN")], DAY)["fields"]["make"] == "Opel"


def test_unsure_type_key_is_said():
    assert not R.sort_out([LEFT, "14.03.2012 0035 AVN00021 4"], DAY)["key_sure"] and R.sort_out([LEFT], DAY)["key_sure"]


def test_two_readings_of_the_vin_are_never_called_sure():
    got = R.sort_out([LEFT, "W0LPD6EC9C1048213", "W0LPD6EC9C1O482I8"], DAY)
    assert got["fields"]["vin"] == ASTRA["vin"] and got["settled"] and not got["vin_sure"]
    assert not R.sort_out([LEFT], DAY)["vin_sure"]


@pytest.mark.parametrize("word", ["WWZZZAUZJW118390", "WVWZZAUZJW118390", "WUWZZZAUZJW118390", "WVWZZZAUZJW118390"])
def test_swallowed_letters_of_a_vw_number(word):
    assert R._vins(f"E {word} 3 7") == ["WVWZZZAUZJW118390"]


def test_nothing_is_made_up():
    assert R.sort_out(["Liebe Eltern, am 14.01.2028 ist Elternabend", ""], DAY)["fields"] == {}
    assert R._tuv("NÄCHSTE HU 11/35", DAY) is None
    assert R._plate("205/60 R 16 92V") is None


def test_frame_and_tiles_stay_inside_the_picture():
    assert R.frame('{"schein": false}', 2000, 1400)[0] is False
    assert R.frame("keine Ahnung", 2000, 1400) == (True, (0.0, 0.0, 2000.0, 1400.0))
    for answer in ('{"schein":true,"box_2d":[94, 83, 765, 903]}', '{"schein":true,"box_2d":[0, 0, 1000, 1000]}', '{"schein":true,"box_2d":[0, 200, 1000, 600]}'):
        for x, y, w, h in R.tiles(R.frame(answer, 2000, 1400)[1]):
            assert x >= 0 and y >= 0 and x + w <= 2000.5 and y + h <= 1400.5 and w > 100 and h > 100


@pytest.fixture
def model(garage, monkeypatch):  # noqa: F811
    """Eigenes Modell mit festen Antworten."""
    from app.brain import home_llm
    monkeypatch.setattr(home_llm, "load", lambda: {"enabled": True})
    monkeypatch.setattr(home_llm, "status", lambda: (True, ""))
    monkeypatch.setattr(N, "decode", lambda data: (b"bild", "image/jpeg"))
    monkeypatch.setattr(R, "_size", lambda image: (2000, 1400))
    monkeypatch.setattr(R, "_cut", lambda image, *box: b"stueck")
    monkeypatch.setattr(R, "_picture", lambda image, how: how.encode())
    garage.up = ""                                                          # diese Drehung stellt das Foto richtig
    garage.asked = []
    garage.answers = {"copy": [LEFT, RIGHT], "spell": ["W 0 L P D 6 E C 9 C 1 0 4 8 2 1 3"], "box": '{"schein":true,"box_2d":[90,80,760,900]}'}

    def ask(image, prompt, max_tokens, parts=None):
        if prompt == R._HEAD:
            how = parts[0].decode()
            return "richtig" if (garage.up in how if garage.up else "transpose" not in how and "flip" not in how) else "kopf"
        if prompt == R._KEYS:
            return "14.03.2012 0035 AVH00021 4"
        kind = "box" if prompt == R._BOX else "spell" if prompt == R._SPELL else "copy"
        garage.asked.append(kind)
        if kind == "box":
            return garage.answers["box"]
        rest = garage.answers[kind]
        return rest.pop(0) if len(rest) > 1 else rest[0]
    monkeypatch.setattr(N, "ask_model", ask)
    return garage


def test_read_suggests_and_saves_nothing(model):
    got = R.read("x", "Kim")
    assert got["fields"]["first_reg"] == "14.03.2012" and got["fields"]["tuv"] == "03/2027" and got["fields"]["model"] == "Astra J"
    assert got["vehicle_id"] == "" and got["hint"] == "" and [c["id"] for c in got["cars"]] == ["golf", "zoe"]
    assert model.asked == ["box", "copy", "copy", "copy", "spell"]
    assert C.files() == {}
    C.save("golf", {"plate": "MU AB 123"})
    model.answers["copy"] = [LEFT, RIGHT]
    assert R.read("x", "Kim")["vehicle_id"] == "golf"


@pytest.mark.parametrize("how", ["hflip,vflip", "transpose=1", "transpose=2"])
def test_photo_that_lies_on_its_side_is_turned_first(model, monkeypatch, how):
    model.up, seen = how, []
    monkeypatch.setattr(R, "_cut", lambda image, *box: seen.append(image) or b"stueck")
    assert R.read("x", "Kim")["fields"]["vin"] == ASTRA["vin"]
    assert set(seen) == {how.encode()}


def test_unclear_photo_and_missing_model(model, monkeypatch):
    from app.brain import home_llm
    model.answers["copy"] = ["Das Bild enthält keinen lesbaren Text."]
    with pytest.raises(N.PhotoError, match="konnte ich nicht lesen"):
        R.read("x", "Kim")
    model.answers["box"] = '{"schein":false}'
    with pytest.raises(N.PhotoError, match="keinen Fahrzeugschein"):
        R.read("x", "Kim")
    monkeypatch.setattr(home_llm, "status", lambda: (False, "aus"))
    with pytest.raises(N.PhotoError, match="antwortet gerade nicht"):
        R.read("x", "Kim")
    monkeypatch.setattr(home_llm, "load", lambda: {})
    with pytest.raises(N.PhotoError, match="eigenen PC"):
        R.read("x", "Kim")


def test_free_edition_reads_no_papers(model, free_tier):
    with pytest.raises(N.PhotoError):
        R.read("x", "Kim")
    assert model.asked == []


def test_app_saves_for_a_known_and_for_a_new_car(garage, monkeypatch):  # noqa: F811
    act = lambda args, who="Kim": app_info.action("car_papers", who, args)  # noqa: E731
    act({"vehicle_id": "golf", "hsn": "0035", "tsn": "AVH", "first_reg": "14.03.2012", "tuv": "03/2027"})
    assert C.files()["golf"]["first_reg"] == "2012-03-14" and C.files()["golf"]["tuv"] == "2027-03"
    act({"vehicle_id": "golf", "tuv": "03/2025", "plate": "MU AB 123"})                     # der Schein kennt noch den alten Termin
    assert C.files()["golf"]["tuv"] == "2027-03" and C.files()["golf"]["plate"] == "MU AB 123"
    new = {"label": "Astra", "vin": ASTRA["vin"], "first_reg": "14.03.2012"}
    with pytest.raises(app_info.AppInfoError, match="freigegeben"):
        act(new)
    monkeypatch.setattr(app_settings, "allowed", lambda person, cfg=None: person == "Kim")
    with pytest.raises(app_info.AppInfoError):
        act({**new, "hsn": "35"})
    assert len(C.items(garage.cfg())) == 2                                                    # kein leeres Auto nach einem Tippfehler
    act(new)
    car = next(v for v in C.items(garage.cfg()) if v["label"] == "Astra")
    assert C.files()[car["id"]]["model"] == "Astra J"
    with pytest.raises(app_info.AppInfoError, match="gibt es schon"):
        act(new)
    with pytest.raises(app_info.AppInfoError):
        act(new, None)
    assert [v["id"] for v in C.items(garage.cfg())][:2] == ["golf", "zoe"]


def test_routes_for_app_and_admin(model):
    r = _client().post("/vehicles/papers", json={"image": "x"})
    assert r.status_code == 200 and r.json()["fields"]["tsn"] == "AVH"
    model.answers["box"] = '{"schein":false}'
    r = _client().post("/vehicles/papers", json={"image": "x"})
    assert r.status_code == 422 and "Fahrzeugschein" in r.json()["detail"]


def test_from_outside_over_the_relay(model, monkeypatch):
    from app.modules.sync import erika_relay
    from app.services import person_resolve, sync_service
    monkeypatch.setattr(sync_service, "_sync_request_bytes", lambda *a, **k: (b"x", "image/jpeg"))
    monkeypatch.setattr(person_resolve, "person_for_sync_user", lambda uid: "Kim")
    monkeypatch.setattr(app_settings, "allowed", lambda person, cfg=None: person == "Kim")
    erika_relay._read_photo("schein1", True, user_id="7", car=True)
    got = erika_relay._executed.pop("schein1")[1]
    assert got["ok"] and got["fields"]["vin"] == ASTRA["vin"] and got["can_add"] is True
