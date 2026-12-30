"""Saugroboter per Sprache: Raum → passender Roboter, Reinigungsart, Durchgänge,
Uhrzeit als Auftrag. Es fährt hier nie ein echter Roboter (clean_segments ist gefälscht)."""
from __future__ import annotations

import pytest

MODES = [{"key": "sweeping", "cleaning_mode_option": "sweeping", "suction_level": 1, "water_volume": 0},
         {"key": "mopping", "cleaning_mode_option": "mopping", "suction_level": 3, "water_volume": 3},
         {"key": "sweeping_and_mopping", "cleaning_mode_option": "sweeping_and_mopping", "suction_level": 1, "water_volume": 3}]
CFG = {"robots": {"vacuum_configs": {
    "vacuum.krumel_knecht": {"modes": MODES + [{"key": "mopping_after_sweeping", "cleaning_mode_option": "mopping_after_sweeping"}],
                             "rooms": [{"id": 5, "name": "Esszimmer"}, {"id": 6, "name": "Wohnzimmer"},
                                       {"id": 7, "name": "Küche"}, {"id": 4, "name": "Flur"}]},
    "vacuum.carsten_carsten": {"modes": MODES, "rooms": [{"id": 1, "name": "Bad"}, {"id": 2, "name": "Schlafzimmer"},
                                                         {"id": 5, "name": "Flur"}]},
}}}
ROBOTS = [{"entity_id": "vacuum.krumel_knecht", "name": "Krümel Knecht", "domain": "vacuum"},
          {"entity_id": "vacuum.carsten_carsten", "name": "Carsten", "domain": "vacuum"}]


@pytest.fixture
def core(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.robot_service import RobotService
    calls = []
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: CFG)
    monkeypatch.setattr(RobotService, "list_robots_with_config", lambda self, cfg: ROBOTS)
    monkeypatch.setattr(RobotService, "clean_segments", lambda self, body: calls.append(body) or {"ok": True})
    from app.services.homeassistant_service import HomeAssistantService
    ha_state = {"vacuum.krumel_knecht": "docked", "vacuum.carsten_carsten": "docked"}
    monkeypatch.setattr(HomeAssistantService, "get_state", lambda self, e: {"state": ha_state.get(e, "docked")})
    started = {"v": True}
    monkeypatch.setattr(RobotService, "_robot_started", lambda self, e: started["v"])
    monkeypatch.setattr("time.sleep", lambda s: None)
    c = RobotCore()
    c._calls = calls
    c._ha_state = ha_state
    c._started = started
    return c


def _one(core):
    [body] = core._calls
    return body["entity_id"], body["segments"], body["cleaning_mode_option"], body["cleaning_times"]


def test_clean_kitchen_twice_picks_robot_by_room_and_mops(core):
    reply = core._try_robot_command("reinige die Küche doppelt")
    assert _one(core) == ("vacuum.krumel_knecht", [7], "sweeping_and_mopping", 2)
    assert reply == "Krümel Knecht fährt jetzt los und wird die Küche in zwei Durchgängen saugen und wischen."
    assert core._calls[0]["water_volume"] == 3


def test_vacuum_living_room_only_sucks(core):
    core._try_robot_command("sauge das Wohnzimmer")
    assert _one(core) == ("vacuum.krumel_knecht", [6], "sweeping", 1)


def test_bedroom_infinitive_goes_to_carsten(core):
    reply = core._try_robot_command("das Schlafzimmer reinigen")
    assert _one(core) == ("vacuum.carsten_carsten", [2], "sweeping_and_mopping", 1)
    assert reply.startswith("Carsten fährt jetzt los")


@pytest.mark.parametrize("text,expect", [
    ("wisch die Küche", ("vacuum.krumel_knecht", [7], "mopping", 1)),
    ("putz das Badezimmer dreimal", ("vacuum.carsten_carsten", [1], "sweeping_and_mopping", 3)),
    ("saug und wisch danach das Esszimmer", ("vacuum.krumel_knecht", [5], "mopping_after_sweeping", 1)),
    ("Carsten soll den Flur saugen", ("vacuum.carsten_carsten", [5], "sweeping", 1)),
    ("reinige die Küche in 2 Durchgängen", ("vacuum.krumel_knecht", [7], "sweeping_and_mopping", 2)),
])
def test_variants(core, text, expect):
    core._try_robot_command(text)
    assert _one(core) == expect


def test_rooms_of_two_robots_send_both(core):
    reply = core._try_robot_command("sauge Küche und Schlafzimmer")
    assert sorted(b["entity_id"] for b in core._calls) == ["vacuum.carsten_carsten", "vacuum.krumel_knecht"]
    assert "Krümel Knecht" in reply and "Carsten" in reply


def test_same_room_name_on_two_robots_asks(core):
    reply = core._try_robot_command("sauge den Flur")
    assert core._calls == [] and "welcher soll fahren" in reply


@pytest.mark.parametrize("text", ["wurde die Küche gesaugt?", "wann hat Carsten das Bad gereinigt",
                                  "ist die Küche gewischt"])
def test_questions_do_not_start(core, text):
    core._try_robot_command(text)
    assert core._calls == []


def test_time_becomes_task_and_runs_later(core):
    from datetime import datetime, timedelta, timezone
    from app.database.db import get_connection
    from app.modules.watches import service as ws
    reply = core._try_robot_command("sauge das Wohnzimmer um 14 Uhr", "Tobias")
    assert core._calls == [] and "um 14:00 Uhr fährt Krümel Knecht los" in reply
    [w] = ws.active()
    assert w["kind"] == "time" and w["params"]["action"]["type"] == "robot_clean"
    with get_connection() as conn:
        conn.execute("UPDATE watches SET params=json_set(params, '$.at', ?)",
                     ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),))
    assert ws.check_all(CFG) == 1
    assert _one(core) == ("vacuum.krumel_knecht", [6], "sweeping", 1)


def test_unreachable_robot_is_not_sent(core, monkeypatch):
    import sys
    monkeypatch.setattr(sys.modules[__name__], "ROBOTS", [{**ROBOTS[0], "state": "unavailable"}, ROBOTS[1]])
    from datetime import datetime, timedelta, timezone
    from app.database.db import get_connection
    from app.modules.watches import service as ws
    reply = core._try_robot_command("sauge das Wohnzimmer", "Tobias")
    assert core._calls == [] and "nicht erreichbar" in reply and "sobald er wieder da ist" in reply
    [w] = ws.active()
    assert w["kind"] == "device_online" and "Krümel Knecht wieder erreichbar ist" in ws.describe(w["kind"], w["params"])

    def tick():
        with get_connection() as conn:   # Prüfabstand überspringen
            conn.execute("UPDATE watches SET checked_at=?", ((datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(),))
        return ws.check_all(CFG)

    core._ha_state["vacuum.krumel_knecht"] = "unavailable"
    assert tick() == 0 and core._calls == []                 # noch offline
    core._ha_state["vacuum.krumel_knecht"] = "docked"
    core._started["v"] = False
    assert tick() == 0 and len(core._calls) == 1             # gesendet, aber nicht losgefahren → nochmal
    core._started["v"] = True
    assert tick() == 1 and len(core._calls) == 2             # jetzt gestartet → erledigt + Meldung
    assert ws.active() == []
    with get_connection() as conn:
        text = conn.execute("SELECT text FROM reminders").fetchone()["text"]
    assert "wieder erreichbar" in text and "losgefahren" in text


def test_offline_gives_up_after_three_tries(core):
    from datetime import datetime, timedelta, timezone
    from app.database.db import get_connection
    from app.modules.watches import service as ws
    ws.defer_until_online({"type": "robot_clean", "label": "Krümel Knecht saugen", "name": "Krümel Knecht",
                           "entity_id": "vacuum.krumel_knecht", "segments": [6]}, "Krümel Knecht", None, "x")
    core._started["v"] = False
    fired = 0
    for _ in range(3):
        with get_connection() as conn:
            conn.execute("UPDATE watches SET checked_at=?", ((datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(),))
        fired += ws.check_all(CFG)
    assert fired == 1 and len(core._calls) == 3 and ws.active() == []
    with get_connection() as conn:
        assert "nach 3 Versuchen" in conn.execute("SELECT text FROM reminders").fetchone()["text"]


def test_unknown_condition_does_not_start(core):
    reply = core._try_robot_command("sauge das Wohnzimmer wenn wir weg sind")
    assert core._calls == [] and "kein Roboter losgefahren" in reply


@pytest.mark.parametrize("text,entity", [
    ("Reinige die Küche doppelt", "vacuum.krumel_knecht"),
    ("Sauge das Wohnzimmer.", "vacuum.krumel_knecht"),
    ("Das Schlafzimmer reinigen", "vacuum.carsten_carsten"),
])
def test_chat_reaches_robot_skill(core, monkeypatch, text, entity):
    monkeypatch.setattr(core, "get_status", lambda: {})
    monkeypatch.setattr(core, "preview_chat_prompt", lambda *a, **k: "")
    result = core.chat(text)
    assert "fährt jetzt los" in result["reply"]
    assert [b["entity_id"] for b in core._calls] == [entity]


def test_room_accusative():
    from app.integrations.robot_core import _room_accusative as acc
    assert [acc(x) for x in ("Flur", "Küche", "Wohnzimmer", "Bad", "Hauswirtschaftsraum", "Linas Zimmer", "Lilo")] == \
        ["den Flur", "die Küche", "das Wohnzimmer", "das Bad", "den Hauswirtschaftsraum", "Linas Zimmer", "Lilo"]


def test_karsten_spelling_and_several_rooms(core):
    reply = core._try_robot_command("sage Karsten dass er den Flur das Schlafzimmer und das Badezimmer reinigen soll", "Tobias")
    entity, segments, *_ = _one(core)
    assert entity == "vacuum.carsten_carsten" and sorted(segments) == [1, 2, 5]
    assert reply.startswith("Carsten")


@pytest.mark.parametrize("answer, entity", [("Carsten", "vacuum.carsten_carsten"), ("krümelknecht", "vacuum.krumel_knecht"),
                                            ("den Karsten bitte", "vacuum.carsten_carsten")])
def test_answer_to_robot_question_starts_it(core, monkeypatch, answer, entity):
    monkeypatch.setattr(core, "get_status", lambda: {})
    monkeypatch.setattr(core, "preview_chat_prompt", lambda *a, **k: "")
    assert "welcher soll fahren" in core.chat("kannst du den Flur bitte doppelt reinigen", "Tobias")["reply"]
    assert core._calls == []
    core.chat(answer, "Tobias")
    got, segments, _mode, times = _one(core)
    assert got == entity and segments in ([4], [5]) and times == 2


def test_robot_question_expires_and_is_per_person(core):
    core._try_robot_command("sauge den Flur", "Tobias")
    assert core._try_robot_command("Carsten", "Lina") is None and core._calls == []
    core._robot_choice["tobias"]["at"] -= 600
    assert core._try_robot_command("Carsten", "Tobias") is None and core._calls == []


def _light_fakes(monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider
    switched = []
    monkeypatch.setattr(HomeAssistantProvider, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(HomeAssistantProvider, "execute_light_command", lambda self, q: switched.append(q) or "Licht Arbeitszimmer aus.")
    return switched


def test_light_waits_for_robot_and_fires_later(core, monkeypatch):
    from app.modules.watches import service as ws
    switched = _light_fakes(monkeypatch)
    reply = core._try_light_command("schalte bitte das Licht im Arbeitszimmer aus wenn Carsten fertig ist mit seiner Reinigung", "Tobias")
    assert switched == []
    assert reply == "Okay, sobald Carsten fertig ist, schalte ich das Licht im Arbeitszimmer aus. Du findest das unter Aufträge."
    [w] = ws.active()
    assert w["kind"] == "entity" and w["params"]["entity_id"] == "vacuum.carsten_carsten"
    assert w["params"]["action"]["command"] == "schalte bitte das Licht im Arbeitszimmer aus"

    class _HA:
        def __init__(self, state):
            self.state = state

        def get_state(self, e):
            return {"state": self.state}
    ws.check_all(config={}, ha=_HA("cleaning"))
    assert switched == []
    ws.check_all(config={}, ha=_HA("docked"))
    assert switched == ["schalte bitte das Licht im Arbeitszimmer aus"]
    from app.database.db import get_connection
    with get_connection() as conn:
        text = conn.execute("SELECT text FROM reminders ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert text == "Carsten ist jetzt fertig – ich habe das Licht im Arbeitszimmer ausgeschaltet."


def test_light_condition_never_switches_now(core, monkeypatch):
    import sys
    switched = _light_fakes(monkeypatch)
    assert "nichts geändert" in core._try_light_command("mach das Licht im Flur aus wenn ich ins Bett gehe", "Tobias")
    monkeypatch.setattr(sys.modules[__name__], "ROBOTS", [{**ROBOTS[0]}, {**ROBOTS[1], "state": "docked"}])
    assert "nächste Reinigung beendet hat, schalte ich Licht im Flur aus" in core._try_light_command(
        "Licht im Flur aus sobald Carsten fertig ist", "Tobias")
    assert switched == []


def test_light_watch_waits_until_robot_worked(core, monkeypatch):
    from app.modules.watches import service as ws
    switched = _light_fakes(monkeypatch)
    core._try_light_command("Licht im Flur aus sobald Carsten fertig ist", "Tobias")

    class _HA:
        state = "docked"

        def get_state(self, e):
            return {"state": self.state}
    ha = _HA()
    ws.check_all(config={}, ha=ha)          # steht noch an der Station: nicht gleich schalten
    ha.state = "cleaning"
    ws.check_all(config={}, ha=ha)
    assert switched == []
    ha.state = "docked"
    ws.check_all(config={}, ha=ha)
    assert switched == ["Licht im Flur aus"]


def test_doppelten_reinigung_means_two_cycles(core):
    core._try_robot_command("schicke Carsten bitte ins Bad zur doppelten Reinigung", "Tobias")
    assert _one(core)[3] == 2


def test_own_battery_is_not_the_car(core):
    assert core._try_vehicle_query("Wie ist dein Akkustand?") is None
    assert core.BATTERY_QUESTION_PATTERN.search("Wie ist dein Akkustand?")


# ── 22.12.: „die Küche muss gesaugt werden“ → „Du müsstest die Küche selbst saugen“ ──

@pytest.fixture
def people(core, monkeypatch):
    core._robot_choice.clear()
    monkeypatch.setattr(type(core), "_person_names", staticmethod(lambda: ["Tobias", "Martina", "Lina", "Jonas"]))
    return core


@pytest.mark.parametrize("text,expect", [
    ("die Küche muss gesaugt werden", ("vacuum.krumel_knecht", [7], "sweeping", 1)),
    ("die Küche muss doppelt gereinigt werden", ("vacuum.krumel_knecht", [7], "sweeping_and_mopping", 2)),
    ("die Küche muss doppelt geputzt werden", ("vacuum.krumel_knecht", [7], "sweeping_and_mopping", 2)),
    ("das Schlafzimmer müsste mal wieder gesaugt werden", ("vacuum.carsten_carsten", [2], "sweeping", 1)),
    ("das Bad könnte mal gewischt werden", ("vacuum.carsten_carsten", [1], "mopping", 1)),
    ("im Wohnzimmer muss gesaugt und gewischt werden", ("vacuum.krumel_knecht", [6], "sweeping_and_mopping", 1)),
    ("die Küche bitte staubsaugen", ("vacuum.krumel_knecht", [7], "sweeping", 1)),
    ("mach bitte die Küche sauber", ("vacuum.krumel_knecht", [7], "sweeping_and_mopping", 1)),
    ("ich möchte, dass das Esszimmer gesaugt wird", ("vacuum.krumel_knecht", [5], "sweeping", 1)),
    ("kannst du nicht mal die Küche saugen", ("vacuum.krumel_knecht", [7], "sweeping", 1)),
    ("der Saugroboter soll die Küche wischen", ("vacuum.krumel_knecht", [7], "mopping", 1)),
    ("gekrümelknecht bitte in die Küche um zu saugen", ("vacuum.krumel_knecht", [7], "sweeping", 1)),
    ("starte die Reinigung im Bad", ("vacuum.carsten_carsten", [1], "sweeping_and_mopping", 1)),
    ("saug bitte unter dem Tisch im Esszimmer", ("vacuum.krumel_knecht", [5], "sweeping", 1)),
])
def test_wish_without_robot_name_starts(people, text, expect):
    assert "fährt jetzt los" in (people._try_robot_command(text, "Tobias") or "")
    assert _one(people) == expect


@pytest.mark.parametrize("text", [
    "die Küche muss nicht gesaugt werden", "bitte die Küche nicht saugen", "ich putze gerade die Küche",
    "wir saugen gleich das Wohnzimmer", "Carsten hat das Bad gesaugt", "ich habe die Küche gesaugt",
    "die Fenster in der Küche müssen geputzt werden", "putz mal die Dusche im Bad", "Jonas soll die Küche saugen",
    "die Küche wurde heute schon gewischt", "in der Küche ist es schön", "was soll ich in der Küche kochen",
    "Krümel ist in der Küche", "die Küche ist sauber", "lass uns in der Küche essen", "wir machen Pause in der Küche",
    "die Treppe muss gesaugt werden", "ich soll nach Hause kommen", "mir fallen die Haare aus", "schick Martina eine Nachricht",
])
def test_nothing_drives_and_nothing_is_offered(people, text):
    assert people._try_robot_command(text, "Tobias") is None
    assert people._calls == [] and people._robot_choice.get("tobias") is None


@pytest.mark.parametrize("text,question,expect", [
    ("ich muss noch die Küche saugen", "Soll Krümel Knecht die Küche saugen?", ("vacuum.krumel_knecht", [7], "sweeping", 1)),
    ("im Bad liegen überall Krümel", "Soll Carsten das Bad saugen und wischen?", ("vacuum.carsten_carsten", [1], "sweeping_and_mopping", 1)),
    ("die Küche ist total dreckig", "Soll Krümel Knecht die Küche saugen und wischen?", ("vacuum.krumel_knecht", [7], "sweeping_and_mopping", 1)),
    ("die Küche ist nicht mehr sauber", "Soll Krümel Knecht die Küche saugen und wischen?", ("vacuum.krumel_knecht", [7], "sweeping_and_mopping", 1)),
    ("die Küche muss doppelt", "Soll Krümel Knecht die Küche in zwei Durchgängen saugen und wischen?", ("vacuum.krumel_knecht", [7], "sweeping_and_mopping", 2)),
    ("muss die Küche mal wieder gesaugt werden?", "Soll Krümel Knecht die Küche saugen?", ("vacuum.krumel_knecht", [7], "sweeping", 1)),
])
def test_unclear_wish_is_offered_and_yes_starts(people, text, question, expect):
    assert people._try_robot_command(text, "Tobias") == question
    assert people._calls == []
    assert "fährt jetzt los" in people._try_robot_command("ja bitte", "Tobias")
    assert _one(people) == expect


def test_offer_is_dropped_by_any_other_answer(people):
    people._try_robot_command("die Küche ist dreckig", "Tobias")
    assert people._try_robot_command("nein danke", "Tobias") is None
    assert people._try_robot_command("ja", "Tobias") is None and people._calls == []


def test_robot_without_room_asks_and_continues(people):
    assert people._try_robot_command("schicke Karsten", "Tobias") == "Welche Räume soll Carsten reinigen?"
    assert "Carsten fährt jetzt los" in people._try_robot_command("ins Schlafzimmer", "Tobias")
    assert _one(people)[:2] == ("vacuum.carsten_carsten", [2])


def test_wrong_robot_for_room_offers_the_right_one(people):
    assert people._try_robot_command("schicke Karsten in die Küche zum Saugen", "Tobias") == \
        "Carsten kann die Küche nicht reinigen. Soll Krümel Knecht das übernehmen?"
    people._try_robot_command("ja", "Tobias")
    assert _one(people) == ("vacuum.krumel_knecht", [7], "sweeping", 1)


def test_open_chore_is_not_booked_as_done():
    from app.brain.tool_select import wanted
    assert "hausaufgabe_erledigt" not in wanted("die Treppe müsste mal gesaugt werden")
    assert "hausaufgabe_erledigt" in wanted("Jonas hat die Treppe gesaugt")


@pytest.mark.parametrize("text,cmd", [("schick Carsten nach Hause", "return_to_base"), ("Krümelknecht stopp", "stop"),
                                      ("Carsten soll Pause machen", "pause")])
def test_steering_named_robot(people, monkeypatch, text, cmd):
    from app.services.robot_service import RobotService
    sent = []
    monkeypatch.setattr(RobotService, "command", lambda self, e, c: sent.append(c) or {"ok": True})
    assert people._try_robot_command(text, "Tobias")
    assert sent == [cmd] and people._calls == []


@pytest.mark.parametrize("text,search", [("wer sind denn wir?", False), ("wer sind wir eigentlich", False), ("wer ist mein Chef", False),
                                         ("wer ist Olaf Scholz", True), ("was ist ein Quasar", True), ("wer war Willy Brandt", True)])
def test_who_are_we_is_no_web_search(temp_db, text, search):
    from app.search.providers.wikipedia import WikipediaProvider
    from app.search.service import SearchService
    assert SearchService().needs_search(text) is search
    assert WikipediaProvider().can_handle(text) is search


@pytest.mark.parametrize("offer", ["die Küche ist dreckig", "saug den Flur"])
@pytest.mark.parametrize("text, cmd", [("Carsten, mach Pause", "pause"), ("Carsten soll nach Hause", "return_to_base"), ("Carsten stopp", "stop")])
def test_steering_is_no_answer_to_the_offer(core, monkeypatch, offer, text, cmd):
    """30.12.2026: „Willi, mach Pause“ nach „Soll Willi die Küche saugen?“ schickte ihn los."""
    from app.services.robot_service import RobotService
    done = []
    monkeypatch.setattr(RobotService, "command", lambda self, e, c, *a, **k: done.append((e, c)) or {})
    assert core._try_robot_command(offer).endswith("?")
    core._try_robot_command(text)
    assert done == [("vacuum.carsten_carsten", cmd)] and not core._calls
