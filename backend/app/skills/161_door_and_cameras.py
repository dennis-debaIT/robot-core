"""„Hat es geklingelt?“, „Wer war an der Tür?“, „Ist jemand im Garten?“, „Zeig mir die Haustür“.

Ohne Klingel im Haus antwortete das Modell „Ja, es hat gerade geklingelt“ und erfand Besuch von der Telekom."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from app.services import premium
from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_RING = re.compile(r"\b(?:hat|hats|hat's|wer|wann)\b.*\bgeklingelt\b", _I)
_DOOR = re.compile(r"\b(?:wer|jemand)\b.*\b(?:an|vor)\s+der\s+(?:haus)?tür\b", _I)
_PLACE = re.compile(r"\b(?:(?:ist|war|bewegt\s+sich|gab\s+es)\b.*\b(?:jemand|wer|etwas|was|bewegung)|(?:wer|was)\s+(?:ist|war|bewegt\s+sich|läuft))\b.*\b(?:im|in\s+der|am|auf\s+der|vor\s+der|vorm)\s+(?P<p>garten|terrasse|einfahrt|hof|carport|garage|balkon)\b", _I)
_COUNT = re.compile(r"\bwie\s*viele\s+kameras\b|\bwelche\s+kameras\b", _I)
_ONLINE = re.compile(r"\b(?:ist|sind|läuft|laufen|geht|gehen|funktionier\w*)\b.*\bkameras?\b.*\?\s*$", _I)
_HIDE = re.compile(r"\b(?:mach|schließ|blend|nimm|schalt)\w*\b.*\bkameras?\b.*\b(?:weg|zu|aus|runter)\b|\bkameras?\b.*\b(?:schließen|ausblenden)\b", _I)
_SHOW = re.compile(r"\b(?:zeig\w*|öffne\w*)\b.*\b(?P<c>kameras?|haustür|garten|terrasse|einfahrt|hof|garage)\b|\b(?:mach|schalt)\w*\b.*\b(?P<c2>kameras?)\b.*\b(?:an|auf)\W*$", _I)
_NOT_SHOW = re.compile(r"\b(?:foto\w*|rezept|weg|temperatur|wetter)\b|\böffne\w*\s+(?:mir\s+)?(?:die|das)\s+(?:haustür|garage\w*)\b", _I)
_ELSE = re.compile(r"\b(?:wenn|sobald|erinner\w*|bescheid|nicht|witz|geschichte|damals|telefon|handy|wecker)\b", _I)
# „Was war heute vor der Tür los?“, „Wer war gestern da?“, „Was haben die Kameras heute gesehen?“
_DAY = r"(?<!vor)(?P<d>heute|gestern)"
_RECAP = re.compile(rf"\b(?:was|wer|war|waren|gab\s+es|ist|fass\w*|erzähl\w*)\b.*\b{_DAY}\b.*\b(?:vor\s+(?:der|unserer)\s+(?:haus)?tür|an\s+der\s+(?:haus)?tür|vorm\s+haus|vor\s+dem\s+haus|kameras)\b"
                    r"|\b(?:was|wer|war|waren|gab\s+es|fass\w*)\b.*\b(?:vor\s+(?:der|unserer)\s+(?:haus)?tür|an\s+der\s+(?:haus)?tür|vorm\s+haus|vor\s+dem\s+haus|kameras)\b.*(?<!vor)(?P<e>heute|gestern)\b"
                    r"|^\W*(?:erika\W+)?wer\s+war\s+(?:denn\s+)?(?P<f>heute|gestern)\s+(?:alles\s+|so\s+)?(?:da|hier|bei\s+uns)\W*$"
                    r"|\bkamera(?:s|-?tages)?-?\s?rückblick\b", _I)
_PARCEL = re.compile(r"\b(?:kam|kamen|gekommen|gebracht|geliefert|abgegeben|abgelegt|da|angekommen|vor\s+der\s+(?:haus)?tür)\b.*\b(?:paket\w*|päckchen)\b|\b(?:paket\w*|päckchen)\b.*\b(?:gekommen|gebracht|geliefert|abgegeben|abgelegt|da|angekommen|vor\s+der\s+(?:haus)?tür)\b", _I)
_PARCEL_ASK = re.compile(r"^\W*(?:erika\W+)?(?:und\s+)?(?:ist|sind|war|waren|kam|kamen|wurde\w*|hat|gab|liegt|steht)\b", _I)
_PARCEL_NOT = re.compile(r"\b(?:morgen|wann|wo|sendung\w*|verfolg\w*|dhl|hermes|dpd|gls|ups|amazon)\b", _I)
_WHERE = {"garten": "Im Garten", "terrasse": "Auf der Terrasse", "einfahrt": "In der Einfahrt", "hof": "Im Hof", "carport": "Am Carport",
          "garage": "In der Garage", "balkon": "Auf dem Balkon"}


def _norm(t: str) -> str:
    t = t.lower()
    for a, b in (("ä", "a"), ("ö", "o"), ("ü", "u"), ("ß", "ss")):
        t = t.replace(a, b)
    return t


def _at_door(rows: list[dict]) -> datetime | None:
    from app.services import door_events as D
    door = [s for s in rows if D.is_motion(s) and re.search(r"haust|tur|door|eingang", s["entity_id"])]
    return D.last(door)[0] if door else None


def _live(rows: list[dict], yes: str, no: str) -> str:
    """Ohne Lizenz zählt nur, was gerade ist, nicht was war."""
    from app.services import door_events as D
    now = datetime.now(timezone.utc)
    for s in rows:
        event = str(s.get("entity_id")).startswith("event.")
        at = D._time(s.get("state")) if event else now if str(s.get("state")) == "on" else None
        if at and now - at < timedelta(minutes=2):
            return yes
    return f"{no} {premium.refusal('camera_events')}"


def ring(text: str) -> str:
    from app.services import door_events as D
    rows = D.states()
    bells = [s for s in rows if D.is_bell(s)]
    if bells and premium.has("camera_events") and re.search(r"(?<!vor)\bgestern\b", text, _I):
        from app.services.situation_service import now_local
        today = now_local().replace(hour=0, minute=0, second=0, microsecond=0)
        hits = D.between(bells, today - timedelta(days=1), today)
        if hits is None:
            return "Für gestern habe ich dazu keine Aufzeichnungen."
        clocks = list(dict.fromkeys(f"{h.astimezone(today.tzinfo):%H:%M}" for h in hits))
        return f"Gestern hat es um {', '.join(clocks[:6])} Uhr geklingelt." if clocks else "Nein, gestern hat niemand geklingelt."
    if bells and not premium.has("camera_events"):
        return _live(bells, "Ja, gerade eben.", "Gerade klingelt niemand.")
    who = "Wer es war, kann ich nicht erkennen. " if re.search(r"\bwer\b", text, _I) else ""
    if not bells:
        if premium.has("camera_events") and (at := _at_door(rows)):
            return f"{who}Bewegung an der Haustür gab es zuletzt {D.when(at)}."
        return "Eine Klingel ist bei mir nicht eingerichtet, das bekomme ich nicht mit."
    at, covered = D.last(bells)
    recent = at is not None and datetime.now(timezone.utc) - at < timedelta(minutes=15)
    if at is None:
        out = "In den letzten 24 Stunden hat niemand geklingelt." if covered else "Die Klingel meldet mir dazu gerade nichts."
    elif recent and not who:
        out = f"Ja, {D.when(at)}."
    else:
        out = f"Zuletzt hat es {D.when(at)} geklingelt."
        if not who and re.match(r"\W*(?:erika\W+)?hat", text, _I):
            out = f"Gerade nicht. {out}"
    if (who or _DOOR.search(text)) and (moved := _at_door(rows)) and (at is None or moved > at + timedelta(minutes=2)):
        out += f" Bewegung an der Haustür gab es {D.when(moved)}."
    return who + out


def _logged(place: str, at: datetime | None = None) -> dict | None:
    """Letzter Eintrag im Kameraprotokoll zu einem Ort, bei ``at`` nur, wenn er zu diesem Zeitpunkt passt."""
    from app.modules.cameras import events as E
    for r in E.rows(limit=60):
        if place in _norm(r["camera"]) and r["kinds"] != ["ring"]:
            return r if at is None or abs(r["last_at"] - at) < timedelta(minutes=5) else None
    return None


def motion(place: str) -> str:
    from app.services import door_events as D
    key, where = _norm(place), _WHERE[place.lower()]
    rows = [s for s in D.states() if D.is_motion(s) and (key in s["entity_id"] or key in _norm(str((s.get("attributes") or {}).get("friendly_name") or "")))]
    if not rows:
        return f"{where} habe ich keinen Bewegungsmelder, das kann ich dir nicht sagen."
    if not premium.has("camera_events"):
        return _live(rows, f"{where} bewegt sich gerade etwas. Wer oder was es ist, erkenne ich nicht.", f"{where} bewegt sich gerade nichts.")
    at, covered = D.last(rows)
    if at is None:
        return f"{where} hat sich in den letzten 24 Stunden nichts bewegt." if covered else f"{where} meldet der Bewegungsmelder gerade nichts."
    now = datetime.now(timezone.utc) - at < timedelta(minutes=2)
    if (row := _logged(key, at)) and (known := set(row["kinds"]) - {"motion", "ring"}):
        from app.modules.cameras import events as E
        return f"{where} {'gerade eben' if now else D.when(at)}: {E.title(known)} erkannt."
    what = "bewegt sich gerade etwas" if now else f"gab es zuletzt {D.when(at)} eine Bewegung"
    return f"{where} {what}. Wer oder was es war, erkenne ich nicht."


_SEEN = re.compile(r"\bkameras?\b.*\b(?:gesehen|aufgenommen|aufgezeichnet|erkannt|bemerkt|entdeckt|gefilmt)\b", _I)


def _today(cams: list[str], text: str = "") -> str:
    """Zusammenfassung aus dem Kameraprotokoll: wie oft heute, was zuletzt."""
    from app.modules.cameras import events as E
    from app.services import door_events as D, equipment
    from app.services.situation_service import now_local
    names = {c["entity_id"]: c["name"] for c in E.cameras(equipment.config(), D.states())}
    where = ""
    if m := re.search(r"\b(garten|terrasse|einfahrt|hof|carport|garage|haustür|eingang)\b", text, _I):       # „Was hat die Kamera im Garten gesehen?“ nannte die Haustür
        own = {e: n for e, n in names.items() if _norm(m[1]) in _norm(f"{e} {n}")}
        if not own:
            return f"Eine Kamera „{m[1][:1].upper()}{m[1][1:]}“ kenne ich nicht. Es gibt: {', '.join(names.values())}." if names else ""
        names, where = own, f" bei der Kamera {next(iter(own.values()))}"
    rows = [r for r in E.rows(since=now_local().replace(hour=0, minute=0, second=0, microsecond=0)) if r["camera"] in names and r["kinds"] != ["ring"]]
    if not rows:
        return f"Heute gab es{where} noch keine Bewegung." if where else ""
    people = [r for r in rows if "person" in r["kinds"]]
    top = (people or rows)[0]
    count = f"Heute gab es{where} {'eine Bewegung' if len(rows) == 1 else f'{len(rows)} Bewegungen'}"
    if people:
        count += ", dabei wurde eine Person erkannt" if len(rows) == 1 else f", {'einmal' if len(people) == 1 else f'{len(people)}-mal'} mit einer Person"
    return f"{count}. Zuletzt {D.when(top['last_at'])}: {names[top['camera']]}, {E.title(top['kinds'])}. Wer es war, kann ich nicht erkennen."


def seen(text: str = "") -> str:
    """„Hat die Kamera heute jemanden gesehen?“ — die letzte Bewegung je Ort, ohne zu raten, wer es war."""
    from app.services import door_events as D, equipment
    cams = equipment.camera_entities(equipment.config())
    if not cams:
        return "Eine Kamera ist bei mir nicht eingerichtet."
    # nur die Melder der Kameras, nicht der im Badezimmer
    if (said := _today(cams, text)):
        return said
    places = {_norm(e.partition(".")[2]).split("_")[0] for e in cams}
    own = [s for s in D.states() if D.is_motion(s) and _norm(s["entity_id"].partition(".")[2]).split("_")[0] in places]
    if not own:
        return "Die Kameras melden mir keine Bewegungen, das kann ich dir nicht sagen."
    hits = []
    for s in own:
        if (at := D.last([s])[0]):
            hits.append((at, " ".join(str((s.get("attributes") or {}).get("friendly_name") or s["entity_id"].partition(".")[2].replace("_", " ")).split())))
    if not hits:
        return "In den letzten 24 Stunden ist mir keine Bewegung gemeldet worden."
    at, name = max(hits)
    return f"Die letzte Bewegung war {D.when(at)}: {name}. Wer es war, kann ich nicht erkennen."


def recap(text: str, parcel: bool = False) -> str | None:
    from app.modules.cameras import story
    from app.services import equipment
    from app.services.situation_service import now_local
    cfg = equipment.config()
    if not equipment.camera_entities(cfg):
        return None if parcel else "Eine Kamera ist bei mir nicht eingerichtet."
    if not premium.has("camera_events"):
        return premium.refusal("camera_events")
    if parcel and not story.able(cfg):
        return "Pakete erkenne ich nur, wenn Bilder zum Kameraprotokoll eingeschaltet sind und ein Sprachmodell sie ansehen darf. Das geht im Admin-Bereich unter Kameras. Deshalb kann ich dir das nicht sagen."
    back = bool(re.search(r"(?<!vor)gestern", text, _I))
    first = now_local().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1 if back else 0)
    word, cams = "Gestern" if back else "Heute", story._cameras(cfg)
    return story.parcels(cams, first, word) if parcel else story.recap(cfg, cams, first, word)


def cameras(text: str, counting: bool) -> str:
    from app.services import door_events, equipment
    ids = equipment.camera_entities(equipment.config())
    if not ids:
        return "Eine Kamera ist bei mir nicht eingerichtet."
    known = {s["entity_id"]: s for s in door_events.states()}
    name = lambda e: str(((known.get(e) or {}).get("attributes") or {}).get("friendly_name") or e.partition(".")[2].replace("_", " ")).strip()  # noqa: E731
    if counting:
        return f"Ich kenne {'eine Kamera' if len(ids) == 1 else f'{len(ids)} Kameras'}: {', '.join(name(e) for e in ids[:6])}."
    pick = [e for e in ids if any(w in _norm(f"{e} {name(e)}") for w in re.findall(r"garten|terrasse|einfahrt|hof|garage|haustur|tur", _norm(text)))] or ids
    off = [name(e) for e in pick if str((known.get(e) or {}).get("state") or "unavailable") in ("unavailable", "unknown")]
    if not off:
        return f"Ja, {name(pick[0])} ist erreichbar." if len(pick) == 1 else "Ja, alle Kameras sind erreichbar."
    return f"Nicht erreichbar {'ist' if len(off) == 1 else 'sind'} gerade: {', '.join(off)}."


def show(mode: str = "cameras") -> None:
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, "display_intent", json.dumps({"mode": mode, "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=15)).isoformat()}))


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if len(text) > 100 or _ELSE.search(text):
        return None, None
    try:
        if _PARCEL.search(text) and _PARCEL_ASK.search(text) and not _PARCEL_NOT.search(text) and (said := recap(text, parcel=True)):
            return said, None
        if _RECAP.search(text) and not _RING.search(text):
            return recap(text), None
        if _RING.search(text) or _DOOR.search(text):
            return ring(text), None
        if m := _PLACE.search(text):
            return motion(m["p"]), None
        if _SEEN.search(text):
            return seen(text), None
        if _COUNT.search(text) or _ONLINE.search(text) and not re.search(r"\b(?:foto\w*|handy\w*)\b", text, _I):
            return cameras(text, bool(_COUNT.search(text))), None
        if _HIDE.search(text):
            show("cameras_off")
            return "Okay, das Display zeigt wieder die Übersicht.", None
        if (m := _SHOW.search(text)) and not _NOT_SHOW.search(text):
            from app.services import equipment
            cams = [_norm(e) for e in equipment.camera_entities(equipment.config())]
            word = _norm(m["c"] or m["c2"])
            if not cams:
                return "Eine Kamera ist bei mir nicht eingerichtet.", None
            if not word.startswith("kamera") and not any(word in c for c in cams):
                return "Dort habe ich keine Kamera.", None
            show()
            return "Die Kameras sind jetzt auf dem Display zu sehen.", None
    except Exception:  # noqa: BLE001 — ohne Home Assistant antwortet der normale Weg
        pass
    return None, None


SKILL = Skill(name="door_and_cameras", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
