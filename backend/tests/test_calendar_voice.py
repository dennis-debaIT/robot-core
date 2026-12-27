"""Termine per Sprache ändern, Überschneidungen, Vorlauf, Personen und Abfahrt."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from app.modules.calendar import change, departure, events as ce, extras, overlap, reminders

TZ = timezone(timedelta(hours=1))
NOW = datetime(2027, 1, 3, 12, 0, tzinfo=TZ)          # Sonntag


def ev(uid, title, start, end, entity="calendar.google", rid=None, **more):
    kind = "dateTime" if "T" in start else "date"
    tail = "+01:00" if kind == "dateTime" else ""
    return {"uid": uid, "summary": title, "start": {kind: start + tail}, "end": {kind: end + tail}, "recurrence_id": rid,
            "rrule": "FREQ=WEEKLY" if rid else None, "_entity_id": entity, "_calendar": entity, **more}


class Cal:
    """Kalender, der Befehle wirklich ausführt."""
    def __init__(self):
        self.items = [ev("a", "Zahnarzt", "2027-01-05T09:00:00", "2027-01-05T10:00:00"),
                      ev("s", "Sport", "2027-01-05T18:00:00", "2027-01-05T19:00:00", rid="s_0105"),
                      ev("s", "Sport", "2027-01-12T18:00:00", "2027-01-12T19:00:00", rid="s_0112"),
                      ev("f1", "Friseur", "2027-01-06T14:00:00", "2027-01-06T15:00:00"), ev("f2", "Friseur Lina", "2027-01-20T14:00:00", "2027-01-20T15:00:00"),
                      ev("u", "Urlaub", "2027-02-01", "2027-02-08"), ev("r", "Elternabend", "2027-01-07T19:00:00", "2027-01-07T20:00:00", "calendar.lesen")]
        self.sent, self.count = [], 0

    def between(self, first, last):
        return sorted((e for e in self.items if first <= date.fromisoformat(extras.start_of(e)[:10]) <= last), key=extras.start_of)

    def send(self, m):
        self.sent.append(m["type"].rsplit("/", 1)[1])
        if m["type"].endswith("create"):
            e = m["event"]
            kind = "dateTime" if "T" in e["dtstart"] else "date"
            self.count += 1
            self.items.append({"uid": f"n{self.count}", "summary": e["summary"], "start": {kind: e["dtstart"]}, "end": {kind: e["dtend"]}, "recurrence_id": None,
                               "rrule": None, "_entity_id": m["entity_id"], "_calendar": m["entity_id"], "location": e.get("location")})
        else:
            self.items = [e for e in self.items if not (e["uid"] == m["uid"] and (m.get("recurrence_id") in (None, e["recurrence_id"])))]

    def at(self, title):
        return [extras.start_of(e) for e in sorted(self.items, key=extras.start_of) if e["summary"] == title]


@pytest.fixture()
def cal(temp_db, monkeypatch):
    from app.database.db import get_connection
    from app.services import situation_service, time_parse_de
    c = Cal()
    monkeypatch.setattr(situation_service, "local_tz", lambda: TZ)
    monkeypatch.setattr(change, "_now", lambda: NOW)
    monkeypatch.setattr(time_parse_de, "now_local", lambda *a: NOW)      # „Mittwoch“ hing sonst am echten Wochentag
    monkeypatch.setattr(overlap, "between", c.between)
    monkeypatch.setattr(ce, "features", lambda: {"calendar.google": 3, "calendar.lesen": 0})
    monkeypatch.setattr(ce, "_send", c.send)
    monkeypatch.setattr(ce, "push_now", lambda: None)
    monkeypatch.setattr(ce, "_provider", lambda: type("P", (), {"_get": lambda self, path: [e for e in c.items if e["_entity_id"] in path]})())
    with get_connection() as conn:
        for name in ("Tobias", "Martina", "Lina"):
            conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES(?, '2026', '2026')", (name,))
    change._pending.clear(); change._undo.clear(); extras._forget_cache()
    return c


def say(text):
    return change.handle(text, "Tobias")


@pytest.mark.parametrize("text,start", [
    ("Verschieb den Zahnarzt auf Freitag um 10", "2027-01-08T10:00:00+01:00"),
    ("Erika, kannst du den Zahnarzttermin auf Mittwoch verschieben?", "2027-01-06T09:00:00+01:00"),
    ("Verschieb den Zahnarzt auf 11 Uhr", "2027-01-05T11:00:00+01:00"),
    ("Verleg den Zahnarzt um eine Stunde nach hinten", "2027-01-05T10:00:00+01:00"),
    ("Verschieb den Zahnarzt eine Woche später", "2027-01-12T09:00:00+01:00"),
    ("Verschieb den Zahnarzt auf den 19. um halb elf", "2027-01-19T10:30:00+01:00"),
    ("Ändere den Termin Zahnarzt auf den 5.2. um 8 Uhr", "2027-02-05T08:00:00+01:00"),
    ("Verschieb den Zahnarzt auf nächste Woche", "2027-01-05T09:00:00+01:00")])
def test_move(cal, text, start):
    out = say(text)
    assert cal.at("Zahnarzt") == [start], out
    assert out.startswith("Verschoben: " if start != "2027-01-05T09:00:00+01:00" else "Zahnarzt steht schon")


def test_weekday_means_the_week_of_the_event(cal):
    assert "Freitag, 22.1." in say("Verschieb Friseur Lina auf Freitag")


def test_move_series_only_once_and_undo(cal):
    out = say("Verschieb den Sport auf 20 Uhr")
    assert "nur dieser eine Termin der Serie" in out and cal.at("Sport") == ["2027-01-05T20:00:00+01:00", "2027-01-12T18:00:00+01:00"]
    assert say("Verschieb den Zahnarzt auf Freitag") and change.undo("Tobias").startswith("Okay, Zahnarzt ist wieder")
    assert cal.at("Zahnarzt") == ["2027-01-05T09:00:00+01:00"] and change.undo("Tobias") is None


def test_unclear_target_asks_instead_of_guessing(cal):
    assert say("Verschieb den Zahnarzt auf irgendwann im Sommer um 10") == "Auf wann soll ich Zahnarzt übermorgen um 09:00 Uhr verschieben?" and not cal.sent
    assert say("auf Freitag um 10").startswith("Verschoben: Zahnarzt ist jetzt am Freitag, 8.1. um 10:00")


def test_unnamed_event_is_confirmed_first(cal):
    assert say("Verschieb den Termin am Mittwoch auf 16 Uhr").startswith("Soll ich Friseur") and not cal.sent
    assert say("ja") and cal.at("Friseur") == ["2027-01-06T16:00:00+01:00"]


def test_delete_only_after_yes(cal):
    q = say("Sag den Zahnarzt ab")
    assert q.startswith("Soll ich Zahnarzt übermorgen um 09:00 Uhr aus dem Kalender löschen?") and "absagen musst du selbst" in q and not cal.sent
    assert "wie er ist" in say("nein") and say("ja") is None and cal.at("Zahnarzt")
    say("Lösch den Zahnarzt")
    assert say("Wie wird das Wetter?") is None and say("ja") is None and cal.at("Zahnarzt")
    say("Lösch den Zahnarzt")
    assert say("ja") == "Gelöscht: Zahnarzt, übermorgen um 09:00 Uhr." and not cal.at("Zahnarzt")
    assert change.undo("Tobias") and cal.at("Zahnarzt") == ["2027-01-05T09:00:00+01:00"]


def test_several_matches_are_asked(cal):
    assert say("Lösch den Friseur").startswith("Welchen meinst du: Friseur") and not cal.sent
    assert say("den zweiten").startswith("Soll ich Friseur Lina") and say("ja") and not cal.at("Friseur Lina") and cal.at("Friseur")


def test_limits(cal):
    assert "nur lesen" in say("Verschieb den Elternabend auf Freitag")
    assert say("Verschieb den Tierarzttermin auf Freitag").endswith("finde ich nicht im Kalender.")
    assert "schon vorbei" in say("Verschieb den Zahnarzt auf den 1.")
    assert "Mehrere Termine" in say("Lösch alle Termine")
    for t in ("Lösch die Milch von der Liste", "Verschieb das Sofa nach links", "Verschieb den Wecker auf sieben", "Lösch das Licht", "Streich die Wand", "ja", "nein"):
        assert say(t) is None, t
    assert not cal.sent


def test_other_person_cannot_confirm(cal):
    say("Lösch den Zahnarzt")
    assert change.handle("ja", "Martina") is None and cal.at("Zahnarzt")


# ── Überschneidungen ────────────────────────────────────────────────────────

NEW = {"title": "Reifenwechsel", "start": "2027-01-05T09:30:00", "end": "2027-01-05T10:30:00", "entity_id": "calendar.google"}


def test_conflict_is_asked_and_can_be_confirmed(cal):
    res = ce.create({**NEW, "check": True})
    assert res["saved"] is False and "Zahnarzt, 09:00 bis 10:00 Uhr" in res["message"] and not cal.sent
    assert ce.create(NEW)["conflicts"] and cal.sent == ["create"]


def test_no_conflict_for_neighbours_all_day_radio_and_itself(cal):
    cal.items += [ev("x", "Ferien", "2027-01-05", "2027-01-06"), ev("y", "Radio Quiz", "2027-01-05T11:00:00", "2027-01-05T12:00:00")]
    free = {**NEW, "check": True}
    assert "saved" not in ce.create({**free, "start": "2027-01-05T10:00:00", "end": "2027-01-05T12:00:00"})
    z = cal.items[0]
    assert "saved" not in ce.update({**change._ref(z), **change._form(z), "end": "2027-01-05T09:45:00", "check": True})


def test_different_people_do_not_conflict(cal):
    extras.save("calendar.google", "Zahnarzt", "2027-01-05T09:00:00+01:00", remind=None, people=["Martina"])
    assert "saved" not in ce.create({**NEW, "people": "Lina", "check": True})
    assert ce.create({**NEW, "people": "Martina, Tobias", "check": True})["saved"] is False


# ── Merkmale am Termin ──────────────────────────────────────────────────────

def test_extras_follow_the_event(cal):
    ce.create({**NEW, "start": "2027-01-09T09:00:00", "end": "2027-01-09T10:00:00", "remind": 60, "people": "martina,Fremder"})
    new = cal.items[-1]
    assert extras.view(new, "calendar.google") == {"remind": 60, "people": ["Martina"]}
    ce.update({**change._ref(new), **change._form(new), "start": "2027-01-10T09:00:00", "end": "2027-01-10T10:00:00"})       # ältere App schickt nichts mit
    new = cal.items[-1]
    assert extras.view(new, "calendar.google") == {"remind": 60, "people": ["Martina"]}
    extras.note_uids(cal.items)
    assert extras.view({**new, "start": {"dateTime": "2027-01-11T15:00:00+01:00"}}, "calendar.google")["remind"] == 60          # am Handy verschoben
    ce.update({**change._ref(new), **change._form(new), "remind": "", "people": ""})
    assert extras.view(cal.items[-1], "calendar.google") == {"remind": None, "people": []}
    ce.delete(change._ref(cal.items[-1]))
    assert extras.rows(True) == []


def test_series_extras_and_exception(cal):
    extras.save("calendar.google", "Sport", "2027-01-05T18:00:00+01:00", remind=30, people=[], repeats=True)
    one, two = [e for e in cal.items if e["summary"] == "Sport"]
    assert extras.view(two, "calendar.google")["remind"] == 30
    extras.after_change(two, "calendar.google", {"summary": "Sport", "dtstart": "2027-01-12T18:00:00+01:00"}, "calendar.google", {"remind": None}, "one")
    assert extras.view(two, "calendar.google")["remind"] is None and extras.view(one, "calendar.google")["remind"] == 30


def test_bad_reminder_is_refused(cal):
    with pytest.raises(ce.CalendarError):
        ce.create({**NEW, "remind": "bald"})
    assert not cal.sent


# ── Erinnern ────────────────────────────────────────────────────────────────

@pytest.fixture()
def out(cal, monkeypatch):
    from app.services import push_service
    from app.services.integration_config_service import IntegrationConfigService
    got = []
    monkeypatch.setattr(push_service, "_get_device_targets", lambda: [{"token": "t1", "name": "Tobias"}, {"token": "m1", "name": "Martina"}])
    monkeypatch.setattr(push_service, "send_notification", lambda title, body, channel="reminders", data=None, person=None: got.append((person, title, body)) or 1)
    monkeypatch.setattr("app.main._llm_appointment_message", lambda *a: None)
    IntegrationConfigService().update_config({"attention": {"appointment_reminder_enabled": False, "departure_enabled": False}})
    prov = type("P", (), {"get_events_upcoming": lambda self, days, selected_calendars=None: [dict(e) for e in cal.items]})()

    def run(when, **att):
        if att:
            IntegrationConfigService().update_config({"attention": att})
        got.clear()
        reminders.tick(datetime.fromisoformat(when + "+01:00"), prov)
        return list(got)
    return run


def keep(title, start, remind, people=(), saved="2027-01-01T00:00:00+00:00"):
    from app.database.db import get_connection
    extras.save("calendar.google", title, start, remind=remind, people=list(people))
    with get_connection() as conn:
        conn.execute("UPDATE calendar_extras SET saved_at=?", (saved,))
    extras._forget_cache()


def bell():
    from app.database.db import get_connection
    with get_connection() as conn:
        return [r["message"] for r in conn.execute("SELECT message FROM notifications ORDER BY id")]


def test_own_lead_time_once_for_these_people(cal, out):
    keep("Zahnarzt", "2027-01-05T09:00:00+01:00", 60, ["Martina"])
    assert out("2027-01-05T07:50:00") == []
    assert out("2027-01-05T08:01:00") == [("Martina", "📅 Termin", "In einer Stunde: Zahnarzt um 09:00 Uhr.")]
    assert out("2027-01-05T08:03:00") == [] and bell() == []


def test_person_without_phone_hears_it_at_the_display(cal, out):
    keep("Zahnarzt", "2027-01-05T09:00:00+01:00", 60, ["Lina"])
    assert out("2027-01-05T08:01:00") == [] and bell() == ["Lina: In einer Stunde: Zahnarzt um 09:00 Uhr."]


def test_everyone_without_people_and_day_before(cal, out):
    keep("Zahnarzt", "2027-01-05T09:00:00+01:00", 1440)
    assert out("2027-01-04T09:01:00") == [(None, "📅 Termin", "Morgen um 09:00 Uhr: Zahnarzt.")] and len(bell()) == 1


def test_all_day_event(cal, out):
    keep("Urlaub", "2027-02-01", 1440)
    assert out("2027-01-31T17:55:00") == []
    assert out("2027-01-31T18:01:00")[0][2] == "Morgen: Urlaub."


def test_lead_time_already_over_when_saved(cal, out):
    keep("Zahnarzt", "2027-01-05T09:00:00+01:00", 60, saved="2027-01-05T07:30:00+00:00")
    assert out("2027-01-05T08:32:00") == []


def test_general_reminder_unchanged_and_replaced_by_own(cal, out):
    assert out("2027-01-06T13:46:00", appointment_reminder_enabled=True, appointment_reminder_minutes_before=15)[0][1] == "📅 Termin-Erinnerung"
    keep("Zahnarzt", "2027-01-05T09:00:00+01:00", 120)
    assert len(out("2027-01-05T07:01:00")) == 1 and out("2027-01-05T08:50:00") == []


def test_departure(cal, out, monkeypatch):
    cal.items[0]["location"] = "Praxis Süd, Neustadt"
    monkeypatch.setattr(departure, "plan", lambda place: {"travel_min": 30, "frost": False})
    keep("Zahnarzt", "2027-01-05T09:00:00+01:00", 30, ["Tobias"])
    assert out("2027-01-05T08:15:00") == []
    got = out("2027-01-05T08:21:00", departure_enabled=True)
    assert got == [("Tobias", "🚗 Abfahrt", "Zahnarzt um 09:00 Uhr (Praxis Süd): ca. 30 Min Fahrt, also spätestens um 08:20 Uhr los.")]
    assert out("2027-01-05T08:31:00") == []             # der Vorlauf fällt in die Fahrt: keine zweite Meldung


def test_departure_switch_follows_old_setting():
    assert departure.enabled({"appointment_reminder_enabled": True}) and not departure.enabled({})
    assert not departure.enabled({"appointment_reminder_enabled": True, "departure_enabled": False}) and departure.enabled({"departure_enabled": True})


def test_remind_by_voice(cal):
    assert say("Erinnere mich zwei Stunden vor dem Zahnarzt").startswith("Mache ich. Ich erinnere dich 2 Stunden vorher an Zahnarzt")
    assert extras.view(cal.items[0], "calendar.google") == {"remind": 120, "people": ["Tobias"]}
    assert "nicht mehr" in say("Erinnere mich eine Woche vor dem Zahnarzt")
    assert say("Erinnere mich vor dem Schlafen an die Tabletten") is None and say("Erinnere mich 10 Minuten vor 18 Uhr an den Kuchen") is None
