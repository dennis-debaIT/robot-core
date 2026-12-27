from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.modules.pv import hours as H
from tests.test_power_history import HA, _row

TZ = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 12, 27, 21, 25, tzinfo=TZ)
CFG = {"pv": {"enabled": True, "sensors": {"power": "sensor.pv", "grid": "sensor.netz"}},
       "energy": {"enabled": True, "tariffs": {"grid_price_ct": 40}, "sensors": [{"id": "n", "label": "Netz", "entity_id": "sensor.netz", "role": "grid", "import_counter": "sensor.z"}]}}


@pytest.mark.parametrize("text,first,last", [
    ("in den letzten 2 Stunden", (27, 19, 25), (27, 21, 25)),
    ("in den letzten zwei Stunden", (27, 19, 25), (27, 21, 25)),
    ("in der letzten Stunde", (27, 20, 25), (27, 21, 25)),
    ("seit 18 Uhr", (27, 18, 0), (27, 21, 25)),
    ("seit 23 Uhr", (26, 23, 0), (27, 21, 25)),
    ("zwischen 14 und 18 Uhr", (27, 14, 0), (27, 18, 0)),
    ("gestern von 14:30 bis 18 Uhr", (26, 14, 30), (26, 18, 0)),
    ("letzte Nacht", (26, 22, 0), (27, 6, 0)),
    ("gestern Abend", (26, 18, 0), (27, 0, 0)),
    ("heute Abend", (27, 18, 0), (27, 21, 25)),
])
def test_window(text, first, last):
    w = H.window(text, NOW)
    assert (w.first, w.last) == (datetime(2026, 12, *first, tzinfo=TZ), datetime(2026, 12, *last, tzinfo=TZ))


@pytest.mark.parametrize("text", ["heute", "letzte Woche", "in den letzten 14 Tagen", "zwischen 22 und 23 Uhr"])
def test_no_window(text):
    assert H.window(text, NOW) is None


class Meter(HA):
    """1 kWh je Stunde bis 19:25 Uhr, danach 0,5."""

    def get_history(self, entity, start, end, chunk_hours=24):
        if entity != "sensor.z":
            return [_row(0, start.isoformat())]
        out, t = [], start
        turn = NOW.astimezone(timezone.utc) - timedelta(hours=2)
        while t <= end:
            h = (t - turn).total_seconds() / 3600
            out.append(_row(100 + (h if h < 0 else h / 2), t.isoformat()))
            t += timedelta(minutes=5)
        return out


@pytest.fixture
def ha(temp_db, monkeypatch):
    from app.services import premium
    monkeypatch.setattr(premium, "has", lambda f: True)
    return Meter(states={"sensor.z": (101, "kWh"), "sensor.netz": (-500, "W"), "sensor.pv": (0, "W")})


def test_less_than_before(ha):
    ask = lambda q: H.answer(q, CFG, NOW, ha)  # noqa: E731
    assert ask("habe ich in den letzten 2 Stunden weniger Strom verbraucht als in den Stunden davor?") == "Ja, in den letzten 2 Stunden waren es 1,0 Kilowattstunden, in den 2 Stunden davor 2,0. Das sind 50 Prozent weniger."
    assert ask("Haben wir in den letzten 2 Stunden mehr Strom verbraucht als davor?").startswith("Nein, in den letzten 2 Stunden waren es 1,0")
    assert ask("Wie viel Strom haben wir in den letzten 2 Stunden verbraucht?") == "In den letzten 2 Stunden habt ihr etwa 1,0 Kilowattstunden Strom verbraucht. Alles davon kam aus dem Netz."
    assert ask("Was hat der Strom in den letzten 2 Stunden gekostet?").endswith("das kostet 0,40 Euro.")
    assert ask("Wie viel Strom haben wir heute verbraucht?") is None and ask("Warum haben wir in den letzten 2 Stunden so viel Strom verbraucht?") is None


def test_free_version_and_missing_meter(ha, monkeypatch):
    from app.services import premium
    monkeypatch.setattr(premium, "has", lambda f: False)
    assert "Euro." not in H.answer("Was hat der Strom in den letzten 2 Stunden gekostet?", CFG, NOW, ha)
    assert "Anlage" not in H.answer("Wie viel Strom haben wir gestern Abend verbraucht?", CFG, NOW, ha)
    assert "kein Stromzähler" in H.answer("Wie viel Strom haben wir in der letzten Stunde verbraucht?", {}, NOW, ha)


def test_other_wordings(ha):
    ask = lambda q: H.answer(q, CFG, NOW, ha)  # noqa: E731
    assert ask("Ist der Verbrauch in den letzten 2 Stunden gesunken?").startswith("Ja, in den letzten 2 Stunden waren es 1,0")
    assert ask("Verbrauchen wir gerade mehr Strom als vor einer Stunde?").startswith("Ungefähr gleich viel: In der letzten Stunde")
    assert ask("Wie viel haben wir in den letzten 2 Stunden verbraucht?").startswith("In den letzten 2 Stunden habt ihr etwa 1,0")
    assert ask("Wie viel Wasser haben wir in den letzten 2 Stunden verbraucht?") is None
