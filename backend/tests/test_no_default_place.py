"""Ohne eingetragenen Standort gibt es kein Wetter eines fremden Ortes, und Schalter heißen nicht wie die Geräte eines bestimmten Hauses."""
from app.search.providers import weather as W
from app.search.providers.homeassistant import HomeAssistantProvider as H


def test_no_place_no_weather(temp_db, monkeypatch):
    monkeypatch.delenv("ROBOT_WEATHER_LOCATION", raising=False)
    asked = []
    monkeypatch.setattr(W.WeatherProvider, "_geocode_single", lambda self, x: asked.append(x))
    monkeypatch.setattr(W, "get_weather_fast", lambda s, loc: asked.append(loc) or (None, False))
    assert W._get_device_location() == "" and W.WeatherProvider().search("Wie wird das Wetter?")["snippet"] == W.NO_PLACE
    assert W.WeatherProvider().get_display_data() is None and asked == []
    W.WeatherProvider().search("Wie wird das Wetter in Hamburg?")
    assert asked == ["Hamburg"]                                     # mit Ortsangabe geht es weiter


def test_switches_of_robots_are_no_lights(monkeypatch):
    e = lambda i: {"entity_id": i, "state": "off", "attributes": {}}  # noqa: E731
    monkeypatch.setattr(H, "_get", lambda self, path: [e(i) for i in ("vacuum.flocke_flocke", "lawn_mower.gerd", "switch.flocke_teppich", "switch.gerd_party", "switch.gartenlicht", "switch.terrasse", "light.flur")])
    assert {x["entity_id"] for x in H().get_lights()} == {"switch.gartenlicht", "switch.terrasse", "light.flur"}
