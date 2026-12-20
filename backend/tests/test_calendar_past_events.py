"""Kalender-Display: beendete Termine verschwinden, laufende stehen unter „Heute"."""
from __future__ import annotations

from datetime import datetime, timedelta

from app.search.providers import homeassistant as ha


def _data(monkeypatch, events):
    monkeypatch.setattr(ha.HomeAssistantProvider, "get_events_upcoming", lambda self, **kw: events)
    return ha.HomeAssistantProvider().get_display_data()


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S+01:00")


def test_event_ended_after_midnight_is_hidden(monkeypatch):
    now = datetime.now()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = min(now - timedelta(minutes=1), midnight + timedelta(minutes=30))
    if end <= midnight:  # direkt nach Mitternacht: Ende knapp vor jetzt, Start gestern
        end = now - timedelta(seconds=30)
    ev = {"summary": "Weihnachtssingen", "start": {"dateTime": _iso(midnight - timedelta(hours=13, minutes=30))},
          "end": {"dateTime": _iso(end)}}
    d = _data(monkeypatch, [ev])
    assert d["total_count"] == 0 and d["days"] == []


def test_running_event_from_yesterday_shows_under_today(monkeypatch):
    now = datetime.now()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    ev = {"summary": "Messe", "start": {"dateTime": _iso(midnight - timedelta(hours=5))},
          "end": {"dateTime": _iso(now + timedelta(days=2))}}
    allday = {"summary": "Urlaub", "start": {"date": (midnight - timedelta(days=2)).date().isoformat()},
              "end": {"date": (midnight + timedelta(days=3)).date().isoformat()}}
    over = {"summary": "Vorbei", "start": {"date": (midnight - timedelta(days=2)).date().isoformat()},
            "end": {"date": midnight.date().isoformat()}}
    d = _data(monkeypatch, [allday, over, ev])
    [day] = d["days"]
    assert day["label"] == "Heute"
    titles = {e["title"]: e["time"] for e in day["events"]}
    assert titles == {"Urlaub": "Ganztags", "Messe": "läuft"}


def test_todays_and_future_events_unchanged(monkeypatch):
    now = datetime.now()
    tomorrow = (now + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
    ev = {"summary": "Zahnarzt", "start": {"dateTime": _iso(tomorrow)}, "end": {"dateTime": _iso(tomorrow + timedelta(hours=1))}}
    d = _data(monkeypatch, [ev])
    assert d["days"][0]["label"] == "Morgen" and d["days"][0]["events"][0]["time"] == "10:00"
