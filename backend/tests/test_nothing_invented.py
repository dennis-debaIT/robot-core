"""Erfundene Termine und Laufzeiten: Das Modell nannte auf „Gib mir das Morgenbriefing“ einen Zahnarzt und ein Treffen, die es nicht gibt."""
import pytest

from app.brain.reply_guard import NO_CALENDAR, NO_RECORD, Gate, invented_appointment, invented_duration
from tests.test_lights_and_robots import h, say  # noqa: F401
from tests.test_floors import house  # noqa: F401
from tests.test_households import home  # noqa: F401

LIE = "Du hast morgen um 09:00 Uhr einen Termin beim Zahnarzt und um 14:30 Uhr ein Treffen mit Sarah. Das wird ein anstrengender Tag für dich."
DATA = "Kalender: morgen 14:00–15:00 Hitquiz, Freitag 9 Uhr Friseur"


def _run(text, known=DATA, truth="Im Kalender steht: Morgen: 14:00 Hitquiz."):
    g = Gate(claims=False, known=lambda: known, calendar=lambda s: truth)
    return "".join(g.push(c) for c in text) + g.finish()


def test_the_invented_day_is_replaced():
    assert _run(LIE) == "Im Kalender steht: Morgen: 14:00 Hitquiz." and _run(LIE, truth="") == NO_CALENDAR
    assert _run("Gern, Tobias. " + LIE).startswith("Gern, Tobias. ") and "Sarah" not in _run("Gern, Tobias. " + LIE)


@pytest.mark.parametrize("text", ["Du hast morgen um 14 Uhr einen Termin: Hitquiz.", "Am Freitag um 9:00 Uhr steht dein Friseurtermin an.", "Hast du morgen einen Termin beim Zahnarzt?",
                                  "Ein Termin beim Zahnarzt dauert meist eine halbe Stunde.", "Der Zug fährt um 8 Uhr.", "Dein Tag klingt entspannt."])
def test_true_and_general_sentences_stay(text):
    assert not invented_appointment(text, DATA)


@pytest.mark.parametrize("text", ["Du hast morgen einen Termin beim Zahnarzt.", "Heute steht ein Treffen mit Sarah an.", "Du hast heute keine Termine.", "Dein Friseurtermin ist am Freitag um 10 Uhr."])
def test_invented_ones_are_found(text):
    assert invented_appointment(text, DATA)


def test_durations_need_a_record():
    said = "Das Licht im Flur war heute insgesamt 4 Stunden und 12 Minuten an. Du bist ja ein echter Nachtschwärmer."
    assert _run(said) == NO_RECORD and _run(said, "Licht Flur: heute 4 Stunden und 12 Minuten") == said
    assert not invented_duration("Die Waschmaschine braucht etwa 90 Minuten.", "")


def test_own_earlier_words_are_no_proof(h):
    known = h.core._truth_source({"messages": [{"role": "system", "content": "x"}, {"role": "assistant", "content": LIE}, {"role": "user", "content": "Habe ich morgen Zahnarzt?"}]})["known"]()
    assert "Zahnarzt" not in known


@pytest.mark.parametrize("text", ["Gib mir das Morgenbriefing", "Tagesüberblick bitte", "Briefing", "Wie sieht mein Tag morgen aus?", "Gib mir einen Überblick über den Tag"])
def test_briefing_comes_from_data(h, monkeypatch, text):
    from app.services import summary_service as S
    monkeypatch.setattr(S, "collect", lambda *a: ["Heute hast du keine Termine."])
    monkeypatch.setattr(S, "tomorrow_facts", lambda: ["Morgen steht an: um 14:00 Uhr Hitquiz."])
    assert any(x in say(h, text) for x in ("Heute hast du keine Termine.", "um 14:00 Uhr Hitquiz"))


@pytest.mark.parametrize("text", ["Schalte das Morgenbriefing aus", "Wann kommt das Morgenbriefing?"])
def test_other_briefing_sentences_are_left_alone(h, text):
    assert "Guten" not in (say(h, text) or "")


def test_room_after_the_question_is_used(h, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    t = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    monkeypatch.setattr(P, "get_history", lambda self, e, *a, **k: [{"state": "on", "last_changed": t}])
    assert say(h, "Wie lange war das Licht heute an?").startswith("Welches Licht")
    assert say(h, "Bad").startswith("Das Licht Bad war heute") and h.sent == []


def test_a_free_day_needs_a_look_into_the_calendar():
    looked = "Termine der nächsten 14 Tage: Morgen 14:00 Uhr Hitquiz"
    free = "Morgen hast du ja mal wieder einen freien Tag zum Faulenzen."
    assert invented_appointment(free, "x") and not invented_appointment(free, looked)
    assert invented_appointment("Morgen steht noch nichts Konkretes fest.", "x")
    assert not invented_appointment("Du hast morgen keinen Termin am Vormittag, also kannst du ausschlafen.", looked)
    assert not invented_appointment("Morgen hast du leider keine Treffen im Kalender, nur das Hitquiz um 14 Uhr.", looked)
    assert invented_appointment("Morgen hast du um 9 Uhr einen Termin.", looked)


@pytest.mark.parametrize("text", ["Bereite mich auf morgen vor", "Erzähl mir von meinem Tag morgen", "Was erwartet mich morgen?", "Ist morgen ein voller Tag?", "Muss ich morgen früh raus?"])
def test_questions_about_tomorrow_use_the_data(h, monkeypatch, text):
    from app.services import summary_service as S
    monkeypatch.setattr(S, "tomorrow_facts", lambda: ["Morgen steht an: um 14:00 Uhr Hitquiz."])
    assert "Hitquiz" in say(h, text)


def test_how_long_a_device_ran_is_no_calendar_question():
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    assert P._CALENDAR_NOT_ME.search("Wie lange war heute der Fernseher an?") and not P._CALENDAR_NOT_ME.search("Was steht heute an?")


def test_a_guessed_moment_is_not_said():
    said = "Das war am Montag um 18:30 Uhr im Fitnessstudio."
    assert _run(said) == "Das weiß ich nicht sicher, und raten möchte ich nicht." and _run(said, "Montag 18:30 Sport") == said


def test_a_told_appointment_is_offered_and_only_entered_after_yes(h, monkeypatch):
    from app.modules.calendar.service import CalendarWriteService as C
    made = []
    monkeypatch.setattr(C, "resolve_entity", lambda self, p=None: "calendar.test")
    monkeypatch.setattr(C, "create_event", lambda self, e, t, a, b, *x, **k: made.append((t, a.weekday(), a.hour)) or True)
    q = "Ich habe am Dienstag um 15 Uhr einen Termin beim Friseur"
    assert say(h, q) == "Soll ich dir das in den Kalender eintragen: am Dienstag um 15 Uhr Friseur?" and made == []
    assert "eingetragen" in say(h, "Ja") and made == [("Friseur", 1, 15)]
    say(h, q), say(h, "Nein")
    assert "Kalender eintragen" not in (say(h, "Ich habe am Dienstag um 15 Uhr keinen Termin") or "") and len(made) == 1
