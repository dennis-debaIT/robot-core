"""Verstümmelte Titel nicht eintragen, sondern nachfragen; eben Eingetragenes löschen, verschieben, umbenennen."""
from __future__ import annotations

import pytest

from app.modules.calendar import change, speech, titles
from tests.test_calendar_talk import book  # noqa: F401
from tests.test_calendar_voice import cal  # noqa: F401

ME = "Tobias"


@pytest.fixture(autouse=True)
def fresh():
    speech._open.clear(); change._made.clear()


def make(text, person=ME):
    return speech.create(text, person)


@pytest.mark.parametrize("text, title", [
    ("trag bitte in den Kalender ein dass Kim um 14 Uhr für Lina vorbeikommt", "Kim kommt für Lina vorbei"),
    ("trag ein das Kim um 14 Uhr für Lina vorbeikommt", "Kim kommt für Lina vorbei"),
    ("trag ein, dass Tante Kim am Freitag um 3 zu Besuch kommt", "Tante Kim kommt zu Besuch"),
    ("trag ein um 14 Uhr kommt Kim für Lina vorbei", "Kim kommt für Lina vorbei"),
    ("trag ein dass ich um 15 Uhr Kim abhole", "Kim abholen"),
    ("trag ein dass ich morgen um 9 zum Zahnarzt muss", "Zahnarzt"),
    ("trag ein dass Lina um 10 Geburtstag hat", "Lina Geburtstag"),
    ("trag ein dass um 8 Uhr bei Oma die Handwerker kommen", "Bei Oma kommen die Handwerker"),
    ("trag ein Oma holt um 15 Uhr Lina ab", "Oma holt Lina ab"),
    ("trag das Treffen mit Kim um 14 Uhr ein", "Treffen mit Kim"),
    ("trag um 18 Uhr mit Lina zum Schwimmen ein", "Mit Lina zum Schwimmen"),
    ("trag um 12 Uhr Essen ein", "Essen"),
    ("trag um 12 Uhr ein Treffen Vorstand ein", "Treffen Vorstand"),
    ("trag ein dass die Schule morgen ausfällt", "Schule fällt aus"),
    ("trag morgen um 9 Müll rausbringen ein", "Müll rausbringen"),
    ("erstelle bitte einen Termin für 14 Uhr mit dem Titel kim kommt für Lina vorbei", "Kim kommt für Lina vorbei"),
])
def test_titles(text, title):
    got = speech.title_of(text)
    assert got == title and not titles.problem(got)


def test_missing_name_is_asked_and_time_can_be_corrected(book):
    said = make("trag bitte in den Kalender ein dass um 14:11 Uhr für Lina vorbeikommt")
    assert not book.made and "für Lina vorbeikommt" in said and "14:11" in said and said.endswith("Wie soll der Termin heißen?")
    said = speech.title_answer("Kim kommt um 14 Uhr für Lina vorbei", ME)
    assert "'Kim kommt für Lina vorbei'" in said and "14:00" in said
    assert [m[1] for m in book.made] == ["Kim kommt für Lina vorbei"]


@pytest.mark.parametrize("answer, title", [("Kim kommt vorbei", "Kim kommt vorbei"), ("Der Titel ist Besuch von Kim", "Besuch von Kim"), ("er soll Kinderturnen heißen", "Kinderturnen"),
                                           ("Licht im Keller reparieren", "Licht im Keller reparieren")])
def test_answers(book, answer, title):
    assert make("trag für morgen 10 Uhr einen Termin ein") == speech.ASK_TITLE
    assert f"'{title}'" in speech.title_answer(answer, ME)
    assert book.made[0][1] == title and book.made[0][2].isoformat() == "2027-01-04T10:00:00"


def test_answer_with_another_day(book):
    make("trag für morgen 10 Uhr einen Termin ein")
    assert "10:00" in speech.title_answer("Zahnarzt am Freitag", ME)
    assert book.made[0][1] == "Zahnarzt" and book.made[0][2].isoformat() == "2027-01-08T10:00:00"


@pytest.mark.parametrize("other", ["Wie spät ist es?", "Mach das Licht im Flur an", "Trag morgen um 9 Friseur ein"])
def test_something_else_is_no_title(book, other):
    make("trag für morgen 10 Uhr einen Termin ein")
    assert speech.title_answer(other, ME) is None and not book.made


def test_no_and_other_person(book):
    make("trag für morgen 10 Uhr einen Termin ein")
    assert speech.title_answer("Kim kommt", "Lina") is None
    assert speech.title_answer("nein, lass es", ME) == "Okay, dann trage ich nichts ein." and not book.made


def test_title_survives_the_next_question(book):
    assert make("trag bitte einen Termin ein") == speech.ASK_TITLE
    assert speech.title_answer("Kim kommt vorbei", ME) == speech.ASK_DAY
    assert "'Kim kommt vorbei'" in speech.answer("morgen um 9 Uhr", ME)


@pytest.mark.parametrize("text", ["lösche bitte diesen Termin den du gerade erstellt hast", "Lösch den Termin, den du eben eingetragen hast", "lösch den gerade erstellten Termin wieder",
                                  "lösch den Termin von eben", "lösch diesen Termin", "Lösch den letzten Termin wieder", "kannst du den Termin den ich gerade eingetragen habe wieder löschen"])
def test_delete_the_one_just_made(book, text):
    make("trag morgen um 9 Uhr Friseur Max ein"); make("trag morgen um 14 Uhr Kinderturnen ein")
    assert change.handle(text, ME).startswith("Gelöscht: Kinderturnen")
    assert not book.at("Kinderturnen") and book.at("Friseur Max")
    assert "steht wieder" in change.undo(ME) and book.at("Kinderturnen")


def test_only_the_right_one(book):
    make("trag morgen um 9 Uhr Friseur Max ein"); make("trag morgen um 14 Uhr Kinderturnen ein")
    assert change.handle("lösch den Zahnarzt Termin", ME).startswith("Soll ich Zahnarzt")         # benannt: wie bisher mit Nachfrage
    change._pending.clear()
    assert "Friseur Max" in change.handle("lösch den Termin davor", ME) and book.at("Kinderturnen")
    assert "keinen Termin" in change.handle("lösch den Termin den du gerade erstellt hast", "Lina")
    assert change.handle("lösch den Termin am Freitag den du gerade erstellt hast", ME) and book.at("Kinderturnen")


def test_series_goes_completely(book):
    make("Trag jeden Montag um 18 Uhr Yoga ein")
    assert "ganze Serie" in change.handle("lösch den Termin den du gerade erstellt hast", ME) and not book.at("Yoga")


def test_move_and_rename(book):
    make("trag morgen um 14 Uhr Kinderturnen ein")
    assert "15:00" in change.handle("verschieb den Termin den du gerade erstellt hast auf 15 Uhr", ME)
    assert change.handle("der Termin soll Kim kommt vorbei heißen", ME).startswith("Umbenannt: Kim kommt vorbei")
    assert book.at("Kim kommt vorbei")[0].startswith("2027-01-04T15:00")
    assert "heißt wieder Kinderturnen" in change.undo(ME)
    assert change.handle("Benenne den Termin um in Turnen mit Lina", ME).startswith("Umbenannt: Turnen mit Lina")
    assert change.handle("lösch den Termin den du gerade erstellt hast", ME).startswith("Gelöscht: Turnen mit Lina")
    assert change.handle("Nenn mir den nächsten Termin", ME) is None


def test_model_tool_refuses_rubbish(book, monkeypatch):
    from app.brain.tools import ToolContext
    from app.modules.calendar import tools
    ctx = ToolContext.__new__(ToolContext)
    object.__setattr__(ctx, "person_name", ME)
    assert tools._add_event({"titel": "Dass für Lina vorbeikommt", "beginn": "2027-01-04T10:00"}, ctx).startswith("FEHLER")
    assert not book.made


def test_rename_by_name(book):
    assert change.handle("Benenne den Termin Zahnarzt um in Zahnarzt Lina", ME).startswith("Umbenannt: Zahnarzt Lina")
    assert book.at("Zahnarzt Lina") and not book.at("Zahnarzt")


def test_bare_order_and_afterthought(book):
    from importlib import import_module
    from types import SimpleNamespace
    skill = import_module("app.skills.003_calendar_title")
    say = lambda t: skill._handle(SimpleNamespace(message=t, person_name=ME))[0]  # noqa: E731
    assert say("erstelle einen Termin") == speech.ASK_TITLE
    assert say("Elternsprechtag") == speech.ASK_DAY and not book.made
    assert "'Kim kommt vorbei'" in say("Kim kommt morgen um 15 Uhr vorbei, trag das bitte ein")
    assert "'Zahnarzt'" in say("Ich habe morgen um 9 Uhr Zahnarzt, trag das bitte in den Kalender ein")
    assert say("Ich mag Nudeln, schreib das bitte ein") is None and say("Wie spät ist es?") is None


@pytest.mark.parametrize("data,question", [('{"title": "Spiel", "date": "", "time": ""}', "Für welchen Tag?"), ('{"title": "Spiel", "date": "2099-01-24", "time": ""}', "Um wie viel Uhr?")])
def test_the_model_never_invents_day_or_time(temp_db, monkeypatch, data, question):
    from types import SimpleNamespace
    from app.brain import llm_client, no_llm
    from app.integrations.robot_core import RobotCore
    from app.modules.calendar.service import CalendarWriteService
    made = []
    monkeypatch.setattr(no_llm, "active", lambda: False)
    monkeypatch.setattr(llm_client, "LLMRouter", lambda: SimpleNamespace(generate=lambda *a, **k: {"reply": data}))
    monkeypatch.setattr(CalendarWriteService, "resolve_entity", lambda self, p: "calendar.familie")
    monkeypatch.setattr(CalendarWriteService, "create_event", lambda self, *a: made.append(a) or True)
    core = SimpleNamespace(_CALENDAR_PATTERN=RobotCore._CALENDAR_PATTERN, _calendar_local_parse=lambda t: None, audit=SimpleNamespace(log_warn=lambda **k: pytest.fail(str(k))))
    said = RobotCore._try_calendar_command(core, "gibt es dafür einen Eintrag im Kalender? wenn nein, erstelle einen Termin für das Spiel", "Tobias")
    assert said == question and made == []
