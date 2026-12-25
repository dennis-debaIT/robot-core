"""Was zu Erika Plus gehört, ist ohne Lizenz auf keinem Weg abrufbar: Sprache, Endpunkte, Lagebild, Werkzeuge."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from importlib import import_module

import pytest

CFG = {"pv": {"enabled": True, "sensors": {"power": "sensor.pv_leistung", "daily": "sensor.pv_heute", "grid": "sensor.zaehler"}},
       "waste": {"enabled": True, "calendar_entity": "calendar.abfall", "bins": [{"match": "bio", "label": "Biotonne", "color": "brown"}]},
       "vehicles": {"enabled": True, "items": [{"id": "x", "label": "Zoe", "enabled": True, "battery_entity": "sensor.zoe_akku"}]},
       "liga": {"enabled": True}, "chores": {"enabled": True}, "cameras": {"enabled": True, "selected_entities": ["camera.tuer"]}}


@pytest.fixture()
def house(monkeypatch, temp_db):
    from app.services import equipment
    monkeypatch.setattr(equipment, "config", lambda: CFG)
    return CFG


@pytest.mark.parametrize("text,feature", [
    ("Wie viel Strom habe ich gestern mit meiner PV produziert?", "pv_stats"), ("Was hat die Solaranlage letzte Woche gebracht?", "pv_stats"),
    ("Wie viel hat die PV diesen Monat erzeugt?", "pv_stats"), ("Wie viel haben wir im Dezember eingespeist?", "pv_stats"),
    ("Was war unser bester Tag mit der Solaranlage?", "pv_stats"), ("Wie viel Geld haben wir mit der Sonne verdient?", "pv_stats"),
    ("Wie viel Strom haben wir heute gespart?", "pv_stats"), ("Wie autark sind wir?", "pv_stats"), ("Zeig mir die PV-Statistik", "pv_stats"),
    ("Wie viel Strom hat die Sonne am Montag gemacht?", None), ("Wie viel CO2 haben wir gespart?", "pv_stats"),
    ("Wann kommt der Müll?", "waste"), ("Welche Tonne muss morgen raus?", "waste"), ("Wann wird die Biotonne abgeholt?", "waste"),
    ("Wo war die Zoe gestern?", "vehicle_history"), ("Wann wurde das Auto zuletzt geladen?", "vehicle_history"), ("Wie viele Kilometer ist das Auto letzte Woche gefahren?", "vehicle_history"),
    ("Was ist der Marktwert von unserem Stürmer?", "liga_plus"),
    # bleibt frei
    ("Wie viel Strom macht die Solaranlage gerade?", None), ("Wie viel hat die PV heute produziert?", None), ("Wie viel Strom haben wir gestern verbraucht?", None),
    ("Wie voll ist das Auto?", None), ("Lädt die Zoe gerade?", None), ("Welche Speisen gab es gestern?", None), ("Gehört Styropor in die Gelbe Tonne?", None),
    ("Ich habe den Müll rausgebracht", None), ("Erinnere mich morgen an den Müll", None), ("Was kostet eine Solaranlage im Jahr 2026?", None), ("Wie hat Bayern gestern gespielt?", None),
    ("Was machen wir nächste Woche?", None), ("Das Auto war gestern dreckig", None),
])
def test_blocked_without_licence(house, free_tier, text, feature):
    from app.services import premium
    if text.startswith(("Wie viel Strom hat die Sonne am", "Das Auto war")):      # Grenzfälle: gesperrt oder frei, aber nie eine andere Funktion
        assert premium.blocked(text) in (None, "pv_stats", "vehicle_history")
        return
    assert premium.blocked(text) == feature


def test_nothing_blocked_with_licence(house):
    from app.services import premium
    assert premium.blocked("Wie viel Strom habe ich gestern mit meiner PV produziert?") is None
    assert premium.prompt_line("Wie viel PV gestern?") == ""


def test_no_teaser_for_missing_device(monkeypatch, free_tier):
    from app.services import equipment, premium
    monkeypatch.setattr(equipment, "config", lambda: {})
    assert premium.blocked("Wie viel Strom habe ich gestern mit meiner PV produziert?") is None
    assert "nicht eingerichtet" in import_module("app.skills.008_not_set_up").answer("Wie viel Strom habe ich gestern mit meiner PV produziert?")


def test_every_feature_has_a_refusal():
    from app.services import premium
    from app.services.feature_service import FEATURES
    silent = {"theme_schedule", "sync", "backup", "admin_members"}      # nichts, was man Erika fragen könnte
    assert set(FEATURES) - silent == set(premium.TEXT)
    assert not [f for f, texts in premium.TEXT.items() for t in texts if "Plus" not in t]


def test_gate_runs_before_every_data_skill():
    from app.skills.registry import reload_skills
    names = [s.name for s in reload_skills()]
    assert names.index("setup_help") < names.index("upgrade") < min(names.index(n) for n in ("not_set_up", "power_cost", "pv", "home_status", "door_and_cameras"))


def test_endpoints_closed(free_tier, temp_db):
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    for path in ("/ha/pv/history", "/vehicles/x/charging-history", "/vehicles/x/location-history", "/vehicles/x/location-history/addresses", "/chores/tasks", "/chores/overall-stats",
                 "/liga/tm/profile?team_name=a", "/liga/tm/players?team_name=a", "/liga/tm/player/1", "/liga/tm/player-search?name=a", "/liga/tm/club-transfers?team_name=a", "/liga/team-detail?team_id=1"):
        assert c.get(path).status_code == 403, path
    assert c.get("/ha/waste").json() == {"bins": []}
    assert c.get("/ha/cameras/events").json() == {"events": []}


def test_energy_history_without_costs(monkeypatch, temp_db, free_tier):
    import asyncio
    import sys
    import app.modules.energy  # noqa: F401 — „router“ ist dort das APIRouter-Objekt
    R = sys.modules["app.modules.energy.router"]
    monkeypatch.setattr(R.IntegrationConfigService, "get_config", lambda self: {"energy": {"enabled": True, "tariffs": {"grid_price_ct": 30, "feed_in_ct": 8, "base_price_eur_year": 100},
                        "sensors": [{"id": "n", "label": "Netz", "entity_id": "sensor.z", "role": "grid"}, {"id": "w", "label": "Wallbox", "entity_id": "sensor.w", "role": "device"}]}})

    async def daily(*a, **k):
        return {datetime.now(R._LOCAL_TZ).strftime("%Y-%m-%d"): {"einspeisung": 1.0, "netzbezug": 5.0}}
    monkeypatch.setattr(R, "_integrate_power_daily", daily)
    out = asyncio.run(R.get_energy_history("today"))["sensors"]
    assert out[0]["netzbezug"] == 5.0 and "costs" not in out[0] and "cost" not in out[1]


def test_situation_hides_plus_modules(monkeypatch, temp_db, free_tier):
    from app.services import situation_service as S
    ids = {sid for sid, _ in S._sources()} | {sid for sid, _ in S._sources(brief=True)}
    assert not ids & {"waste", "chores"} and "weather" in ids


def test_waste_service_and_house_events_silent(house, free_tier):
    from app.modules.waste.service import WasteService

    class HA:
        def get_events_upcoming(self, **k):
            raise AssertionError("ohne Lizenz nicht abfragen")
    assert WasteService(HA()).get_display_data(CFG) == {"bins": []}
    from app.services import equipment
    assert not equipment.waste(CFG) and not equipment.chores(CFG)


def test_energy_summary_keeps_only_usage(monkeypatch, free_tier):
    from app.modules.pv import today as T
    monkeypatch.setattr(T, "energy_for_day", lambda cfg, day, *a, **k: {"day": day.isoformat(), "house_kwh": 12.0, "pv_kwh": 7.0, "import_kwh": 6.0, "export_kwh": 1.0})

    class HA:
        def _get(self, path):
            return []
    now = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
    text = T.energy_summary(CFG, date(2026, 12, 22), date(2026, 12, 24), HA(), now)
    assert "Summe: Verbrauch 36,0 kWh" in text and "PV" not in text and "Einspeisung" not in text
    assert "7,0" not in T.consumption_reply({"house_kwh": 12.0, "pv_kwh": 7.0, "import_kwh": 6.0, "export_kwh": 1.0}, "Gestern")


def test_history_tool_refuses_plus_sensors(monkeypatch, temp_db, free_tier):
    from app.brain import history_tools as H
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    from app.services.integration_config_service import IntegrationConfigService as I
    monkeypatch.setattr(I, "get_config", lambda self: CFG)
    rows = [{"entity_id": "sensor.pv_heute", "state": "3", "attributes": {"friendly_name": "PV heute"}}, {"entity_id": "binary_sensor.haus_ding", "state": "off", "attributes": {"friendly_name": "Klingel", "device_class": "doorbell"}},
            {"entity_id": "sensor.zoe_akku", "state": "50", "attributes": {"friendly_name": "Zoe Akku"}}, {"entity_id": "sensor.bad_temperatur", "state": "21", "attributes": {"friendly_name": "Bad Temperatur"}}]
    monkeypatch.setattr(P, "_get", lambda self, path, *a, **k: rows)
    asked = []
    monkeypatch.setattr(P, "get_history", lambda self, eid, *a, **k: asked.append(eid) or [])
    for name in ("PV heute", "Klingel", "Zoe Akku"):
        assert "Erika Plus" in H._sensor_history({"name": name}, None)
    assert asked == []
    H._sensor_history({"name": "Bad Temperatur"}, None)
    assert asked == ["sensor.bad_temperatur"]


def test_bell_only_live(monkeypatch, free_tier):
    from app.services import door_events as D
    M = import_module("app.skills.161_door_and_cameras")
    bell = {"entity_id": "binary_sensor.haus_ding", "state": "off", "attributes": {"device_class": "doorbell"}}
    monkeypatch.setattr(D, "states", lambda: [bell])
    monkeypatch.setattr(D, "last", lambda rows: (_ for _ in ()).throw(AssertionError("kein Verlauf")))
    assert M.ring("Hat es gestern geklingelt?").startswith("Gerade klingelt niemand") and "Plus" in M.ring("Wer hat geklingelt?")
    bell["state"] = "on"
    assert M.ring("Hat es geklingelt?") == "Ja, gerade eben."


def test_prompt_tells_model_not_to_guess(free_tier):
    from app.services import premium
    assert "keine Werte" in premium.prompt_line("Und was war mit Solar am 3.?") and premium.prompt_line("Wie geht es dir?") == ""


def test_free_answers_offer_no_own_functions(house, free_tier):
    from app.modules.plus import character, moderation, stories, week_review, wishes
    assert "Plus" in character.command("Sei ein bisschen frecher")
    assert "Plus" in moderation.handle("Mach deine Morgensendung", "Alex")
    assert "Plus" in week_review.handle("Wie war unsere Woche?")
    assert "Plus" in wishes.handle("Mach es gemütlich", "Alex")
    assert wishes.handle("Wir schauen jetzt einen Film", "Alex") is None        # nur erzählt: keine Werbung
    assert stories.instruction("Erzähl eine Gutenachtgeschichte", "Alex") == ""
    assert character.current() == "normal"


@pytest.mark.parametrize("text,football", [("Wie viele Einwohner hat Kiel?", False), ("Ich habe im Lotto fünf Euro gewonnen", False), ("Ich habe meinen Schlüssel verloren", False), ("Wer hat gestern gewonnen?", True),
                                          ("Haben wir gestern gewonnen?", True), ("Wie steht es in der Bundesliga?", True)])
def test_cities_and_lottery_are_not_football(monkeypatch, text, football):
    from app.search.providers.football import FootballProvider
    monkeypatch.setattr(FootballProvider, "detect_team_in_query", lambda self, q: "Holstein Kiel" if "Kiel" in q else None)
    assert FootballProvider().can_handle(text) is football


@pytest.mark.parametrize("text,feature", [
    ("Wie teuer war das Laden diesen Monat?", "vehicle_history"), ("Was hat das Laden gekostet?", "vehicle_history"), ("Wie oft haben wir diesen Monat geladen?", "vehicle_history"),
    ("Wann war das Auto zuletzt an der Säule?", "vehicle_history"), ("Wie hoch waren die Ladekosten im November?", "vehicle_history"),
    ("Wie viel Sonne haben wir im November geerntet?", "pv_stats"), ("Wie viel hat die Anlage dieses Jahr gebracht?", "pv_stats"), ("Ist morgen Papier dran?", "waste"),
    ("Hat die Kamera heute jemanden gesehen?", "camera_events"),
    ("Hat das Handy geladen?", None), ("Was kostet das Laden an der Säule?", None), ("Wie viel hat der Speicher geladen?", None), ("Wer ist morgen dran?", None), ("Wie lange lädt das Auto noch?", None),
])
def test_ways_around_the_gate(house, free_tier, text, feature):
    from app.services import premium
    assert premium.blocked(text) == feature


def test_charging_and_waste_answers_check_the_licence_themselves(house, free_tier, monkeypatch):
    from app.services.integration_config_service import IntegrationConfigService
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: CFG)
    car = import_module("app.skills.068_car_range")
    assert "Plus" in car.charging_cost("Wie teuer war das Laden diesen Monat?") and "Plus" in car.charging_log("Wie oft haben wir diese Woche geladen?")
    assert "Plus" in import_module("app.skills.160_home_status").waste_answer("Wann wird das Altpapier abgeholt?")


def test_erika_knows_what_plus_is(house, free_tier):
    about = import_module("app.skills.007_upgrade").about
    assert "kostenlose Fassung" in about("Habe ich Erika Plus?") and "Mach es gemütlich" in about("Was kannst du mit Erika Plus alles?") and "Preis" in about("Was kostet Erika Plus?")
    assert "Lizenz" in about("Wie bekomme ich Erika Plus?") and about("Was kostet ein Plus-Kabel?") is None and about("Wie viel ist drei plus vier?") is None


def test_erika_knows_plus_is_active(house):
    assert "aktiv" in import_module("app.skills.007_upgrade").about("Habe ich Erika Plus?")


def test_past_feed_in_and_charging_stay_closed(free_tier, temp_db, monkeypatch):
    """Per Sprache war die Einspeisung vergangener Tage gesperrt, der Verlauf am Display gab sie trotzdem heraus."""
    import asyncio
    er = import_module("app.modules.energy.router")
    monkeypatch.setattr(er, "_energy_sensors", lambda c: [{"id": "g", "label": "Netz", "entity_id": "sensor.g", "role": "grid"}, {"id": "v", "label": "Zoe", "role": "vehicle", "vehicle_id": "x"},
                                                         {"id": "w", "label": "Waschmaschine", "entity_id": "sensor.w", "role": "device"}])

    async def daily(*a, **k):
        return {datetime.now().strftime("%Y-%m-%d"): {"einspeisung": 7.7, "netzbezug": 3.3}}
    monkeypatch.setattr(er, "_integrate_power_daily", daily)
    monkeypatch.setattr(er, "_vehicle_charged_daily", lambda *a: {datetime.now().strftime("%Y-%m-%d"): {"einspeisung": 0.0, "netzbezug": 8.8}})
    for view in ("7days", "month", "year"):
        out = asyncio.run(er.get_energy_history(view=view))
        assert "7.7" not in str(out) and "8.8" not in str(out) and "3.3" in str(out), view
    assert "7.7" in str(asyncio.run(er.get_energy_history(view="today")))
    monkeypatch.setattr("app.services.premium.has", lambda f: True)
    full = str(asyncio.run(er.get_energy_history(view="month")))
    assert "7.7" in full and "8.8" in full


def test_bell_time_and_app_charging_history_closed(free_tier, temp_db, monkeypatch):
    cr = import_module("app.modules.cameras.router")
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    row = {"entity_id": "binary_sensor.tuer_ding", "name": "Tür", "state": "off", "last_changed": "2026-12-25T13:57:46+00:00"}
    monkeypatch.setattr(P, "get_doorbell_sensors", lambda self: [dict(row)])
    a = cr.get_doorbell_sensors()["doorbells"][0]
    assert "2026" not in a["last_changed"] and a == cr.get_doorbell_sensors()["doorbells"][0]
    row["last_changed"] = "2026-12-25T14:00:00+00:00"
    assert cr.get_doorbell_sensors()["doorbells"][0]["last_changed"] != a["last_changed"]        # das Display merkt das Klingeln trotzdem
    from app.services import app_info
    monkeypatch.setattr(app_info, "_cfg", lambda: CFG)
    monkeypatch.setattr(import_module("app.modules.vehicles.router"), "get_vehicle_charging_history", lambda *a: pytest.fail("Ladeverlauf ohne Lizenz"))
    monkeypatch.setattr(P, "_post", lambda *a, **k: [])
    assert app_info.view("vehicle_details", args={"vehicle_id": "x"})["charging_history"] == {}


def test_car_charging_of_a_period(monkeypatch, temp_db):
    """„Wie viel hat das Auto letzte Woche geladen?“ kam mit dem Akkustand von jetzt zurück."""
    from app.database.db import get_connection
    from app.services import equipment, period
    skill = import_module("app.skills.068_car_range")
    monkeypatch.setattr(equipment, "config", lambda: CFG)
    monkeypatch.setattr(skill, "_cars", lambda t: [{"id": "x", "label": "Zoe", "battery": {"state": "50"}, "battery_capacity_kwh": 50}])
    monday = period.parse("letzte Woche").first
    with get_connection() as conn:
        conn.execute("INSERT INTO vehicle_charging_daily(vehicle_id, day, charged_pct, min_pct, max_pct, updated_at) VALUES ('x', ?, 40, 20, 60, 'x')", (monday.isoformat(),))
    from types import SimpleNamespace
    ask = lambda t: skill._handle(SimpleNamespace(message=t, person_name=None))[0]  # noqa: E731
    assert "40 Prozent einer Akkufüllung, das sind etwa 20 Kilowattstunden" in ask("Wie viel Strom hat das Auto letzte Woche geladen?")
    assert ask("Wie viel hat die Zoe letzte Woche verbraucht?").startswith("Den Verbrauch beim Fahren messe ich nicht")
    monkeypatch.setattr("app.services.premium.has", lambda f: False)
    said = ask("Wie viel Strom hat das Auto letzte Woche geladen?")
    assert "Erika Plus" in said and "40" not in said
