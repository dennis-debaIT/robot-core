"""„Was hast du gesagt?“, „Sag das nochmal“ → Erikas letzter Satz, wörtlich und ohne Sprachmodell.

„Was war deine letzte Antwort?“ ging in die Websuche und lieferte eine Netflix-Serie."""
from __future__ import annotations

import re
from importlib import import_module

from app.skills.base import Skill, SkillContext

_ASK = re.compile(r"^\W*(?:erika\W+)?(?:(?:entschuldig\w*|sorry|moment|nochmal|bitte)\W+)*(?:"
                  r"was\s+(?:hast|hattest)\s+du\s+(?:(?:da|gerade|eben|denn|noch\s?mal)\s+)*gesagt"
                  r"|was\s+war\s+(?:noch\s?mal\s+)?deine\s+letzte\s+antwort"
                  r"|(?:kannst\s+du\s+)?(?:das|es)?\s*(?:bitte\s+)?(?:noch\s?mal\s+)?wiederhol\w*(?:\s+(?:das|es|bitte|noch\s?mal))*"
                  r"|(?:kannst\s+du\s+(?:das|es)\s+(?:bitte\s+)?noch\s?mal\s+sagen)"
                  r"|sag\w*\s+(?:das|es)?\s*(?:bitte\s+)?noch\s?(?:mal|einmal)(?:\s+bitte)?"
                  r"|wie\s+bitte)\W*$", re.IGNORECASE)


def _handle(ctx: SkillContext):
    if not _ASK.match(ctx.message or ""):
        return None, None
    said = import_module("app.skills.004_never_mind").last_reply(ctx.person_name)
    return said or "Ich habe gerade noch nichts gesagt.", None


SKILL = Skill(name="repeat", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
