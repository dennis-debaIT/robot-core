"""„Was hast du dir über mich gemerkt?“, „Was ist mein Lieblingsessen?“, „Vergiss alles über mich“: aus dem Profil, ohne Internet."""
import re

from app.memory import told
from app.skills.base import Skill, SkillContext

_ALL = re.compile(r"\b(?:was|wie\s+viel)\b.*\bweißt\s+du\b.*\b(?:über|von)\s+mi(?:ch|r)\b|\bwas\s+(?:hast\s+du|weißt\s+du)\b.*\b(?:über|von)\s+mi(?:ch|r)\b.*\b(?:gemerkt|gespeichert|gelernt)\b"
                  r"|\bwas\s+hast\s+du\s+(?:dir\s+)?(?:alles\s+)?(?:über|von)\s+mi(?:ch|r)\b|^\W*(?:erika\W+)?(?:wie\s+gut\s+)?kennst\s+du\s+mich(?:\s+(?:eigentlich|gut|schon|überhaupt))*\W*$", re.I)
_WIPE = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:vergiss|lösch\w*)\s+(?:bitte\s+)?alles\b.*\b(?:mich|mir)\b", re.I)


_FRIEND = re.compile(r"^\W*(?i:(?:erika\W+)?(?:und\s+)?was\s+(?:mag|liebt|isst|trinkt))\s+(?P<n>[A-ZÄÖÜ][\wäöüß-]+)(?:\s+(?:gern\w*|denn|eigentlich|am\s+liebsten))*\W*$")


def _friend(ctx: SkillContext) -> str | None:
    """„Was mag Lena?“ über jemanden, der nicht im Haus wohnt: aus den Notizen."""
    m = _FRIEND.match(ctx.message or "")
    if not m or m["n"].lower() in {n.lower() for n in ctx.core._person_names()}:
        return None
    from app.services.note_service import NoteService
    person = ctx.core.profile.get_person(ctx.person_name) or {}
    about = [str(n["content"]).strip(" .") for n in NoteService().list_notes(person_id=person.get("id")) or []
             if re.search(rf"\b{re.escape(m['n'])}\b.*\b(?:mag|liebt|isst|trinkt|mögen)\b", str(n.get("content")), re.I)]
    return f"Du hast mir gesagt: {'. '.join(about[:3])}." if about else None


def _handle(ctx: SkillContext):
    text = ctx.message or ""
    if _WIPE.search(text):
        return ("Einzelnes lösche ich sofort, sag zum Beispiel: Vergiss, dass ich Lasagne mag. Alles auf einmal geht nur im Admin unter Personen, "
                "damit es niemand aus Versehen auslöst."), None
    if not ctx.person_name:
        return None, None
    if _ALL.search(text):
        said = ctx.core._try_answer_person_knowledge_question("Was weißt du über mich?", ctx.person_name)
        return (said if said and "kein bestätigtes" not in said else f"Bisher nur, dass du {ctx.person_name} bist. Sag zum Beispiel: Merk dir, dass ich gern Tee trinke."), None
    if said := _friend(ctx):
        return said, None
    text = told.follow_up(text, ctx.core._get_last_user_message(ctx.person_name))
    return told.recall(text, (ctx.core.profile.get_person(ctx.person_name) or {}).get("facts") or []), None


SKILL = Skill(name="about_me", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
