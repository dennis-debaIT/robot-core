"""„Der Mäher macht Winterschlaf“, „Weck den Mäher auf“, „Ist Willi noch im Winterschlaf?“"""
from __future__ import annotations

import re
from importlib import import_module

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_NAP = re.compile(r"\bwinter(?:schlaf|pause|ruhe)\b|\b(?:ein)?gewinter[nt]\w*\b|\beinwintern\b|\büberwinter\w*\b", _I)
_MOWER = re.compile(r"\b\w*mäh(?:er|robot)\w*\b", _I)
_END = re.compile(r"\b(?:aus|raus)\s+(?:dem|seinem|der|seiner)\s+winter|\bwinter\w+\W+(?:\w+\W+){0,3}?(?:beende\w*|aus|ausschalten|abschalten|vorbei|zu\s+ende|aufheben|abbrechen|fertig)\b"
                  r"|\bbeende\w*\b|\b(?:nicht|kein\w*)\b.*\bwinter|\b(?:auf)?ge?weckt?\b|\bweck\w*\b|\baufwach\w*\b|\baufgewacht\b|\bwach\b", _I)
_ASK = re.compile(r"^\W*(?:(?:erika|und|sag\s+mal|weißt\s+du|ob)\W+)*(?:ist|macht|hält|schläft|sind|hat|wie|wann|warum|wieso|seit|was|wer|welche\w*|bis)\b", _I)
_WAKE = re.compile(r"^\W*(?:(?:erika|bitte|dann|jetzt)\W+)*(?:weck\w*|wach)\b|\b(?:wieder\s+)?(?:wach|aufgewacht)\W*$|\baufwecken\W*$", _I)
_PRONOUN = re.compile(r"^\W*(?:(?:erika|ja|ach|also|nein|und)\W+)*(?:der|er)\s+(?:\w+\s+){0,4}winter(?:schlaf|pause|ruhe)\W*$", _I)


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    nap_word, wake_word = _NAP.search(text), _WAKE.search(text)
    if not (nap_word or wake_word) or len(text.split()) > 14:
        return None, None
    from app.modules.robots import winter
    from app.services import equipment
    try:
        mowers = equipment.robots(equipment.config(), "lawn_mower")
    except Exception:  # noqa: BLE001 — ohne Home Assistant antwortet der normale Weg
        return None, None
    people = {n.lower() for n in ctx.core._person_names()}
    picked = [r for r in ctx.core._robots_named(text, mowers) if nap_word or r["name"].lower() not in people]      # „Weck Willi“ kann ein Mensch sein
    if not picked and _MOWER.search(text):
        if not mowers:
            return "Ein Mähroboter ist bei mir nicht eingerichtet.", None
        picked = mowers
    if not picked and len(mowers) == 1 and _PRONOUN.match(text):
        said = import_module("app.skills.004_never_mind").last_reply(ctx.person_name).lower()
        picked = mowers if mowers[0]["name"].lower() in said else []         # der Igel macht auch Winterschlaf
    if not picked:
        return None, None
    names = " und ".join(r["name"] for r in picked)
    many, naps = len(picked) > 1, [r for r in picked if r.get("winter")]
    if _ASK.match(text) or text.endswith("?") and not re.match(r"^\W*(?:erika\W+)?(?:kannst|könntest|würdest)\b", text, _I):
        if not naps:
            return f"Nein, {names} {'machen' if many else 'macht'} gerade keinen Winterschlaf.", None
        awake = [r["name"] for r in picked if not r.get("winter")]
        return ". ".join(winter.line(r).rstrip(".") for r in naps) + (f". {' und '.join(awake)} nicht" if awake else "") + ". Er wacht auf, sobald er wieder mäht oder du ihn weckst.", None
    if wake_word or _END.search(text):
        for r in naps:
            winter.put(r, False)
        if not naps:
            return f"{names} {'machen' if many else 'macht'} gar keinen Winterschlaf.", None
        gone = [r["name"] for r in naps if str(r.get("base_state") or "").lower() == "unavailable"]
        return f"Der Winterschlaf von {' und '.join(r['name'] for r in naps)} ist beendet." + (f" Erreichbar ist {gone[0]} aber noch nicht, schalte ihn bitte ein." if len(gone) == 1 else ""), None
    if len(naps) == len(picked):
        return f"{names} {'schlafen' if many else 'schläft'} schon.", None
    for r in picked:
        winter.put(r, True)
    return f"Alles klar, {names} {'machen' if many else 'macht'} jetzt Winterschlaf. Ich melde solange keinen Ausfall, und im Frühling {'wachen sie' if many else 'wacht er'} von selbst auf, sobald {'sie' if many else 'er'} wieder {'mähen' if many else 'mäht'}.", None


SKILL = Skill(name="winter_sleep", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
