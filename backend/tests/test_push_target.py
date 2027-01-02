"""Ein Tippen auf den Push führt in den passenden Bereich."""
from __future__ import annotations

import sys
import types

import pytest

from app.services import push_target as T

CFG = {"robots": {"selected_entities": ["vacuum.willi"]}, "pv": {"sensors": {"power": "sensor.pv"}}, "lights": {"selected_entities": ["switch.lampe"]},
       "vehicles": {"enabled": True, "items": [{"id": "z", "label": "Zoe", "enabled": True, "battery_entity": "sensor.zoe_akku"}]}}


@pytest.mark.parametrize("entity,area", [
    ("vacuum.willi", "robots"), ("sensor.willi_fehler", "robots"), ("lawn_mower.max", "robots"), ("waste", "waste"), ("calendar", "calendar"), ("chores", "chores"), ("pv", "pv"),
    ("sensor.pv", "pv"), ("fuel", "fuel"), ("month_report", "report"), ("severe_weather", "start"), ("sensor.zoe_akku", "vehicles"), ("switch.lampe", "lights"),
    ("binary_sensor.tor", ""), ("habit", ""), ("watch:3", ""), (None, "")])
def test_area(monkeypatch, entity, area):
    from app.services import equipment
    monkeypatch.setattr(equipment, "config", lambda: CFG)
    assert T.area(entity) == area
    assert T.data(entity) == {"open": "chat", **({"area": area} if area else {})}


def test_question_is_sent_without_system_notification(monkeypatch):
    """Nur dann kann die App Knöpfe zeigen; alle anderen Pushs bleiben, wie sie sind."""
    from app.services import push_service
    got = []
    fake = types.SimpleNamespace(Message=lambda **k: k, Notification=lambda **k: k, AndroidConfig=lambda **k: k, AndroidNotification=lambda **k: k, send=got.append)
    monkeypatch.setitem(sys.modules, "firebase_admin", types.SimpleNamespace(messaging=fake))
    monkeypatch.setattr(push_service, "_get_firebase_app", lambda: None)
    monkeypatch.setattr(push_service, "tokens_for", lambda _p: ["t"])
    push_service.send_notification("A", "B", data={"open": "chat", "say": "[]"})
    push_service.send_notification("A", "B", data={"open": "chat"})
    assert got[0]["notification"] is None and got[0]["data"]["title"] == "A" and got[0]["data"]["body"] == "B"
    assert got[1]["notification"] == {"title": "A", "body": "B"} and "title" not in got[1]["data"]


def test_list_behind_the_bell_knows_the_area(temp_db):
    """Auch unterwegs: Der hochgeladene Stand trägt den Bereich mit."""
    from app.modules.sync import erika_relay
    from app.services.notification_service import NotificationService
    svc = NotificationService()
    for eid in ("waste", "camera.hof", "vehicle_doors", None):
        svc.create_quiet_note("Text", entity_id=eid)
    want = {"waste": "waste", "camera.hof": "cameras", "vehicle_doors": "vehicles", None: ""}
    assert {n["entity_id"]: n["area"] for n in svc.list_notifications()} == want
    assert {n["entity_id"]: n["area"] for n in erika_relay._notifications_snapshot()["notifications"]} == want
