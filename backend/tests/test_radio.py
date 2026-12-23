"""Radio-Modul + Sprach-Skill (ohne echten Lautsprecher, ohne Internet)."""
from __future__ import annotations

import importlib
from types import SimpleNamespace

import pytest

skill = importlib.import_module("app.skills.035_radio")

FAVS = [{"name": "RADIO BOB!", "url": "https://bob.example/stream", "logo": "https://bob.example/logo.png"},
        {"name": "hr3", "url": "https://hr3.example/live", "logo": ""}]


@pytest.mark.parametrize("text,expected", [
    ("Spiel Radio Bob", ("play", "radio bob", "")),
    ("spiel bitte radio bob in der Küche", ("play", "radio bob", "in der küche")),
    ("Mach das Radio an", ("play", "", "")),
    ("spiele den Sender SWR3 im Wohnzimmer", ("play", "swr3", "im wohnzimmer")),
    ("Radio aus", ("stop", "", "")),
    ("mach das Radio aus!", ("stop", "", "")),
    ("stopp die Musik", ("stop", "", "")),
    ("was läuft gerade im Radio?", ("now", "", "")),
    ("spiel hr3", ("play_fav", "hr3", "")),
    ("schalte den Fernseher an", None),
    ("was läuft heute im Fernsehen", None),
])
def test_parse(text, expected):
    assert skill.parse(text) == expected


@pytest.fixture()
def ha(temp_db, monkeypatch):
    from app.modules.radio import service
    calls, state = [], {"state": "playing", "attributes": {}}

    class FakeHA:
        provider = SimpleNamespace(_base_url="http://ha:8123", _token="t")

        def call_service_detail(self, domain, svc, data):
            calls.append((domain, svc, data))
            return True, "", ""

        def get_state(self, eid):
            return state

        def get_states(self):
            return [{"entity_id": "media_player.kuche", "attributes": {"friendly_name": "Küche Lautsprecher"}},
                    {"entity_id": "media_player.wohnzimmer", "attributes": {"friendly_name": "Wohnzimmer"}},
                    {"entity_id": "light.x", "attributes": {}}]
    monkeypatch.setattr("app.services.homeassistant_service.HomeAssistantService", FakeHA)
    monkeypatch.setattr(service, "config", lambda: {"enabled": True, "player": "media_player.wohnzimmer",
                                                    "favorites": FAVS})
    monkeypatch.setattr(service, "search", lambda name, limit=8: [])
    return SimpleNamespace(calls=calls, state=state, service=service)


def _say(text):
    return skill._handle(SimpleNamespace(message=text, captured=text.lower(), person_name="Dennis", core=None, client_id="dtest"))[0]


def test_play_favorite_in_room_and_now_playing(ha):
    assert _say("Spiel Radio Bob in der Küche") == "Ich spiele RADIO BOB! in der Küche."
    domain, svc, data = ha.calls[-1]
    assert (domain, svc, data["entity_id"], data["media_content_id"]) == \
        ("media_player", "play_media", "media_player.kuche", "https://bob.example/stream")
    assert data["extra"]["thumb"] == "https://bob.example/logo.png"

    ha.state["attributes"] = {"media_title": "AC/DC - Thunderstruck", "media_content_id": "https://bob.example/stream"}
    now = ha.service.now_playing()
    assert now["active"] and now["artist"] == "AC/DC" and now["title"] == "Thunderstruck"
    assert now["image"] == "/radio/image?kind=logo"
    ha.service._cache.clear()
    assert _say("Was läuft gerade?") == "Auf RADIO BOB! läuft gerade AC/DC mit „Thunderstruck“."

    ha.state["attributes"]["entity_picture"] = "/api/media_player_proxy/media_player.kuche?token=x&cache=1"
    ha.service._cache.clear()
    assert ha.service.now_playing()["image"].startswith("/radio/image?kind=cover")


def test_radio_on_uses_first_favorite_and_stop(ha):
    assert _say("Mach das Radio an") == "Ich spiele RADIO BOB!"
    assert ha.calls[-1][2]["entity_id"] == "media_player.wohnzimmer"
    assert _say("Radio aus") == "Radio ist aus."
    assert ha.calls[-1][1] == "media_stop"
    assert ha.service.now_playing() == {"active": False}


def test_unrelated_and_unknown(ha):
    assert _say("spiel was anderes") is None          # kein Lieblingssender → anderer Skill
    assert _say("mach das Licht an") is None
    assert _say("Spiel Radio Xyz") == "Einen Sender „radio xyz“ habe ich nicht gefunden."
    assert _say("Spiel Radio Bob im Keller") == "Einen Lautsprecher „Keller“ kenne ich nicht."
    assert _say("was läuft gerade?") is None           # kein Radio aktiv


def test_overlay_ends_when_speaker_stops(ha, monkeypatch):
    from datetime import datetime, timedelta, timezone
    _say("Spiel hr3")
    now = ha.service._read_now()
    now["started_at"] = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    ha.service._write_now(now)
    ha.state["state"] = "idle"
    assert ha.service.now_playing() == {"active": False}
    assert ha.service._read_now() is None


def test_split_title_and_config():
    from app.modules.radio import normalize_config, service
    assert service.split_title("Radio Bob", "", "RADIO BOB") == ("", "")
    assert service.split_title("Song", "Band", "X") == ("Band", "Song")
    cfg = normalize_config({"player": "light.x", "favorites": [
        {"name": " A  B ", "url": "https://a", "logo": "javascript:x"}, {"name": "", "url": "https://b"},
        {"name": "C", "url": "ftp://c"}, "kaputt"]})
    assert cfg["player"] == "" and cfg["favorites"] == [{"name": "A B", "url": "https://a", "logo": ""}]


def test_default_plays_in_asking_browser_with_icy_titles(ha, monkeypatch):
    import io
    import urllib.request
    import time as _time
    monkeypatch.setattr(ha.service, "config", lambda: {"enabled": True, "player": "", "favorites": FAVS})
    r = skill._handle(SimpleNamespace(message="Spiel Radio Bob", captured="", person_name=None, core=None,
                                      client_id="dabc123"))
    assert r[0] == "Ich spiele RADIO BOB!" and not ha.calls        # kein HA-Lautsprecher
    now = ha.service.now_playing()
    assert now["active"] and now["mode"] == "browser" and now["client"] == "dabc123"
    assert now["stream"].startswith("/radio/stream") and now["image"] == "/radio/image?kind=logo"

    meta = b"StreamTitle='Queen - Bohemian Rhapsody';"
    meta += b"\0" * (-len(meta) % 16)
    body = b"A" * 8 + bytes([len(meta) // 16]) + meta + b"B" * 8 + b"\0" + b"C" * 3

    class Resp(io.BytesIO):
        headers = {"Content-Type": "audio/mpeg", "icy-metaint": "8"}
    seen = {}

    def fake_urlopen(req, timeout=0):
        seen["url"], seen["icy"] = req.full_url, req.headers.get("Icy-metadata")
        return Resp(body)
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    ctype, chunks = ha.service.stream_chunks()
    assert ctype == "audio/mpeg" and b"".join(chunks) == b"A" * 8 + b"B" * 8 + b"C" * 3
    assert seen == {"url": "https://bob.example/stream", "icy": "1"}
    ha.service._cache.clear()
    now = ha.service.now_playing()
    assert (now["artist"], now["title"]) == ("Queen", "Bohemian Rhapsody")

    # niemand hört mehr zu → Radio gilt als aus
    ha.service._stream["last_read"] = _time.monotonic() - ha.service.NO_LISTENER_S - 1
    assert ha.service.now_playing() == {"active": False}
    assert ha.service.stream_chunks() is None


def test_room_still_uses_ha_speaker(ha, monkeypatch):
    monkeypatch.setattr(ha.service, "config", lambda: {"enabled": True, "player": "", "favorites": FAVS})
    assert _say("Spiel hr3 in der Küche") == "Ich spiele hr3 in der Küche."
    assert ha.calls[-1][2]["entity_id"] == "media_player.kuche"


NDR = {"name": "N-JOY", "url": "https://icecast.ndr.de/ndr/njoy/live/mp3/128/stream.mp3", "logo": "", "country": "DE"}
OTHER = {"name": "NJOY Radio", "url": "https://stream.radiojar.com/x", "logo": "", "country": "MK"}
HLS = {"name": "N-JOY HQ", "url": "https://x/seglist.m3u8", "logo": "", "country": "DE"}


def _directory(q, limit=8):
    q = q.lower()
    return [s for s in (OTHER, HLS, NDR) if q in s["name"].lower()]


@pytest.mark.parametrize("text", ["spiele njoy", "spiele radio njoy", "spiele njoy radio", "spiel N-Joy",
                                  "Spiel N Joy"])
def test_njoy_spellings(ha, monkeypatch, text):
    monkeypatch.setattr(ha.service, "search", _directory)
    assert _say(text) == "Ich spiele N-JOY."
    assert ha.calls[-1][2]["media_content_id"] == NDR["url"]


def test_plain_play_needs_clear_name(ha, monkeypatch):
    monkeypatch.setattr(ha.service, "search", lambda q, limit=8: [OTHER] if "was" in q else [])
    assert _say("spiel was anderes") is None
    assert _say("spiel musik") == "Ich spiele RADIO BOB!"            # „Musik“ allein = Lieblingssender


def test_bare_stop_only_while_radio_runs(ha):
    assert _say("stop") is None                      # kein Radio → anderer Skill
    _say("Spiel hr3")
    for word in ("stop", "Stopp bitte", "aus", "mach aus", "hör auf", "Ruhe"):
        _say("Spiel hr3")
        assert _say(word) == "Radio ist aus.", word


def test_speaker_volume(ha):
    assert ha.service.set_volume(0.5) is False                 # nichts läuft
    _say("Spiel hr3")
    ha.state["attributes"] = {"volume_level": 0.3, "media_content_id": "https://hr3.example/live"}
    assert ha.service.now_playing()["volume"] == 0.3
    assert ha.service.set_volume(1.7) is True
    assert ha.calls[-1] == ("media_player", "volume_set", {"entity_id": "media_player.wohnzimmer", "volume_level": 1.0})


@pytest.mark.parametrize("text,expected", [
    ("ich nöchte radio schleswig holstein hören", ("play", "radio schleswig holstein", "")),
    ("Ich möchte gerne Radio Bob in der Küche hören", ("play", "radio bob", "in der küche")),
    ("lass uns N-JOY hören", ("play_fav", "n-joy", "")),
    ("ich will Radio hören", ("play", "", "")),
    ("ich möchte kein Radio hören", None),
    ("ich möchte Musik hören", ("play", "", "")),
    ("spiel Musik", ("play", "", "")),
])
def test_want_to_hear(text, expected):
    assert skill.parse(text) == expected


def test_rsh_by_full_name_and_abbreviation(ha, monkeypatch):
    names = ["NDR Info (Schleswig-Holstein)", "RSH Radio Schleswig-Holstein AAC 64 kBit", "R.SH Live", "RSH Live"]
    stations = [{"name": n, "url": f"https://s/{i}", "logo": "", "country": "DE"} for i, n in enumerate(names)]
    monkeypatch.setattr(ha.service, "search",
                        lambda q, limit=8: [s for s in stations if q.lower() in s["name"].lower()])
    assert _say("ich nöchte radio schleswig holstein hören") == "Ich spiele RSH Radio Schleswig-Holstein AAC 64 kBit."
    assert _say("spiele RSH") == "Ich spiele RSH Live."
