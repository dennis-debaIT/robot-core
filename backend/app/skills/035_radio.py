"""Radio per Sprache: „spiel Radio Bob“, „mach das Radio in der Küche an“, „Radio aus“,
„was läuft gerade?“. Sender und Lautsprecher: Modul app/modules/radio."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_LEAD = r"^(?:erika[,!]?\s+)?(?:bitte\s+)?(?:kannst du\s+|könntest du\s+)?(?:mal\s+)?"
_STOP = re.compile(
    r"\b(?:radio|musik)\b.{0,25}\b(?:aus|stopp\w*|stop|beende\w*|ausmachen|ausschalten)\b"
    r"|" + _LEAD + r"(?:stopp\w*|stop|beende\w*)\s+(?:das\s+|die\s+)?(?:radio|musik)\b")
_PLAY = re.compile(
    _LEAD + r"(?:spiel\w*|mach\w*|schalt\w*|start\w*)\s+(?:mal\s+|bitte\s+|mir\s+|uns\s+)*"
    r"(?:(?:das|den)\s+)?(?P<kw>radio|radiosender|sender)\b(?P<rest>.*)$")
_PLAY_FAV = re.compile(_LEAD + r"(?:spiel\w*|mach\w*)\s+(?:mal\s+|bitte\s+|mir\s+|uns\s+)*(?P<rest>.+)$")
# „ich möchte Radio Bob hören“, „lass uns N-JOY hören“ → wie „spiel …“
_WANT = re.compile(
    r"^(?:erika[,!]?\s+)?(?:(?:ich|wir)\s+(?:\w?öchten?|wollen|will|würden?)|lass\w*\s+uns)\s+"
    r"(?:(?:gerne?|bitte|jetzt|mal|wieder)\s+)*(?P<rest>.+?)\s+(?:an)?hören(?:\s+bitte)?$")
_VOLUME = re.compile(r"\b(?P<dir>lauter|leiser)\b|\blautstärke\b.*?\b(?P<pct>\d{1,3})\b")
_NEGATED = re.compile(r"\b(?:kein\w*|nicht\w*|nie)\b")
# „sorg mal für ein bisschen Musik in der Küche“, „mach Musik an“ → Lieblingssender
_MUSIC = re.compile(_LEAD + r"(?:spiel|mach|sorg|leg|schalt)\w*\s+(?:(?:mal|bitte|mir|uns|doch|wieder)\s+)*(?:für\s+)?"
                    r"(?:(?:ein\s+bisschen|ein\s+wenig|etwas|ne\s+runde|die)\s+)?(?:musik|mucke)(?P<rest>.*)$")
# „Spiel Weihnachtsmusik“: einzelne Lieder gehen nicht, ein passender Sender schon
_GENRE = re.compile(_LEAD + r"(?:spiel|mach)\w*\s+(?:(?:mal|bitte|mir|uns|doch|etwas|ein\s+bisschen)\s+)*(?P<g>weihnachts|kinder|jazz|rock|pop|schlager|klassik|klassische|country|techno|party|entspannungs|latin|volks|blues|reggae)[\s-]*(?:musik|lieder)(?:\s+an)?(?P<rest>\s+(?:in|im|auf)\s+.+)?$")
_WHICH = re.compile(r"^(?:erika\W+)?(?:welche|was\s+für)\s+(?:radio)?sender\s+(?:kennst|hast|gibt|kannst|kann)\b")
_ARTIST = re.compile(_LEAD + r"spiel\w*\s+(?:(?:mal|bitte|mir|uns|doch)\s+)*(?:was|etwas|musik|lieder|songs?|ein\s+lied|das\s+lied|den\s+song)\s+(?:von|mit)\s+(?!(?:mir|uns|den\s+kindern)\b)\S.*$")
_GENERIC = {"musik", "etwas", "etwas musik", "was", "lied", "ein lied", "das lied", "lieder", "song", "weiter"}
_ROOM = re.compile(r"\s+(?P<room>(?:in|im|auf)\s+(?:der\s+|dem\s+|den\s+)?[\wäöüß][\wäöüß ]*)$")
_PREP = re.compile(r"^(?:in|im|auf)\s+(?:der\s+|dem\s+|den\s+)?")
_TAIL = re.compile(r"(?:\s+(?:an|ein|ab|bitte|mal))+$")
# Kurz und ohne „Radio“ — gilt nur, solange Radio läuft
_BARE_STOP = re.compile(
    _LEAD + r"(?:stopp?|stop|halt|aus|ausmachen|ausschalten|beenden?|schluss|ruhe|sei (?:mal )?still"
    r"|(?:mach|schalt)\w*\s+(?:es\s+|das\s+)?(?:wieder\s+)?aus|hör\w*\s+auf|aufhören)"
    r"(?:\s+(?:bitte|jetzt|damit|mal|wieder))*$")
_NOW = re.compile(r"\b(?:was|welch\w*\s+(?:lied|titel|song)|wer)\b.{0,30}\b(?:läuft|spielt|singt|ist das|kommt)\b")


def _clean(text: str) -> str:
    return " ".join(re.sub(r"[.!?]+$", "", text.strip().lower()).split())


def _enabled() -> bool:
    from app.modules.radio import service
    return service.config().get("enabled", True) is not False


def parse(text: str) -> tuple[str, str, str] | None:
    """→ (aktion, sender, raum) oder None. aktion: play | stop | now"""
    t = _clean(text)
    if _STOP.search(t):
        return "stop", "", ""
    want = _WANT.match(t)
    if want:
        if _NEGATED.search(t):
            return None
        t = "spiel " + want.group("rest")
    if (m := _MUSIC.match(t)) and not _NEGATED.search(t):
        rest = _TAIL.sub("", m.group("rest") or "")
        rm = _ROOM.fullmatch(rest) if rest.strip() else None
        if rm or not rest.strip():
            return "play", "", (rm.group("room").strip() if rm else "")
    m = _PLAY.match(t)
    fav_only = False
    if not m:
        m = _PLAY_FAV.match(t)
        fav_only = True
    if m:
        rest = _TAIL.sub("", " " + m.group("rest")).strip()
        room = ""
        rm = _ROOM.search(" " + rest)
        if rm:
            room = rm.group("room").strip()
            rest = (" " + rest)[: rm.start()].strip()
        rest = _TAIL.sub("", " " + rest).strip()
        if fav_only and not rest:
            return None
        tail = re.search(r"\s+(?:radio|radiosender|sender)$", " " + rest)
        if fav_only and tail:                       # „spiel N-JOY Radio“
            rest, fav_only = (" " + rest)[: tail.start()].strip(), False
            if not rest:
                return None
            rest = "radio " + rest
        if not fav_only and rest and m.groupdict().get("kw") == "radio":
            rest = "radio " + rest          # „Radio Bob“ ist der Sendername
        if fav_only and rest in _GENERIC:
            return None                     # „spiel Musik“ nennt keinen Sender
        return ("play_fav" if fav_only else "play"), rest, room
    if _NOW.search(t) and ("radio" in t or "gerade" in t or "da" in t.split()):
        return "now", "", ""
    return None


def _volume(m: re.Match[str], service) -> str:
    now = service.now_playing()
    if not now.get("active"):
        return "Gerade läuft kein Radio."
    if m["pct"]:
        level = min(100, int(m["pct"])) / 100
    elif now.get("volume") is None:
        return "Die Lautstärke stellst du hier am besten direkt am Display oder am Gerät ein."
    else:
        level = max(0.05, min(1.0, float(now["volume"]) + (0.1 if m["dir"] == "lauter" else -0.1)))
    if not service.set_volume(level):
        return "Die Lautstärke stellst du hier am besten direkt am Display oder am Gerät ein."
    return f"Radio ist jetzt auf {round(level * 100)} Prozent."


_OTHER = re.compile(r"^\W*(?:(?:nein|bitte|mal|mach|spiel|was|ein|einen|den|etwas)\s+)*(?:etwas\s+anderes|was\s+anderes|anderes|andere[nr]?\s+sender|nächste[nr]?\s+sender|nächster|weiter\s*schalten|umschalten)\W*$")


def _handle(ctx: SkillContext):
    from app.modules.radio import service
    if not _enabled():
        return None, None
    if _OTHER.match(_clean(ctx.message)) and (now := service._read_now()):          # „etwas anderes“: der nächste Lieblingssender
        favs = [f for f in service.config().get("favorites") or [] if isinstance(f, dict) and f.get("url")]
        at = next((i for i, f in enumerate(favs) if f.get("name") == now.get("station")), -1)
        if not favs or len(favs) == 1 and at == 0:
            return "Welchen Sender möchtest du? Weitere Lieblingssender sind nicht angelegt.", None
        nxt = favs[(at + 1) % len(favs)]
        ok, err = service.play(nxt, now.get("player"), getattr(ctx, "client_id", None))
        return (f"Ich spiele {nxt['name']}." if ok else err), None
    vol = _VOLUME.search(_clean(ctx.message))
    if vol and (service._read_now() or re.search(r"\bradio\b|\bmusik\b", ctx.message.lower())):
        return _volume(vol, service), None
    if _BARE_STOP.match(_clean(ctx.message)) and service._read_now():
        p: tuple[str, str, str] | None = ("stop", "", "")
    else:
        p = parse(ctx.message)
    if _WHICH.search(_clean(ctx.message)):
        favs = [str(f.get("name")) for f in service.config().get("favorites") or [] if isinstance(f, dict) and f.get("name")]
        known = f"Deine Lieblingssender sind {', '.join(favs[:6])}. " if favs else ""
        return f"{known}Andere suche ich dir auch, sag zum Beispiel: Spiel Radio Bob.", None
    if g := _GENRE.match(_clean(ctx.message)):
        word = {"klassische": "klassik", "weihnachts": "weihnachten", "entspannungs": "relax", "volks": "volksmusik"}.get(g["g"], g["g"])
        place = _PREP.sub("", (g["rest"] or "").strip())
        player = service.find_player(place) if place else None
        if place and not player:
            return f"Einen Lautsprecher „{place.title()}“ kenne ich nicht.", None
        if station := service.find_station(word):
            ok, err = service.play(station, player, getattr(ctx, "client_id", None))
            return (f"Dafür habe ich einen Sender: {station['name']}." if ok else err), None
        return "Dazu finde ich gerade keinen Radiosender.", None
    if not p or p[0] == "play_fav" and _ARTIST.match(_clean(ctx.message)):
        if _ARTIST.match(_clean(ctx.message)):
            return "Einzelne Lieder oder Künstler kann ich nicht abspielen, nur Radiosender. Sag zum Beispiel: Spiel Radio.", None
        return None, None
    action, name, room = p
    if action == "stop":
        if not service._read_now() and "radio" not in ctx.message.lower():
            return ("Gerade läuft bei mir keine Musik.", None) if re.search(r"\bmusik\b", ctx.message.lower()) else (None, None)
        service.stop()
        return "Radio ist aus.", None
    if action == "now":
        now = service.now_playing()
        if not now.get("active"):
            # ohne Radio suchte das Modell im Internet nach Musik-Erkennungs-Apps
            return ("Bei mir läuft gerade kein Radio. Was sonst im Raum spielt, höre ich nicht." if re.search(r"\b(?:lied|titel|song|sender|radio)\b", ctx.message, re.I) else None), None
        if now.get("title"):
            who = f"{now['artist']} mit „{now['title']}“" if now.get("artist") else f"„{now['title']}“"
            return f"Auf {now['station']} läuft gerade {who}.", None
        return f"Gerade läuft {now['station']} — welches Lied, meldet der Sender nicht.", None
    if action == "play_fav" and len(service._norm(name)) < 3:
        return None, None
    # Ohne „Radio“ im Satz nur Lieblingssender oder eindeutiger Sendername
    # („spiel N-JOY“ ja, „spiel was anderes“ nein → dann andere Skills/Sprachmodell)
    station = service.find_station(name, strict=action == "play_fav")
    if not station and action == "play_fav":
        return None, None
    if not station:
        if name:
            return f"Einen Sender „{name}“ habe ich nicht gefunden.", None
        return "Sag mir, welchen Sender ich spielen soll — oder leg im Admin Lieblingssender an.", None
    word = _PREP.sub("", room)
    player = service.find_player(word) if room else None
    if room and not player:
        return f"Einen Lautsprecher „{word.title()}“ kenne ich nicht.", None
    ok, err = service.play(station, player, getattr(ctx, "client_id", None))
    if not ok:
        return err, None
    where = f" {room[: len(room) - len(word)]}{word.title()}" if room else ""
    said = f"Ich spiele {station['name']}{where}"
    return said + ("" if said[-1] in ".!?" else "."), None


SKILL = Skill(name="radio", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
