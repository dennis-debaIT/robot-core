from datetime import datetime, timedelta, timezone

from app.database.db import get_connection
from app.modules.threads import calendar_followup as CF
from app.modules.threads import service as ts

NOW = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)


def ev(title, start_h_ago, end_h_ago, uid=None):
    return {"summary": title, "uid": uid or title,
            "start": {"dateTime": (NOW - timedelta(hours=start_h_ago)).isoformat()},
            "end": {"dateTime": (NOW - timedelta(hours=end_h_ago)).isoformat()}}


class Prov:
    def __init__(self, events):
        self.events, self.paths = events, []

    def list_calendars(self):
        return [{"entity_id": e} for e in self.events]

    def _get(self, path):
        self.paths.append(path)
        return self.events.get(path.split("?")[0].split("/calendars/")[1], [])


def _persons():
    now = NOW.isoformat()
    with get_connection() as conn:
        for name in ("Dennis", "Nela", "Christin"):
            conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES (?,?,?)", (name, now, now))
        ids = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM persons")}
        for name, cal in (("Dennis", "calendar.dennis"), ("Christin", "calendar.familie"), ("Nela", "calendar.familie")):
            conn.execute("INSERT INTO person_profile_facts(person_id, trait_type, value, created_at, updated_at)"
                         " VALUES (?,?,?,?,?)", (ids[name], "write_calendar_entity", cal, now, now))


def test_due_events_skip_routine_allday_long_and_future():
    events = [ev("Zahnarzt", 2, 1), ev("Arbeit", 9, 1), ev("Training", 1, -1), ev("Konferenz", 30, 2),
              {"summary": "Weihnachten", "start": {"date": "2026-12-20"}, "end": {"date": "2026-12-21"}},
              ev("Friseur", 10, 7)]
    assert [e["summary"] for e in CF.due_events(events, NOW)] == ["Zahnarzt"]


def test_tick_creates_once_for_owner_or_named_person(temp_db):
    _persons()
    prov = Prov({"calendar.dennis": [ev("Zahnarzt", 2, 1)],
                 "calendar.familie": [ev("Nela Handballspiel", 3, 1), ev("Elternabend", 3, 2)]})
    assert CF.tick(NOW, prov, force=True) == 2
    assert [t["question"] for t in ts.open_for("Dennis")] == ["Wie war es beim Zahnarzt?"]
    assert [t["text"] for t in ts.open_for("Nela")] == ["Nela Handballspiel"]
    assert ts.open_for("Christin") == []          # gemeinsamer Kalender ohne Namen → niemand
    assert CF.tick(NOW + timedelta(minutes=40), prov) == 0   # schon gesehen
    assert CF.tick(NOW + timedelta(minutes=5), prov) == 0    # zu früh, nicht einmal abgefragt


def test_tick_respects_optout(temp_db):
    _persons()
    ts.set_person_enabled("Dennis", False)
    assert CF.tick(NOW, Prov({"calendar.dennis": [ev("Zahnarzt", 2, 1)]}), force=True) == 0


def test_only_appointments_worth_asking(temp_db):
    """25.12.2026: „Wie ist es gelaufen: NDR1 NS | Hitquiz?“ und „… Nägel?“"""
    from app.modules.threads import worth
    q = lambda t, **k: worth.event_question({"summary": t, **k})  # noqa: E731
    for title in ("NDR1 NS | Hitquiz", "NJOY - Mashup", "Radio Hamburg - Wetter schätzen", "Konzert im Radio", "Handwerker", "Paket abholen", "Zahnarzt (abgesagt)", ""):
        assert q(title) is None, title
    assert q("Physiotherapie", rrule="FREQ=WEEKLY") is None and q("Friseur", recurrence_id="1") is None
    assert q("Nägel") == "Wie sind deine Nägel geworden?" and q("Mia Kinderarzt").startswith("Wie war dein Arzttermin")
    assert q("Abendessen mit Tom") and q("Weihnachtsfeier") == "Wie war die Feier?" and q("U7 Kinderarzt")
