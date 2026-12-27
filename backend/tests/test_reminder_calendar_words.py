"""Kalender, Erinnerungen und Timer in Alltagssätzen, ohne Sprachmodell."""
from datetime import date, datetime, timedelta, timezone
from importlib import import_module
from zoneinfo import ZoneInfo

import pytest

from app.database.db import get_connection
from app.integrations.robot_core import RobotCore
from app.modules.calendar import speech
from app.services import chat_feed_service, date_de, reminder_words, repeating, time_parse_de
from app.skills.base import SkillContext

TZ = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 12, 27, 11, 0, tzinfo=TZ)          # Sonntag
R = import_module("app.skills.106_reminders")
E9 = import_module("app.skills.109_every")
TIMER = import_module("app.skills.130_timer")
ASK = import_module("app.skills.061_calendar_ask")


@pytest.fixture
def core(temp_db, monkeypatch):
    monkeypatch.setattr(time_parse_de, "now_local", lambda now=None: now or NOW)
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        for name in ("Tobias", "Martina"):
            conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES (?,?,?)", (name, now, now))
    R._open.clear(), speech._open.clear(), E9._open.clear()
    return RobotCore()


def say(core, text, person="Tobias"):
    ctx = SkillContext(message=text, captured=text, person_name=person, core=core)
    for skill in (R.SKILL, E9.SKILL):
        if reply := skill.handle(ctx)[0]:
            return reply
    return core._try_reminder_command(text, person)


def rows():
    with get_connection() as conn:
        out = conn.execute("SELECT * FROM reminders WHERE dismissed=0 ORDER BY id").fetchall()
    return [(r["text"], f"{datetime.fromisoformat(r['fire_at']).astimezone(TZ):%d.%m. %H:%M}", r["repeat_rule"], r["person_name"]) for r in out]


@pytest.mark.parametrize("text, topic, at, rule", [
    ("Erinnere mich in einer Woche an die Rechnung", "Rechnung", "03.01. 09:00", None),
    ("Erinnere mich in zwei Wochen am Montag um 8 an die Steuer", "Steuer", "04.01. 08:00", None),
    ("Erinnere mich an Silvester um 23 Uhr an den Sekt", "Sekt", "31.12. 23:00", None),
    ("Erinnere mich Ende Januar an die Steuer", "Steuer", "31.01. 09:00", None),
    ("Erinnere mich am ersten Januar um 8 an die Zählerstände", "Zählerstände", "01.01. 08:00", None),
    ("Erinnere mich in einem halben Jahr an den Zahnarzt", "Zahnarzt", "27.06. 09:00", None),
    ("Setz eine Erinnerung für morgen 9 Uhr: Arzt anrufen", "Arzt anrufen", "28.12. 09:00", None),
    ("Könntest du mich morgen um 9 an die Nudeln erinnern", "die Nudeln", "28.12. 09:00", None),
    ("Ich möchte morgen um 9 an den Arzt erinnert werden", "den Arzt", "28.12. 09:00", None),
    ("Sag mir um 17 Uhr Bescheid, dass ich tanken muss", "tanken", "27.12. 17:00", None),
    ("Erinnere mich um 18 Uhr dass ich Mama anrufen muss", "Mama anrufen", "27.12. 18:00", None),
    ("Erinnere mich am letzten Freitag im Monat um 10 Uhr an die Miete", "Miete", "29.01. 10:00", "o5:4"),
    ("Erinnere mich jeden ersten Montag im Monat um 9 an die Blumen", "Blumen", "04.01. 09:00", "o1:0"),
    ("Erinnere mich jedes Jahr am 3. Mai um 9 an den Hochzeitstag", "Hochzeitstag", "03.05. 09:00", "y1:05-03"),
    ("Erinnere mich alle zwei Stunden ans Trinken", "Trinken", "27.12. 13:00", "h2:"),
])
def test_one_reminder(core, text, topic, at, rule):
    assert say(core, text)
    assert rows() == [(topic, at, rule, "Tobias")]


def test_several_times_and_days(core):
    say(core, "Erinnere mich um 8 und um 20 Uhr an die Tabletten")
    assert [r[1] for r in rows()] == ["28.12. 08:00", "27.12. 20:00"]
    say(core, "Erinnere mich jeden Tag um 8, 12 und 18 Uhr an die Tropfen")
    assert [(r[1], r[2]) for r in rows()[2:]] == [("28.12. 08:00", "d1"), ("27.12. 12:00", "d1"), ("27.12. 18:00", "d1")]
    say(core, "Erinnere mich am Montag und am Mittwoch um 8 an die Sporttasche")
    assert [r[1] for r in rows()[5:]] == ["28.12. 08:00", "30.12. 08:00"]


@pytest.mark.parametrize("text, begin", [
    ("Erinnere mich gestern um 8 an den Bus", "Das liegt schon"),
    ("Erinnere mich heute um 7 Uhr morgens an den Bus", "Diese Uhrzeit ist heute schon vorbei"),
    ("Erinnere mich alle 30 Minuten ans Lüften", "So oft"),
    ("Kannst du mir eine Erinnerung machen?", "Gern."),
    ("Stell eine Erinnerung für Samstag", "Gern."),
])
def test_nothing_wrong_is_stored(core, text, begin):
    assert say(core, text).startswith(begin)
    assert rows() == []


def test_question_and_answer(core):
    assert say(core, "Erinnere mich an den Zahnarzt") == "Wann soll ich dich erinnern?"
    assert say(core, "morgen um 9") and rows() == [("den Zahnarzt", "28.12. 09:00", None, "Tobias")]
    say(core, "Erinnere mich an den Keller")
    assert say(core, "Wie wird das Wetter morgen") is None
    assert say(core, "morgen um 9") is None and len(rows()) == 1
    assert say(core, "Erinnere mich am Wochenende an den Keller").startswith("Am Samstag oder")
    say(core, "Samstag um 10")
    assert rows()[1][:2] == ("den Keller", "02.01. 10:00")
    assert say(core, "Erinnere mich nächste Woche an den Filter").startswith("An welchem Tag")
    say(core, "am Mittwoch um 9")
    assert rows()[2][:2] == ("Filter", "30.12. 09:00")


def test_other_person(core):
    assert say(core, "Erinnere Martina morgen um 8 an die Schlüssel") == "Ich erinnere Martina morgen um 08:00 Uhr an: die Schlüssel."
    assert rows() == [("die Schlüssel", "28.12. 08:00", None, "Martina")]
    assert say(core, "Welche Erinnerungen habe ich?") == "Du hast keine aktiven Erinnerungen."
    assert say(core, "Lösche alle Erinnerungen") == "Du hast keine aktiven Erinnerungen."
    assert "Schlüssel" in say(core, "Woran sollst du mich erinnern?", "Martina")


def test_delete_all_leaves_others_and_light_plans(core):
    with get_connection() as conn:
        for text, who, light in (("Arzt", "Tobias", None), ("Müll", None, None), ("Friseur", "Martina", None), ("Licht", "Tobias", "Licht an")):
            conn.execute("INSERT INTO reminders(text, fire_at, person_name, light_command, notified, dismissed, created_at) VALUES (?,?,?,?,0,0,?)",
                         (text, "2027-01-02T08:00:00+00:00", who, light, "2026-12-27T08:00:00+00:00"))
    said = say(core, "Lösche alle Erinnerungen", None)
    assert "Martina, Tobias" in said and [r[0] for r in rows()] == ["Arzt", "Friseur", "Licht"]
    assert "Geplante Schaltungen bleiben: Licht" in say(core, "Lösche alle Erinnerungen")
    assert [r[0] for r in rows()] == ["Friseur", "Licht"]


@pytest.mark.parametrize("said, at", [("auf 10 Uhr", "28.12. 10:00"), ("auf Freitag um 11", "01.01. 11:00"), ("auf übermorgen", "29.12. 09:00"),
                                      ("auf Montagabend um 7", "28.12. 19:00"), ("auf den 3. Januar", "03.01. 09:00")])
def test_move(core, said, at):
    say(core, "Erinnere mich morgen um 9 an Arzt")
    assert say(core, f"Verschieb die Erinnerung an den Arzt {said}").startswith("Okay")
    assert [r[1] for r in rows()] == [at]


def test_move_of_a_synced_reminder_makes_a_new_one(core):
    say(core, "Erinnere mich morgen um 9 an Arzt")
    with get_connection() as conn:
        conn.execute("UPDATE reminders SET sync_server_id='7'")
    say(core, "Verschieb die Erinnerung auf 10 Uhr")
    assert [r[1] for r in rows()] == ["28.12. 10:00"]
    with get_connection() as conn:
        assert [(r["dismissed"], r["sync_server_id"]) for r in conn.execute("SELECT * FROM reminders ORDER BY id")] == [(1, "7"), (0, None)]


def test_stop_and_when(core):
    say(core, "Erinnere mich morgen um 9 an den Arzt")
    assert "09:00" in say(core, "Wann erinnerst du mich an den Arzt?")
    say(core, "Du brauchst mich nicht mehr an den Arzt zu erinnern")
    assert rows() == []


def test_late_note(monkeypatch):
    monkeypatch.setattr(time_parse_de, "now_local", lambda now=None: NOW)
    assert reminder_words.late_note((NOW - timedelta(minutes=3)).isoformat()) == ""
    assert reminder_words.late_note((NOW - timedelta(hours=2)).isoformat()) == " (war für 09:00 Uhr)"
    assert reminder_words.late_note("kaputt") == ""


def test_personal_reminder_is_private_in_the_chat(core):
    with get_connection() as conn:
        chat_feed_service.add(conn, "Arzt", person="Tobias")
        chat_feed_service.add(conn, "Müll ist morgen")
    def seen(who):
        return [i["text"] for i in chat_feed_service.history(who)["items"]]
    assert seen("Tobias") == ["Arzt", "Müll ist morgen"]
    assert seen("Martina") == seen(None) == ["Müll ist morgen"]
    assert len(chat_feed_service.recent_for_prompt(person="Martina")) == 1
    assert len(chat_feed_service.recent_for_prompt(person="Tobias")) == 2


def test_clock_change_keeps_the_time():
    at = datetime(2027, 3, 27, 8, 0, tzinfo=TZ)                 # Nacht auf den 28.3.: Umstellung auf Sommerzeit
    _, nxt = repeating.first("d1", 8, 0, at)
    assert (nxt.day, nxt.hour) == (28, 8)
    assert date_de.add_months(date(2027, 1, 31), 1) == date(2027, 2, 28)


@pytest.fixture
def calendar(core, monkeypatch):
    made = []

    class Fake:
        def write_entity_for_person(self, person):
            return None

        def resolve_entity(self, person):
            return "calendar.familie"

        def create_event(self, entity, title, start, end):
            made.append((title, f"{start:%d.%m. %H:%M}", f"{end:%H:%M}"))
            return True

        def create_all_day(self, entity, title, first, last):
            made.append((title, f"{first:%d.%m.}", f"{last:%d.%m.}"))
            return True
    monkeypatch.setattr("app.modules.calendar.service.CalendarWriteService", Fake)
    return made


@pytest.mark.parametrize("text, event", [
    ("Trag morgen von 14 bis 16 Uhr Besprechung ein", ("Besprechung", "28.12. 14:00", "16:00")),
    ("Trag morgen 14 Uhr Besprechung für zwei Stunden ein", ("Besprechung", "28.12. 14:00", "16:00")),
    ("Trag am Freitag von 10 bis 2 Brunch ein", ("Brunch", "01.01. 10:00", "14:00")),
    ("Trag morgen Urlaub ein", ("Urlaub", "28.12.", "28.12.")),
    ("Trag am Samstag ganztägig Umzug ein", ("Umzug", "02.01.", "02.01.")),
    ("Trag morgen um 9 beim Zahnarzt in Neustadt ein", ("Zahnarzt in Neustadt", "28.12. 09:00", "10:00")),
    ("Mach einen Termin für Dienstag 14 Uhr beim Steuerberater", ("Steuerberater", "29.12. 14:00", "15:00")),
    ("Neuer Termin: Freitag 16 Uhr Kaffee mit Jonas", ("Kaffee mit Jonas", "01.01. 16:00", "17:00")),
    ("Kannst du morgen um 10 den Schornsteinfeger eintragen?", ("Schornsteinfeger", "28.12. 10:00", "11:00")),
    ("Leg einen Termin an: Montag 8 Uhr Elternsprechtag in der Schule", ("Elternsprechtag in der Schule", "28.12. 08:00", "09:00")),
    ("Trag ein: Zahnarzt am 7. Januar um 10", ("Zahnarzt", "07.01. 10:00", "11:00")),
    ("Trag am Freitag um 24 Uhr Party ein", ("Party", "02.01. 00:00", "01:00")),
])
def test_calendar_entry(calendar, text, event):
    assert speech.create(text, "Tobias").startswith("Termin '")
    assert calendar == [event]


@pytest.mark.parametrize("text, begin", [
    ("Trag gestern um 9 Uhr Arzt ein", "Dieser Tag ist schon vorbei"),
    ("Setz am 30. Februar um 9 Uhr Test in den Kalender", "Den 30. Februar gibt es nicht"),
    ("Trag Kino ein", speech.ASK_DAY), ("Trag morgen Abend Kino ein", speech.ASK_TIME),
])
def test_calendar_does_not_guess(calendar, text, begin):
    assert speech.create(text, "Tobias").startswith(begin) and calendar == []


def test_calendar_question_and_answer(calendar):
    speech.create("Trag Kino ein", "Tobias")
    assert speech.answer("Ich trage heute ein rotes Kleid", "Tobias") is None
    speech.create("Trag morgen Abend Kino ein", "Tobias")
    speech.answer("um acht", "Tobias")
    assert calendar == [("Kino", "28.12. 20:00", "21:00")]


@pytest.mark.parametrize("text", ["Ich trage heute ein rotes Kleid", "Trag Milch auf die Einkaufsliste ein", "Erinnere mich morgen um 9 an den Termin", "Wann ist mein Termin?"])
def test_not_a_calendar_order(text):
    assert not speech.wanted(text)


def test_free(core, monkeypatch):
    monkeypatch.setattr(ASK, "_none_there", lambda: None)
    monkeypatch.setattr(ASK, "fetch", lambda a, b: [{"day": a, "time": "15:00", "until": "16:00", "title": "Friseur", "summary": "Friseur"}])
    assert ASK.free("Habe ich morgen um 18 Uhr Zeit?", NOW).startswith("Ja, morgen um 18:00")
    assert ASK.free("Habe ich morgen um 15 Uhr Zeit?", NOW).startswith("Da steht schon")


def test_several_timers(core, monkeypatch):
    seen = []
    monkeypatch.setattr(core, "_try_timer_command", lambda t: seen.append(t) or f"{t} gestellt.", raising=False)
    TIMER.several("Stell zwei Timer, einen auf 5 und einen auf 10 Minuten", core)
    assert seen == ["Timer 5 Minuten", "Timer 10 Minuten"]


def test_watcher_delivers_once_and_only_to_the_person(temp_db, monkeypatch):
    import asyncio

    from app import main
    pushed = []
    monkeypatch.setattr("app.services.push_service.send_notification", lambda title, body, **k: pushed.append((body, k.get("person"))))
    now = datetime.now(timezone.utc)
    with get_connection() as conn:
        conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES ('Tobias','x','x')")
        for text, ago, rule in (("Arzt", 5, None), ("Tabletten", 7200, "d1")):
            conn.execute("INSERT INTO reminders(text, fire_at, person_name, repeat_rule, notified, dismissed, created_at) VALUES (?,?,?,?,0,0,?)",
                         (text, (now - timedelta(seconds=ago)).isoformat(), "Tobias Baum", rule, now.isoformat()))
    naps = []

    async def nap(_):
        naps.append(1)
        if len(naps) == 3:
            raise asyncio.CancelledError
    monkeypatch.setattr(main.asyncio, "sleep", nap)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main._reminder_watcher_loop())
    assert [p[1] for p in pushed] == ["Tobias Baum"] * 2
    assert pushed[1][0] == "Arzt" and pushed[0][0].startswith("Tabletten (war für ")
    assert len(chat_feed_service.history("Tobias")["items"]) == 2 and chat_feed_service.history("Martina")["items"] == []
    with get_connection() as conn:
        assert conn.execute("SELECT count(*) FROM reminders WHERE notified=0 AND dismissed=0 AND text='Tabletten'").fetchone()[0] == 1
