"""Auto-Akte: TÜV, Inspektion, Reifen, Versicherung und alte Autos ohne Verbindung."""
from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.modules.vehicles import carfile as C
from app.skills.base import SkillContext

GOLF = {"id": "golf", "label": "Golf", "enabled": True}
ZOE = {"id": "zoe", "label": "Zoe", "enabled": True, "ev_profile_enabled": True, "battery_entity": "sensor.zoe_akku", "odometer_entity": "sensor.zoe_km"}
DAY = date(2027, 2, 10)


@pytest.fixture
def garage(temp_db, monkeypatch):
    from app.database.db import get_connection
    from app.search.providers import weather
    from app.services.homeassistant_service import HomeAssistantService
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.notification_service import NotificationService
    IntegrationConfigService().update_config({"vehicles": {"enabled": True, "items": [GOLF, ZOE]}})
    with get_connection() as conn:
        conn.execute("DELETE FROM persons")
        for i, n in ((1, "Kim"), (2, "Alex")):
            conn.execute("INSERT INTO persons(id, name, created_at, updated_at) VALUES (?,?,'2027-01-01','2027-01-01')", (i, n))
    g = SimpleNamespace(day=DAY, told=[], days=[(8, 14)] * 7)
    monkeypatch.setattr(C, "_today", lambda: g.day)
    monkeypatch.setattr(C, "_forecast", lambda: g.days)
    monkeypatch.setattr(C, "_changed", lambda: None)
    monkeypatch.setattr(HomeAssistantService, "get_state", lambda self, e: {"entity_id": e, "state": "64", "attributes": {}} if e == "sensor.zoe_akku" else None)
    monkeypatch.setattr(weather, "get_weather_display_data", lambda *a, **k: {})
    monkeypatch.setattr(NotificationService, "create_manual_notification", lambda self, text, **k: g.told.append((text, k)))
    g.cfg = lambda: IntegrationConfigService().get_config()

    def tick(hour=10):
        C._checked["hour"] = ""
        return C.tick(g.cfg(), datetime(g.day.year, g.day.month, g.day.day, hour))
    g.tick = tick
    from app.integrations.robot_core import RobotCore
    core = RobotCore()
    g.say = lambda text, who="Kim": core._dispatch_skills(SkillContext(message=text, captured=text, person_name=who, core=core))[0]
    C._checked["hour"] = ""
    return g


def _client():
    from app.main import app
    return TestClient(app)


def _texts(g):
    return [h["text"] for h in C.all_due(g.cfg(), g.day, g.days)]


# ── Fälligkeit ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("day,text,late", [
    (date(2027, 1, 31), None, False), (date(2027, 2, 1), "Der TÜV läuft Ende März ab.", False), (date(2027, 3, 31), "Der TÜV läuft diesen Monat ab.", False),
    (date(2027, 4, 1), "Der TÜV ist seit Ende März abgelaufen.", True), (date(2028, 1, 2), "Der TÜV ist seit Ende März 2027 abgelaufen.", True)])
def test_tuv_from_the_month_before(day, text, late):
    hints = C.due(GOLF, {"tuv": "2027-03"}, day)
    assert [(h["text"], h["late"]) for h in hints] == ([(text, late)] if text else [])


def test_january_is_announced_in_december():
    assert C.due(GOLF, {"tuv": "2028-01"}, date(2027, 12, 1))[0]["text"] == "Der TÜV läuft Ende Januar 2028 ab."


@pytest.mark.parametrize("tyres,day,days,asked", [
    ("summer", date(2027, 9, 30), [(0, 2)] * 7, None), ("summer", date(2027, 10, 5), [(9, 16)] * 7, None), ("summer", date(2027, 10, 5), [(2, 8)] * 7, "Winterreifen"),
    ("summer", date(2027, 11, 1), None, "Winterreifen"), ("summer", date(2028, 1, 20), None, "Winterreifen"), ("summer", date(2028, 3, 16), [(0, 2)] * 7, None),
    ("winter", date(2027, 3, 31), [(9, 16)] * 7, None), ("winter", date(2027, 4, 5), [(6, 16)] * 7, "Sommerreifen"), ("winter", date(2027, 4, 5), [(-1, 9)] * 7, None),
    ("winter", date(2027, 4, 5), None, None), ("winter", date(2027, 4, 20), None, "Sommerreifen"), ("winter", date(2027, 12, 1), None, None), ("all", date(2027, 12, 1), None, None)])
def test_tyres_ask_by_weather_and_at_the_latest_by_date(tyres, day, days, asked):
    hints = C.due(GOLF, {"tyres": tyres}, day, days)
    assert [h["text"] for h in hints] == ([f"Sind die {asked} schon drauf?"] if asked else [])
    assert not hints or [a["label"] for a in hints[0]["actions"]] == ["Ja", "Noch nicht"]


def test_service_by_month_or_kilometres(garage):
    f = {"service_last": "2026-06", "service_months": 24, "service_last_km": 100000, "service_km": 15000}
    assert C.due(GOLF, {**f, "km": 113999}, DAY) == []
    assert C.due(GOLF, {**f, "km": 114200}, DAY)[0]["text"] == "In 800 Kilometern ist die Inspektion fällig."
    assert C.due(GOLF, {**f, "km": 116200}, DAY)[0]["text"] == "Die Inspektion ist seit 1.200 Kilometern fällig."
    assert C.due(GOLF, f, date(2028, 5, 3))[0]["text"] == "Im Juni ist die Inspektion fällig."


def test_insurance_four_weeks_before_and_once_a_year(garage):
    C.save("golf", {"insurance": "30.11."})
    garage.day = date(2027, 10, 30)
    assert _texts(garage) == []
    garage.day = date(2027, 11, 5)
    assert _texts(garage) == ["Bis zum 30. November könnt ihr die Autoversicherung kündigen oder wechseln."]
    C.answer("golf", "insurance", "done")
    assert _texts(garage) == []
    garage.day = date(2028, 11, 5)
    assert len(_texts(garage)) == 1


# ── Melden und antworten ────────────────────────────────────────────────────

def test_told_once_to_everybody_with_buttons(garage):
    C.save("golf", {"tuv": "2027-03", "owner": 1, "carer": 2})
    assert garage.tick(8) == [] and garage.tick() == ["Golf: Der TÜV läuft Ende März ab."] and garage.tick() == []
    text, extra = garage.told[0]
    assert extra["person"] is None and extra["entity_id"] == "vehicle_file" and [a["label"] for a in extra["actions"]] == ["Erledigt", "Später"]
    C.answer("golf", "tuv", "later")
    assert _texts(garage) == [] and garage.tick() == []
    garage.day = date(2027, 2, 17)
    assert garage.tick() == ["Golf: Der TÜV läuft Ende März ab."]
    garage.day = date(2027, 3, 2)
    assert garage.tick() == ["Golf: Der TÜV läuft diesen Monat ab."]
    assert "Februar" not in C.answer("golf", "tuv", "done") and C.files()["golf"]["tuv"] == "2029-03" and _texts(garage) == []


def test_only_the_carer_if_wanted(garage):
    C.save("golf", {"tuv": "2027-03", "carer": 2, "tell": "carer"})
    garage.tick()
    assert garage.told[0][1]["person"] == "Alex"


def test_buttons_in_the_app_are_understood(garage):
    """Jeder Knopf an einer Meldung schickt einen Satz an Erika. Der muss bei der Auto-Akte landen."""
    C.save("golf", {"tuv": "2027-03", "tyres": "summer", "service_last": "2026-02", "service_months": 12, "insurance": "20.2."})
    C.save("zoe", {"tuv": "2027-03", "tyres": "summer"})
    garage.tick()
    assert len(garage.told) == 6
    for _text, extra in garage.told:
        for a in reversed(extra["actions"]):
            assert garage.say(a["say"]).startswith(("Gut, ", "Notiert")), a
    f = C.files()
    assert f["golf"]["tuv"] == f["zoe"]["tuv"] == "2029-02" and f["golf"]["tyres"] == f["zoe"]["tyres"] == "winter"
    assert f["golf"]["service_last"] == "2027-02" and _texts(garage) == []


def test_a_question_once_asked_stays_when_it_gets_warmer(garage):
    C.save("golf", {"tyres": "summer"})
    garage.day, garage.days = date(2027, 10, 5), [(1, 6)] * 7
    assert garage.tick() == ["Golf: Sind die Winterreifen schon drauf?"]
    garage.days = [(10, 17)] * 7
    assert _texts(garage) == ["Sind die Winterreifen schon drauf?"] and garage.tick() == []


# ── Sprache ─────────────────────────────────────────────────────────────────

def test_voice(garage):
    say = garage.say
    assert say("Der Golf hat TÜV bis März 2027") == "Notiert, der Golf hat TÜV bis März 2027."
    assert say("Wann muss der Golf zum TÜV?") == "Der Golf muss bis Ende März zum TÜV."
    assert say("Die Zoe hat TÜV bis 5/2028") == "Notiert, die Zoe hat TÜV bis Mai 2028."
    assert say("Wann ist der nächste TÜV?") == "Der Golf muss bis Ende März zum TÜV. Die Zoe muss bis Ende Mai 2028 zum TÜV."
    assert "nächste TÜV ist im Februar 2029" in say("Der TÜV ist erledigt")           # nur einer steht an
    assert say("Beim Golf sind jetzt Winterreifen drauf") == "Notiert, auf dem Golf sind jetzt Winterreifen."
    assert say("Welche Reifen sind auf dem Golf drauf?") == "Auf dem Golf sind Winterreifen."
    assert say("Der Golf hat 142.000 Kilometer") == "Notiert, der Golf hat 142.000 Kilometer."
    assert say("Wie ist der Kilometerstand vom Golf?") == "Der Golf hat 142.000 Kilometer, Stand 10. Februar."
    assert "wären weniger" in say("Der Golf hat jetzt 14.300 Kilometer drauf")
    C.save("golf", {"owner": 1, "carer": 2, "plate": "mu ab 12"})
    assert say("Wem gehört der Golf?") == "Der Golf gehört Kim, und Alex kümmert sich darum."
    assert say("Wer kümmert sich um den Golf?", None) == say("Wem gehört der Golf?")
    assert say("Wie ist das Kennzeichen von meinem Auto?") == "Das Kennzeichen vom Golf ist MU AB 12."
    assert say("Steht beim Golf etwas an, was ist fällig?").startswith("Beim Golf steht gerade nichts an.")


def test_old_car_never_gets_the_values_of_the_other_one(garage):
    for q in ("Wie voll ist der Golf?", "Wo steht der Golf?", "Wie viel Reichweite hat der Golf noch?"):
        assert garage.say(q) == "Der Golf schickt mir keine Daten. Tankstand und Standort kenne ich deshalb nicht.", q
    assert "64" in garage.say("Wie voll ist die Zoe?") and "64" in garage.say("Wie voll ist das Auto?")


@pytest.mark.parametrize("text", ["Erinnere mich am Montag an den TÜV", "Wir brauchen neue Reifen", "Trag einen Termin für den TÜV ein", "Die Inspektion der Heizung ist erledigt",
                                  "Was kosten Winterreifen?", "Ich muss den Golf noch waschen", "Ich spiele morgen Golf", "Der Golf hat noch 300 Kilometer Reichweite",
                                  "Die Inspektion ist erledigt", "Wir sind heute 500 Kilometer gefahren", "Morgen kommen die Winterreifen drauf"])
def test_other_sentences_stay_with_the_others(garage, text):
    from importlib import import_module
    assert import_module("app.skills.014_car_file").answer(text, "Kim") is None


# ── Ansicht, Rechte, Plus ───────────────────────────────────────────────────

def test_views_for_display_app_and_admin(garage):
    c = _client()
    C.save("golf", {"tuv": "2027-03", "km": 142000, "owner": 1})
    d = c.get("/vehicles").json()
    assert [v["id"] for v in d["vehicles"]] == ["zoe", "golf"]                      # das verbundene zuerst, das nimmt das Widget
    golf = d["vehicles"][1]
    assert golf["plain"] and golf["odometer"]["state"] == "142000" and {"label": "TÜV", "value": "bis März 2027", "late": False} in golf["file"]
    assert c.get("/vehicles/due").json()["due"][0]["text"] == "Der TÜV läuft Ende März ab."
    from app.modules.sync.erika_relay import _vehicles_snapshot
    snap = _vehicles_snapshot(garage.cfg())
    assert [v["id"] for v in snap["vehicles"]] == ["zoe", "golf"] and snap["due"]
    assert c.post("/vehicles/due/answer", json={"vehicle_id": "golf", "kind": "tuv", "answer": "done"}).status_code == 200
    assert c.get("/vehicles/due").json()["due"] == []
    assert c.post("/vehicles/due/answer", json={"vehicle_id": "weg", "kind": "tuv", "answer": "done"}).status_code == 422
    from app.services import app_info
    out = app_info.action("car_km", "Kim", {"vehicle_id": "golf", "km": "143.500"})
    assert [v["id"] for v in out["vehicles"]] == ["zoe", "golf"] and out["vehicles"][1]["odometer"]["state"] == "143500"
    with pytest.raises(app_info.AppInfoError):
        app_info.action("car_km", None, {"vehicle_id": "golf", "km": 1})


def test_bad_values_are_refused(garage):
    for bad in ({"tuv": "13/2027"}, {"km": "viel"}, {"owner": 99}, {"insurance": "31.2."}, {"tyres": "nass"}, {"quatsch": 1}, {"service_km": 5}):
        with pytest.raises(C.CarFileError):
            C.save("golf", bad)
    C.save("golf", {"tuv": "03/2027"})
    C.save("golf", {"tuv": ""})
    assert "tuv" not in C.files()["golf"]


def test_free_edition_shows_the_car_but_no_file(garage, free_tier):
    C._write("golf", {"tuv": "2027-03", "km": 142000})
    d = _client().get("/vehicles").json()
    assert d["vehicles"][1] == {"id": "golf", "label": "Golf", "ev_profile_enabled": False, "plain": True, "file": []} and d["due"] == []
    assert garage.tick() == [] and "Plus" in garage.say("Wann muss der Golf zum TÜV?")
    assert _client().post("/vehicles/due/answer", json={"vehicle_id": "golf", "kind": "tuv", "answer": "done"}).status_code == 403


def test_household_with_only_an_old_car(garage):
    from app.modules.vehicles import MODULE
    from app.services.integration_config_service import IntegrationConfigService
    IntegrationConfigService().update_config({"vehicles": {"items": [GOLF]}})
    assert MODULE.display_enabled(garage.cfg()) and "keine Daten" in garage.say("Wie voll ist das Auto?")
    IntegrationConfigService().update_config({"vehicles": {"items": [{"id": "x", "label": "Fahrzeug 1", "enabled": True}]}})
    assert not MODULE.display_enabled(garage.cfg()) and _client().get("/vehicles").json()["vehicles"] == []


def test_when_to_change_tyres_and_following_question(garage):
    C.save("golf", {"tyres": "winter"})
    garage.day = date(2027, 1, 5)
    assert garage.say("Wann müssen die Sommerreifen wieder drauf?") == "Auf dem Golf sind Winterreifen. Sobald es im Frühling mild bleibt, frage ich dich nach den Sommerreifen."
    garage.day = date(2027, 5, 1)
    assert garage.say("Wann müssen die Sommerreifen wieder drauf?").endswith("Die Sommerreifen können jetzt drauf.")
    C.save("golf", {"tyres": "summer"})
    garage.day = date(2027, 11, 5)
    assert garage.say("Brauche ich schon Winterreifen?").endswith("Jetzt gehören Winterreifen drauf.")
    assert garage.say("Und wann ist die Inspektion?").startswith("Das ist bei mir noch nicht eingetragen.")


def test_vin_gives_the_make_but_never_a_model(garage):
    f = C.save("golf", {"vin": "wvw zzz 1kz 9w 1o3 456", "model": "Golf 6"})
    assert f["vin"] == "WVWZZZ1KZ9W103456" and f["make"] == "Volkswagen"
    assert C.save("golf", {"make": "VW", "vin": "WAUZZZ8K9BA123456"})["make"] == "VW"          # von Hand geht vor
    assert "make" not in C.save("zoe", {"vin": "XXXZZZ1KZ9W123456"})
    for bad in ("WVW123", "WVWZZZ1KZ9W1034567", "WVWZZZ1KZ9W10345ß"):
        with pytest.raises(C.CarFileError):
            C.save("golf", {"vin": bad})
    assert C.save("golf", {"built": "1972", "vin": "1122334455"})["vin"] == "1122334455"       # vor 1981 kürzer
    line = C.context_line(garage.cfg())
    assert "1122334455" not in line and "VW Golf 6" in line


def test_vw_group_vin_gives_the_model_too(garage):
    assert C.save("golf", {"vin": "WVWZZZAUZFW123456"})["model"] == "Golf 7"
    assert C.save("zoe", {"vin": "TMBJJ7NE0E0123456"}).get("model") is None                    # unbekannter Code: nichts raten
    C.save("zoe", {"make": "", "model": "", "vin": "UU1DBG00000123456"})
    assert (C.files()["zoe"]["make"], C.files()["zoe"]["model"]) == ("Dacia", "Spring")
    assert set(C._MODELS) <= set(C._MAKERS)


@pytest.mark.parametrize("vin,name", [("W0LPD6EC9C1000001", "Astra J"), ("W0LPE8EL1B8000001", "Astra J Kombi"), ("W0LPD9EM8D2000001", "Zafira Tourer"),
                                      ("W0LPC3E10D1000001", None), ("W0L0AHL4882000001", None)])
def test_opel(vin, name):
    assert C.maker(vin) == "Opel" and C.model(vin) == name


def test_hsn_and_tsn(garage):
    f = C.save("golf", {"hsn": "0603", "tsn": "bgu00042"})
    assert (f["hsn"], f["tsn"]) == ("0603", "BGU") and "BGU" not in (C.context_line(garage.cfg()) or "")
    for bad in ({"hsn": "63"}, {"tsn": "A"}):
        with pytest.raises(C.CarFileError):
            C.save("golf", bad)


def test_hsn_and_tsn_give_make_and_model(garage, tmp_path, monkeypatch):
    import gzip
    from app.modules.vehicles import car_types
    monkeypatch.setattr(car_types, "FILE", tmp_path / "t.gz")
    assert car_types.lookup("0035", "AVH") is None                                             # ohne Liste: von Hand
    with gzip.open(car_types.FILE, "wt", encoding="utf-8") as f:
        f.write("0035AVH\tOpel\tAstra\n0603BGU\tVolkswagen\tGolf\n")
    f = C.save("golf", {"hsn": "OO35", "tsn": "avh000123"})
    assert (f["hsn"], f["tsn"], f["make"], f["model"]) == ("0035", "AVH", "Opel", "Astra")
    assert C.save("golf", {"vin": "W0LPD6EC9C1000001"})["model"] == "Astra J"                  # genauer
    f = C.save("golf", {"vin": "", "hsn": "0603", "tsn": "BGU"})
    assert f["make"] == "Volkswagen" and C.save("golf", {"model": "Omas Golf"})["model"] == "Omas Golf"
    assert C.save("golf", {"hsn": "0035", "tsn": "AVH"})["model"] == "Omas Golf"               # von Hand bleibt
    from importlib import import_module
    router = import_module("app.modules.vehicles.router")
    assert router.get_vehicle_type("0035", "AVH")["found"] == {"make": "Opel", "model": "Astra"}
    assert router.get_vehicle_type("0035", "ZZZ")["found"] is None


def test_makers_are_unique_and_three_long():
    codes = [c for v in C._MAKERS.values() for c in v.split()]
    assert len(codes) == len(set(codes)) and all(len(c) == 3 and not set(c) & set("IOQ") for c in codes)


def test_first_registration_sets_the_first_tuv_of_a_new_car(garage):
    f = C.save("golf", {"first_reg": "14.03.2026"})
    assert (f["first_reg"], f["tuv"]) == ("2026-03-14", "2029-03")
    assert "tuv" not in C.save("zoe", {"first_reg": "03/2014"})                                # alt: da hilft nur die Plakette
    assert C.save("golf", {"first_reg": "15.04.2026"})["tuv"] == "2029-03"                     # Eingetragenes bleibt
    for bad in ("31.02.2014", "2014", "01.01.2099"):
        with pytest.raises(C.CarFileError):
            C.save("golf", {"first_reg": bad})
    with pytest.raises(C.CarFileError):
        C.save("golf", {"built": "14"})


def test_voice_knows_age_model_and_vin(garage):
    assert garage.say("Wie alt ist der Golf?") == "Das ist beim Golf noch nicht eingetragen. Eintragen kannst du es im Admin unter Fahrzeuge."
    assert garage.say("Der Golf ist Baujahr 2009") == "Notiert, der Golf ist Baujahr 2009."
    assert garage.say("Welches Baujahr ist der Golf?") == "Der Golf ist Baujahr 2009."
    assert garage.say("Der Golf wurde am 14. März 2009 zugelassen") == "Notiert, der Golf wurde am 14.03.2009 zugelassen."
    assert garage.say("Wie alt ist der Golf?") == "Der Golf ist 17 Jahre alt, zugelassen am 14.03.2009."
    C.save("golf", {"vin": "WVWZZZ1KZ9W103456", "model": "Golf 6"})
    assert garage.say("Welches Modell ist der Golf?") == "Der Golf ist ein Volkswagen Golf 6, Baujahr 2009."
    assert garage.say("Wie ist die FIN vom Golf?").endswith("Sie endet auf 3 4 5 6.")


def test_done_twice_counts_once(garage):
    C.save("golf", {"tuv": "2027-02", "service_last": "2026-02", "service_months": 12})
    garage.day = date(2027, 2, 27)
    first = C.answer("golf", "tuv", "done"), C.answer("golf", "service", "done")
    garage.day = date(2027, 3, 1)
    assert "schon notiert" in C.answer("golf", "tuv", "done") and "schon notiert" in C.answer("golf", "service", "done")
    assert "schon" not in " ".join(first) and C.files()["golf"]["tuv"] == "2029-02" and C.files()["golf"]["service_last"] == "2027-02"
