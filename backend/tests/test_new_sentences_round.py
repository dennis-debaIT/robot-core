"""Neue Sätze vom 28.12.2026: Falsches, leere Zusagen und Lücken."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from importlib import import_module
from types import SimpleNamespace

import pytest

from app.integrations.robot_core import RobotCore

NOW = datetime(2027, 5, 19, 14, 20, tzinfo=timezone(timedelta(hours=2)))


def skill(name):
    return import_module(f"app.skills.{name}")


def test_fireworks_sale():
    S = skill("012_new_year")
    ask = "ab wann kann ich Feuerwerk kaufen?"
    assert S.answer(ask, date(2026, 12, 27)).startswith("Ab Dienstag, dem 29. Dezember")
    assert S.answer(ask, date(2026, 12, 28)).startswith("Ab morgen")
    assert "noch bis Silvester" in S.answer(ask, date(2026, 12, 30))
    assert "letzte Tag" in S.answer(ask, date(2026, 12, 31))
    assert [S.sale_start(y).day for y in (2023, 2024, 2025, 2026, 2028)] == [28, 28, 29, 29, 28]
    assert "31. Dezember und am 1. Januar" in S.answer("Wann darf man Böller zünden?", date(2026, 12, 27))
    for other in ("Setz Feuerwerk auf die Liste", "Wo kann man das Feuerwerk sehen?", "Wann ist Silvester?", "Magst du Feuerwerk?"):
        assert S.answer(other, date(2026, 12, 27)) is None


def test_rules_and_deadlines_are_looked_up():
    from app.search.service import SearchService
    need = SearchService().needs_search
    assert need("Ab wann kann ich Erdbeeren pflanzen?") and need("Darf man sonntags Glas in den Container werfen?")
    assert not need("Ab wann kann ich das Auto laden?") and not need("Bis wann muss die Wäsche fertig sein, muss ich los?")


def fleet(*states):
    return [{"entity_id": f"{d}.{n.lower()}", "name": n, "domain": d, "base_state": s, "state": s} for d, n, s in states]


def test_stop_all_robots_includes_the_mower():
    sent = []
    svc = SimpleNamespace(command=lambda e, c: sent.append((e, c)))
    bots = fleet(("vacuum", "Willi", "cleaning"), ("vacuum", "Berta", "docked"), ("lawn_mower", "Max", "mowing"))
    assert RobotCore._steer_all("stoppe alle roboter", bots, svc) == "Willi und Max halten an."
    assert sent == [("vacuum.willi", "stop"), ("lawn_mower.max", "pause")]
    sent.clear()
    assert "zurück zur Station" in RobotCore._steer_all("alle roboter nach hause", bots, svc)
    assert sent == [("vacuum.willi", "return_to_base"), ("lawn_mower.max", "dock")]
    sent.clear()
    assert RobotCore._steer_all("stoppe alle roboter", fleet(("vacuum", "Berta", "docked")), svc) == "Gerade ist kein Roboter unterwegs."
    for other in ("stoppe alle saugroboter", "sind alle roboter zurück?", "alle roboter sollen die küche saugen"):
        assert RobotCore._steer_all(other, bots, svc) is None
    assert not sent


def test_lamp_levels_by_name(monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider as H
    monkeypatch.setattr(H, "get_lights", lambda self: [{"name": n, "entity_id": "light.x", "is_group": False, "state": "on"} for n in ("Licht Flur", "Wohnzimmer", "Küche")])
    say = RobotCore()._bare_light_command
    assert say("Mach Wohnzimmer auf 20 Prozent und die Küche auf 50") == "Licht Wohnzimmer auf 20 Prozent und Küche auf 50 Prozent"
    assert say("Dimm den Flur auf 10 Prozent") == "Licht Flur auf 10 Prozent"
    assert say("Lade das Auto auf 80 Prozent") is None and say("Stell das Radio auf 20 Prozent") is None


def test_wishes_get_an_honest_answer(monkeypatch):
    from app.brain import no_llm
    from app.services import equipment
    cfg = {"robots": {"vacuum_configs": {"vacuum.willi": {"rooms": [{"name": "Küche"}]}}}}
    monkeypatch.setattr(equipment, "config", lambda: cfg)
    monkeypatch.setattr(equipment, "robots", lambda c, d="vacuum": [{"name": "Willi"}] if d == "vacuum" else [])
    core = SimpleNamespace(_room_in_text=lambda x, t: x.lower() in t)
    say = lambda t: skill("139_robot_wishes")._handle(SimpleNamespace(message=t, core=core))[0]  # noqa: E731
    assert "nur nach Räumen" in say("Willi soll nur den Teppich saugen")
    assert "Willi soll die Küche saugen und danach wischen" in say("Willi soll nach dem Saugen wischen")
    assert say("Willi soll in der Küche nach dem Saugen wischen") is None and say("Ich will nach dem Saugen wischen") is None
    assert no_llm._robot_told("Willi soll im Garten graben") and not no_llm._robot_told("Lina soll aufräumen")


def test_period_since_weekday_and_kinds():
    from app.modules.pv import past
    from app.services.period import parse
    p = parse("Wie viel Strom haben wir seit Montag verbraucht?", NOW.date())
    assert (p.first, p.last, p.label) == (date(2027, 5, 17), date(2027, 5, 19), "Seit Montag")
    assert past.kind("Was war unser teuerster Tag diesen Monat?") == "dear"
    assert past.kind("An welchem Tag haben wir am meisten Strom verbraucht?") == "peak"
    assert past.kind("Wann war der sonnigste Tag diese Woche?") == "best"
    assert past.kind("Wann wird der sonnigste Tag diese Woche?") != "best"


def test_yesterday_against_the_day_before(monkeypatch):
    from app.modules.pv import hours
    from app.services import equipment
    monkeypatch.setattr(equipment, "meter", lambda c: "x")
    monkeypatch.setattr(hours, "measure", lambda cfg, a, b, ha=None, now=None: {"house": 10.0 if a.day == 18 else 8.0, "imp": 0.0, "pv": 0.0})
    said = hours.answer("War der Verbrauch gestern höher als vorgestern?", {}, NOW)
    assert said.startswith("Ja, gestern waren es 10") and "vorgestern 8" in said
    assert hours.answer("War der Verbrauch gestern niedriger als vorgestern?", {}, NOW).startswith("Nein")


def test_shopping_amount_and_strike(monkeypatch, temp_db):
    from app.services import sync_service
    S, items = skill("145_shopping_list"), [{"id": 1, "text": "Drei Paprika"}, {"id": 2, "text": "Nudeln"}]
    monkeypatch.setattr(sync_service, "list_items", lambda: list(items))
    monkeypatch.setattr(sync_service, "delete_item", lambda i: items.remove(next(x for x in items if x["id"] == i)))
    monkeypatch.setattr(sync_service, "create_item", lambda t: items.append({"id": 9, "text": t}))
    say = lambda t: S._handle(SimpleNamespace(message=t, person_name="Tobias", core=SimpleNamespace(_set_shopping_display_intent=lambda: None)))[0]  # noqa: E731
    assert say("Mach aus drei Paprika fünf").endswith("Fünf Paprika.")
    assert "Nudeln" in say("Was fehlt noch zum Einkaufen?")
    assert "gestrichen: Nudeln" in say("Streich die Nudeln") and [i["text"] for i in items] == ["Fünf Paprika"]
    assert say("Streich die Wand") is None


def test_reminders_for_all_and_of_others(monkeypatch):
    S, got = skill("106_reminders"), []
    core = SimpleNamespace(_person_names=lambda: ["Tobias", "Lina"])
    monkeypatch.setattr(S, "_add", lambda t, p, c: got.append((t, p)) or "Ich erinnere dich um 18:00 Uhr an: Essen.")
    say = lambda t: S._handle(SimpleNamespace(message=t, person_name="Tobias", core=core))[0]  # noqa: E731
    assert say("Erinnere uns alle um 18 Uhr ans Essen") == "Ich erinnere euch um 18:00 Uhr an: Essen."
    assert got == [("Erinnere mich um 18 Uhr ans Essen", None)]
    assert say("Welche Erinnerungen hat Lina?") == "Die Erinnerungen von Lina nenne ich nur Lina selbst."


def test_calendar_duration(monkeypatch):
    S = skill("061_calendar_ask")
    row = {"day": date(2027, 5, 21), "to": date(2027, 5, 21), "time": "19:00", "until": "20:30", "end": None, "title": "Elternabend", "where": ""}
    monkeypatch.setattr(S, "find", lambda term, today: [row] if "Eltern" in term else [])
    assert S.lasts("Elternabend", NOW.date()).startswith("1 Stunde und 30 Minuten: übermorgen um 19:00 Uhr Elternabend bis 20:30")
    assert S.lasts("Flug", NOW.date()) is None


def test_evening_events_are_not_in_the_morning():
    from app.modules.calendar import speech
    for title in ("Elternabend", "Kino", "Grillabend mit Max", "Stammtisch"):
        assert speech._EVENING.search(title)
    for title in ("Zahnarzt", "Abendmahl", "Kinokasse", "Frühstück"):
        assert not speech._EVENING.search(title)


@pytest.mark.parametrize("text,want", [("Hat Lina geantwortet?", "Lina"), ("Lies mir die Nachricht von Lina vor", "Lina"), ("Lies meine Nachrichten vor", None)])
def test_inbox_words(text, want):
    m = skill("011_straight_answers")._INBOX.search(text)
    assert m and (m["n"] or m["n2"] or m["n3"] or m["n4"]) == want


def test_news_is_not_the_inbox():
    assert not skill("011_straight_answers")._INBOX.search("Lies mir die Nachrichten vor")


def test_template_without_hits_is_no_warning(monkeypatch):
    from app.search.providers import homeassistant as H
    ha = H.HomeAssistantProvider()
    ha._token = "x"
    warned = []
    monkeypatch.setattr("app.audit.service.AuditService.log_warn", lambda self, **k: warned.append(k))
    monkeypatch.setattr(H.http_pool, "request", lambda *a, **k: (200, {}, b""))
    assert ha._post("/template", {}) is None and not warned
