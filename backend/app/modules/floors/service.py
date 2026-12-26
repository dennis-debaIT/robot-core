"""Auf welcher Etage ist ein Gerät, und welche Etage meint ein Satz?

Eingetragen wird nur, wo die Saugroboter fahren. Lichter bekommen ihre Etage über die Räume der Roboter
(„Küche“ → unten), einzelne lassen sich fest zuordnen. Ist nichts eingetragen, kennt Erika keine Etagen und
alles bleibt, wie es war — in einer Wohnung auf einer Ebene braucht das niemand.
"""
from __future__ import annotations

import re
from typing import Any

_I = re.IGNORECASE
LEVELS: tuple[tuple[str, str], ...] = (
    ("keller", "Keller"), ("eg", "Erdgeschoss"), ("og", "Obergeschoss"), ("og2", "2. Obergeschoss"), ("dg", "Dachgeschoss"))
ORDER = [k for k, _ in LEVELS]
_PLACE = {"keller": "im Keller", "eg": "im Erdgeschoss", "og": "im Obergeschoss", "og2": "im zweiten Obergeschoss", "dg": "im Dachgeschoss"}
_STOREY = r"(?:stock\w*|etage|obergeschoss|og)"
_WORDS: tuple[tuple[str, str], ...] = (
    ("og2", rf"(?:zweite[nrs]?|2\.)\s*{_STOREY}"),
    ("og", rf"(?:erste[nrs]?|1\.)\s*{_STOREY}|obergeschoss|og"),
    ("eg", r"erdgeschoss|parterre|eg"),
    ("keller", r"keller|untergeschoss|kellergeschoss"),
    ("dg", r"dachgeschoss|dachboden|dg"),
    ("oben", r"oben|obere[nr]?\s+(?:etage|stock\w*)"),
    ("unten", r"unten|untere[nr]?\s+(?:etage|stock\w*)"),
)
_LEAD = r"(?:\b(?:hier|da|dort)\s+)?(?:\b(?:im|in\s+der|in\s+dem|ins|in\s+den|in\s+die|auf\s+der|auf\s+dem|vom|von|nach|aus\s+dem|das|die|der|den)\s+)?"
_ANY = re.compile(_LEAD + r"\b(?:" + "|".join(f"(?P<{k}>{rx})" for k, rx in _WORDS) + r")\b(?!-)", _I)


def section(cfg: dict[str, Any] | None = None) -> dict[str, dict[str, str]]:
    if cfg is None:
        try:
            from app.services import equipment
            cfg = equipment.config()
        except Exception:  # noqa: BLE001 — ohne Einstellungen gibt es keine Etagen
            cfg = {}
    s = (cfg or {}).get("floors") or {}
    return {k: {e: f for e, f in (s.get(k) or {}).items() if f in ORDER} for k in ("robots", "lights")}


def used(cfg: dict[str, Any] | None = None) -> list[str]:
    """Eingetragene Etagen von unten nach oben."""
    s = section(cfg)
    return sorted({*s["robots"].values(), *s["lights"].values()}, key=ORDER.index)


def _resolve(word: str, have: list[str]) -> list[str]:
    if word not in ("oben", "unten"):
        return [word] if word in have else []
    living = [f for f in have if f != "keller"]
    if len(living) == 1 and "keller" in have:
        return living if word == "oben" else ["keller"]      # Bungalow mit Keller
    ground = "eg" if "eg" in living or living in (["og"], ["og2"], ["dg"]) else (living or [""])[0]
    return [f for f in living if (f == ground if word == "unten" else f != ground)]


def pick(text: str, cfg: dict[str, Any] | None = None, names: list[str] = ()) -> list[str] | None:
    """Gemeinte Etagen. ``None``: von einer Etage ist nicht die Rede; ``[]``: schon, aber dort ist nichts eingetragen.
    ``names``: Räume und Lampen; heißt eine selbst „Lampe oben“ oder „Keller“, ist sie gemeint."""
    found = [(m.lastgroup or "", m.group(m.lastgroup or 0)) for m in _ANY.finditer(text or "")]
    found = [(k, w) for k, w in found if not any(re.search(r"\b" + re.escape(w) + r"\b", str(n or ""), _I) for n in names)]
    if not found:
        return None
    have = used(cfg)
    out: list[str] = []
    for word, _ in found:
        hit = _resolve(word, have)
        if not hit and word in ("keller", "dg"):
            continue                                  # dann ist es einfach ein Raum
        out += [f for f in hit if f not in out]
    return None if not out and all(k in ("keller", "dg") for k, _ in found) else out


def strip(text: str) -> str:
    """Satz ohne die Etage, damit „oben“ nicht als Raumname gesucht wird."""
    return " ".join(_ANY.sub(" ", text or "").split())


def spoken(text: str) -> str:
    """Etage in den Worten der Frage: „oben“, „im Obergeschoss“."""
    m = _ANY.search(text or "")
    word = (m.lastgroup or "") if m else ""
    return _PLACE.get(word) or word


def place(floor: str, cfg: dict[str, Any] | None = None) -> str:
    """„oben“/„unten“, wenn das eindeutig ist, sonst „im Dachgeschoss“."""
    have = used(cfg)
    for word in ("unten", "oben"):
        if _resolve(word, have) == [floor] and len([f for f in have if f != "keller"]) + ("keller" in have) == 2:
            return word
    return _PLACE.get(floor, "")


def robot_floor(entity_id: str, cfg: dict[str, Any] | None = None) -> str:
    return section(cfg)["robots"].get(entity_id, "")


def _room_floors(cfg: dict[str, Any] | None) -> dict[str, set[str]]:
    if cfg is None:
        from app.services import equipment
        try:
            cfg = equipment.config()
        except Exception:  # noqa: BLE001
            cfg = {}
    robots, out = section(cfg)["robots"], {}
    for eid, vc in (((cfg or {}).get("robots") or {}).get("vacuum_configs") or {}).items():
        for x in (vc or {}).get("rooms") or []:
            if x.get("name") and robots.get(eid):
                out.setdefault(str(x["name"]).strip().lower(), set()).add(robots[eid])
    return out


def light_floors(lights: list[dict[str, Any]], cfg: dict[str, Any] | None = None) -> dict[str, tuple[str, bool]]:
    """entity_id → (Etage oder „“, fest eingetragen?)."""
    fixed, rooms = section(cfg)["lights"], _room_floors(cfg)

    def guess(name: str) -> str:
        words = " " + " ".join(re.findall(r"[a-zäöüß0-9]+", name.lower())) + " "
        hits = {f for room, floors in rooms.items() if f" {' '.join(re.findall(r'[a-zäöüß0-9]+', room))} " in words for f in floors}
        return hits.pop() if len(hits) == 1 else ""    # Flur gibt es oben und unten: lieber offen lassen

    own = {l["entity_id"]: fixed.get(l["entity_id"]) or guess(str(l.get("name") or "")) for l in lights}
    out = {e: (f, e in fixed) for e, f in own.items()}
    for g in (l for l in lights if l.get("is_group")):
        gid, members = g["entity_id"], [str(m) for m in g.get("members") or []]
        if not own[gid] and len(inside := {own.get(m) for m in members if own.get(m)}) == 1:
            out[gid] = (inside.pop(), False)
        for m in members:                             # Lampe gehört zum Raum, nicht umgekehrt
            if m in out and m not in fixed and out[gid][0]:
                out[m] = (out[gid][0], False)
    return out


def on_floor(lights: list[dict[str, Any]], floors: list[str], cfg: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Was „alle Lichter oben“ schaltet: Räume und einzelne Lampen, die in keinem Raum stecken."""
    where = light_floors(lights, cfg)
    members = {str(m) for l in lights if l.get("is_group") for m in l.get("members") or []}
    return [l for l in lights if where[l["entity_id"]][0] in floors and l["entity_id"] not in members]


def missing(text: str, what: str) -> str:
    return f"Für {spoken(text).removeprefix('im ') or 'diese Etage'} ist bei mir noch {what} eingetragen. Das geht im Admin unter Geräte, Etagen."
