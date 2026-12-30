"""Notizen speichern/suchen/löschen/auflisten."""
import re

from app.skills.base import Skill, SkillContext


# „Mach eine Notiz: Reifen wechseln“ → „Notiere Reifen wechseln“
_MAKE = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest)\s+du\s+)?(?:mach|erstell|schreib|leg)\w*\s+(?:(?:mir|bitte|mal)\s+)*(?:eine\s+)?(?:neue\s+)?notiz(?:\s+an)?\s*[:,–-]\s*(?P<x>\S.*)$", re.I)


_FORGET = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?vergiss(?:\s+bitte)?\s*(?:das\s+(?:mit|über|von)\s+(?:dem\s+|der\s+|den\s+|die\s+)?|,?\s*dass\s+|die\s+notiz\s+(?:zu|über|mit)?\s*(?:dem\s+|der\s+|den\s+)?)(?P<x>\S.{2,80}?)(?:\s+(?:bitte|wieder))?\W*$", re.I)


# „Lösche die Notiz über den Monteur“, „… zum Monteur“: gesucht wurde wörtlich nach „den Monteur“
_DELETE = re.compile(r"^\W*(?:erika\W+)?(?:(?:bitte|kannst\s+du|könntest\s+du)\s+)*(?:(?:lösch|entfern|streich)\w*\s+(?:bitte\s+)?)?(?:die|meine)\s+notiz\s+(?:(?:zu|zum|zur|über|von|vom|mit|wegen)\s+)?(?:(?:dem|der|den|die|das|meine\w?)\s+)?(?P<x>\S.{2,80}?)(?P<v>\s+(?:löschen|entfernen|weg))?\W*$", re.I)


def _facts(ctx: SkillContext, about: str) -> str | None:
    """„Vergiss, dass ich Lasagne mag“: Vorlieben stehen im Profil, nicht in den Notizen. Nur die eigenen."""
    if not ctx.person_name or not re.match(r"^(?:ich|mein\w*|mir)\b", about, re.I):
        return None
    me = ctx.core.profile.get_person(ctx.person_name) or {}
    low = about.lower()
    hits = [f for f in me.get("facts") or [] if f.get("trait_type") in ("preference", "dislike", "interest") and len(v := str(f.get("value") or "").lower().strip()) >= 3
            and re.search(rf"\b{re.escape(v)}\b", low)]
    if len(hits) != 1:
        from app.memory import told
        hits = [f] if (f := told.forget(me.get("facts") or [], about)) else []
    if not hits or not hits[0].get("id"):
        return None
    ctx.core.profile.delete_fact(me["id"], hits[0]["id"])
    return f"Okay, das mit „{hits[0]['value']}“ habe ich vergessen."


def forget(ctx: SkillContext, about: str) -> str | None:
    """„Vergiss das mit den Erdnüssen“ — genau eine passende Notiz wird gelöscht, bei mehreren fragt Erika nach."""
    from app.services.note_service import NoteService
    p = ctx.core.profile.get_person(ctx.person_name) if ctx.person_name else None
    svc = NoteService()
    words = [w.lower() for w in re.findall(r"[\wäöüß]{4,}", about) if w.lower() not in ("dass", "nicht", "eine", "einen", "keine")]
    stem = lambda w: w[:max(4, len(w) - 2)]  # noqa: E731
    if re.match(r"^(?:den|die|das)?\s*(?:du|ich|wir)\b.*\b(?:gerade|eben|vorhin|zuletzt)\b.*\b(?:erstellt|gemacht|notiert|angelegt|gespeichert|aufgeschrieben)\b", about, re.I):
        from datetime import datetime, timedelta, timezone
        since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        fresh = sorted((n for n in svc.list_notes(person_id=p["id"] if p else None) or [] if str(n.get("created_at") or "") >= since), key=lambda n: str(n["created_at"]))
        if not fresh:
            return "In der letzten Stunde habe ich nichts notiert. Welche Notiz meinst du?"
        svc.delete(fresh[-1]["id"])
        return f"Okay, vergessen: {fresh[-1]['content'] or fresh[-1]['title']}"
    hits = [n for n in svc.list_notes(person_id=p["id"] if p else None) or [] if words and all(stem(w) in f"{n.get('title')} {n.get('content')}".lower() for w in words)]
    if not hits:
        return f"Dazu habe ich keine Notiz: {about}."
    if len(hits) > 1:
        return f"Welche Notiz meinst du: {', '.join(str(n['title']) for n in hits[:4])}? Sag zum Beispiel: Lösche die Notiz {hits[0]['title']}."
    svc.delete(hits[0]["id"])
    return f"Okay, vergessen: {hits[0]['content'] or hits[0]['title']}"


# „Was habe ich über den Klempner notiert?“, „Welche Notizen habe ich zum Garten?“ (las alle vor)
_ABOUT = re.compile(r"^\W*(?:erika\W+)?was\s+(?:hab\w*|haben)\s+(?:ich|wir)\s+(?:mir\s+|uns\s+)?(?:über|zu|zum|zur|wegen|von|vom)\s+(?P<x>.+?)\s+(?:notiert|aufgeschrieben|gemerkt)\W*$"
                    r"|\bnotiz(?:en)?\b.*?\b(?:über|zum|zur|zu|wegen)\s+(?P<y>[^?.!]{3,50})\W*$", re.I)


def about(ctx: SkillContext) -> str | None:
    text = " ".join((ctx.message or "").split())
    m = _ABOUT.search(text)
    if not m or not re.match(r"^\W*(?:erika\W+)?(?:was|welche|hab\w*|gibt|zeig|lies|sag)\b", text, re.I):
        return None
    from app.services.note_service import NoteService
    term = re.sub(r"^(?:den|die|das|dem|der|meine\w*|unsere\w*)\s+|\s+(?:notiert|aufgeschrieben|gemerkt|habe\s+ich|hab\s+ich|vor|an)$", "", (m["x"] or m["y"]).strip(), flags=re.I)
    words = [w.lower() for w in re.findall(r"[\wäöüß]{3,}", term)]
    if not words:
        return None
    p = ctx.core.profile.get_person(ctx.person_name) if ctx.person_name else None
    stem = lambda w: w[:max(4, len(w) - 2)]  # noqa: E731
    hits = [n for n in NoteService().list_notes(person_id=p["id"] if p else None) or [] if all(stem(w) in f"{n.get('title')} {n.get('content')}".lower() for w in words)]
    if not hits:
        return f"Zu „{term}“ habe ich keine Notiz."
    ctx.core._set_notes_display_intent()
    return " ".join((str(n["content"]) if str(n["content"]).startswith(str(n["title"])) else f"{n['title']}: {n['content']}").rstrip(" .") + "." for n in hits[:4])


# „Welche Schuhgröße hat Jonas?“, wenn genau das notiert ist
_WHICH = re.compile(r"^\W*(?:erika\W+)?welche[nrs]?\s+(?P<x>[\wäöüß-]{4,})\s+(?:hat|haben|trägt|braucht)\s+(?P<y>[\wäöüß-]{3,})\W*$", re.I)


def which(ctx: SkillContext) -> str | None:
    m = _WHICH.match(" ".join((ctx.message or "").split()))
    if not m or m["y"].lower() in ("ich", "wir", "du", "der", "die", "das"):
        return None
    from app.services.note_service import NoteService
    p = ctx.core.profile.get_person(ctx.person_name) if ctx.person_name else None
    hits = [n for n in NoteService().list_notes(person_id=p["id"] if p else None) or [] if all(w.lower() in f"{n.get('title')} {n.get('content')}".lower() for w in (m["x"], m["y"]))]
    return f"Notiert ist: {hits[0]['title']}: {hits[0]['content']}." if len(hits) == 1 and hits[0]["title"] != hits[0]["content"] else f"Notiert ist: {hits[0]['content']}." if len(hits) == 1 else None


_WHEN = re.compile(r"^\W*(?:[Ee]rika\W+)?[Ww]ann\s+(?:kommt|kommen|ist|war|sind|muss)\s+(?:(?:der|die|das|denn|noch\s+mal|nochmal)\s+)*(?P<x>[A-ZÄÖÜ][\wäöüß-]{3,})\W*$")


def when(ctx: SkillContext) -> str | None:
    """„Wann kommt der Klempner?“ stand in einer Notiz. Nur, wenn genau eine passt und eine Zeit nennt."""
    m = _WHEN.match(" ".join((ctx.message or "").split()))
    if not m:
        return None
    from app.services.note_service import NoteService
    p = ctx.core.profile.get_person(ctx.person_name) if ctx.person_name else None
    hits = [n for n in NoteService().list_notes(person_id=p["id"] if p else None) or [] if m["x"].lower() in str(n.get("content")).lower() and re.search(r"\d|\b\w+tag\b|\bmittwoch\b", str(n.get("content")), re.I)]
    return f"Notiert ist: {hits[0]['content']}." if len(hits) == 1 else None


def _handle(ctx: SkillContext):
    if said := about(ctx) or which(ctx) or when(ctx):
        return said, None
    if (m := _DELETE.match(ctx.message or "")) and (m["v"] or re.search(r"\b(?:lösch|entfern|streich)", ctx.message, re.I)):
        return forget(ctx, m["x"].strip()), None
    if m := _FORGET.match(ctx.message or ""):
        if said := _facts(ctx, m["x"].strip()):
            return said, None
        return forget(ctx, m["x"].strip()), None
    from app.memory import told
    if said := told.remember(ctx.message or "", ctx.person_name, ctx.core):
        return said, None
    if (note := told.as_note(ctx.message or "")) and not re.match(r"^\W*(?:erika\W+)?(?:bitte\s+)?merk\w*\s+(?:dir\b\s*)?(?:bitte\b\s*)?,?\s*(?:der|die|das)\b", ctx.message or "", re.I):
        return ctx.core._try_note_command(f"Notiere: {note}", ctx.person_name), None
    if m := _MAKE.match(ctx.captured or ""):
        return ctx.core._try_note_command(f"Notiere: {m['x']}", ctx.person_name), None
    return ctx.core._try_note_command(ctx.captured, ctx.person_name), None


SKILL = Skill(name="note", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
