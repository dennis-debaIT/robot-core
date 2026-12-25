"""Notizen speichern/suchen/löschen/auflisten."""
import re

from app.skills.base import Skill, SkillContext


# „Mach eine Notiz: Reifen wechseln“ → „Notiere Reifen wechseln“
_MAKE = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest)\s+du\s+)?(?:mach|erstell|schreib|leg)\w*\s+(?:(?:mir|bitte|mal)\s+)*(?:eine\s+)?(?:neue\s+)?notiz(?:\s+an)?\s*[:,–-]\s*(?P<x>\S.*)$", re.I)


_FORGET = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?vergiss\s+(?:bitte\s+)?(?:das\s+(?:mit|über|von)\s+(?:dem\s+|der\s+|den\s+|die\s+)?|,?\s*dass\s+|die\s+notiz\s+(?:zu|über|mit)?\s*(?:dem\s+|der\s+|den\s+)?)(?P<x>\S.{2,80}?)(?:\s+(?:bitte|wieder))?\W*$", re.I)


def forget(ctx: SkillContext, about: str) -> str | None:
    """„Vergiss das mit den Erdnüssen“ — genau eine passende Notiz wird gelöscht, bei mehreren fragt Erika nach."""
    from app.services.note_service import NoteService
    p = ctx.core.profile.get_person(ctx.person_name) if ctx.person_name else None
    svc = NoteService()
    words = [w.lower() for w in re.findall(r"[\wäöüß]{4,}", about) if w.lower() not in ("dass", "nicht", "eine", "einen", "keine")]
    stem = lambda w: w[:max(4, len(w) - 2)]  # noqa: E731
    hits = [n for n in svc.list_notes(person_id=p["id"] if p else None) or [] if words and all(stem(w) in f"{n.get('title')} {n.get('content')}".lower() for w in words)]
    if not hits:
        return f"Dazu habe ich keine Notiz: {about}."
    if len(hits) > 1:
        return f"Welche Notiz meinst du: {', '.join(str(n['title']) for n in hits[:4])}? Sag zum Beispiel: Lösche die Notiz {hits[0]['title']}."
    svc.delete(hits[0]["id"])
    return f"Okay, vergessen: {hits[0]['content'] or hits[0]['title']}"


def _handle(ctx: SkillContext):
    if m := _FORGET.match(ctx.message or ""):
        return forget(ctx, m["x"].strip()), None
    if m := _MAKE.match(ctx.captured or ""):
        return ctx.core._try_note_command(f"Notiere: {m['x']}", ctx.person_name), None
    return ctx.core._try_note_command(ctx.captured, ctx.person_name), None


SKILL = Skill(name="note", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
