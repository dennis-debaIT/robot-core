import importlib
from datetime import date

bd = importlib.import_module("app.skills.018_birthday")


class _Profile:
    def __init__(self):
        self.facts = {}
        self.cleared = []

    def upsert_fact_resolved(self, person_name, trait_type, value, source_memory_id, confidence):
        self.facts[(person_name, trait_type)] = value
        return {"person": None, "conflict": None}

    def clear_trait(self, person, trait):
        self.cleared.append((person, trait))

    def get_person(self, name):
        if name.lower() not in ("tobias", "lina"):
            return None
        n = name.capitalize()
        return {"name": n, "facts": [{"trait_type": t, "value": v} for (p, t), v in self.facts.items() if p == n]}


class _Core:
    def __init__(self):
        self.profile = _Profile()


def _ctx(text, core, person="Tobias"):
    from app.skills.base import SkillContext
    return SkillContext(message=text, captured=text.lower(), person_name=person, core=core)


def test_store_and_ask(monkeypatch):
    monkeypatch.setattr(bd, "_today", lambda: date(2026, 12, 21))
    core = _Core()
    for text in ("ich habe am 16.06.1989 Geburtstag. merke dir das bitte.",
                 "Mein Geburtstag ist der 16. Juni 1989",
                 "ich bin am 16.6.1989 geboren"):
        reply, _ = bd._handle(_ctx(text, core))
        assert reply.startswith("Gemerkt.") and "du bist 37" in reply, (text, reply)
        assert core.profile.facts[("Tobias", "birthday")] == "16.06.1989"
    assert ("Tobias", "age") in core.profile.cleared
    reply, _ = bd._handle(_ctx("wie alt bin ich?", core))
    assert "16. Juni" in reply and "37" in reply and "177 Tage" in reply
    reply, _ = bd._handle(_ctx("wann habe ich Geburtstag", core))
    assert "16. Juni" in reply


def test_other_person_and_unknown(monkeypatch):
    monkeypatch.setattr(bd, "_today", lambda: date(2026, 12, 21))
    core = _Core()
    reply, _ = bd._handle(_ctx("Lina hat am 3. April 2015 Geburtstag", core))
    assert "Lina hat am 3. April" in reply and "ist 11" in reply
    assert bd._handle(_ctx("Gustav hat am 3. April Geburtstag", core))[0] is None
    assert bd._handle(_ctx("wann hat Lina Geburtstag", core))[0].startswith("Lina hat")
    assert bd._handle(_ctx("wann hat Gustav Geburtstag", core))[0] is None
    assert bd._handle(_ctx("wie alt bin ich", _Core()))[0].startswith("Deinen Geburtstag kenne ich noch nicht")
    assert bd._handle(_ctx("welche Termine habe ich morgen", core))[0] is None


def test_dates():
    assert bd.age_on(16, 6, 1989, date(2026, 6, 15)) == 36
    assert bd.age_on(16, 6, 1989, date(2026, 6, 16)) == 37
    assert bd.days_until(29, 2, date(2026, 3, 1)) == (date(2028, 2, 29) - date(2026, 3, 1)).days
    assert bd.describe("16.06.", date(2026, 6, 16), you=True).endswith("Alles Gute!")
    assert bd.from_value("quatsch") is None


def test_weather_location_not_from_verbs():
    from app.search.providers.weather import WeatherProvider
    w = WeatherProvider.__new__(WeatherProvider)
    assert w._extract_location("wie soll das Wetter morgen werden?") is None
    assert w._extract_location("wie wird das Wetter morgen?") is None
    assert w._extract_location("Brauche ich morgen eine Jacke?") is None
    assert w._extract_location("wie wird das wetter morgen in hamburg") == "Hamburg"
    assert w._extract_location("Wetter Neustadt") == "Neustadt"
