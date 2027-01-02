"""Ereignisprotokoll der Kameras: wann war Bewegung, eine Person, ein Fahrzeug, wann hat es geklingelt.

* Welche Melder zu einer Kamera gehören, ergibt sich aus dem Namen: ``camera.hof_live_ansicht`` → ``binary_sensor.hof_motion``.
* Ein Besuch ist ein Eintrag: Meldungen mit weniger als ``VISIT`` Abstand werden zusammengefasst. Klingeln steht immer einzeln.
* Nimmt die Kamera Filme auf (Ring), ist jede Aufnahme ein Eintrag (``RECORDING``): Wer nach anderthalb Minuten zurückkommt, steht zweimal da.
* ring-mqtt meldet erst nur Bewegung und reicht „Person erkannt“ als Attribut nach, deshalb zählt ``lastMotionTime``.
* Ring meldet nur, wofür es auch benachrichtigt. „Nur aufnehmen“ steht allein in ``sensor.…_letzte_aktivitat`` (rund eine Minute später).
* Nur mit Erika Plus wird etwas gemerkt, nach ``KEEP_DAYS`` ist es wieder weg. Bilder dazu nur, wenn eingeschaltet (``pictures.py``)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

FEATURE = "camera_events"
KEEP_DAYS = 14
VISIT = timedelta(minutes=2)
RECORDING = timedelta(seconds=45)       # Ring meldet eine Aufnahme mehrfach, bis zu zehn Sekunden versetzt
RING_IN_CLIP = timedelta(seconds=90)    # so lange nach dem Beginn einer Aufnahme kann das Klingeln darin liegen
KINDS = ("ring", "package", "person", "vehicle", "animal", "motion")
LABEL = {"ring": "Geklingelt", "package": "Paket", "person": "Person", "vehicle": "Fahrzeug", "animal": "Tier", "motion": "Bewegung"}

_SUFFIX = re.compile(r"_(?:(?:high|medium|low|hohe|mittlere|niedrige)_(?:resolution_channel|auflosung)(?:_insecure)?|(?:schnappschusse_in_)?(?:hochauflosung|standardauflosung)|"
                     r"snapshots_(?:clear|fluent|main|sub)|ausgewogen|last_motion|last_ring|letzte_bewegung|letztes_klingeln|live_1080p|live_ansicht|live_view|live|snapshot|letzte_aufnahme|last_recording|fluent|clear|balanced|sub|main|substream|mainstream|stream|hd|sd|camera|kamera)$")
_AFTER = r"(?:_?(?:erkennung|detection))?(?:_(?:detected|detection|erkannt|erkennung|occupancy|alarm|sensor|melder))?"
_WORDS = (("ring", r"ding|chime|klingel|klingeln|doorbell|visitor|besucher|turklingel"), ("person", r"person(?:en)?|people|human|mensch|menschen"),
          ("vehicle", r"vehicle|fahrzeug|car|auto"), ("animal", r"animal|pet|tier|haustier|dog|cat|hund|katze"),
          ("motion", r"motion|bewegungs?|bewegungsmelder|cell_motion|pir|line_crossing|linienuberschreitung|field|felder|intrusion"))
_ACTIVITY = re.compile(r"(?:letzte_aktivitat|last_activity)")
_SETTING = ("_detection", "erkennung")
_KIND = [(k, re.compile(rf"(?:smart_)?(?:{w}){_AFTER}")) for k, w in _WORDS]


# ── Kameras und ihre Melder ─────────────────────────────────────────────────

def stem(entity_id: str) -> str:
    obj = entity_id.partition(".")[2]
    while (cut := _SUFFIX.sub("", obj)) != obj:
        obj = cut
    return obj


def _plain(text: str) -> str:
    text = text.lower()
    for a, b in (("ä", "a"), ("ö", "o"), ("ü", "u"), ("ß", "ss")):
        text = text.replace(a, b)
    return text


def _name(entity_id: str, wanted: str, state: dict[str, Any] | None) -> str:
    """Name aus der Einrichtung; hat ihn nur jemand ohne Umlaut getippt, gilt die Schreibweise aus Home Assistant."""
    own = re.sub(r"\s*(?:Live-Ansicht|Live View|Live|Snapshot)$", "", str(((state or {}).get("attributes") or {}).get("friendly_name") or ""), flags=re.IGNORECASE).strip()
    wanted = wanted.strip()
    if own and (not wanted or _plain(own) == _plain(wanted)):
        return own
    return wanted or stem(entity_id).replace("_", " ").title()


def _sensors(base: str, known: dict[str, dict[str, Any]]) -> dict[str, str]:
    sensors: dict[str, str] = {}
    for other, state in known.items():
        domain, _, obj = other.partition(".")
        if not obj.startswith(f"{base}_"):
            continue
        rest = obj[len(base) + 1:]
        if domain in ("binary_sensor", "event"):
            kind = next((k for k, rx in _KIND if rx.fullmatch(rest)), None)
            if kind:
                sensors[other] = kind
        elif domain == "sensor" and _ACTIVITY.fullmatch(rest) and (state.get("attributes") or {}).get("device_class") == "timestamp":
            sensors[other] = "motion"
    return sensors


def _renamed(state: dict[str, Any] | None) -> str:
    """In Home Assistant umbenannt: ``camera.garten_live_ansicht_2`` heißt „Einfahrt“, die Melder dazu ``binary_sensor.einfahrt_motion``."""
    name = str(((state or {}).get("attributes") or {}).get("friendly_name") or "")
    return stem("camera." + re.sub(r"[^a-z0-9]+", "_", _plain(name)).strip("_"))


def cameras(cfg: dict[str, Any], states: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Die ausgewählten Kameras mit Namen, Standbild und Meldern (``sensors``: Entität → Art)."""
    section = cfg.get("cameras") or {}
    if not section.get("enabled", True):
        return []
    known = {str(s.get("entity_id")): s for s in states}
    out: list[dict[str, Any]] = []
    for eid in section.get("selected_entities") or []:
        own = (section.get("camera_configs") or {}).get(eid) or {}
        base = stem(eid)
        sensors = _sensors(base, known)
        if not sensors and (other_base := _renamed(known.get(eid))) and (found := _sensors(other_base, known)):
            base, sensors = other_base, found
        if any(c["stem"] == base for c in out):
            continue                        # Live- und Standbild derselben Kamera
        for s in [s for s in sensors if s.startswith("binary_sensor.") and s.endswith(_SETTING) and not s.endswith(("field_detection", "felderkennung"))]:
            if any(o != s and k == sensors[s] and not o.endswith(_SETTING) for o, k in sensors.items()):
                del sensors[s]              # UniFi: „… detection“ sagt nur, ob die Erkennung eingeschaltet ist
        if own.get("doorbell_sensor"):
            sensors[str(own["doorbell_sensor"])] = "ring"
        snap = f"camera.{base}_snapshot"
        clips = sorted(e for e, s in known.items() if (e == eid or e.partition(".")[2].startswith(f"{base}_")) and e.startswith(("camera.", "select."))
                       and {"video_url", "recordingUrl"} & set(s.get("attributes") or {}))
        out.append({"entity_id": eid, "stem": base, "name": _name(eid, str(own.get("name") or ""), known.get(eid)),
                    "image_entity": snap if snap in known else eid, "sensors": sensors,
                    # woher Bilder zum Eintrag kommen können (pictures.py)
                    "clips": clips, "near": RECORDING if clips or any(s.startswith("sensor.") for s in sensors) else VISIT,
                    "images": sorted(e for e in known if e.startswith(f"image.{base}_") and not re.search(r"_(?:map|karte|qr_?code|latest|birdseye)$", e)),
                    "dated": bool(((known.get(snap) or {}).get("attributes") or {}).get("timestamp"))})
    return out


def possible(cam: dict[str, Any], states: list[dict[str, Any]], vision: bool, looks: bool = False) -> list[str]:
    """Was diese Kamera überhaupt melden kann. Nur das wird in der App angeboten."""
    known = {str(s.get("entity_id")): s for s in states}
    can = set(cam["sensors"].values())
    if any("personDetected" in ((known.get(e) or {}).get("attributes") or {}) for e in cam["sensors"]):
        can.add("person")
    if vision and cam["dated"] and "motion" in can:
        can |= {"person", "vehicle", "animal"}
    if looks and can - {"ring"}:
        can.add("package")                  # story.py sieht sich die Bilder an
    return [k for k in KINDS if k in can]


# ── Meldungen lesen ─────────────────────────────────────────────────────────

def parse_time(value: Any) -> datetime | None:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc)
    try:
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def read(entity_id: str, kind: str, state: str, changed: datetime | None, attrs: dict[str, Any]) -> list[tuple[datetime, str]]:
    """(Zeitpunkt, Art) aus einem Zustand. Alte Zeitpunkte kommen dabei mehrfach vor, das ist gewollt."""
    if entity_id.startswith("event."):
        at = parse_time(state)
        return [(at, kind)] if at else []
    if entity_id.startswith("sensor."):
        at, what = parse_time(state), {"motion": "motion", "ding": "ring"}.get(str(attrs.get("category")))
        return [(at, what)] if at and what else []          # „on_demand“: jemand hat nur live geschaut
    out = [(changed, kind)] if state == "on" and changed else []
    if kind == "motion" and (at := parse_time(attrs.get("lastMotionTime"))):
        out.append((at, "motion"))
        if attrs.get("personDetected") in (True, "true", "True"):
            out.append((at, "person"))
    return out


# ── Speicher ────────────────────────────────────────────────────────────────

def _table(conn: Any) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS camera_events (id INTEGER PRIMARY KEY AUTOINCREMENT, camera TEXT NOT NULL, kinds TEXT NOT NULL, at TEXT NOT NULL, last_at TEXT NOT NULL, note TEXT)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_camera_events ON camera_events(camera, at)")
    if not any(r[1] == "note" for r in conn.execute("PRAGMA table_info(camera_events)")):
        conn.execute("ALTER TABLE camera_events ADD COLUMN note TEXT")      # None: noch nicht angesehen, leer: nichts zu sagen


def _iso(at: datetime) -> str:
    return at.astimezone(timezone.utc).isoformat(timespec="seconds")


def _join(kinds: set[str]) -> str:
    return ",".join(k for k in KINDS if k in kinds)


def add(camera: str, kind: str, at: datetime, visit: timedelta = VISIT, recording: bool = False) -> tuple[int, bool, bool]:
    """Eintragen oder zum laufenden Besuch dazulegen: (Eintrag, ist neu, Art kam dazu).

    ``recording``: ``at`` ist der Beginn einer Aufnahme. Geklingelt wird oft erst mittendrin, das ist dasselbe Klingeln."""
    from app.database.db import get_connection
    ring = kind == "ring"
    near = timedelta(seconds=30) if ring else visit
    with get_connection() as conn:
        _table(conn)
        conn.execute("BEGIN IMMEDIATE")           # lesen und schreiben in einem Zug, sonst überschreibt ein zweiter Eintrag den ersten
        rows = conn.execute("SELECT id, kinds, at, last_at FROM camera_events WHERE camera=? AND at<=? AND last_at>=? AND (kinds='ring')=? ORDER BY at DESC LIMIT 1",
                            (camera, _iso(at + near), _iso(at - near), int(ring))).fetchall()
        if not rows and ring and recording:
            rows = conn.execute("SELECT id, kinds, at, last_at FROM camera_events WHERE camera=? AND kinds='ring' AND at>? AND at<=? ORDER BY at LIMIT 1",
                                (camera, _iso(at), _iso(at + RING_IN_CLIP))).fetchall()
        if rows:
            r = rows[0]
            kinds = set(r["kinds"].split(","))
            conn.execute("UPDATE camera_events SET kinds=?, at=?, last_at=? WHERE id=?",
                         (_join(kinds | {kind}), min(r["at"], _iso(at)), max(r["last_at"], _iso(at)), r["id"]))
            return int(r["id"]), False, kind not in kinds
        cur = conn.execute("INSERT INTO camera_events(camera, kinds, at, last_at) VALUES (?,?,?,?)", (camera, kind, _iso(at), _iso(at)))
        conn.execute("DELETE FROM camera_events WHERE last_at < ?", (_iso(datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)),))
        return int(cur.lastrowid), True, True


def kinds_of(event_id: int) -> set[str]:
    from app.database.db import get_connection
    with get_connection() as conn:
        _table(conn)
        row = conn.execute("SELECT kinds FROM camera_events WHERE id=?", (event_id,)).fetchone()
    return set(row["kinds"].split(",")) if row else set()


def one(event_id: int) -> dict[str, Any] | None:
    from app.database.db import get_connection
    with get_connection() as conn:
        _table(conn)
        r = conn.execute("SELECT id, camera, kinds, at, last_at, note FROM camera_events WHERE id=?", (event_id,)).fetchone()
    return _row(r) if r else None


def describe(event_id: int, note: str, *kinds: str, drop: str = "") -> None:
    """Was auf den Bildern zu sehen ist; ``kinds`` kommen zu den Arten dazu, ``drop`` war falsch gemeldet."""
    from app.database.db import get_connection
    with get_connection() as conn:
        _table(conn)
        conn.execute("BEGIN IMMEDIATE")
        r = conn.execute("SELECT kinds FROM camera_events WHERE id=?", (event_id,)).fetchone()
        if r:
            conn.execute("UPDATE camera_events SET note=?, kinds=? WHERE id=?", (note, _join(set(r["kinds"].split(",")) - {drop} | {k for k in kinds if k}), event_id))


def _row(r: Any) -> dict[str, Any]:
    return {"id": r["id"], "camera": r["camera"], "kinds": r["kinds"].split(","), "at": parse_time(r["at"]), "last_at": parse_time(r["last_at"]), "note": r["note"]}


def rows(camera: str | None = None, since: datetime | None = None, limit: int = 300) -> list[dict[str, Any]]:
    from app.database.db import get_connection
    since = since or datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)
    with get_connection() as conn:
        _table(conn)
        found = conn.execute("SELECT id, camera, kinds, at, last_at, note FROM camera_events WHERE last_at>=? AND (? IS NULL OR camera=?) ORDER BY at DESC, id DESC LIMIT ?",
                             (_iso(since), camera, camera, limit)).fetchall()
    return [_row(r) for r in found]


def newest(camera: str) -> datetime | None:
    got = rows(camera, limit=1)
    return got[0]["last_at"] if got else None


def title(kinds: list[str] | set[str]) -> str:
    """„Person und Fahrzeug“; „Bewegung“ nur, wenn sonst nichts erkannt wurde."""
    names = [LABEL[k] for k in KINDS if k in kinds and k != "motion"] or [LABEL["motion"]]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} und {names[-1]}"


def main_kind(kinds: list[str] | set[str]) -> str:
    return next(k for k in KINDS if k in kinds)


# ── Ansicht für App und Display ─────────────────────────────────────────────

_DAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")


def shown(row: dict[str, Any], tz: Any, today: Any) -> dict[str, Any]:
    a, b = row["at"].astimezone(tz), row["last_at"].astimezone(tz)
    gone = (today - a.date()).days
    clock = f"{a:%H:%M}" if (b - a) < VISIT else f"{a:%H:%M} bis {b:%H:%M}"
    return {"id": row["id"], "camera": row["camera"], "kinds": row["kinds"], "kind": main_kind(row["kinds"]), "title": title(row["kinds"]), "note": row["note"] or "",
            "at": row["at"].isoformat(), "time": clock,
            "day": {0: "Heute", 1: "Gestern"}.get(gone) or f"{_DAYS[a.weekday()]}, {a.day}.{a.month}."}


def for_display(cfg: dict[str, Any], states: list[dict[str, Any]], limit: int = 50) -> list[dict[str, Any]]:
    """Die letzten 24 Stunden im Format, das das Display schon kennt."""
    names = {c["entity_id"]: c["name"] for c in cameras(cfg, states)}
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    return [{"entity_id": r["camera"], "name": names[r["camera"]], "state": "on", "when": r["at"].isoformat(), "label": title(r["kinds"]), "note": r["note"] or "",
             "type": "ding" if (k := main_kind(r["kinds"])) == "ring" else k, "id": r["id"]} for r in rows(since=since, limit=limit) if r["camera"] in names]
