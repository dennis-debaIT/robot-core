"""Termine auf dem Display und in der App anlegen, ändern und löschen."""
from __future__ import annotations

import pytest

from app.modules.calendar import events as ce
from app.services import app_info as ai

SPORT = {"uid": "s1", "recurrence_id": "s1_20270104", "rrule": "FREQ=WEEKLY;BYDAY=MO", "summary": "Sport",
         "start": {"dateTime": "2027-01-04T18:00:00+01:00"}, "end": {"dateTime": "2027-01-04T19:00:00+01:00"}}
ARZT = {"uid": "a1", "recurrence_id": None, "rrule": None, "summary": "Zahnarzt",
        "start": {"dateTime": "2027-01-05T09:00:00+01:00"}, "end": {"dateTime": "2027-01-05T10:00:00+01:00"}}
KNOWN = {"calendar.google": 3, "calendar.lokal": 7, "calendar.nur_lesen": 0, "calendar.muell": 3}


@pytest.fixture()
def ha(temp_db, monkeypatch):
    from app.services.integration_config_service import IntegrationConfigService
    IntegrationConfigService().update_config({"waste": {"calendar_entity": "calendar.muell"}})
    sent: list[dict] = []
    monkeypatch.setattr(ce, "features", lambda: dict(KNOWN))
    monkeypatch.setattr(ce, "_send", lambda m: sent.append(m))
    monkeypatch.setattr(ce, "push_now", lambda: None)

    class P:
        def _get(self, path):
            return [SPORT, ARZT]
    monkeypatch.setattr(ce, "_provider", P)
    return sent


def _ref(ev, entity="calendar.google", **more):
    return {"entity_id": entity, "uid": ev["uid"], "recurrence_id": ev["recurrence_id"] or "",
            "old_start": ev["start"]["dateTime"], **more}


def _new(**more):
    return {"title": "Zahnarzt", "start": "2027-01-06T11:00:00", "end": "2027-01-06T12:00:00", **more}


def test_create_timed_all_day_and_repeating(ha):
    ce.create({**_new(location=" Neustadt "), "entity_id": "calendar.google"})
    assert ha[0]["event"] == {"dtstart": "2027-01-06T11:00:00+01:00", "dtend": "2027-01-06T12:00:00+01:00",
                              "summary": "Zahnarzt", "location": "Neustadt"}
    ce.create({"title": "Urlaub", "all_day": True, "start": "2027-07-01", "end": "2027-07-14",
               "entity_id": "calendar.google", "repeat": "yearly"})
    assert ha[1]["event"] == {"dtstart": "2027-07-01", "dtend": "2027-07-15", "summary": "Urlaub", "rrule": "FREQ=YEARLY"}


@pytest.mark.parametrize("bad", [
    {"title": " "}, {"start": "bald"}, {"end": "2027-01-06T10:00:00"}, {"end": "2027-01-06T11:00:00"},
    {"entity_id": "calendar.nur_lesen"}, {"entity_id": "calendar.muell"}, {"entity_id": "calendar.fremd"},
    {"entity_id": "../states"}, {"repeat": "FREQ=SECONDLY"}, {"all_day": True, "start": "2027-01-06", "end": "2027-01-05"}])
def test_bad_input_sends_nothing(ha, bad):
    with pytest.raises(ce.CalendarError):
        ce.create({**_new(entity_id="calendar.google"), **bad})
    assert ha == []


def test_change_without_update_support_creates_first_then_deletes(ha):
    ce.update({**_ref(ARZT), **_new()})
    assert [m["type"] for m in ha] == ["calendar/event/create", "calendar/event/delete"]
    assert ha[1] == {"type": "calendar/event/delete", "entity_id": "calendar.google", "uid": "a1"}


def test_failed_create_keeps_old_event(ha, monkeypatch):
    def refuse(m):
        ha.append(m)
        raise ce.CalendarError("nein")
    monkeypatch.setattr(ce, "_send", refuse)
    with pytest.raises(ce.CalendarError):
        ce.update({**_ref(ARZT), **_new()})
    assert [m["type"] for m in ha] == ["calendar/event/create"]


def test_failed_delete_after_create_is_said(ha, monkeypatch):
    def refuse(m):
        if m["type"].endswith("delete"):
            raise ce.CalendarError("nein")
    monkeypatch.setattr(ce, "_send", refuse)
    with pytest.raises(ce.CalendarError, match="alte ließ sich aber nicht entfernen"):
        ce.update({**_ref(ARZT), **_new()})


def test_native_update_and_move_to_other_calendar(ha):
    ce.update({**_ref(ARZT, "calendar.lokal"), **_new()})
    assert [m["type"] for m in ha] == ["calendar/event/update"]
    ha.clear()
    ce.update({**_ref(ARZT, "calendar.lokal"), **_new(new_entity_id="calendar.google")})
    assert [(m["type"], m["entity_id"]) for m in ha] == [("calendar/event/create", "calendar.google"),
                                                         ("calendar/event/delete", "calendar.lokal")]


def test_series_one_future_all(ha):
    ce.delete(_ref(SPORT))
    ce.delete(_ref(SPORT, scope="future"))
    ce.delete(_ref(SPORT, scope="all"))
    base = {"type": "calendar/event/delete", "entity_id": "calendar.google", "uid": "s1"}
    assert ha == [{**base, "recurrence_id": "s1_20270104"},
                  {**base, "recurrence_id": "s1_20270104", "recurrence_range": "THISANDFUTURE"}, base]


def test_series_edit(ha):
    same_day = _new(title="Sport", start="2027-01-04T19:00:00", end="2027-01-04T20:00:00")
    ce.update({**_ref(SPORT), **same_day})
    assert "rrule" not in ha[0]["event"] and "recurrence_range" not in ha[1]       # nur dieser
    ha.clear()
    ce.update({**_ref(SPORT, scope="future"), **same_day})
    assert ha[0]["event"]["rrule"] == "FREQ=WEEKLY;BYDAY=MO" and ha[1]["recurrence_range"] == "THISANDFUTURE"
    ha.clear()
    ce.update({**_ref(SPORT, scope="future"), **_new(title="Sport")})             # Montag → Mittwoch
    assert ha[0]["event"]["rrule"] == "FREQ=WEEKLY"
    with pytest.raises(ce.CalendarError):
        ce.update({**_ref(SPORT, scope="all"), **same_day})


@pytest.mark.parametrize("rule", ["FREQ=WEEKLY;BYDAY=MO,WE", "FREQ=MONTHLY;BYDAY=1MO", "FREQ=WEEKLY;COUNT=5;BYDAY=MO", ""])
def test_series_that_cannot_move_changes_nothing(ha, monkeypatch, rule):
    monkeypatch.setitem(SPORT, "rrule", rule)
    with pytest.raises(ce.CalendarError):
        ce.update({**_ref(SPORT, scope="future"), **_new()})
    assert ha == []


def test_changed_meanwhile_or_unreachable_changes_nothing(ha, monkeypatch):
    for bad in ({"uid": "x"}, {"old_start": "2027-01-05T08:00:00+01:00"}, {"uid": ""}, {"entity_id": "calendar.nur_lesen"}):
        with pytest.raises(ce.CalendarError):
            ce.delete({**_ref(ARZT), **bad})

    class Down:
        def _get(self, path):
            return None
    monkeypatch.setattr(ce, "_provider", Down)
    with pytest.raises(ce.CalendarError, match="antwortet"):
        ce.delete(_ref(ARZT))
    assert ha == []


def test_app_actions_and_readable_errors(ha):
    assert ai.action("calendar_save", "Tobias", {**_new(), "entity_id": "calendar.google"})["ok"]
    assert ai.action("calendar_update", "Tobias", {**_ref(ARZT), **_new()})["ok"]
    assert ai.action("calendar_delete", "Tobias", _ref(ARZT))["ok"]
    with pytest.raises(ai.AppInfoError, match="Titel"):
        ai.action("calendar_save", "Tobias", {"entity_id": "calendar.google"})


def test_events_carry_what_editing_needs(temp_db):
    r = ce.ref(SPORT, "calendar.google", KNOWN)
    assert r == {"entity_id": "calendar.google", "uid": "s1", "recurrence_id": "s1_20270104", "repeats": True, "editable": True, "remind": None, "people": []}
    assert not ce.ref(ARZT, "calendar.nur_lesen", KNOWN)["editable"]
    assert not ce.ref({**ARZT, "uid": None}, "calendar.google", KNOWN)["editable"]


def test_real_websocket_round_trip(temp_db, monkeypatch):
    """Anmeldung, Befehl und Ablehnung über eine echte Verbindung, auch aus einer laufenden Ereignisschleife."""
    import asyncio
    import json

    import websockets
    got: list[dict] = []

    async def server(ws, *_):
        await ws.send(json.dumps({"type": "auth_required"}))
        assert json.loads(await ws.recv())["access_token"] == "t"
        await ws.send(json.dumps({"type": "auth_ok"}))
        msg = json.loads(await ws.recv())
        got.append(msg)
        ok = msg["uid"] == "gut"
        await ws.send(json.dumps({"id": msg["id"], "type": "result", "success": ok, "error": None if ok else {"code": "not_supported"}}))

    async def run():
        async with websockets.serve(server, "127.0.0.1", 0) as s:
            port = s.sockets[0].getsockname()[1]
            monkeypatch.setattr(ce, "_provider", lambda: type("P", (), {"_token": "t", "_base_url": f"http://127.0.0.1:{port}"})())
            await asyncio.to_thread(ce._send, {"type": "calendar/event/delete", "uid": "gut"})
            with pytest.raises(ce.CalendarError, match="lässt das nicht zu"):
                await asyncio.to_thread(ce._send, {"type": "calendar/event/delete", "uid": "schlecht"})
    asyncio.run(run())
    assert [m["uid"] for m in got] == ["gut", "schlecht"]
    monkeypatch.setattr(ce, "_provider", lambda: type("P", (), {"_token": "t", "_base_url": "http://127.0.0.1:1"})())
    with pytest.raises(ce.CalendarError, match="nicht geantwortet"):
        ce._send({"type": "calendar/event/delete", "uid": "gut"})
