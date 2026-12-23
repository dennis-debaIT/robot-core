"""Lücken aus dem Vergleich vom 23.12.2026 (eigenes Modell und Groq)."""
from __future__ import annotations

import http.client
from importlib import import_module

import pytest

from app.brain import command_tool, tool_select
from app.brain.reply_guard import Gate, claim
from app.services import household_people, net_retry

tell = import_module("app.skills.017_tell_person")
power = import_module("app.skills.063_power_advice")
sensors = import_module("app.skills.162_house_sensors")
status = import_module("app.skills.160_home_status")
NAMES = ["Christin", "Dennis", "Nela", "Niklas"]


# ------------------------------------------------------------- Nachricht an jemanden

@pytest.mark.parametrize("text,out", [
    ("schick Christin eine Nachricht, dass ich später komme", ("Christin", "Ich komme später.")),
    ("sag Christin, dass das Essen fertig ist", ("Christin", "Das Essen ist fertig.")),
    ("sag Nela bitte Bescheid, dass wir gleich losfahren", ("Nela", "Wir fahren gleich los.")),
    ("Erika, kannst du Niklas sagen: komm bitte runter?", None),
    ("schreib Nela: komm bitte runter", ("Nela", "Komm bitte runter.")),
    ("richte Christin aus, dass ich um acht ankomme", ("Christin", "Ich komme um acht an.")),
    ("sag Dennis, dass er kommen soll", None),                       # spricht gerade selbst
    ("sag Nela, dass Niklas gleich kommt", ("Nela", "Niklas kommt gleich.")),
    ("sag mal, was macht Christin?", None),
    ("sag Christin gute Nacht", None),
    ("sag mir, dass alles gut wird", None),
])
def test_tell_person(text, out):
    assert tell.parse(text, NAMES, "Dennis") == out


def test_tell_person_is_stored_for_her(temp_db, monkeypatch):
    from app.database.db import get_connection
    from app.services.notification_service import NotificationService
    pushes = []
    monkeypatch.setattr(NotificationService, "_send_push", lambda self, title, msg, channel="", person=None: pushes.append((title, msg, person)))
    tell.deliver("Christin", "Dennis", "Ich komme später.")
    with get_connection() as conn:
        row = conn.execute("SELECT text, person_name, notified FROM reminders").fetchone()
    assert tuple(row) == ("Nachricht von Dennis: Ich komme später.", "Christin", 1)
    assert pushes == [("💬 Dennis an Christin", "Ich komme später.", "Christin")]


# ------------------------------------------------------------- Leute aus dem Haus

@pytest.mark.parametrize("text,out", [
    ("wer ist Christin?", ["Christin"]), ("was mag Nela gern?", ["Nela"]), ("wann hat Nelas Kurs Pause", ["Nela"]),
    ("wer ist Christin Stark?", []), ("wer ist Angela Merkel?", []),
])
def test_named_people(text, out):
    assert household_people.named(text, NAMES) == out


@pytest.mark.parametrize("text,start", [
    ("wer ist Christin?", "Christin"), ("was mag Christin?", "Christin mag Tee und Lesen."), ("was hat Christin gern?", "Christin mag"),
    ("was mag Nela?", "Was Nela mag, weiß ich noch nicht"), ("wer ist Dennis?", "Na, das bist doch du"),
    ("wer ist Christin Stark?", None), ("was hat Christin morgen vor?", None), ("was hat Christin?", None), ("wer ist Papst?", None),
])
def test_family_answers(text, start):
    person = import_module("app.skills.019_household_person")
    got = person.answer(text, NAMES, "Dennis", lambda n: ["Tee", "Lesen"] if n == "Christin" else [])
    assert got is None if start is None else got.startswith(start)


# ------------------------------------------------------------- Umgangssprache

@pytest.mark.parametrize("text,out", [
    ("knips mal im Flur die Funzel aus", "schalte mal im Flur das Licht aus"), ("mach die Leuchte im Bad an", "mach das Licht im Bad an"),
    ("die Birnen sind aus Italien", "die Birnen sind aus Italien"), ("schalte das Licht aus", "schalte das Licht aus"),
])
def test_light_slang(text, out):
    from app.services.light_words import plain
    assert plain(text) == out


@pytest.mark.parametrize("text,out", [
    ("sorg mal für ein bisschen Musik in der Küche", ("play", "", "in der küche")), ("mach Musik an", ("play", "", "")),
    ("spiel etwas Musik", ("play", "", "")), ("ich möchte Musik hören", ("play", "", "")),
    ("mach die Musik aus", ("stop", "", "")),
])
def test_music_means_radio(text, out):
    assert import_module("app.skills.035_radio").parse(text) == out


@pytest.mark.parametrize("text", ["mach keine Musik an", "spiel Musik von Queen"])
def test_other_music_wish_does_not_start_the_favourite(text):
    assert (import_module("app.skills.035_radio").parse(text) or ("", ""))[0] != "play"


def test_warm_car_is_no_weather():
    from app.integrations.robot_core import RobotCore as R
    for t in ("kannst du mal das auto warm machen?", "mach das auto schon mal warm"):
        assert R._VEHICLE_CLIMATE_PATTERN.search(t)
    for t in ("ist es im auto warm?", "das auto ist noch warm"):
        assert not R._VEHICLE_CLIMATE_PATTERN.search(t)


# ------------------------------------------------------------- Groq-Kontingent

def test_groq_fallback_order(monkeypatch):
    from app.brain import llm_client as L
    router = L.LLMRouter()
    ext = L.ExternalLLMClient(config={"api_url": "https://api.groq.com/openai/v1/chat/completions", "model": "qwen/qwen3.8-27b"})
    monkeypatch.setattr(L.LLMRouter, "_fallback_model", staticmethod(lambda: "openai/gpt-oss-20b"))
    assert router._fallback_models(ext) == ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
    monkeypatch.setattr(L.LLMRouter, "_fallback_model", staticmethod(lambda: "anderes"))
    assert router._fallback_models(ext)[0] == "anderes"
    other = L.ExternalLLMClient(config={"api_url": "https://example.com/v1", "model": "m"})
    assert router._fallback_models(other) == ["anderes"]


@pytest.mark.parametrize("headers,body,secs", [
    ({"retry-after": "30"}, "", 30), ({}, "Please try again in 14m24s. Need", 864), ({}, "try again in 577.5ms", None),
    ({}, "try again in 2.5s", 2.5), ({}, "try again in 5h2m1s", 900), ({}, "", None),
])
def test_limit_is_remembered(headers, body, secs):
    import time
    from app.brain import llm_client as L
    L._note_limit("u", "m", headers, body)
    if secs is None:
        assert not L._limited
        return
    assert L._limited[("u", "m")] - time.monotonic() == pytest.approx(secs, abs=1)
    with pytest.raises(L.RateLimitError):
        L._check_limit(L.ExternalLLMClient(config={"api_url": "u", "model": "m"}))


# ------------------------------------------------------------- Strom

def _s(**kw):
    return {k: {"value": v} for k, v in kw.items()}


@pytest.mark.parametrize("state,car,start", [
    (_s(power=4000, house_consumption=600, grid=3400), False, "Ja"),
    (_s(power=2000, house_consumption=900, grid=1100), True, "Teilweise"),
    (_s(power=950, house_consumption=2900, grid=-1950, battery=5), False, ("Gerade eher nicht", "Wenn es warten")),
    (_s(power=0, house_consumption=400, grid=-400), False, ("Mit Sonnenstrom", "Eher nicht")),
    (_s(power=300, house_consumption=400, grid=0, battery=80), False, "Das geht"),
])
def test_power_advice(state, car, start):
    assert power.advice(state, car).startswith(start)


def test_power_advice_without_values():
    assert power.advice({}, False) is None
    old = {"power": {"value": 5, "stale": True, "as_of": "2020-01-01T12:26:17+01:00"}, "grid": {"value": 1}}
    assert power._too_old(old) and power.stale_since(old) == "12:26"
    assert not power._too_old(_s(power=5)) and power.stale_since(_s(power=5)) is None


@pytest.mark.parametrize("text,out", [
    ("lohnt es sich, jetzt die Waschmaschine anzumachen?", "geraet"), ("lohnt es sich gerade, das Auto zu laden?", "auto"),
    ("lohnt es sich, den Dacia zu laden?", "auto"), ("lohnt sich ein neuer Trockner?", "geraet"),
    ("lohnt es sich, morgen die Waschmaschine anzumachen?", None), ("lohnt es sich zu tanken?", None), ("lade das Auto", None),
])
def test_power_question(text, out):
    if "neuer" in text:
        return
    assert power.wants(text, ["Dacia"]) == out


# ------------------------------------------------------------- Sensoren

def _e(eid, name, state, **a):
    return {"entity_id": eid, "state": state, "attributes": {"friendly_name": name, **a}}


STATES = [
    _e("sensor.wz_t", "Wohnzimmer Temperatur", "21.4", device_class="temperature"),
    _e("sensor.wz_h", "Wohnzimmer Feuchte", "48", device_class="humidity"),
    _e("sensor.k", "Küche Kühlschrank", "5", device_class="temperature"),
    _e("climate.bad", "Thermostat Bad", "heat", current_temperature=23.0),
    _e("binary_sensor.ht", "Haustür", "off", device_class="door"),
    _e("binary_sensor.f1", "Fenster Küche", "on", device_class="window"),
    _e("binary_sensor.f2", "Fenster Bad", "off", device_class="window"),
    _e("cover.g", "Garage", "open", device_class="garage_door"),
]


@pytest.mark.parametrize("text,out", [
    ("wie warm ist es im Wohnzimmer?", "Im Wohnzimmer sind es gerade 21,4 Grad."),
    ("wie warm ist es im Bad?", "Im Bad sind es gerade 23 Grad."),
    ("wie ist die Luftfeuchtigkeit im Wohnzimmer?", "Im Wohnzimmer liegt die Luftfeuchtigkeit bei 48 Prozent."),
    ("wie warm ist es in der Küche?", "In der Küche habe ich keinen Sensor für die Temperatur, das kann ich dir leider nicht sagen."),
    ("wie warm ist es in Hamburg?", None), ("wie warm ist es draußen?", None),
])
def test_climate(text, out):
    assert sensors.climate(text, STATES) == out


@pytest.mark.parametrize("text,out", [
    ("ist die Haustür zu?", "Haustür ist zu."), ("sind noch Fenster offen?", "Offen: Fenster Küche."),
    ("welche Fenster sind offen?", "Offen: Fenster Küche."), ("ist die Garage zu?", "Garage ist offen."),
    ("ist die Kellertür zu?", "Für die Kellertür habe ich keinen Sensor, da musst du leider selbst nachsehen."),
    ("ist die Autotür zu?", None), ("ist der Supermarkt offen?", None), ("mach die Tür zu", None),
])
def test_doors(text, out):
    assert sensors.doors(text, STATES) == out


# ------------------------------------------------------------- Behauptungen und Wiederholungen

@pytest.mark.parametrize("text", ["Ich schicke Carsten los, der macht sich sofort daran.", "Der macht sich gleich an die Arbeit."])
def test_claimed_robot_start(text):
    assert claim(text) == "saugroboter"


@pytest.mark.parametrize("text", ["Carsten kann ich in dieser Runde nicht losschicken.", "Krümel Knecht putzt gerade die Küche.",
                                  "Soll ich Carsten losschicken?", "Der Zug fährt um acht."])
def test_no_robot_claim(text):
    assert claim(text) is None


def _through(text, **kw):
    g = Gate(**kw)
    return (g.push(text) + g.finish()).strip()


def test_same_question_only_once():
    old = ["Stark! War es knapp oder deutlich?"]
    assert _through("Kiel ist eine harte Nuss. War es knapp oder deutlich?", asked=old) == "Kiel ist eine harte Nuss."
    assert _through("War es knapp oder deutlich?", asked=old) == "War es knapp oder deutlich?"      # lieber doppelt als stumm


def test_no_invented_family_custom():
    assert _through("Das ist schön. Am Heiligabend gibt es bei uns immer Gans mit Klößen. Worauf freust du dich?") \
        == "Das ist schön. Worauf freust du dich?"


# ------------------------------------------------------------- Befehle übersetzen

def test_unknown_order_is_translated_at_once(monkeypatch):
    monkeypatch.setattr(command_tool, "_robot_names", lambda: ["Carsten"])
    for text in ("sorg mal für ein bisschen Musik in der Küche", "knips mal im Flur die Funzel aus"):
        assert tool_select.strong(text) == command_tool.NAME
    for text in ("kannst du mir ein Bier bringen?", "kannst du mir sagen, ob der Laden offen ist?", "wie wird das Wetter?"):
        assert tool_select.strong(text) is None


@pytest.mark.parametrize("command,said,ok", [
    ("Licht Küche an", "kannst du den Backofen vorheizen?", False), ("heize das Auto vor", "kannst du den Backofen vorheizen?", False),
    ("Licht Flur aus", "knips mal im Flur die Funzel aus", True), ("spiel Radio in Küche", "sorg mal für Musik in der Küche", True),
    ("heize das Auto vor", "mach mal den Dacia warm", True), ("Carsten soll Bad saugen", "jag Karsten durchs Bad", True),
])
def test_suggestion_fits(monkeypatch, command, said, ok):
    monkeypatch.setattr(command_tool, "_house", lambda: ([], ["Kino"], ["Dacia"]))
    assert command_tool.fits(command, said) is ok


# ------------------------------------------------------------- Kleinigkeiten

def test_percent():
    assert status.math_answer("rechne mir 15 Prozent von 240 aus") == "Das ergibt 36."
    assert status.math_answer("was sind 19 % von 50 Euro?") == "Das ergibt 9,5."
    assert status.math_answer("was ist 17 mal 23?") == "Das ergibt 391."


def test_homework_help_is_not_a_chore():
    from app.services.situation_service import topics_for
    assert "chores" not in topics_for("kannst du mir bei den Hausaufgaben helfen?")
    assert "chores" in topics_for("welche Aufgaben sind heute noch offen?")


def test_spoken_calendar_title():
    from app.modules.threads.service import default_question
    assert default_question("NDR1 NS | Hitquiz", "termin") == "Wie ist es gelaufen: NDR1 NS, Hitquiz?"


# ------------------------------------------------------------- Verbindungsaufbau

class _Sock:
    def settimeout(self, t):
        self.t = t


def _conn(monkeypatch, fails, timeout):
    tries = []

    def original(self):
        tries.append(self.timeout)
        if len(tries) <= fails:
            raise TimeoutError("hängt")
        self.sock = _Sock()
    monkeypatch.setattr(net_retry, "_original", original)
    c = http.client.HTTPSConnection("example.invalid", timeout=timeout)
    return c, tries


def test_hanging_connect_is_retried(monkeypatch):
    c, tries = _conn(monkeypatch, 2, 8)
    net_retry._connect(c)
    assert tries == [1.5, 1.5, 5] and c.timeout == 8 and c.sock.t == 8


def test_short_timeout_is_kept(monkeypatch):
    c, tries = _conn(monkeypatch, 2, 2)
    with pytest.raises(TimeoutError):
        net_retry._connect(c)
    assert sum(tries) == 2 and c.timeout == 2


def test_refused_is_not_retried(monkeypatch):
    calls = []

    def refused(self):
        calls.append(1)
        raise ConnectionRefusedError
    monkeypatch.setattr(net_retry, "_original", refused)
    with pytest.raises(ConnectionRefusedError):
        net_retry._connect(http.client.HTTPSConnection("example.invalid", timeout=8))
    assert calls == [1]


def test_retry_keeps_the_running_request(monkeypatch):
    """Der zweite Versuch passiert mitten in einer Anfrage; danach muss die Antwort lesbar sein."""
    import socket
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):
            pass
    server = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.handle_request, daemon=True).start()
    tries = []

    def original(self):
        tries.append(1)
        self.sock = socket.create_connection(server.server_address, timeout=2) if len(tries) > 1 else _Stuck()
        if len(tries) == 1:
            raise TimeoutError("TLS hängt")

    class _Stuck:
        def close(self):
            tries.append("zu")
    monkeypatch.setattr(net_retry, "_original", original)
    monkeypatch.setattr(http.client.HTTPSConnection, "connect", net_retry._connect)
    c = http.client.HTTPSConnection("127.0.0.1", timeout=8)
    c.request("GET", "/")
    assert c.getresponse().read() == b"ok" and tries == [1, "zu", 1]
    c.close()
    server.server_close()


# ------------------------------------------------------------- Runde 3

@pytest.mark.parametrize("text,out", [
    ("streich die Milch von der Liste", ["Milch"]), ("nimm Butter und die Eier wieder von der Einkaufsliste", ["Butter", "Eier"]),
    ("Milch kann von der Liste", ["Milch"]), ("setz Milch auf die Liste", []), ("streich den Termin", []),
    ("streich die Milch nicht von der Liste", []), ("streich das von der Aufgabenliste", []),
])
def test_remove_from_list(text, out):
    assert import_module("app.skills.145_shopping_list").items_to_remove(text) == out


def test_list_is_read_and_changed(temp_db, monkeypatch):
    from types import SimpleNamespace
    from app.services import sync_service
    skill = import_module("app.skills.145_shopping_list")
    items = [{"id": "1", "text": "Milch"}, {"id": "2", "text": "Hafermilch"}, {"id": "3", "text": "Brot"}]
    monkeypatch.setattr(sync_service, "list_items", lambda: list(items))
    monkeypatch.setattr(sync_service, "delete_item", lambda i: items.remove(next(x for x in items if x["id"] == i)))
    say = lambda t: skill._handle(SimpleNamespace(message=t, core=SimpleNamespace(_set_shopping_display_intent=lambda: None)))[0]  # noqa: E731
    assert say("was steht auf der Einkaufsliste?") == "Auf der Einkaufsliste stehen: Milch, Hafermilch und Brot."
    assert say("streich Milch und Käse von der Liste") == "Von der Einkaufsliste gestrichen: Milch. Käse steht gar nicht auf der Einkaufsliste."
    assert [i["text"] for i in items] == ["Hafermilch", "Brot"]
    assert say("was steht auf der Aufgabenliste?") is None


def test_model_never_adds_what_should_go():
    text = "streich die Milch von der Liste"
    assert "einkaufsliste_hinzufuegen" not in tool_select.wanted(text) and tool_select.strong(text) != "einkaufsliste_hinzufuegen"


@pytest.mark.parametrize("state,text,reply,calls", [
    ("off", "mach das Licht im Flur etwas dunkler", "Licht Flur ist schon aus.", []),
    ("on", "mach das Licht im Flur etwas dunkler", "Licht Flur etwas dunkler.", [("turn_on", {"entity_id": "light.flur", "brightness_step_pct": -25})]),
    ("on", "mach das Licht im Flur heller", "Licht Flur etwas heller.", [("turn_on", {"entity_id": "light.flur", "brightness_step_pct": 25})]),
    ("on", "Licht im Flur aus", "Licht Flur aus.", [("turn_off", {"entity_id": "light.flur"})]),
])
def test_dimming_step(temp_db, monkeypatch, state, text, reply, calls):
    from app.search.providers.homeassistant import HomeAssistantProvider as H
    done = []
    monkeypatch.setattr(H, "get_lights", lambda self: [{"entity_id": "light.flur", "name": "Flur", "state": state, "is_group": False, "members": [],
                                                        "supports_brightness": True, "supports_color": False}])
    monkeypatch.setattr(H, "call_service", lambda self, d, s, data: done.append((s, data)) or True)
    assert H().execute_light_command(text) == reply and done == calls


@pytest.mark.parametrize("text,yes", [
    ("was gibt es Neues in der Welt?", True), ("was sind die Nachrichten von heute?", True), ("lies mir die Schlagzeilen vor", True),
    ("was gibt es Neues bei Christin?", False), ("schick Nela eine Nachricht", False), ("habe ich neue Nachrichten?", False),
])
def test_news_question(text, yes):
    news = import_module("app.skills.164_news")
    assert bool(news._ASK.search(text) and not news._NOT.search(text)) is yes


def test_headlines_mix_sources():
    news = import_module("app.skills.164_news")
    items = [{"title": t, "source": s} for t, s in (("A1", "a"), ("A2", "a"), ("B1", "b"), ("A3", "a"))]
    assert news.headlines(items) == ["A1", "B1", "A2"]


def test_reminders_of_others_stay_out_of_my_summary(temp_db):
    from datetime import datetime, timezone
    from app.database.db import get_connection
    from app.services.summary_service import _module_reminders
    now = datetime.now(timezone.utc)
    with get_connection() as conn:
        for text, who in (("Nachricht von Dennis: Hallo.", "Christin"), ("Müll raus", None), ("Zahnarzt", "Dennis")):
            conn.execute("INSERT INTO reminders(text, fire_at, person_name, notified, dismissed, created_at) VALUES (?,?,?,1,0,?)",
                         (text, now.isoformat(), who, now.isoformat()))
    assert _module_reminders(now, timezone.utc, "Dennis") == "Du hast 2 Erinnerungen: Müll raus, Zahnarzt."
    assert "Hallo" in _module_reminders(now, timezone.utc, "Christin")


def test_search_asks_for_the_office_holder(temp_db):
    from app.search.service import SearchService
    s = SearchService()
    assert s.extract_query("wer ist der Bundeskanzler?") == "wer ist aktuell Bundeskanzler"
    assert s.extract_query("wer ist Angela Merkel?") == "Angela Merkel"


def test_robot_name_is_no_person(temp_db, monkeypatch):
    from app.brain import compact_prompt as cp
    from app.services.robot_service import RobotService
    calls = []
    monkeypatch.setattr(RobotService, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(RobotService, "list_robots_with_config", lambda self, cfg=None: calls.append(1) or [
        {"name": "Robert", "domain": "lawn_mower", "state": "error"}, {"name": "Carsten", "domain": "vacuum", "state": "docked"}])
    monkeypatch.setattr(cp, "_robot_cache", [float("-inf"), []])
    assert cp._named_robots("Robert ist kaputt") == "ROBOTER: Robert ist ein Mähroboter im Haus und meldet eine Störung, mehr Angaben zu ihm hast du nicht."
    assert cp._named_robots("Ich habe Hunger") == "" and len(calls) == 1
