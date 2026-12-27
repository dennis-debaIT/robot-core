"""Aufträge ansagen und löschen, „lass das so“ beim Licht, verhörte Saugfrage (27.12.2026)."""
from __future__ import annotations

from importlib import import_module

import pytest


@pytest.fixture
def jobs(temp_db, monkeypatch):
    from app.modules.watches import service as ws
    from app.services import equipment
    monkeypatch.setattr(equipment, "config", lambda: {"vehicles": {"items": [{"id": "a", "label": "Zoe"}]}})
    ws.create("entity", {"entity_id": "sensor.a", "name": "Akku vom Zoe", "op": "ge", "value": 80, "value_label": "80 %"}, "Zoe ist bei 80 Prozent", "Tobias")
    ws.create("weather", {"cond": "frost"}, "Pflanzen reinholen", "Martina")
    return ws


def ask(t):
    return import_module("app.skills.105_tasks").answer(t)


def test_list_and_delete_one(jobs):
    said = ask("Welche Aufträge laufen gerade?")
    assert "2 Aufträge" in said and "Pflanzen reinholen" in said
    assert "Zoe ist bei 80 Prozent" in ask("Lösche den Auftrag vom Auto") and len(jobs.active()) == 1
    assert "gelöscht" in ask("Lösch den Auftrag mit den Pflanzen") and ask("Welche Aufträge laufen?") == "Gerade läuft kein Auftrag."


def test_all_only_after_yes(jobs):
    assert "wirklich" in ask("Lösche alle Aufträge") and len(jobs.active()) == 2
    assert "2 Aufträge sind gelöscht" in ask("Ja, alle Aufträge löschen") and not jobs.active()


def test_unknown_deletes_nothing(jobs):
    assert "finde ich keinen" in ask("Lösche den Auftrag mit der Garage") and len(jobs.active()) == 2
    assert ask("Ich habe viele Aufträge auf der Arbeit") is None and ask("Wie voll ist das Auto?") is None


@pytest.fixture
def ha(temp_db, monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider as H
    lights = [{"entity_id": f"light.{n.lower()}", "name": n, "state": "on", "is_group": False} for n in ("Wohnzimmer", "Flur", "Stehlampe")]
    sent = []
    monkeypatch.setattr(H, "get_lights", lambda self: [dict(x) for x in lights])
    monkeypatch.setattr(H, "_send_lights", lambda self, calls, ls: sent.extend((c[2]["entity_id"], c[1]) for c in calls) or [])
    h = H()
    h.sent = sent
    return h


@pytest.mark.parametrize("text", ["schalte bitte die Stehlampe aus und das Licht im Wohnzimmer Lasso", "Mach das Licht Stehlampe aus und lass das Wohnzimmer so", "Licht Stehlampe aus und das Wohnzimmer lass wie es ist"])
def test_leave_it_as_it_is(ha, text):
    said = ha.execute_light_command(text)
    assert ha.sent == [("light.stehlampe", "turn_off")] and "Wohnzimmer bleibt so" in said


def test_leave_on_and_except_still_work(ha):
    ha.execute_light_command("schalte die Stehlampe aus und das Licht im Wohnzimmer lass an")
    assert ("light.wohnzimmer", "turn_on") in ha.sent and ("light.stehlampe", "turn_off") in ha.sent
    ha.sent.clear()
    ha.execute_light_command("mach alle Lichter aus, aber lass das Wohnzimmer an")
    assert all(e != "light.wohnzimmer" for e, s in ha.sent if s == "turn_off") and len(ha.sent) >= 2


def test_football_waits_longer_after_each_429(monkeypatch, temp_db):
    import urllib.error
    from app.services import openligadb_liga as O
    monkeypatch.setattr(O, "_pause", {"until": 0.0})
    monkeypatch.setattr(O, "_groups", {})
    now = [1000000.0]
    monkeypatch.setattr(O.time, "time", lambda: now[0])
    calls = []

    def urlopen(req, timeout):
        calls.append(1)
        raise urllib.error.HTTPError("https://example.invalid", 429, "x", {}, None)
    monkeypatch.setattr(O, "urlopen", urlopen)
    waits = []
    for _ in range(6):
        O._current_group("bl1")
        waits.append(O._pause["until"] - now[0])
        now[0] = O._pause["until"] + 1
    assert waits[:3] == [120, 240, 480] and max(waits) <= 1800 and len(calls) == 6


def test_room_without_light_is_said(ha):
    said = ha.execute_light_command("Mach das Licht im Flur aus und das im Bad auch")
    assert ha.sent == [("light.flur", "turn_off")] and "Bad kenne ich nicht" in said
    assert "kenne ich nicht" not in ha.execute_light_command("Licht im Flur aus und im Wohnzimmer an")


def test_rent_is_not_a_power_cost(temp_db, monkeypatch):
    from app.modules.energy.router import _energy_tariffs
    from app.modules.plus import power_check as P
    from app.services import equipment
    cfg = {"energy": {"tariffs": {"grid_price_ct": 30, "base_price_eur_year": 60, "extra_fees_eur_year": 2252.4, "separate_eur_month": 187.7}}}
    assert _energy_tariffs(cfg)[3] == pytest.approx(0, abs=0.01)
    cfg["energy"]["tariffs"]["extra_fees_eur_year"] = 2300
    assert _energy_tariffs(cfg)[3] == pytest.approx(47.6)
    monkeypatch.setattr(equipment, "config", lambda: cfg)
    assert P.handle("Wie viel PV-Miete zahle ich?")[0].startswith("Eingetragen sind 187,70 Euro im Monat")
    assert P._RENT.search("Wie hoch ist die Miete?") is None
