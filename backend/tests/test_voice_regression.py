"""Regressionstabelle für den lokalen Sprachpfad.

Realistische Whisper-Sätze (Satzzeichen, Großschreibung, „Erika,“-Präfix,
Füllwörter, Zahlen als Ziffern oder Wörter) laufen durch die echte
Skill-Kette (RobotCore._dispatch_skills, alle Skills aus app/skills/). Erwartet
wird entweder (Skill-Name, Teilstring der Antwort) oder None = der Satz muss an
das Sprachmodell gehen.

Die Uhr ist eingefroren (time_parse_de.now_local → Donnerstag 18:00, mindestens
eine Woche in der Zukunft), damit Uhrzeit-Antworten deterministisch sind.
Skills mit Außenwirkung (Home Assistant, Roboter, Fahrzeug, PV, LLM, Kalender)
sind durch Attrappen ersetzt — nie das Live-System.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from app.services import time_parse_de as tp


def _frozen_now() -> datetime:
    """Donnerstag 18:00 lokal, 7–13 Tage ab heute."""
    today = tp.now_local()
    days = (3 - today.weekday()) % 7 + 7
    d = (today + timedelta(days=days)).date()
    return datetime(d.year, d.month, d.day, 18, 0, tzinfo=today.tzinfo)


NOW = _frozen_now()


@pytest.fixture
def frozen(monkeypatch):
    real = tp.now_local
    monkeypatch.setattr(tp, "now_local", lambda now=None: NOW if now is None else real(now))
    return NOW


@pytest.fixture
def core(temp_db, monkeypatch, frozen):
    from app.audit.service import AuditService
    from app.conversation.service import ConversationService
    from app.integrations.robot_core import RobotCore
    from app.profile.service import PersonProfileService
    c = RobotCore.__new__(RobotCore)   # ohne __init__: nur Parser-/Skill-Logik
    c.audit = AuditService()
    c.conversation = ConversationService()
    c.profile = PersonProfileService()
    monkeypatch.setattr(c, "get_status", lambda: {
        "battery_level": 80, "display_status": "idle",
        "device": {"update_status": "idle", "effective_state": "ready"},
    })
    monkeypatch.setattr(c.conversation, "extract_topics", lambda msg: [])

    # ── Attrappen für alles mit Außenwirkung ──
    from app.search.providers.homeassistant import HomeAssistantProvider
    import re

    def fake_light(self, query):
        if self._LIGHT_CMD.search(query) and re.search(r"licht|lampe|beleuchtung", query, re.I):
            return "Licht geschaltet."
        return None
    monkeypatch.setattr(HomeAssistantProvider, "execute_light_command", fake_light)

    class FakeCalendar:
        def resolve_entity(self, person_name):
            return "calendar.test"

        def create_event(self, entity_id, title, start, end):
            return True

    class FakeRouter:
        def generate(self, payload, timeout_seconds=None):
            # absichtlich falsches Datum: der Parser muss es überschreiben
            return {"reply": '{"title": "Termin", "date": "2000-01-01", "time": "12:00", "duration_min": 30}'}

    import app.brain.llm_client as llm_client
    import app.modules.calendar.service as cal_service
    monkeypatch.setattr(cal_service, "CalendarWriteService", FakeCalendar)
    monkeypatch.setattr(llm_client, "LLMRouter", FakeRouter)

    from app.skills import registry
    marker = {
        "vehicle": lambda ctx: "FAHRZEUG" if c._VEHICLE_QUERY_PATTERN.search(ctx.captured) else None,
        "pv": lambda ctx: "PV" if c._PV_QUERY_PATTERN.search(ctx.captured) else None,
        "robot": lambda ctx: "ROBOTER" if (c.ROBOT_QUERY_PATTERN.search(ctx.captured)
                                           or c.ROBOT_COMMAND_PATTERN.search(ctx.captured)) else None,
    }
    skills = []
    for skill in registry.get_skills():
        handle = skill.handle
        if skill.name in marker:
            handle = (lambda f: (lambda ctx: (f(ctx), None)))(marker[skill.name])

        def recording(ctx, _h=handle, _n=skill.name):
            reply, extra = _h(ctx)
            if reply:
                c._last_skill = _n
            return reply, extra
        skills.append(replace(skill, handle=recording))
    monkeypatch.setattr(registry, "get_skills", lambda: skills)
    return c


def _run(core, text):
    from app.skills.base import SkillContext
    core._last_skill = None
    captured = text.strip()
    reply, _reason, _extra = core._dispatch_skills(
        SkillContext(message=text, captured=captured, person_name=None, core=core))
    return (core._last_skill, reply) if reply else None


def _weekday_offset(weekday: int) -> int:
    return (weekday - NOW.weekday()) % 7


# Erwartung: None → Sprachmodell; sonst (skill, Teilstring)
ROWS = [
    # ── Timer ──
    ("Erika, stell einen Timer auf zehn Minuten.", ("timer", "Timer auf 10 Minuten gestellt")),
    ("Stell bitte einen Timer für 5 Minuten für die Nudeln", ("timer", "Timer für Nudeln auf 5 Minuten")),
    ("Timer auf anderthalb Stunden.", ("timer", "Timer auf 1 Stunde und 30 Minuten")),
    ("Stell einen Timer auf eine halbe Stunde", ("timer", "Timer auf 30 Minuten")),
    ("stell einen timer auf zweieinhalb minuten", ("timer", "Timer auf 2 Minuten und 30 Sekunden")),
    ("Stell einen Timer auf 1 Stunde 20.", ("timer", "Timer auf 1 Stunde und 20 Minuten")),
    ("Stell einen Timer auf 90 Sekunden", ("timer", "Timer auf 1 Minute und 30 Sekunden")),
    ("Äh, stell mir mal einen Timer auf fünfundvierzig Minuten", ("timer", "Timer auf 45 Minuten")),
    ("Stell einen Timer auf eine Viertelstunde", ("timer", "Timer auf 15 Minuten")),
    ("Starte einen Timer über neunundneunzig Minuten", ("timer", "Timer auf 1 Stunde und 39 Minuten")),
    ("Stell einen Timer auf eine Stunde und zwanzig Minuten", ("timer", "Timer auf 1 Stunde und 20 Minuten")),
    ("Weck mich in 20 Minuten.", ("timer", "Timer auf 20 Minuten")),
    ("Stell einen Wecker auf halb sieben", ("timer", "Wecker um 18:30 Uhr gestellt")),
    ("Erika, weck mich morgen um 7 Uhr.", ("timer", "Wecker morgen um 07:00 Uhr gestellt")),
    ("Wie lange dauert der Timer noch?", ("timer", "Es läuft gerade kein Timer")),
    ("Stopp den Timer.", ("timer", "Es läuft gerade kein Timer")),
    ("Wie lange dauert ein Flug nach Mallorca?", None),
    ("Ich habe mir einen neuen Timer gekauft.", None),
    ("Wann habe ich den Timer gestellt?", None),
    ("Mein Wecker hat heute um 6 Uhr nicht geklingelt.", None),
    ("Stell einen Timer auf ein paar Minuten", None),

    # ── Erinnerungen: Uhrzeit ──
    ("Erinnere mich morgen um halb acht an den Müll.", ("reminder", "morgen um 07:30 Uhr an: den Müll.")),
    ("Erika, erinnere mich am Montag abends um 8 an die Mülltonne.",
     ("reminder", "um 20:00 Uhr an: die Mülltonne.")),
    ("Erinnere mich am Sonntag um 10 Uhr an den Anruf bei Oma",
     ("reminder", "um 10:00 Uhr an: den Anruf bei Oma.")),
    ("Erinnere mich um 15.30 Uhr an den Zahnarzt.", ("reminder", "morgen um 15:30 Uhr an: den Zahnarzt.")),
    ("Erinnere mich um 7 an die Tabletten", ("reminder", "dich um 19:00 Uhr an: die Tabletten.")),
    ("erinnere mich um viertel nach sieben an die tagesschau", ("reminder", "um 19:15 Uhr an: die tagesschau.")),
    ("Erinnere mich um viertel vor acht daran, die Katze zu füttern.",
     ("reminder", "um 19:45 Uhr daran, die Katze zu füttern.")),
    ("Erinnere mich um dreiviertel acht an das Abendessen", ("reminder", "um 19:45 Uhr an: das Abendessen.")),
    ("Erinnere mich heute Abend um acht an den Film.", ("reminder", "dich um 20:00 Uhr an: den Film.")),
    ("Erinnere mich um 8 Uhr abends an den Film", ("reminder", "dich um 20:00 Uhr an: den Film.")),
    ("Erinnere mich übermorgen um 15 Uhr 30 an die Steuer", ("reminder", "übermorgen um 15:30 Uhr an: die Steuer.")),
    ("Erinnere mich morgen früh um 6 an den Flug", ("reminder", "morgen um 06:00 Uhr an: den Flug.")),
    ("Erinnere mich morgen um 3 an das Paket", ("reminder", "morgen um 15:00 Uhr an: das Paket.")),
    ("Erinnere mich um 19:30 an die Nachrichten", ("reminder", "dich um 19:30 Uhr an: die Nachrichten.")),
    ("Erinnere mich um Mitternacht an das Feuerwerk", ("reminder", "morgen um 00:00 Uhr an: das Feuerwerk.")),
    ("Erinnere mich an den Müll morgen um halb acht.", ("reminder", "morgen um 07:30 Uhr an: den Müll.")),
    ("Erinnere mich um zehn nach sieben an die Wäsche", ("reminder", "um 19:10 Uhr an: die Wäsche.")),
    ("Erinnere mich heute um 8 an den Müll", ("reminder", "dich um 20:00 Uhr an: den Müll.")),
    # ── Erinnerungen: Dauer ──
    ("Erinnere mich in anderthalb Stunden an die Wäsche.", ("reminder", "in 1 Stunde und 30 Minuten an: die Wäsche.")),
    ("Erinnere mich in einer halben Stunde daran, dass die Pizza fertig ist.",
     ("reminder", "in 30 Minuten an: die Pizza fertig ist.")),
    ("Erinnere mich in 20 Minuten an den Tee", ("reminder", "in 20 Minuten an: den Tee.")),
    ("Erinnere mich in fünfundzwanzig Minuten an den Kuchen.", ("reminder", "in 25 Minuten an: den Kuchen.")),
    ("Erinnere mich in 1 Stunde 20 an den Braten", ("reminder", "in 1 Stunde und 20 Minuten an: den Braten.")),
    # ── Erinnerungen → Sprachmodell ──
    ("Erinnere mich morgen früh an den Müll.", ("quick_action", "Um wie viel Uhr")),
    ("Erinnere mich jeden Tag um 8 an die Tabletten", ("every", "jeden Tag um 08:00 Uhr an: Tabletten")),
    ("Erinnere mich am 24.12. um 9 Uhr an die Geschenke", ("every", "24.12. um 09:00 Uhr an: Geschenke")),
    ("Erinnere mich kurz nach acht an den Anruf", None),
    ("Erinnere mich am Wochenende an den Rasen.", ("reminders", "Am Samstag oder am Sonntag")),
    ("Erinnere mich heute um 9 Uhr morgens an den Bäcker", ("reminders", "heute schon vorbei")),
    ("Erinnere mich um 25:10 Uhr an den Müll", ("straight_answers", "gibt es nicht")),
    ("Erinnere mich nächste Woche an den Reifenwechsel", ("reminders", "An welchem Tag nächste Woche")),
    ("Erinnerst du dich an unseren Urlaub?", None),
    ("Kannst du dich an gestern erinnern?", None),

    # ── Einkaufsliste ──
    ("Erika, schreib Milch auf die Einkaufsliste.", ("shopping", '"Milch" wurde zur Einkaufsliste hinzugefügt.')),
    ("Setz bitte zwei Packungen Butter auf die Einkaufsliste",
     ("shopping", '"zwei Packungen Butter" wurde zur Einkaufsliste')),
    ("Füge Eier zur Einkaufsliste hinzu.", ("shopping", '"Eier" wurde zur Einkaufsliste')),
    ("Lösche Milch von der Einkaufsliste", ("shopping_list", "Milch steht gar nicht auf der Einkaufsliste.")),
    ("Was steht auf der Einkaufsliste?", ("shopping_list", "Die Einkaufsliste ist leer.")),
    ("Schreib es auf die Einkaufsliste", None),

    # ── Notizen / Ablageorte ──
    ("Merk dir, der WLAN-Code ist 12345.", ("note", "Notiert: der WLAN-Code — 12345")),
    ("Was hast du notiert?", ("note", "Ich habe noch keine Notizen gespeichert.")),
    ("Merk dir, der Reisepass liegt in der Schublade im Arbeitszimmer.", ("places", "Reisepass")),
    ("Wo ist der Ersatzschlüssel?", None),

    # ── Licht mit Uhrzeit ──
    ("Schalte um 19 Uhr das Licht im Wohnzimmer ein.", ("light_schedule", "Lichtbefehl um 19:00 Uhr aus.")),
    ("Mach das Licht im Flur um halb acht aus", ("light_schedule", "Lichtbefehl um 19:30 Uhr aus.")),
    ("Schalte morgen früh um 6 das Licht in der Küche an",
     ("light_schedule", "Lichtbefehl morgen um 06:00 Uhr aus.")),
    ("Mach das Licht im Bad an.", ("light_command", "Licht geschaltet.")),
    ("Dimme das Licht um zwei Stufen", ("light_command", "Licht geschaltet.")),
    ("Erinnere mich um 8 an die Lampe im Keller", ("reminder", "um 20:00 Uhr an: die Lampe im Keller.")),

    # ── Kalender (Uhrzeit aus dem Parser, nicht aus dem LLM) ──
    ("Trag Zahnarzt morgen um halb acht ein.", ("calendar", "um 07:30 Uhr eingetragen")),
    ("Trage einen Termin Friseur am Montag um 15 Uhr in den Kalender ein", ("calendar", "um 15:00 Uhr eingetragen")),
    ("Ich trage heute ein rotes Kleid.", None),

    # ── Kurze Hausfragen ohne Sprachmodell (Probelauf 21.12.) ──
    ("Wie spät ist es?", ("home_status", "Es ist ")),

    # ── Sonstiges / Fragen → Sprachmodell ──
    ("Was ist die Hauptstadt von Frankreich?", None),
    ("Wie wird das Wetter morgen um 8?", ("weather", "wo ihr wohnt")),
    ("Um wie viel Uhr fährt der Zug morgen?", None),
    ("Ich muss morgen um halb acht zum Arzt.", None),
    ("Die Lampe im Flur ist kaputt.", None),
    ("Wie viel Akku hast du?", ("runtime_question", "80 %")),
    ("Was haben wir heute besprochen?", ("conversation_summary", "noch nicht miteinander gesprochen")),
]


@pytest.mark.parametrize("text,expected", ROWS, ids=[r[0][:50] for r in ROWS])
def test_voice_regression(core, text, expected):
    result = _run(core, text)
    if expected is None:
        assert result is None, f"sollte ans Sprachmodell gehen, wurde aber von {result} beantwortet"
        return
    assert result is not None, "wurde nicht lokal beantwortet"
    skill, reply = result
    assert skill == expected[0], reply
    assert expected[1] in reply


# ── Gespeicherte Zeitpunkte (nicht nur der Antworttext) ─────────────────────

def _last_fire_local():
    from app.database.db import get_connection
    with get_connection() as conn:
        row = conn.execute("SELECT text, fire_at FROM reminders ORDER BY id DESC LIMIT 1").fetchone()
    return row["text"], datetime.fromisoformat(row["fire_at"]).astimezone(NOW.tzinfo)


@pytest.mark.parametrize("text,offset,hm,label", [
    ("Erinnere mich morgen um halb acht an den Müll", 1, (7, 30), "den Müll"),
    ("Erika, erinnere mich am Montag abends um 8 an die Mülltonne.", _weekday_offset(0), (20, 0), "die Mülltonne"),
    ("Erinnere mich nächsten Freitag um 9 an die Steuer", _weekday_offset(4) or 7, (9, 0), "die Steuer"),
    ("Erinnere mich übernächsten Montag um 10 Uhr an den TÜV", _weekday_offset(0) + 7, (10, 0), "den TÜV"),
    ("Erinnere mich in 3 Tagen um 9 an die Reifen", 3, (9, 0), "die Reifen"),
    ("Erinnere mich am Donnerstag um 8 an den Müll", 0, (20, 0), "den Müll"),
    ("Erinnere mich am Donnerstag um 9 Uhr morgens an den Müll", 7, (9, 0), "den Müll"),
])
def test_reminder_fire_time(core, text, offset, hm, label):
    reply = core._try_reminder_command(text, None)
    assert reply and reply.endswith(f"an: {label}.")
    stored_text, fire = _last_fire_local()
    assert stored_text == label
    assert (fire.date(), fire.hour, fire.minute) == ((NOW + timedelta(days=offset)).date(), *hm)


def test_light_schedule_stores_clean_command(core):
    from app.database.db import get_connection
    assert core._try_light_schedule_command("Schalte morgen um halb acht das Licht im Flur ein", None) == \
        "Okay, ich führe den Lichtbefehl morgen um 07:30 Uhr aus."
    with get_connection() as conn:
        row = conn.execute("SELECT text, light_command, fire_at FROM reminders").fetchone()
    assert row["light_command"] == "Schalte das Licht im Flur ein"
    assert row["text"] == "Lichtbefehl um 07:30 Uhr"
    fire = datetime.fromisoformat(row["fire_at"]).astimezone(NOW.tzinfo)
    assert (fire.date(), fire.hour, fire.minute) == ((NOW + timedelta(days=1)).date(), 7, 30)


def test_alarm_sets_timer_until_clock(core):
    from app.api.routers.timer import get_timer_status
    assert core._try_timer_command("Stell einen Wecker auf 19:15 Uhr") == "Wecker um 19:15 Uhr gestellt."
    timers = get_timer_status()["timers"]
    assert timers[0]["label"] == "Wecker 19:15"
    assert abs(timers[0]["duration_seconds"] - 75 * 60) <= 1


# ── Parser direkt ───────────────────────────────────────────────────────────

THU_18 = NOW


def _at(text, now=THU_18):
    w = tp.parse_when(text, now)
    if w.unsupported or w.at is None:
        return None
    return ((w.at.date() - now.date()).days, w.at.hour, w.at.minute)


@pytest.mark.parametrize("text,expected", [
    ("um 7", (0, 19, 0)),                         # mehrdeutig → nächstes Vorkommen (12h)
    ("um 7 Uhr", (0, 19, 0)),
    ("um 07:00", (1, 7, 0)),                      # führende Null = 24h
    ("um 19:30", (0, 19, 30)),
    ("um 15.30 Uhr.", (1, 15, 30)),               # vorbei → morgen
    ("15 Uhr 30", (1, 15, 30)),
    ("um acht", (0, 20, 0)),
    ("halb acht", (0, 19, 30)),
    ("viertel nach sieben", (0, 19, 15)),
    ("viertel vor acht", (0, 19, 45)),
    ("dreiviertel acht", (0, 19, 45)),
    ("viertel acht", (0, 19, 15)),
    ("fünf vor halb acht", (0, 19, 25)),
    ("fünf nach halb acht", (0, 19, 35)),
    ("zwanzig vor acht", (0, 19, 40)),
    ("um acht abends", (0, 20, 0)),
    ("abends um 8", (0, 20, 0)),
    ("um 11 nachts", (0, 23, 0)),
    ("um 1 mittags", (1, 13, 0)),
    ("nachmittags um 3", (1, 15, 0)),
    ("halb eins nachts", (1, 0, 30)),
    ("um 12", (1, 12, 0)),                         # 12 ohne Tageszeit = Mittag
    ("um Mitternacht", (1, 0, 0)),
    ("um zwanzig Uhr dreißig", (0, 20, 30)),
    ("morgen um halb acht", (1, 7, 30)),           # anderer Tag: 6–12 wie gesagt
    ("morgen um 3", (1, 15, 0)),                   # anderer Tag: 1–5 → nachmittags
    ("morgen früh um 6", (1, 6, 0)),
    ("Morgen Abend um halb neun", (1, 20, 30)),
    ("übermorgen um 15 Uhr", (2, 15, 0)),
    ("in 3 Tagen um 9", (3, 9, 0)),
    ("Freitagabend um 8", (1, 20, 0)),
    ("heute Abend um acht", (0, 20, 0)),
    ("am Donnerstag um 8", (0, 20, 0)),           # heutiger Wochentag, kommt heute noch
    ("am Donnerstag um 9 Uhr morgens", (7, 9, 0)),  # heutiger Wochentag, vorbei → in 7 Tagen
    ("nächsten Donnerstag um 9", (7, 9, 0)),
    ("nächsten Freitag um 9", (1, 9, 0)),
    ("übernächsten Freitag um 9", (8, 9, 0)),
    ("um 8 Uhr ein Brot kaufen", (0, 20, 0)),      # „ein“ ist keine Minute
])
def test_parse_when(text, expected):
    assert _at(text) == expected


@pytest.mark.parametrize("text", [
    "heute um 9 Uhr morgens", "heute morgen um 7", "jeden Tag um 8", "täglich um 7", "montags um 8",
    "am 24.12. um 8", "kurz nach acht", "um 25:10 Uhr", "am Wochenende um 10", "nächste Woche um 9",
    "um 12 Uhr abends", "morgen oder übermorgen um 8", "um 8 oder um 9",
])
def test_parse_when_unsupported(text):
    assert tp.parse_when(text, THU_18).unsupported


@pytest.mark.parametrize("text", [
    "um zwei Grad wärmer", "um 20 Prozent", "um 10 Minuten", "Guten Morgen", "das ist mir zu früh", "Abendessen",
    "um zwei Stufen dunkler",
])
def test_parse_when_no_time(text):
    w = tp.parse_when(text, THU_18)
    assert w.at is None and not w.unsupported and w.day_offset is None


def test_twelve_hour_rule_morning():
    early = THU_18.replace(hour=6, minute=0)
    late = THU_18.replace(hour=22, minute=0)
    assert _at("um 7", early) == (0, 7, 0)
    assert _at("um 7", late) == (1, 7, 0)
    assert _at("halb acht", late) == (1, 7, 30)


@pytest.mark.parametrize("text,seconds", [
    ("anderthalb Stunden", 5400), ("eine halbe Stunde", 1800), ("zweieinhalb Minuten", 150),
    ("1 Stunde 20", 4800), ("90 Sekunden", 90), ("eine Stunde und zwanzig Minuten", 4800),
    ("neunundneunzig Minuten", 5940), ("eine Viertelstunde", 900), ("in einer Dreiviertelstunde", 2700),
    ("eine dreiviertel Stunde", 2700), ("2 Minuten 30", 150), ("1 Stunde 20 Uhr", 3600),
    ("einundsechzig Sekunden", 61), ("ein paar Minuten", None), ("10 Minuten für die Nudeln", 600),
    ("2 Stunden, 15 Minuten und 30 Sekunden", 8130),
])
def test_parse_duration(text, seconds):
    assert tp.parse_duration_seconds(text) == seconds


@pytest.mark.parametrize("word,value", [
    ("null", 0), ("eins", 1), ("zwölf", 12), ("siebzehn", 17), ("dreißig", 30), ("dreissig", 30),
    ("einundzwanzig", 21), ("neunundneunzig", 99), ("hundert", 100), ("halbe", 0.5), ("anderthalb", 1.5),
    ("eineinhalb", 1.5), ("dreieinhalb", 3.5), ("42", 42), ("1,5", 1.5), ("paar", None), ("Uhr", None),
])
def test_number_from_word(word, value):
    assert tp.number_from_word(word) == value


@pytest.mark.parametrize("text,clean", [
    ("den Müll morgen um halb acht", "den Müll"),
    ("die Mülltonne am Montag abends um 8", "die Mülltonne"),
    ("Schalte um 19 Uhr das Licht im Wohnzimmer ein", "Schalte das Licht im Wohnzimmer ein"),
    ("den Kuchen in 25 Minuten", "den Kuchen"),
    ("Guten Morgen Erika", "Guten Morgen Erika"),
    ("die Pizza in der Früh um 7", "die Pizza"),
])
def test_strip_time_expressions(text, clean):
    assert tp.strip_time_expressions(text, THU_18) == clean


def test_describe_when():
    assert tp.describe_when(THU_18.replace(hour=19), THU_18) == "um 19:00 Uhr"
    assert tp.describe_when(THU_18 + timedelta(days=1), THU_18) == "morgen um 18:00 Uhr"
    assert tp.describe_when(THU_18 + timedelta(days=2), THU_18) == "übermorgen um 18:00 Uhr"
    assert tp.describe_when(THU_18 + timedelta(days=4), THU_18) == "am Montag um 18:00 Uhr"
    assert tp.describe_when(THU_18 + timedelta(days=8), THU_18).startswith("am Freitag, ")


def test_tools_share_duration_formatter():
    from app.brain import tools
    assert tools.format_duration_de is tp.format_duration_de
    assert tp.format_duration_de(5400) == "1 Stunde und 30 Minuten"
    assert tp.format_duration_de(61) == "1 Minute und 1 Sekunde"


@pytest.mark.parametrize("text,title,hm", [
    ("Trag Zahnarzt morgen um halb acht ein.", "Zahnarzt", "07:30"),
    ("erstelle einen Kalendereintrag für morgen 14 Uhr mit dem Namen Test 1", "Test 1", "14:00"),
    ("Kalendereintrag für morgen 13 Uhr mit dem Namen Test", "Test", "13:00"),
    ("Trage einen Termin Friseur am Montag um 15 Uhr in den Kalender ein", "Friseur", "15:00"),
])
def test_calendar_title_without_llm(core, text, title, hm):
    parsed = core._calendar_local_parse(text)
    assert parsed is not None and parsed[0] == title and parsed[2] == hm
