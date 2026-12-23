"""„Wer ist Christin?“, „Was mag Nela?“ — Leute aus dem Haus, ohne Internet und ohne Sprachmodell."""
from __future__ import annotations

import random
import re

from app.skills.base import Skill, SkillContext

_WHO = re.compile(r"^\W*(?:erika\W+)?(?:und\s+)?(?:wer\s+ist\s+(?:denn\s+|eigentlich\s+)*|kennst\s+du\s+(?:auch\s+|eigentlich\s+)*)(?P<n>[\wäöüß-]+)\W*$", re.I)
_LIKES = re.compile(r"^\W*(?:erika\W+)?(?:und\s+)?(?:weißt\s+du\W+)?was\s+(?:(?:mag|isst|trinkt|hat)\s+(?P<n>[\wäöüß-]+)(?:\s+(?:denn|eigentlich|so|besonders|am\s+liebsten|gerne?|alles))*"
                    r"|(?P<n2>[\wäöüß-]+)\s+(?:so\s+|gerne?\s+)*mag)\W*$", re.I)


def answer(text: str, names: list[str], speaker: str | None, likes) -> str | None:
    who, what = _WHO.match(text), _LIKES.match(text)
    said = (who or what) and next(g for g in (who or what).groups() if g)
    name = next((n for n in names if said and n.lower() == said.lower()), None)
    if not name:
        return None
    if who:
        others = [n for n in names if n not in (name, speaker)]
        rest = f" Genau wie {' und '.join([', '.join(others[:-1]), others[-1]] if len(others) > 1 else others)}." if others else ""
        if name == speaker:
            return f"Na, das bist doch du, {name}."
        return random.choice((f"{name} gehört zu eurer Familie und wohnt hier mit im Haus.{rest}", f"{name} wohnt hier bei euch.{rest}"))
    if re.search(r"\bhat\b", text, re.I) and not re.search(r"\bgerne?\b|liebsten", text, re.I):
        return None                                     # „Was hat Christin heute vor?“ fragt nach etwas anderem
    found = likes(name)
    if found:
        return f"{name} mag {', '.join(found[:-1]) + ' und ' + found[-1] if len(found) > 1 else found[0]}."
    return f"Was {name} mag, weiß ich noch nicht. Erzählst du es mir?"


def _handle(ctx: SkillContext):
    if not (_WHO.match(ctx.message) or _LIKES.match(ctx.message)):
        return None, None
    from app.services import household_people
    return answer(ctx.message, ctx.core._person_names(), ctx.person_name, household_people.likes), None


SKILL = Skill(name="household_person", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
