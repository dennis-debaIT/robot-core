"""Radio: Sender suchen (radio-browser.info), über einen HA-Lautsprecher abspielen,
„Was läuft?“ fürs Display.

An radio-browser.info geht nur der gesuchte Sendername. Gespielt wird über
media_player.play_media in Home Assistant; was gerade läuft (Interpret/Titel/
Cover), meldet der Lautsprecher selbst.
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Any

from app.services import http_pool

STATE_KEY = "radio_now"
API = "https://de1.api.radio-browser.info/json/stations/search"
UA = {"User-Agent": "robot-core/radio"}
_ACTIVE = {"playing", "buffering", "paused", "on"}
MAX_FAVORITES = 30


def config() -> dict[str, Any]:
    from app.services.integration_config_service import IntegrationConfigService
    return IntegrationConfigService().get_config().get("radio") or {}


def _norm(s: str) -> str:
    s = s.lower().replace("ß", "ss")
    s = re.sub(r"[^a-z0-9äöü ]+", " ", s)
    return " ".join(s.split())


# ── Sender ─────────────────────────────────────────────────────────────

def search(name: str, limit: int = 8) -> list[dict[str, Any]]:
    """Sender bei radio-browser.info suchen (beliebteste zuerst)."""
    name = " ".join(str(name or "").split())[:60]
    if len(name) < 2:
        return []
    q = urllib.parse.urlencode({"name": name, "limit": limit, "hidebroken": "true",
                                "order": "clickcount", "reverse": "true"})
    _, _, raw = http_pool.request("GET", f"{API}?{q}", None, UA, timeout=8)
    out = []
    for s in json.loads(raw.decode() or "[]"):
        url = str(s.get("url_resolved") or s.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        out.append({"name": str(s.get("name") or "").strip()[:80], "url": url[:500],
                    "logo": str(s.get("favicon") or "").strip()[:500],
                    "country": str(s.get("countrycode") or ""), "id": str(s.get("stationuuid") or "")})
    return out


_FILLER = re.compile(r"\b(?:radio|radiosender|sender|fm|live|livestream|stream)\b")
_PLAYLIST = re.compile(r"\.(?:m3u8?|pls|asx)(?:$|\?)", re.IGNORECASE)


def _compact(s: str) -> str:
    """„N-JOY“, „n joy“, „Radio NJOY“ → „njoy“ — Schreibweisen vergleichbar machen."""
    return re.sub(r"[^a-z0-9äöü]", "", _FILLER.sub(" ", _norm(s)))


def _variants(name: str) -> list[str]:
    """Das Senderverzeichnis sucht nur Textstücke: „njoy“ findet „N-JOY“ nicht."""
    core = " ".join(_FILLER.sub(" ", _norm(name)).split())
    out = [name, core]
    one = core.replace(" ", "")
    if one:
        out.append(re.sub(r"(?<=[a-zäöü])(?=\d)", " ", one))     # bayern3 → bayern 3
        if " " in core:
            out.append(core.replace(" ", "-"))                  # schleswig holstein → schleswig-holstein
        if 3 <= len(one) <= 10 and one.isalpha():
            out += [one[0] + "-" + one[1:], one[0] + " " + one[1:]]   # njoy → n-joy / n joy
    seen, res = set(), []
    for v in out:
        v = v.strip()
        if len(v) >= 2 and v.lower() not in seen:
            seen.add(v.lower())
            res.append(v)
    return res


def search_best(name: str, strict: bool = False) -> dict[str, Any] | None:
    """Besten Sender finden: gleicher Name (ohne Leer-/Sonderzeichen) vor „beginnt mit“,
    deutsche Sender zuerst. strict: nur bei eindeutigem Namen (ohne das Wort „Radio“
    im Befehl soll „spiel was anderes“ keinen Zufallssender starten)."""
    want = _compact(name)
    if len(want) < 2:
        return None
    cands: list[dict[str, Any]] = []
    for v in _variants(name):
        try:
            found = search(v, limit=15)
        except Exception:  # noqa: BLE001
            continue
        cands += [s for s in found if not _PLAYLIST.search(s["url"]) and s not in cands]
        if any(_compact(s["name"]) == want and s.get("country") == "DE" for s in cands):
            break

    def rank(s: dict[str, Any]) -> tuple[int, int]:
        c = _compact(s["name"])
        # „radio schleswig holstein“: „RSH Radio Schleswig-Holstein“ vor „NDR Info Schleswig-Holstein“
        match = 0 if c == want else 1 if c.startswith(want) else 2 if _norm(name) in _norm(s["name"]) else 3
        return match, 0 if s.get("country") == "DE" else 1
    if not cands:
        return None
    best = min(cands, key=rank)        # min ist stabil: bei Gleichstand die beliebtere
    if strict and rank(best)[0] != 0:
        return None
    return best


def find_station(name: str, strict: bool = False) -> dict[str, Any] | None:
    """Lieblingssender zuerst (auch Teilname: „Bob“ → „Radio Bob“), sonst Suche."""
    want = _norm(name)
    favs = config().get("favorites") or []
    if not want:
        return favs[0] if favs else None
    for exact in (True, False):
        for f in favs:
            n = _norm(f.get("name", ""))
            if (n == want) if exact else (want in n or n in want):
                return f
    want_c = _compact(name)
    for f in favs:
        if want_c and _compact(f.get("name", "")) == want_c:
            return f
    return search_best(name, strict=strict)


# ── Lautsprecher ───────────────────────────────────────────────────────

def players() -> list[dict[str, str]]:
    from app.services.homeassistant_service import HomeAssistantService
    out = []
    for s in HomeAssistantService().get_states():
        eid = str(s.get("entity_id") or "")
        if eid.startswith("media_player."):
            out.append({"entity_id": eid,
                        "name": str((s.get("attributes") or {}).get("friendly_name") or eid)})
    return sorted(out, key=lambda p: p["name"].lower())


def find_player(room: str) -> str | None:
    """„in der Küche“ → media_player, dessen Name das Wort enthält."""
    want = _norm(room)
    if not want:
        return None
    for p in players():
        if want in _norm(p["name"]) or want in _norm(p["entity_id"].replace("_", " ")):
            return p["entity_id"]
    return None


BROWSER = "erika"   # „Lautsprecher“ = Erika selbst: der Browser/das Display, das gefragt wurde


def play(station: dict[str, Any], player: str | None = None, client_id: str | None = None) -> tuple[bool, str]:
    """player None → Einstellung; leer/„erika“ → im fragenden Browser, sonst HA-media_player."""
    from app.services.homeassistant_service import HomeAssistantService
    player = player or config().get("player") or BROWSER
    if player == BROWSER or not player.startswith("media_player."):
        _write_now({"station": station.get("name") or "Radio", "logo": station.get("logo") or "",
                    "url": station["url"], "player": BROWSER,
                    "client": re.sub(r"[^A-Za-z0-9_-]", "", str(client_id or ""))[:64],
                    "started_at": datetime.now(timezone.utc).isoformat()})
        return True, ""
    data = {"entity_id": player, "media_content_id": station["url"], "media_content_type": "music",
            "extra": {"title": station.get("name") or "Radio"}}
    if station.get("logo"):
        data["extra"]["thumb"] = station["logo"]
    ok, _, _ = HomeAssistantService().call_service_detail("media_player", "play_media", data)
    if not ok:
        return False, "Der Lautsprecher hat das Radio nicht angenommen."
    _write_now({"station": station.get("name") or "Radio", "logo": station.get("logo") or "",
                "url": station["url"], "player": player,
                "started_at": datetime.now(timezone.utc).isoformat()})
    return True, ""


def stop() -> bool:
    from app.services.homeassistant_service import HomeAssistantService
    now = _read_now()
    player = (now or {}).get("player") or config().get("player")
    _write_now(None)
    if not player or not player.startswith("media_player."):
        return True           # im Browser: das Display hört beim nächsten Abfragen auf
    ok, _, _ = HomeAssistantService().call_service_detail("media_player", "media_stop", {"entity_id": player})
    return ok


def set_volume(level: float) -> bool:
    """Lautstärke des HA-Lautsprechers, auf dem Erika gerade Radio spielt (0…1)."""
    from app.services.homeassistant_service import HomeAssistantService
    now = _read_now()
    if not now or not now["player"].startswith("media_player."):
        return False
    level = min(1.0, max(0.0, float(level)))
    ok, _, _ = HomeAssistantService().call_service_detail(
        "media_player", "volume_set", {"entity_id": now["player"], "volume_level": round(level, 2)})
    _cache.clear()
    return ok


def _read_now() -> dict[str, Any] | None:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        v = read_state(conn, STATE_KEY)
    return v if isinstance(v, dict) and v.get("player") else None


def _write_now(value: dict[str, Any] | None) -> None:
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, STATE_KEY, value or {})
    _cache.clear()
    _stream["url"] = (value or {}).get("url") if (value or {}).get("player") == BROWSER else None
    _stream["last_read"] = time.monotonic()
    _stream["icy"] = ""


# ── Was läuft? ─────────────────────────────────────────────────────────

_cache: dict[str, Any] = {}


def split_title(title: str, artist: str, station: str) -> tuple[str, str]:
    """Streams melden oft „Interpret - Titel“ im Titel; der Sendername selbst ist kein Titel."""
    title, artist = (title or "").strip(), (artist or "").strip()
    if not artist and " - " in title:
        a, t = title.split(" - ", 1)
        artist, title = a.strip(), t.strip()
    if _norm(title) == _norm(station):
        title = ""
    return artist, title


def now_playing() -> dict[str, Any]:
    """Für das Display (alle 2 s): nur wenn Erika selbst Radio gestartet hat."""
    now = _read_now()
    if not now:
        return {"active": False}
    if now["player"] == BROWSER:
        return _now_browser(now)
    hit = _cache.get("now")
    if hit and time.monotonic() - hit[0] < 1.5:
        return hit[1]
    from app.services.homeassistant_service import HomeAssistantService
    try:
        st = HomeAssistantService().get_state(now["player"]) or {}
    except Exception:  # noqa: BLE001
        st = {}
    attrs = st.get("attributes") or {}
    state = str(st.get("state") or "")
    content = str(attrs.get("media_content_id") or "")
    started = datetime.fromisoformat(now["started_at"])
    fresh = (datetime.now(timezone.utc) - started).total_seconds() < 30   # Puffern beim Start
    ours = not content or content == now["url"]
    if not fresh and (state not in _ACTIVE or not ours):
        _write_now(None)          # jemand hat ausgeschaltet oder etwas anderes gestartet
        return {"active": False}
    artist, title = split_title(str(attrs.get("media_title") or ""), str(attrs.get("media_artist") or ""),
                                now["station"])
    picture = str(attrs.get("entity_picture") or "")
    vol = attrs.get("volume_level")
    out = {"active": True, "mode": "speaker", "station": now["station"], "artist": artist, "title": title,
           "paused": state == "paused",
           "volume": round(float(vol), 2) if isinstance(vol, (int, float)) else None,
           # Cover vom Lautsprecher, wenn er eins meldet — sonst Senderlogo
           "image": "/radio/image?kind=cover&v=" + urllib.parse.quote(picture[-40:]) if picture
           else ("/radio/image?kind=logo" if now.get("logo") else "")}
    _cache["now"] = (time.monotonic(), out)
    return out


# ── Im Browser: Stream über Erika (https-Seite darf keine http-Streams laden) ──

_stream: dict[str, Any] = {"url": None, "last_read": 0.0, "icy": ""}
NO_LISTENER_S = 45


def _now_browser(now: dict[str, Any]) -> dict[str, Any]:
    if _stream["url"] != now["url"]:            # nach Neustart: Zustand aus der DB übernehmen
        _stream.update(url=now["url"], last_read=time.monotonic(), icy="")
    if time.monotonic() - _stream["last_read"] > NO_LISTENER_S:
        _write_now(None)                        # Browser zu / Wiedergabe beendet
        return {"active": False}
    artist, title = split_title(_stream["icy"], "", now["station"])
    return {"active": True, "mode": "browser", "client": now.get("client") or "",
            "stream": "/radio/stream?s=" + urllib.parse.quote(now["started_at"][-12:]),
            "station": now["station"], "artist": artist, "title": title, "paused": False,
            "image": "/radio/image?kind=logo" if now.get("logo") else ""}


def _parse_icy(meta: bytes) -> str | None:
    m = re.search(rb"StreamTitle='(.*?)';", meta, re.S)
    if not m:
        return None
    raw = m.group(1)
    try:
        return raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return raw.decode("latin-1").strip()


def stream_chunks():
    """Liefert (content_type, Iterator) für den aktuellen Sender — nur den von Erika
    gestarteten (keine fremden Adressen). Liest dabei Interpret/Titel (ICY) mit."""
    import urllib.request
    url = _stream["url"]
    if not url:
        now = _read_now()
        if not now or now["player"] != BROWSER:
            return None
        _stream["url"] = url = now["url"]
    req = urllib.request.Request(url, headers={**UA, "Icy-MetaData": "1"})
    resp = urllib.request.urlopen(req, timeout=10)  # noqa: S310 — Sender aus eigener Auswahl
    ctype = (resp.headers.get("Content-Type") or "audio/mpeg").split(";")[0].strip()
    if not ctype.startswith(("audio/", "application/ogg", "application/octet-stream")):
        resp.close()
        return None
    try:
        metaint = int(resp.headers.get("icy-metaint") or 0)
    except ValueError:
        metaint = 0

    def gen():
        try:
            while _stream["url"] == url:
                if metaint:
                    audio = resp.read(metaint)
                    if not audio:
                        break
                    n = resp.read(1)
                    if n and n[0]:
                        title = _parse_icy(resp.read(n[0] * 16))
                        if title is not None:
                            _stream["icy"] = title
                else:
                    audio = resp.read(16384)
                    if not audio:
                        break
                _stream["last_read"] = time.monotonic()
                yield audio
        finally:
            resp.close()
    return ("audio/mpeg" if ctype == "application/octet-stream" else ctype), gen()


_img_cache: dict[str, tuple[float, str, bytes]] = {}


def image(kind: str) -> tuple[str, bytes] | None:
    """Cover (über HA, braucht den Token) oder Senderlogo — über Erika geladen, damit das
    Display weder den HA-Token noch fremde http-Adressen braucht."""
    now = _read_now()
    if not now:
        return None
    if kind == "logo":
        url, headers = now.get("logo") or "", UA
    else:
        from app.services.homeassistant_service import HomeAssistantService
        p = HomeAssistantService().provider
        st = HomeAssistantService().get_state(now["player"]) or {}
        pic = str((st.get("attributes") or {}).get("entity_picture") or "")
        if not pic:
            return None
        url = pic if pic.startswith("http") else p._base_url.rstrip("/").removesuffix("/api") + pic
        headers = {"Authorization": f"Bearer {p._token}"}
    if not url.startswith(("http://", "https://")):
        return None
    hit = _img_cache.get(url)
    if hit and time.monotonic() - hit[0] < 600:
        return hit[1], hit[2]
    _, hdrs, raw = http_pool.request("GET", url, None, headers, timeout=6)
    ctype = (hdrs.get("Content-Type") or "image/png").split(";")[0].strip()
    if not ctype.startswith("image/") or len(raw) > 2_000_000:
        return None
    if len(_img_cache) > 20:
        _img_cache.clear()
    _img_cache[url] = (time.monotonic(), ctype, raw)
    return ctype, raw
