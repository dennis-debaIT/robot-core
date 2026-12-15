"""Roboter-Meldungen: Zwischenstopps nicht als "fertig" melden, Gerätetyp und
Regeltext ans Sprachmodell geben, neutrale Satzvorgaben, deutsche Zustände.

Hintergrund (erika, Dez. 2026): Krümel Knecht fährt pro Raumreinigung einmal
zwischendurch zur Station und putzt ~30 s später weiter. Regel "returning →
fertig" meldete das jedes Mal (11 Meldungen am Tag statt 6); das Modell hielt
den Saugroboter für einen Mäher und erfand Fragen/Tipps."""
from datetime import datetime, timedelta, timezone

import pytest

import app.services.notification_service as ns
from app.database.db import get_connection, write_state
from app.services import narration
from app.services.notification_service import NotificationService
from app.services.robot_service import RobotService


class SeqHA:
    """HA-Attrappe mit änderbarem Zustand und optionaler Geräteliste."""

    def __init__(self, state: str, states: list[dict] | None = None):
        self.state = state
        self.states = states or []

    def get_state(self, entity_id):
        return {"state": self.state}

    def get_states(self):
        return self.states


@pytest.fixture()
def no_push(monkeypatch):
    monkeypatch.setattr("app.services.push_service.send_notification", lambda **kw: 1)
    monkeypatch.setattr(NotificationService, "_llm_message", staticmethod(lambda *a, **kw: None))


def _rule(svc, target="returning"):
    svc.create_rule({
        "label": "Krümel Knecht fertig", "entity_id": "sensor.krumel_knecht_status",
        "condition_type": "changed_to", "condition_value": target,
        "message": "Krümel Knecht ist fertig und fährt zurück zur Ladestation.",
        "use_llm": False, "enabled": True,
    })
    with get_connection() as conn:
        return conn.execute("SELECT id FROM notification_rules").fetchone()["id"]


def _age_pending(rule_id, seconds):
    with get_connection() as conn:
        since = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()
        write_state(conn, ns.PENDING_PREFIX + str(rule_id), {"since": since, "value": "returning"})


def test_intermediate_stop_is_not_announced(temp_db, no_push):
    ha = SeqHA("room_cleaning")
    svc = NotificationService(ha=ha)
    _rule(svc)
    assert svc.check_rules() == []          # putzt
    ha.state = "returning"
    assert svc.check_rules() == []          # wartet erst ab
    ha.state = "charging"
    assert svc.check_rules() == []
    ha.state = "room_cleaning"              # putzt weiter → Zwischenstopp
    assert svc.check_rules() == []
    ha.state = "charging"
    assert svc.check_rules() == []          # auch später keine Meldung
    assert svc.list_notifications() == []


def test_real_finish_is_announced_after_settle_time(temp_db, no_push):
    ha = SeqHA("room_cleaning")
    svc = NotificationService(ha=ha)
    rule_id = _rule(svc)
    svc.check_rules()
    ha.state = "returning"
    assert svc.check_rules() == []
    ha.state = "charging"
    _age_pending(rule_id, ns.RETURN_SETTLE_SECONDS - 30)
    assert svc.check_rules() == []          # noch nicht lange genug
    _age_pending(rule_id, ns.RETURN_SETTLE_SECONDS + 1)
    fired = svc.check_rules()
    assert [f["message"] for f in fired] == ["Krümel Knecht ist fertig und fährt zurück zur Ladestation."]
    assert svc.check_rules() == []          # nur einmal


def test_dropped_stop_does_not_block_real_finish_by_cooldown(temp_db, no_push):
    """Zwischenstopp und echtes Ende liegen manchmal nur wenige Minuten
    auseinander — der verworfene Stopp darf keinen Cooldown auslösen."""
    ha = SeqHA("room_cleaning")
    svc = NotificationService(ha=ha)
    rule_id = _rule(svc)
    svc.check_rules()
    ha.state = "returning"; svc.check_rules()
    ha.state = "room_cleaning"; svc.check_rules()      # verworfen
    ha.state = "returning"; svc.check_rules()          # 1 Minute später: echtes Ende
    ha.state = "charging"
    _age_pending(rule_id, ns.RETURN_SETTLE_SECONDS + 1)
    assert len(svc.check_rules()) == 1


def test_other_states_still_fire_immediately(temp_db, no_push):
    svc = NotificationService(ha=SeqHA("completed"))
    _rule(svc, target="completed")
    assert len(svc.check_rules()) == 1


_STATES = [
    {"entity_id": "vacuum.krumel_knecht", "attributes": {"friendly_name": "Krümel Knecht  Krümel Knecht"}},
    {"entity_id": "vacuum.carsten_carsten", "attributes": {"friendly_name": "Carsten  Carsten"}},
    {"entity_id": "lawn_mower.robert", "attributes": {"friendly_name": "Robert"}},
    {"entity_id": "sensor.krumel_knecht_status", "attributes": {"friendly_name": "Krümel Knecht Status"}},
    {"entity_id": "sensor.carsten_task_status", "attributes": {"friendly_name": "Carsten Aufgabenstatus"}},
    {"entity_id": "sensor.robert_fehler", "attributes": {"friendly_name": "Robert Fehler"}},
    {"entity_id": "sensor.batterie", "attributes": {"friendly_name": "Batterie"}},
]


@pytest.mark.parametrize("entity,expected", [
    ("sensor.krumel_knecht_status", ("Krümel Knecht", "Saugroboter")),
    ("sensor.carsten_task_status", ("Carsten", "Saugroboter")),
    ("sensor.robert_fehler", ("Robert", "Mähroboter")),
    ("lawn_mower.robert", ("Robert", "Mähroboter")),
    ("sensor.batterie", ("", "")),
])
def test_device_info_finds_robot_and_kind(entity, expected):
    assert NotificationService(ha=SeqHA("x", _STATES))._device_info(entity) == expected


def _capture_llm(monkeypatch):
    captured = {}

    class FakeRouter:
        def generate(self, payload, timeout_seconds=15):
            captured.update(payload)
            return {"reply": "Krümel Knecht ist fertig."}

    monkeypatch.setattr("app.brain.llm_client.LLMRouter", FakeRouter)
    return captured


def test_llm_gets_rule_text_and_vacuum_kind(monkeypatch, temp_db):
    captured = _capture_llm(monkeypatch)
    NotificationService._llm_message(
        "Krümel Knecht fertig", "changed_to", "returning", "returning",
        meaning="Krümel Knecht ist fertig und fährt zurück zur Ladestation.",
        device_name="Krümel Knecht", device_kind="Saugroboter",
    )
    system = captured["messages"][0]["content"]
    user = captured["messages"][1]["content"]
    assert "Krümel Knecht ist fertig und fährt zurück zur Ladestation." in user
    assert "Saugroboter" in user and "Saugroboter" in system
    assert "Mähroboter hat z.B. Klingen" not in system
    assert "keine Fragen, Aufforderungen oder Tipps" in user
    assert "'Kehrt zurück'" not in user
    assert any(a in user for a in narration.STATUS_ANGLES)


def test_status_angles_exclude_question_tip_and_weekday():
    joined = " ".join(narration.STATUS_ANGLES)
    for bad in ("Frage", "Tipp", "Wochentag", "Folge für die Familie"):
        assert bad not in joined


@pytest.mark.parametrize("raw,de", [("completed", "Fertig"), ("room_cleaning", "Reinigt Räume"),
                                    ("cleaning", "Reinigt"), ("returning", "Kehrt zurück")])
def test_vacuum_states_are_translated(raw, de):
    assert RobotService(ha=SeqHA("x"))._translate_error_state(raw) == de
