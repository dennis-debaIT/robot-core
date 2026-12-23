"""„Was gibt es Neues?“, „Was sind die Nachrichten?“ — die neuesten Schlagzeilen der eingestellten Quellen."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_ASK = re.compile(r"\bwas\s+gibt(?:\s+es|'?s)\s+(?:denn\s+|heute\s+|so\s+)*neues(?:\s+(?:in\s+der\s+welt|heute|in\s+den\s+nachrichten|auf\s+der\s+welt))*\W*$"
                  r"|\b(?:nachrichten|schlagzeilen)\b(?!\s+(?:von(?!\s+heute)|an|für|über|zu|aus)\b)(?:\s+(?:von\s+heute|heute|vor|bitte|an))*\W*$"
                  r"|\bwas\s+(?:ist|passiert)\s+(?:heute\s+|gerade\s+|so\s+)*(?:in\s+der\s+welt|auf\s+der\s+welt)(?:\s+(?:los|passiert))?\W*$", re.I)
_NOT = re.compile(r"\b(?:schick|schreib|send|lösch|ungelesen|habe\s+ich|neue\s+nachrichten|meine)\w*\b", re.I)


def headlines(items: list[dict], n: int = 3) -> list[str]:
    """Je Quelle abwechselnd, damit nicht drei Meldungen derselben Seite kommen."""
    out, seen, rest = [], set(), []
    for i in items:
        title = " ".join(str(i.get("title") or "").split()).strip(" .")
        if not title:
            continue
        (rest if i.get("source") in seen else out).append(title)
        seen.add(i.get("source"))
    return (out + rest)[:n]


def _handle(ctx: SkillContext):
    if not _ASK.search(ctx.message) or _NOT.search(ctx.message):
        return None, None
    from app.services.integration_config_service import IntegrationConfigService
    if ((IntegrationConfigService().get_config() or {}).get("news") or {}).get("enabled") is False:
        return None, None
    try:
        from app.modules.news.router import get_news
        titles = headlines((get_news() or {}).get("items") or [])
    except Exception:  # noqa: BLE001 — Quellen nicht erreichbar
        titles = []
    if not titles:
        return "An die Nachrichten komme ich gerade nicht heran.", None
    return "Das Neueste: " + " ".join(t if t[-1] in "?!" else t + "." for t in titles), None


SKILL = Skill(name="news", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
