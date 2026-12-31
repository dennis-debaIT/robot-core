"""Folgefragen auf Roboter-Meldungen (24.12.2026: „was für einen Fehler?“ beantwortete Erika mit ihrem eigenen Akku)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from importlib import import_module
from types import SimpleNamespace

import pytest

follow = import_module("app.skills.009_robot_followup")
own = import_module("app.skills.010_runtime_question")
HINT = "Die Reinigungsaufgabe ist abgeschlossen, bitte das Wischpad reinigen. Bitte reinigen Sie das Waschbrett rechtzeitig."


def _states(error="clean_mop_pad", desc=HINT):
    at = "2026-12-24T19:33:00+00:00"
    s = lambda e, v, **a: {"entity_id": e, "state": v, "attributes": a, "last_changed": at}  # noqa: E731
    return [s("vacuum.putz_blitz", "docked", friendly_name="Putz Blitz", battery_level=62), s("sensor.putz_blitz_state", "drying"),
            s("sensor.putz_blitz_error", error, description=desc), s("sensor.putz_blitz_status", "charging"),
            s("vacuum.berta", "cleaning", friendly_name="Berta", battery_level=80), s("sensor.berta_state", "sweeping"),
            s("sensor.berta_error", "no_error", description="Kein Fehler")]


@pytest.fixture
def core(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.services.homeassistant_service import HomeAssistantService as H
    c = RobotCore()
    c.states = _states()
    monkeypatch.setattr(H, "get_states", lambda self, *a, **k: c.states)
    return c


def _ctx(core, text):
    return SimpleNamespace(message=text, captured=text, person_name="Alex", core=core, client_id=None)


def _notice(entity, message="Meldung", minutes=7):
    from app.database.db import get_connection
    at = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
    with get_connection() as conn:
        n = conn.execute("INSERT INTO notifications(message, entity_id, read, created_at) VALUES (?,?,0,?)", (message, entity, at)).lastrowid
        conn.execute("INSERT INTO chat_feed(title, message, kind, notification_id, created_at) VALUES ('',?,'notice',?,?)", (message, n, at))


def _said(text, minutes=1):
    from app.database.db import get_connection
    with get_connection() as conn:
        conn.execute("INSERT INTO conversation_messages(role, person_name, message, created_at) VALUES ('assistant','Alex',?,?)",
                     (text, (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()))


@pytest.mark.parametrize("text", ["was für einen Fehler? wie ist der Status?", "Was für ein Fehler?", "Wie ist der Status?", "was ist denn los?", "Was hat er denn?", "warum?"])
@pytest.mark.parametrize("entity", ["vacuum.putz_blitz", "sensor.putz_blitz_status"])
def test_question_after_notice_means_the_robot(core, text, entity):
    _notice(entity)
    reply = follow._handle(_ctx(core, text))[0]
    assert "Putz Blitz trocknet das Wischpad (62 % Akku). " in reply and ("Kein Fehler, nur eine Statusmeldung." in reply) == ("Fehler" in text) and "Waschbrett" in reply
    assert own._handle(_ctx(core, text))[0] is None


def test_what_to_do_gives_the_text_of_the_device(core):
    _notice("vacuum.putz_blitz")
    assert "Reinigungsaufgabe ist abgeschlossen" in follow._handle(_ctx(core, "Was muss ich tun?"))[0]


def test_fault_question_skips_other_notices(core):
    _notice("vacuum.putz_blitz", minutes=9)
    _notice("fuel", minutes=3)
    assert "Putz Blitz" in follow._handle(_ctx(core, "Was für ein Fehler?"))[0]
    assert follow._handle(_ctx(core, "Wie ist der Status?"))[0] is None
    assert own._handle(_ctx(core, "Wie ist der Status?"))[0] is None


def test_real_fault_and_gone_fault(core):
    _notice("vacuum.putz_blitz")
    core.states = _states("side_brush", "Bitte prüfen Sie die Bürste.")
    assert follow._handle(_ctx(core, "Was für ein Fehler?"))[0] == "Putz Blitz meldet einen Fehler: Seitenbürste klemmt (62 % Akku)."
    core.states = _states("neuer_code", "Die Räder sind blockiert. Bitte prüfen.")
    assert "Die Räder sind blockiert (62" in follow._handle(_ctx(core, "Was für ein Fehler?"))[0]
    core.states = _states("no_error", "Kein Fehler")
    assert follow._handle(_ctx(core, "Was für ein Fehler?"))[0].startswith("Im Moment meldet er keinen Fehler mehr.")
    assert follow._handle(_ctx(core, "warum?"))[0] is None


def test_named_robot(core):
    for t in ("Was hat Putz Blitz?", "Status von Putz Blitz", "Was für einen Fehler hat der Putz Blitz?"):
        assert "Waschbrett" in follow._handle(_ctx(core, t))[0]
    assert follow._handle(_ctx(core, "Was macht Berta?"))[0] == "Berta saugt gerade (80 % Akku)."
    assert follow._handle(_ctx(core, "Sag Bescheid, wenn Berta einen Fehler hat"))[0] is None


def test_follow_up_to_an_answer(core):
    _said("Berta saugt gerade (80 % Akku).")
    assert "Berta" in follow._handle(_ctx(core, "Wie ist der Status?"))[0]


def test_other_topics_stay_free(core):
    _notice("vacuum.putz_blitz")
    for t in ("Wie ist der Status der Waschmaschine?", "Wie ist dein Status?", "Was ist los in der Welt?", "Wie wird das Wetter?", "Ich habe einen Fehler gemacht"):
        assert follow._handle(_ctx(core, t))[0] is None
    _said("Gern geschehen.")
    assert follow._handle(_ctx(core, "Wie ist der Status?"))[0] is None


def test_own_state_only_when_meant(core):
    for t in ("Wie ist dein Status?", "Wie ist der Status?", "Status", "Erika, wie ist die Lage?"):
        assert "Ich bin" in own._handle(_ctx(core, t))[0]
    for t in ("Wie ist der Status der Waschmaschine?", "Wie ist die Lage in der Ukraine?", "Was für ein Fehler? Wie ist der Status?", "Status vom Auto"):
        assert own._handle(_ctx(core, t))[0] is None


def test_notice_names_the_cause(core, monkeypatch):
    from app.services.insight_service import InsightService
    svc = InsightService()
    monkeypatch.setattr(svc, "_llm_narrate", lambda *a, **k: "Der Putz Blitz hat einen Fehler gemeldet und braucht eine kleine Pause.")
    said = [r["message"] for r in svc._check_robot_status({})]
    assert len(said) == 1 and "Putz Blitz" in said[0] and "Das Waschbrett für das Wischpad sollte gereinigt werden" in said[0]


def test_status_note_is_no_error(core):
    from app.services.robot_service import RobotService
    svc = RobotService()
    robot = next(r for r in svc.list_robots() if r["name"] == "Putz Blitz")
    assert robot["state"] == "drying" and svc._severity_for_state(robot["entity_id"], "clean_mop_pad") == "ok"
    assert svc._severity_for_state(robot["entity_id"], "side_brush") == "error"


def test_worries_after_a_status_note(core):
    _notice("vacuum.putz_blitz")
    assert follow._handle(_ctx(core, "Muss ich mir Sorgen machen?"))[0].startswith("Kein Fehler, nur eine Statusmeldung.")


def test_and_the_other_one(core):
    _said("Putz Blitz trocknet das Wischpad (62 % Akku).")
    assert follow._handle(_ctx(core, "Und Berta?"))[0] == "Berta saugt gerade (80 % Akku)."
    assert follow._handle(_ctx(core, "Und morgen?"))[0] is None
    _said("Berta hat morgen Geburtstag.", 0)
    assert follow._handle(_ctx(core, "Und Putz Blitz?"))[0] is None


def test_order_with_pronoun_keeps_the_robot(core, monkeypatch):
    got = []
    monkeypatch.setattr(core, "_try_robot_command", lambda t, p=None: got.append(t) or "ok")
    _notice("vacuum.putz_blitz")
    for t in ("Kannst du ihn wieder losschicken?", "Schick ihn nach Hause", "Stopp ihn bitte"):
        assert follow._handle(_ctx(core, t))[0] == "ok"
    assert got == ["Kannst du Putz Blitz wieder losschicken?", "Schick Putz Blitz nach Hause", "Stopp Putz Blitz bitte"]
    for t in ("Kannst du ihn anrufen?", "Schick ihn los, wenn wir weg sind", "Ich mag ihn", "Hast du ihn gestartet?"):
        follow._handle(_ctx(core, t))
    assert len(got) == 3


def test_pronoun_without_robot_stays_free(core, monkeypatch):
    monkeypatch.setattr(core, "_try_robot_command", lambda *a: pytest.fail("kein Roboter gemeint"))
    _notice("fuel")
    assert follow._handle(_ctx(core, "Kannst du ihn wieder starten?"))[0] is None


@pytest.mark.parametrize("error,desc,pushes", [("clean_mop_pad", HINT, 0), ("side_brush", "Bitte prüfen Sie die Bürste.", 1)])
def test_status_note_comes_without_push(core, monkeypatch, error, desc, pushes):
    from app.database.db import get_connection
    from app.services.insight_service import InsightService
    core.states = _states(error, desc)
    svc, sent = InsightService(), []
    monkeypatch.setattr(svc, "_llm_narrate", lambda *a, **k: None)
    monkeypatch.setattr(svc.notifications, "_send_push", lambda *a, **k: sent.append(a))
    for entry in svc._check_robot_status({}):
        (svc.notifications.create_quiet_note if entry.get("note") else svc.notifications.create_manual_notification)(
            entry["message"], entity_id=entry["entity_id"], title=entry["title"])
    with get_connection() as conn:
        row = conn.execute("SELECT read, silent FROM notifications").fetchone()
        assert conn.execute("SELECT COUNT(*) AS n FROM chat_feed").fetchone()["n"] == 1
    assert len(sent) == pushes and (pushes or (row["read"], row["silent"]) == (1, 1))


# ── „er“ nach einer Auskunft über den Saugroboter (28.12.2026) ──────────────

@pytest.fixture
def busy(core, monkeypatch):
    from app.modules.robots.eta import EtaService
    core.states.append({"entity_id": "sensor.berta_current_room", "state": "Flur", "attributes": {}, "last_changed": "2026-12-24T19:33:00+00:00"})
    left = {"available": True, "remaining_min": 12, "finish_at": "2026-12-24T20:45:00+01:00",
            "rooms": [{"room": "Bad", "status": "done"}, {"room": "Flur", "status": "current"}, {"room": "Küche", "status": "open"}]}
    monkeypatch.setattr(EtaService, "eta", lambda self, eid, *a, **k: left if eid == "vacuum.berta" else {"available": False, "reason": "not_running"})
    return core


def test_status_names_room_and_time(busy):
    said = follow._handle(_ctx(busy, "Was macht Berta gerade?"))[0]
    assert "Jetzt macht er den Flur, noch etwa 12 Minuten (fertig gegen " in said


@pytest.mark.parametrize("text, want", [("welchen Raum reinigt er gerade", "macht gerade den Flur"), ("Wo ist er gerade?", "macht gerade den Flur"), ("in welchem Raum ist er", "macht gerade den Flur"),
                                        ("wie lange braucht er denn noch", "noch etwa 12 Minuten"), ("wie lange noch?", "noch etwa 12 Minuten"), ("Wann ist er fertig?", "noch etwa 12 Minuten"),
                                        ("welche Räume fehlen noch", "Danach kommt noch Küche"), ("welche Räume hat er schon gemacht", "schon fertig mit: Bad")])
def test_he_means_the_robot(busy, text, want):
    _said("Berta saugt gerade (80 % Akku).")
    assert want in (follow._handle(_ctx(busy, text))[0] or "")


@pytest.mark.parametrize("said, text", [("Dein Termin ist um 14 Uhr.", "wie lange braucht er denn noch"), ("Der Timer läuft.", "wie lange noch?"), ("Berta saugt gerade.", "wie lange braucht das Hähnchen noch"),
                                        ("Jonas ist in der Schule.", "Wo ist er gerade?")])
def test_he_is_someone_else(busy, said, text):
    _said(said)
    assert not follow._handle(_ctx(busy, text))[0]


def test_model_gets_the_robot_line_for_he(busy):
    from app.brain import compact_prompt
    assert compact_prompt._robot_meant("was fehlt ihm noch", "Berta saugt gerade.") and not compact_prompt._robot_meant("was fehlt ihm noch", "Jonas ist krank.")
    from app.modules.robots import context
    from app.services import equipment
    line = context.situation_line(equipment.config()) or ""
    assert "Berta putzt gerade (Flur), noch ca. 12 Min" in line


def test_which_room_without_talk_before(busy):
    """31.12.2026: „welchen Raum reinigt er gerade“ ohne Vorgeschichte ging in die Websuche."""
    assert "macht gerade den Flur" in follow._handle(_ctx(busy, "welchen Raum reinigt er gerade"))[0]
    busy.states[0]["state"] = "cleaning"
    said = follow._handle(_ctx(busy, "welchen Raum reinigt er gerade"))[0]
    assert "macht gerade den Flur" in said and "Putz Blitz" in said
    for s in (busy.states[0], busy.states[4]):
        s["state"] = "docked"
    assert follow._handle(_ctx(busy, "welchen Raum reinigt er gerade"))[0] == "Gerade reinigt keiner der Saugroboter."
