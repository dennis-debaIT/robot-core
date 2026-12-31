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


def test_two_readings_of_the_vin_are_never_called_sure():
    got = R.sort_out([LEFT, "W0LPD6EC9C1048213", "W0LPDGEC9C1048213"], DAY)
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
    garage.asked = []
    garage.answers = {"copy": [LEFT, RIGHT], "spell": ["W 0 L P D 6 E C 9 C 1 0 4 8 2 1 3"], "box": '{"schein":true,"box_2d":[90,80,760,900]}'}

    def ask(image, prompt, max_tokens, parts=None):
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
    assert model.asked == ["box", "copy", "copy", "spell"]
    assert C.files() == {}
    C.save("golf", {"plate": "MU AB 123"})
    assert R.read("x", "Kim")["vehicle_id"] == "golf"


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
