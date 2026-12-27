"""Fehlerbehebungen im Sprachpfad: Skill-Parser, TTS-Normalisierung, Stream-Ausgabe."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest


@pytest.fixture
def core(temp_db):
    from app.audit.service import AuditService
    from app.conversation.service import ConversationService
    from app.integrations.robot_core import RobotCore
    c = RobotCore.__new__(RobotCore)   # ohne __init__: nur Parser-/Skill-Logik
    c.audit = AuditService()
    c.conversation = ConversationService()
    return c


def _reminders():
    from app.database.db import get_connection
    with get_connection() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT id, text, fire_at, dismissed FROM reminders ORDER BY id").fetchall()]


def _add_reminder(text, minutes=60):
    from app.database.db import get_connection
    fire = (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO reminders(text, fire_at, person_name, notified, dismissed, created_at) VALUES (?,?,?,0,0,?)",
            (text, fire, None, datetime.now(timezone.utc).isoformat()),
        )


def _timers():
    from app.api.routers.timer import get_timer_status
    return [t for t in get_timer_status()["timers"] if not t.get("finished")]


# ── 1 Einkaufsliste: Verben/Füllwörter ──────────────────────────────────────

@pytest.mark.parametrize("text,item", [
    ("Schreib Milch auf die Einkaufsliste", "Milch"),
    ("Pack Butter auf die Einkaufsliste", "Butter"),
    ("Tu Käse auf die Einkaufsliste", "Käse"),
    ("Kannst du Milch auf die Einkaufsliste schreiben", "Milch"),
    ("Schreib bitte Milch auf die Einkaufsliste", "Milch"),
    ("Notiere Milch auf der Einkaufsliste", "Milch"),
    ("Füge Eier zur Einkaufsliste hinzu", "Eier"),
    ("Setz Haferflocken auf die Einkaufsliste", "Haferflocken"),
])
def test_shopping_item_without_verbs(text, item):
    from app.integrations.robot_core import RobotCore
    assert RobotCore._extract_shopping_item(text) == ("add", item)


def test_shopping_pronoun_goes_to_llm():
    from app.integrations.robot_core import RobotCore
    assert RobotCore._extract_shopping_item("Schreib es auf die Einkaufsliste") is None


# ── 2 Abkürzungen nur mit Wortgrenze ────────────────────────────────────────

def _tts(text):
    from app.voice.service import TtsService
    return TtsService.normalize_text(text)


def test_abbreviations_need_word_start():
    out = _tts("Ich habe einen Termin. Danach fliege ich nach Mallorca.")
    assert "Terminimal" not in out and "Mallorcirca" not in out
    assert "Termin" in out and "Mallorca" in out
    assert _tts("Das kostet ca. 5 Euro, z.B. heute") == "Das kostet circa 5 Euro, zum Beispiel heute"


# ── 3 Restzeit nur bei Timer-Bezug ──────────────────────────────────────────

def test_remaining_question_without_timer_goes_to_llm(core):
    assert core._try_timer_command("Wie lange dauert ein Flug nach Mallorca?") is None
    assert core._try_timer_command("Wie lange dauert der Timer noch?") == "Es läuft gerade kein Timer."


def test_remaining_question_with_timer_name(core):
    from app.api.routers.timer import set_timer
    set_timer({"duration_seconds": 600, "label": "Nudeln"})
    reply = core._try_timer_command("Wie lange noch bei den Nudeln?")
    assert reply and "Nudeln" in reply
    assert core._try_timer_command("Wie lange dauert ein Flug nach Mallorca?") is None


# ── 4 Notizen ───────────────────────────────────────────────────────────────

def test_note_query_is_not_saved(core):
    from app.services.note_service import NoteService
    reply = core._try_note_command("Was hast du notiert?", None)
    assert reply == "Ich habe noch keine Notizen gespeichert."
    assert NoteService().list_notes() == []


def test_note_strips_comma_and_dass(core):
    from app.services.note_service import NoteService
    core._try_note_command("Merk dir, ich mag Lasagne", None)
    core._try_note_command("Merk dir, dass der Schlüssel unter der Matte liegt", None)
    contents = [n["content"] for n in NoteService().list_notes()]
    assert "ich mag Lasagne" in contents
    assert "der Schlüssel unter der Matte liegt" in contents


def test_note_with_shopping_list_is_left_to_shopping_skill(core):
    from app.services.note_service import NoteService
    assert core._try_note_command("Notiere Milch auf der Einkaufsliste", None) is None
    assert NoteService().list_notes() == []


# ── 5 Erinnerungen löschen ──────────────────────────────────────────────────

def test_delete_all_reminders_is_not_listing(core):
    _add_reminder("Zahnarzt")
    _add_reminder("Wäsche")
    assert core._try_reminder_command("Lösche alle Erinnerungen", None) == "Alle Erinnerungen gelöscht."
    assert all(r["dismissed"] == 1 for r in _reminders())


def test_delete_specific_reminder_only(core):
    _add_reminder("den Zahnarzt anrufen")
    _add_reminder("Wäsche aufhängen")
    reply = core._try_reminder_command("Lösche die Erinnerung an den Zahnarzt", None)
    assert "Zahnarzt" in reply
    state = {r["text"]: r["dismissed"] for r in _reminders()}
    assert state == {"den Zahnarzt anrufen": 1, "Wäsche aufhängen": 0}


def test_delete_unknown_reminder_says_so(core):
    _add_reminder("Wäsche aufhängen")
    reply = core._try_reminder_command("Lösche die Erinnerung an den Friseur", None)
    assert "keine Erinnerung" in reply
    assert _reminders()[0]["dismissed"] == 0


# ── 6 "daran," ──────────────────────────────────────────────────────────────

def test_reminder_daran_with_comma(core):
    reply = core._try_reminder_command("Erinnere mich in 20 Minuten daran, den Ofen auszuschalten", None)
    assert reply == "Ich erinnere dich in 20 Minuten daran, den Ofen auszuschalten."
    assert _reminders()[0]["text"] == "den Ofen auszuschalten"


# ── 7 morgen/übermorgen, 15.30 Uhr, 15 Uhr 30 ───────────────────────────────

def _fire_local():
    return datetime.fromisoformat(_reminders()[-1]["fire_at"]).astimezone()


def test_reminder_tomorrow_with_dot_time(core):
    reply = core._try_reminder_command("Erinnere mich morgen um 15.30 Uhr an den Zahnarzt", None)
    assert reply == "Ich erinnere dich morgen um 15:30 Uhr an: den Zahnarzt."
    fire = _fire_local()
    tomorrow = (datetime.now(timezone.utc).astimezone() + timedelta(days=1)).date()
    assert (fire.date(), fire.hour, fire.minute) == (tomorrow, 15, 30)


def test_reminder_day_after_tomorrow_uhr_minutes(core):
    reply = core._try_reminder_command("Erinnere mich übermorgen um 15 Uhr 30 an die Steuer", None)
    assert reply == "Ich erinnere dich übermorgen um 15:30 Uhr an: die Steuer."
    fire = _fire_local()
    day = (datetime.now(timezone.utc).astimezone() + timedelta(days=2)).date()
    assert (fire.date(), fire.hour, fire.minute) == (day, 15, 30)


def test_reminder_unclear_goes_to_llm(core):
    assert core._try_reminder_command("Erinnere mich morgen früh an den Müll", None) is None
    assert core._try_reminder_command("Erinnere mich am 24.12. um 9 Uhr an den Müll", None) is None
    assert core._try_reminder_command("Erinnere mich jeden Montag um 9 Uhr an den Müll", None) is None
    assert core._try_reminder_command("Erinnere mich um 25:10 Uhr an den Müll", None) is None
    assert _reminders() == []


# ── 8 Dauer-Zahlwörter ──────────────────────────────────────────────────────

@pytest.mark.parametrize("text,seconds", [
    ("stell einen timer auf achtzehn minuten", 18 * 60),
    ("stell einen timer auf fünfundzwanzig minuten", 25 * 60),
    ("stell einen timer auf vierzehn minuten", 14 * 60),
    ("in einer minute", 60),
    ("in einer stunde", 3600),
    ("eine halbe stunde", 1800),
    ("in einer halben stunde", 1800),
    ("anderthalb stunden", 5400),
    ("eineinhalb stunden", 5400),
    ("dreiundvierzig sekunden", 43),
    ("90 sekunden", 90),
    ("1,5 stunden", 5400),
    ("ein paar minuten", None),
])
def test_parse_duration(text, seconds):
    from app.integrations.robot_core import RobotCore
    assert RobotCore._parse_duration_seconds(text) == seconds


# ── 9 Zahlwort ist kein Timer-Name ──────────────────────────────────────────

def test_timer_label_not_number_word(core):
    reply = core._try_timer_command("Stell einen Timer für zehn Minuten")
    assert reply == "Timer auf 10 Minuten gestellt. Ich melde mich wenn die Zeit um ist."
    assert core._extract_timer_label("Stell einen Timer für eine halbe Stunde") is None
    assert core._extract_timer_label("Stell einen Timer für zehn Minuten für die Nudeln") == "Nudeln"


# ── 10 Dauer-Ausgaben ───────────────────────────────────────────────────────

def test_duration_texts_singular_and_half(core):
    assert core._try_timer_command("Stell einen Timer auf 1 Minute") == \
        "Timer auf 1 Minute gestellt. Ich melde mich wenn die Zeit um ist."
    assert core._try_timer_command("Stell einen Timer auf 0,5 Stunden").startswith("Timer auf 30 Minuten gestellt")
    assert core._try_timer_command("Stell einen Timer auf 2,5 Minuten").startswith("Timer auf 2 Minuten und 30 Sekunden gestellt")
    assert core._try_reminder_command("Erinnere mich in einer Minute an den Tee", None) == \
        "Ich erinnere dich in 1 Minute an: den Tee."


def test_tool_timer_duration_text(temp_db):
    from app.brain import tools as T
    ctx = T.ToolContext()
    call = lambda **a: {"id": "c", "type": "function", "function": {"name": "timer_setzen", "arguments": json.dumps(a)}}
    assert T.execute(call(minuten=1, bezeichnung="Tee"), ctx) == "OK: Timer „Tee“ über 1 Minute läuft."
    assert T.execute(call(minuten=90, bezeichnung="Brot"), ctx) == "OK: Timer „Brot“ über 1 Stunde und 30 Minuten läuft."


# ── 11 Timer gezielt stoppen ────────────────────────────────────────────────

def test_stop_named_timer_only(core):
    from app.api.routers.timer import set_timer
    set_timer({"duration_seconds": 600, "label": "Nudeln"})
    set_timer({"duration_seconds": 900, "label": "Pizza"})
    reply = core._try_timer_command("Stopp den Nudel-Timer")
    assert reply == "Timer „Nudeln“ gestoppt."
    assert [t["label"] for t in _timers()] == ["Pizza"]


def test_stop_ambiguous_asks_and_alle_stops_all(core):
    from app.api.routers.timer import set_timer
    set_timer({"duration_seconds": 600, "label": "Nudeln"})
    set_timer({"duration_seconds": 900, "label": "Pizza"})
    reply = core._try_timer_command("Timer stoppen")
    assert reply.startswith("Welchen Timer")
    assert len(_timers()) == 2
    assert core._try_timer_command("Stopp den zweiten Timer") == "Timer „Pizza“ gestoppt."
    set_timer({"duration_seconds": 300, "label": "Tee"})
    assert core._try_timer_command("Stopp alle Timer") == "Alle Timer gestoppt."
    assert _timers() == []


def test_stop_single_timer(core):
    from app.api.routers.timer import set_timer
    set_timer({"duration_seconds": 600, "label": "Tee"})
    assert core._try_timer_command("Timer stoppen") == "Timer gestoppt."
    assert _timers() == []


# ── 12 Stream-Abbruch: nicht doppelt sprechen ───────────────────────────────

class _BrokenStream:
    headers: dict = {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        chunk = {"choices": [{"delta": {"content": "Hallo, ich bin "}}]}
        yield f"data: {json.dumps(chunk)}\n".encode()
        raise TimeoutError("timed out")


def test_stream_abort_after_output_does_not_refetch(monkeypatch, temp_db):
    from app.brain.llm_client import ExternalLLMClient
    monkeypatch.setenv("LLM_PROVIDER", "openai_compat")
    monkeypatch.setenv("LLM_API_URL", "http://example.invalid/v1/chat/completions")
    client = ExternalLLMClient()
    monkeypatch.setattr(client, "_open_request", lambda body, timeout_seconds: _BrokenStream())
    calls = []

    def fallback(payload, timeout_seconds):
        calls.append(1)
        yield "Hallo, ich bin Erika."

    monkeypatch.setattr(client, "_stream_via_nonstream_fallback", fallback)
    out = list(client.stream_generate({"messages": [{"role": "user", "content": "Hi"}]}))
    assert out == ["Hallo, ich bin "]
    assert calls == []


# ── 13 Leerzeichen an Stückgrenzen ──────────────────────────────────────────

def test_chunks_keep_spaces():
    from app.brain.llm_client import ExternalLLMClient
    from app.integrations.robot_core import RobotCore
    text = ("Das kann es leicht geben, wenn der Text lang genug ist und über mehrere Stücke "
            "verteilt werden muss, damit die Ausgabe flüssig bleibt.")
    for pieces in (ExternalLLMClient._chunk_text(text, 30), RobotCore._stream_delta_pieces(text, 30)):
        assert len(pieces) > 1
        assert "".join(pieces) == text
        assert all(len(p) <= 31 for p in pieces)


# ── 14 Ordinalzahl vs. Satzende ─────────────────────────────────────────────

def test_ordinal_not_at_sentence_end():
    assert _tts("Bayern steht auf Platz 1. Dortmund folgt.") == "Bayern steht auf Platz 1, Dortmund folgt"
    assert _tts("Der 1. FC Köln spielt in der 2. Bundesliga") == "Der erste FC Köln spielt in der zweiten Bundesliga"
    assert _tts("Am 3. Mai") == "Am dritten Mai"


# ── 15 Kleinere ─────────────────────────────────────────────────────────────

def test_calendar_pattern_needs_command():
    from app.integrations.robot_core import RobotCore
    p = RobotCore._CALENDAR_PATTERN
    assert not p.search("Ich trage heute ein rotes Kleid")
    assert p.search("Trag Zahnarzt morgen um 10 Uhr ein")
    assert p.search("Bitte trag den Zahnarzt am Montag ein")
    assert p.search("Trage einen Termin Zahnarzt für Montag ein")


def test_conversation_summary_uses_local_midnight(core, monkeypatch):
    from app.database.db import get_connection
    local_midnight = datetime.now(timezone.utc).astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    before = (local_midnight - timedelta(minutes=5)).astimezone(timezone.utc).isoformat()
    after = (local_midnight + timedelta(minutes=5)).astimezone(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute("INSERT INTO conversation_messages(role, message, created_at) VALUES ('user', 'gestern', ?)", (before,))
        conn.execute("INSERT INTO conversation_messages(role, message, created_at) VALUES ('user', 'heute', ?)", (after,))
    monkeypatch.setattr(core.conversation, "extract_topics", lambda msg: [])
    reply = core._try_conversation_summary("Was haben wir heute besprochen?", None)
    assert reply.startswith("Heute haben wir 1 Mal")


def test_note_search_with_umlauts(temp_db):
    from app.services.note_service import NoteService
    svc = NoteService()
    svc.create(title="Größe Schuhe", content="Ölwechsel bei 43")
    assert svc.search("größe")[0]["title"] == "Größe Schuhe"
    assert svc.search("ÖLWECHSEL")[0]["title"] == "Größe Schuhe"
    assert svc.search("fehlt") == []


def test_stt_get_model_is_locked(monkeypatch):
    import sys
    import threading
    import time
    import types
    from app.voice import stt_service
    created = []

    class FakeModel:
        def __init__(self, *a, **k):
            time.sleep(0.05)
            created.append(1)

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=FakeModel))
    monkeypatch.setattr(stt_service, "_model", None)
    threads = [threading.Thread(target=stt_service._get_model) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert created == [1]


def test_shopping_remove_prefers_exact(core, monkeypatch):
    from app.services import sync_service
    items = [{"id": 1, "text": "Hafermilch"}, {"id": 2, "text": "Milch"}]
    deleted = []
    monkeypatch.setattr(sync_service, "list_items", lambda *a, **k: items)
    monkeypatch.setattr(sync_service, "delete_item", lambda i, *a, **k: deleted.append(i))
    reply = core._try_shopping_command("Lösche Milch von der Einkaufsliste")
    assert deleted == [2]
    assert reply == '"Milch" wurde von der Einkaufsliste entfernt.'
