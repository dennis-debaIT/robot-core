"""Offene Fäden (Stufe 3a): merken, nachfragen, erkennen, Abendrückblick."""
from datetime import datetime, timedelta, timezone

import pytest

from app.brain.tools import ToolContext
from app.database.db import get_connection
from app.modules.threads import extract as tx
from app.modules.threads import service as ts
from app.modules.threads import tools as tt


@pytest.fixture(autouse=True)
def _db(temp_db, monkeypatch):
    monkeypatch.setattr(ts, "_in_window", lambda: True)
    pushes = []
    monkeypatch.setattr("app.services.push_service.send_notification",
                        lambda *a, **k: pushes.append((a, k)) or 1)
    yield pushes


def _tool(name):
    return next(t for t in tt.tools({}) if t.name == name)


def _due(tid):
    with get_connection() as conn:
        conn.execute("UPDATE threads SET next_ask_at=? WHERE id=?",
                     ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(), tid))


def _conv(person):
    with get_connection() as conn:
        return [r["message"] for r in conn.execute(
            "SELECT message FROM conversation_messages WHERE person_name=? AND role='assistant'", (person,))]


def test_remember_dedupe_and_context():
    ctx = ToolContext(person_name="Dennis")
    out = _tool("faden_merken").run({"text": "Reifen wechseln", "frage": "Hast du die Reifen gewechselt?",
                                     "art": "vorhaben", "in_tagen": 7}, ctx)
    assert out.startswith("OK")
    again = _tool("faden_merken").run({"text": "die Reifen wechseln", "frage": "x"}, ctx)
    assert again.startswith("HINWEIS")
    assert len(ts.open_for("Dennis")) == 1
    assert "Reifen wechseln" in ts.context_for("Dennis")
    assert ts.context_for("Marie") is None
    assert _tool("faden_merken").run({"text": "x", "frage": "y"}, ToolContext(person_name=None)).startswith("FEHLER")


def test_impulse_display_caps_and_sensitive_kinds():
    a = ts.create("Dennis", "Vorstellungsgespräch", "Wie lief das Vorstellungsgespräch?", "termin", 1)
    b = ts.create("Dennis", "Kopfschmerzen", "Geht es dir besser?", "befinden", 1)
    assert ts.take_impulse("Dennis") is None          # noch nicht fällig
    _due(a["id"]); _due(b["id"])
    imp = ts.take_impulse("Dennis", channel="display")
    assert imp["question"] == "Wie lief das Vorstellungsgespräch?"
    assert _conv("Dennis") == ["Wie lief das Vorstellungsgespräch?"]
    assert ts.take_impulse("Dennis", channel="app") is None    # Mindestabstand (GAP_HOURS)
    with get_connection() as conn:
        conn.execute("UPDATE threads SET last_asked_at=? WHERE last_asked_at IS NOT NULL",
                     ((datetime.now(timezone.utc) - timedelta(hours=4)).isoformat(),))
    assert ts.take_impulse("Dennis", channel="display") is None   # Befinden nie am Display
    assert ts.take_impulse("Dennis", channel="app")["question"] == "Geht es dir besser?"


def test_daily_cap_window_and_optout(monkeypatch):
    for i, text in enumerate(("Mama anrufen", "Papa anrufen", "Rasen mähen", "Keller aufräumen", "Fahrrad reparieren")):
        _due(ts.create("Dennis", text, f"Frage {i}?", "vorhaben")["id"])
    monkeypatch.setattr(ts, "GAP_HOURS", 0)
    assert all(ts.take_impulse("Dennis") for _ in range(ts.DAILY_CAP))
    assert ts.take_impulse("Dennis") is None                # höchstens DAILY_CAP (4) pro Tag
    monkeypatch.setattr(ts, "_in_window", lambda: False)
    _due(ts.create("Marie", "Kuchen backen", "Hast du gebacken?")["id"])
    assert ts.take_impulse("Marie") is None                 # außerhalb des Zeitfensters
    monkeypatch.setattr(ts, "_in_window", lambda: True)
    out = _tool("faden_aendern").run({"aktion": "nachfragen_aus"}, ToolContext(person_name="Marie"))
    assert out.startswith("OK") and ts.take_impulse("Marie") is None
    _tool("faden_aendern").run({"aktion": "nachfragen_an"}, ToolContext(person_name="Marie"))
    assert ts.take_impulse("Marie")["question"] == "Hast du gebacken?"


def test_change_done_postpone_drop_and_evening_review(monkeypatch):
    ctx = ToolContext(person_name="Dennis")
    ts.create("Dennis", "Reifen wechseln", "Reifen?")
    ts.create("Dennis", "Steuererklärung abgeben", "Steuer?")
    ts.create("Dennis", "Keller aufräumen", "Keller?")
    assert _tool("faden_aendern").run({"was": "Reifen", "aktion": "erledigt"}, ctx).startswith("OK")
    assert _tool("faden_aendern").run({"was": "Steuer", "aktion": "verschieben", "tage": 14}, ctx).startswith("OK")
    assert _tool("faden_aendern").run({"was": "Keller", "aktion": "nicht_mehr_fragen"}, ctx).startswith("OK")
    assert [t["text"] for t in ts.open_for("Dennis")] == ["Steuererklärung abgeben"]
    assert ts.done_today("Dennis") == ["Reifen wechseln"]
    from app.services import summary_service as ss
    monkeypatch.setattr(ss, "_evening_pv", lambda *a: None)
    for fn in ("_evening_appliances", "_evening_fuel", "_evening_waste", "_evening_calendar",
               "_evening_reminders", "_evening_weather"):
        monkeypatch.setattr(ss, fn, lambda *a: None)
    monkeypatch.setattr("app.search.providers.homeassistant.HomeAssistantProvider", lambda: None)
    assert ss.build_evening_review("Dennis") == "Guten Abend Dennis. Heute erledigt: Reifen wechseln."


def test_unanswered_thread_expires():
    t = ts.create("Dennis", "Fahrrad reparieren", "Fahrrad?")
    with get_connection() as conn:
        conn.execute("UPDATE threads SET asked_count=2, last_asked_at=? WHERE id=?",
                     ((datetime.now(timezone.utc) - timedelta(days=3)).isoformat(), t["id"]))
    assert ts.expire_stale() == 1 and ts.open_for("Dennis") == []


def test_app_fallback_in_evening_pushes_to_person(_db):
    _due(ts.create("Marie", "Arzttermin", "Wie war es beim Arzt?", "termin")["id"])
    tz = ts._tz()
    assert ts.app_fallback_tick(datetime.now(tz).replace(hour=15)) == 0
    assert ts.app_fallback_tick(datetime.now(tz).replace(hour=19, minute=30)) == 1
    (args, kw), = _db
    assert args[1] == "Wie war es beim Arzt?" and kw["person"] == "Marie" and kw["data"] == {"open": "chat"}
    assert _conv("Marie") == ["Wie war es beim Arzt?"]
    assert ts.app_fallback_tick(datetime.now(tz).replace(hour=20)) == 0


class _FakeLLM:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def generate(self, payload, timeout_seconds=0):
        self.calls.append(payload)
        return {"reply": self.reply, "provider": "gemini"}


def _say(person, text, minutes_ago=5):
    with get_connection() as conn:
        conn.execute("INSERT INTO conversation_messages(role, person_name, message, created_at) VALUES ('user',?,?,?)",
                     (person, text, (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()))


def test_extraction_creates_and_closes(monkeypatch):
    old = ts.create("Dennis", "Reifen wechseln", "Reifen?")
    _say("Dennis", "Die Reifen sind gewechselt. Morgen habe ich übrigens das Vorstellungsgespräch.")
    fake = _FakeLLM('Hier: {"neu": [{"text": "Vorstellungsgespräch", "art": "termin", "in_tagen": 1, '
                    '"frage": "Wie lief das Vorstellungsgespräch?"}, {"text": "Reifen wechseln"}], '
                    f'"erledigt": [{old["id"]}, 999]}}')
    monkeypatch.setattr("app.brain.llm_client.LLMRouter", lambda: fake)
    assert tx.extract_for("Dennis") == {"neu": 1, "erledigt": 1}
    assert [t["text"] for t in ts.open_for("Dennis")] == ["Vorstellungsgespräch"]
    assert "Reifen wechseln" in fake.calls[0]["messages"][1]["content"]
    assert tx.extract_for("Dennis") is None            # höchstens alle 6 Stunden
    assert tx.extract_for("Dennis", force=True) is None   # keine neuen Nachrichten


def test_extraction_failure_keeps_position(monkeypatch):
    _say("Dennis", "Ich muss noch den Keller aufräumen.")
    monkeypatch.setattr("app.brain.llm_client.LLMRouter", lambda: _FakeLLM("kaputt"))
    assert tx.extract_for("Dennis") is None
    with get_connection() as conn:
        rows = conn.execute("SELECT summary FROM audit_log WHERE level='warning'").fetchall()
    assert any("nicht lesbar" in r["summary"] for r in rows)
    monkeypatch.setattr("app.brain.llm_client.LLMRouter",
                        lambda: _FakeLLM('{"neu": [{"text": "Keller aufräumen", "frage": "Keller?"}]}'))
    assert tx.extract_for("Dennis", force=True) == {"neu": 1, "erledigt": 0}


def test_greeting_appends_due_question(monkeypatch):
    from app.api.routers import people
    with get_connection() as conn:
        pid = conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES ('Dennis','x','x')").lastrowid

    class Core:
        class profile:
            @staticmethod
            def get_person_by_id(i):
                return {"id": i, "name": "Dennis"}

        @staticmethod
        def generate_greeting(i):
            return {"text": "Hallo Dennis!", "skip": False}

    monkeypatch.setattr(people, "get_core", lambda: Core)
    monkeypatch.setattr("app.services.summary_service.maybe_morning_briefing", lambda *a: None)
    monkeypatch.setattr("app.services.summary_service.maybe_evening_review", lambda *a: None)
    assert people.get_greeting(pid)["text"] == "Hallo Dennis!"
    _due(ts.create("Dennis", "Reifen wechseln", "Hast du die Reifen gewechselt?")["id"])
    g = people.get_greeting(pid)
    assert g["text"] == "Hallo Dennis! Hast du die Reifen gewechselt?" and g["thread_id"]


def test_appointment_asked_from_18_on_given_day():
    tz = ts._tz()
    day = (datetime.now(tz) + timedelta(days=1)).date()
    out = _tool("faden_merken").run({"text": "Zahnarzt", "frage": "Wie war der Zahnarzt?", "art": "termin",
                                     "nachfragen_am": day.isoformat()}, ToolContext(person_name="Dennis"))
    assert out.startswith("OK")
    at = datetime.fromisoformat(ts.open_for("Dennis")[0]["next_ask_at"]).astimezone(tz)
    assert (at.date(), at.hour) == (day, 18)
    assert ts.parse_ask_on("1999-01-01") is None and ts.parse_ask_on("quatsch") is None


def test_orders_and_shows_are_not_followed_up(monkeypatch):
    """25.12.2026: Erika merkte sich „Esszimmer saugen lassen“ und „nicht erholsame Reise auf dem Schiff“ als Befinden."""
    from app.modules.threads import worth
    monkeypatch.setattr(worth, "_robots", lambda: ["Putz Blitz"])
    no = lambda t, q="", k="vorhaben": worth.reason_against(t, q, k)  # noqa: E731
    assert no("Esszimmer saugen lassen") and no("Küche doppelt putzen lassen") and no("Küche", "Hat der Putzblitz alles geschafft?") and no("Licht im Flur ausschalten")
    assert no("nicht erholsame Reise auf dem Schiff", "", "befinden") and no("Radio Hamburg - Wetter schätzen", "", "termin")
    for text, kind in (("Reifen wechseln", "vorhaben"), ("Heizung reparieren lassen", "vorhaben"), ("Rasen mähen", "vorhaben"), ("Kopfschmerzen", "befinden"), ("Geht es nicht gut", "befinden"), ("Vorstellungsgespräch", "termin"), ("Lampe im Flur aufhängen", "vorhaben")):
        assert no(text, "Hast du es geschafft?", kind) is None, text
    assert _tool("faden_merken").run({"text": "Esszimmer saugen lassen", "frage": "Sauber?"}, ToolContext(person_name="Alex")).startswith("HINWEIS")
    assert _tool("faden_merken").run({"text": "Esszimmer saugen lassen", "frage": "Sauber?"}, ToolContext(person_name="Alex", user_message="Frag mich morgen, ob das Esszimmer sauber ist")).startswith("OK")
    ts.create("Mia", "Esszimmer saugen lassen", "Sauber?", source="auto")
    ts.create("Mia", "Reifen wechseln", "Hast du die Reifen gewechselt?", source="auto")
    ts.expire_stale()
    assert [t["text"] for t in ts.open_for("Mia")] == ["Reifen wechseln"] and len(ts.open_for("Alex")) == 1      # ausdrücklich gewünscht bleibt


def test_only_personal_talk_reaches_the_model():
    from app.modules.threads import worth
    talk = [("user", "das Esszimmer müsste einmal gesaugt werden"), ("assistant", "Der Roboter fährt jetzt los und wird das Esszimmer saugen."),
            ("user", "Licht im Flur bitte 77%"), ("assistant", "Lichter gesetzt: Flur auf 77%."), ("user", "was macht das Auto?"), ("assistant", "Der Akku hat 64 Prozent."),
            ("user", "Ich muss noch die Reifen wechseln"), ("assistant", "Das klingt nach Arbeit.")]
    rows = [{"role": r, "message": m} for r, m in talk]
    assert [r["message"] for r in worth.tells(rows)] == ["Ich muss noch die Reifen wechseln", "Das klingt nach Arbeit."]
    assert worth.tells(rows[:6]) == []
    done = [{"role": "user", "message": "Der Keller ist jetzt sauber"}, {"role": "assistant", "message": "Super!"}]
    assert worth.tells(done) == [] and len(worth.tells(done, waiting=True)) == 2


def test_no_model_call_for_orders_only(monkeypatch):
    fake = _FakeLLM("{}")
    monkeypatch.setattr("app.brain.llm_client.LLMRouter", lambda: fake)
    _say("Alex", "Schalte das Licht im Flur aus")
    assert tx.extract_for("Alex") is None and fake.calls == []


def test_appointments_and_feelings_are_asked_once(monkeypatch):
    monkeypatch.setattr(ts, "GAP_HOURS", 0)
    a, b = ts.create("Alex", "Zahnarzt", "Wie war es beim Zahnarzt?", "termin"), ts.create("Alex", "Reifen wechseln", "Hast du die Reifen gewechselt?")
    asked = []
    for _ in range(4):
        _due(a["id"]); _due(b["id"])
        if imp := ts.take_impulse("Alex"):
            asked.append(imp["id"])
    assert asked.count(a["id"]) == 1 and asked.count(b["id"]) == 2
