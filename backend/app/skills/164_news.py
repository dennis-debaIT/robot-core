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


_MORE = re.compile(r"^\W*(?:(?:und|ok|okay|ja|bitte)\W+)*(?:erzähl\w*|sag\w*|lies|gib|was\s+steht|was\s+ist|worum\s+geht\s+es)\b.*\b(?:mehr|dazu|darüber|davon|(?P<n>erste[nrms]?|zweite[nrms]?|dritte[nrms]?|letzte[nrms]?)(?:\s+(?:meldung|nachricht|schlagzeile))?)\W*$|^\W*mehr\s+(?:dazu|davon|darüber)\W*$|^\W*(?:und\s+)?(?:zu[rm]\s+|die\s+)(?P<n2>erste[nrms]?|zweite[nrms]?|dritte[nrms]?|letzte[nrms]?)(?:\s+(?:meldung|nachricht|schlagzeile))?\W*$", re.I)


def more(ctx: SkillContext) -> str | None:
    """„Erzähl mir mehr dazu“ nach den Schlagzeilen: der Vorspann der Quelle. Das Modell dachte sich den Inhalt aus."""
    from datetime import datetime, timedelta, timezone
    from app.database.db import get_connection
    m = _MORE.match(" ".join((ctx.message or "").split())) or re.match(r"^\W*(?:(?:und|ok|okay|ja|bitte)\W+)*(?:(?:das|die|zum|zur)\s+)(?P<n>erste[nrms]?|zweite[nrms]?|dritte[nrms]?|letzte[nrms]?)(?P<n2>)(?:\s+(?:meldung|nachricht|bitte|mal|noch|genauer|ausführlicher|mehr|näher))*\W*$", " ".join((ctx.message or "").split()), re.I)
    if not m:
        return None
    since = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    with get_connection() as conn:
        rows = conn.execute("SELECT message FROM conversation_messages WHERE role='assistant' AND lower(coalesce(person_name,''))=lower(?) AND created_at>=? ORDER BY id DESC LIMIT 3", (ctx.person_name or "", since)).fetchall()
    said = next((str(r["message"]) for r in rows if str(r["message"]).startswith("Das Neueste: ")), "")
    if not said or str(rows[0]["message"]) != said and not (m["n"] or m["n2"]):
        return None
    from app.modules.news.router import get_news
    told = [i for i in (get_news() or {}).get("items") or [] if (t := " ".join(str(i.get("title") or "").split()).strip(" .")) and t in said]
    told.sort(key=lambda i: said.find(" ".join(str(i["title"]).split()).strip(" .")))
    word = (m["n"] or m["n2"] or "").lower()
    pick = told[1:2] if word.startswith("zweit") else told[2:3] if word.startswith("dritt") else told[-1:] if word.startswith("letzt") else told[:1]
    if not pick:
        return "Mehr als die Schlagzeilen habe ich dazu nicht."
    text = " ".join(str(pick[0].get("description") or "").split())
    if len(text) < 30:
        return f"Zu „{pick[0]['title']}“ liefert die Quelle nur die Schlagzeile."
    if len(text) > 420:
        text = text[:420].rsplit(". ", 1)[0].rstrip(". ") + "."
    others = "" if word or len(told) < 2 else " Sag „zur zweiten“, wenn du die nächste Meldung meinst."
    return f"{' '.join(str(pick[0]['title']).split())}: {text}{others}"


_NEXT = re.compile(r"^\W*(?:und\s+)?(?:was\s+(?:gibt\s+es\s+)?noch|was\s+gibt\s+es\s+sonst(?:\s+noch)?|sonst\s+noch\s+(?:was|etwas)|noch\s+(?:mehr|was|etwas)|weitere(?:\s+(?:nachrichten|meldungen))?|weiter)\W*$", re.I)


def further(ctx: SkillContext) -> str | None:
    """„und was noch?“ → die nächsten Schlagzeilen, die noch nicht dran waren"""
    from datetime import datetime, timedelta, timezone
    from app.database.db import get_connection
    if not _NEXT.match(" ".join((ctx.message or "").split())):
        return None
    since = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    with get_connection() as conn:
        rows = [str(r["message"]) for r in conn.execute("SELECT message FROM conversation_messages WHERE role='assistant' AND lower(coalesce(person_name,''))=lower(?) AND created_at>=? ORDER BY id DESC LIMIT 4", (ctx.person_name or "", since))]
    if not any(r.startswith(("Das Neueste: ", "Außerdem: ")) for r in rows[:2]):
        return None
    from app.modules.news.router import get_news
    told = " ".join(rows)
    left = [i for i in (get_news() or {}).get("items") or [] if (t := " ".join(str(i.get("title") or "").split()).strip(" .")) and t not in told]
    titles = headlines(left)
    return "Außerdem: " + " ".join(t if t[-1] in "?!" else t + "." for t in titles) if titles else "Mehr Meldungen habe ich gerade nicht."


def _handle(ctx: SkillContext):
    try:
        if said := further(ctx):
            return said, None
        if said := more(ctx):
            return said, None
    except Exception:  # noqa: BLE001
        pass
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
