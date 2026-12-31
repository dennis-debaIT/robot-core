"""TÜV, Inspektion, Reifen, Kilometer und „Wem gehört der Golf?“ (Erika Plus, modules/vehicles/carfile.py).

Steht vor den übrigen Autofragen: Ein altes Auto hat keinen Akku, sonst käme auf „Wie voll ist der Golf?“ der Stand vom anderen."""
from __future__ import annotations

import re
from typing import Any

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_KIND = {"tuv": r"\btüv\w*\b|\bt[üu]v\b|\bhauptuntersuchung\b|\bplakette\b", "service": r"\binspektion\w*\b|\b(?:auto|wagen)service\b|\bölwechsel\b",
         "tyres": r"\b(?:winter|sommer|ganzjahres|allwetter)(?:reifen|räder\w*)\b|\breifen\b", "insurance": r"\bauto-?versicherung\b|\bkfz-?versicherung\b"}
_FACT = {"vin": r"\bfin\b|\bfahrgestell\w*|\bfahrzeug-?ident\w*", "first_reg": r"\berstzulassung\w*|\b(?:erst)?zugelassen\b", "built": r"\bbaujahr\w*|\bgebaut\b",
         "age": r"\bwie\s+alt\b", "model": r"\bmodell\b|\bmarke\b|\bhersteller\b"}
_CAR = r"\b(?:auto|wagen|fahrzeug|pkw)s?\b"
_ART = r"(?:der|die|das|den|dem|vom|beim|im|zum|am|mit|mein\w*|unser\w*|dein\w*|euer\w*|sein\w*|ihr\w*)"
_OTHER = re.compile(r"\b(?:termin\w*|kalender|trag\w*|notier\w*|fahrrad|heizung\w*|therme|anhänger|roller|motorrad|saug\w*|roboter\w*|mäher\w*|preis\w*|kostet|kosten|teuer|kauf\w*|bestell\w*|einkauf\w*)\b", _I)
_REMIND = re.compile(r"\berinner\w*|\bsag\s+(?:mir|uns)\s+bescheid\b", _I)
_ASKS = re.compile(r"\?\s*$|^\W*(?:erika\W+)?(?:und\s+)?(?:wann|wie|was|wo|wem|wer|welche\w*|ist|sind|hat|haben|muss|müssen|läuft|brauch\w*|kennst|weißt|zeig\w*|sag\w*)\b", _I)
_DONE = re.compile(r"\b(?:erledigt|gemacht|bestanden|durch|geschafft|fertig|neu(?:en|e)?|gewechselt)\b", _I)
_ON = re.compile(r"\b(?:drauf|montiert|aufgezogen|gewechselt|dran|umgesteckt)\b", _I)
_NOT = re.compile(r"\b(?:nicht|noch\s+keine?n?|nein)\b", _I)
_SHOULD = re.compile(r"\b(?:brauch\w*|muss|müssen|soll\w*|möchte\w*|will|wollen|werde\w*|morgen|nächste\w*|wenn|sobald)\b", _I)
_LATER = re.compile(r"\bspäter\b", _I)
_KM = re.compile(r"(?<![\d.,])(\d{1,3}(?:\.\d{3})+|\d{3,7})\s*(tausend\s*)?(?:km|kilometer)\b", _I)
_KM_SAID = re.compile(r"\b(?:hat|steht|stehen|sind|kilometerstand|tacho|gelaufen|runter|drauf)\b", _I)
_KM_NOT = re.compile(r"\b(?:gefahren|noch|reichweite|weit|entfernt|bis|fahren|tank\w*|akku\w*|alle|in)\b", _I)
_KM_ASK = re.compile(r"\bkilometerstand\b|\btacho\w*\b|\b(?:wie\s*viele?)\s+(?:kilometer|km)\b.*\b(?:hat|drauf|runter|gelaufen)\b", _I)
_LIVE = re.compile(r"\b(?:akku\w*|voll|leer|tank\w*|reichweite|ladestand|lädt|geladen|wo|unterwegs|zu\s*hause|daheim|abgeschlossen|verriegelt|offen|verbrauch\w*|kilometer)\b", _I)
_NEXT = re.compile(r"\bwas\b.*\b(?:steht|fällig|anstehen\w*|erledigen|machen)\b.*|\bakte\b", _I)


def _month(text: str) -> str | None:
    from app.modules.vehicles import carfile as C
    names = "|".join(C.MONTHS)
    if m := re.search(rf"\b({names}|maerz|jänner)\s+(20\d\d)\b", text, _I):
        name = {"maerz": "märz", "jänner": "januar"}.get(m[1].lower(), m[1].lower())
        return f"{m[2]}-{[x.lower() for x in C.MONTHS].index(name) + 1:02d}"
    if m := re.search(r"(?<![\d.])(0?[1-9]|1[0-2])\s*[./]\s*(20\d\d)\b", text):
        return f"{m[2]}-{int(m[1]):02d}"
    return None


def _called(label: str, text: str) -> bool:
    """„Golf“ allein kann der Sport sein, „der Golf“ und „Kombi: …“ meinen das Auto."""
    words = [label, *(w for w in label.split() if len(w) > 2 and not re.fullmatch(r"(?i)auto|wagen|mein\w*|unser\w*|alte\w*|neue\w*|von|der|die|das", w))]
    return any(re.search(rf"\b{_ART}\s+(?:alte[nr]?\s+|neue[nr]?\s+)?{re.escape(w)}s?\b|^\W*(?:erika\W+)?{re.escape(w)}\b", text, _I) for w in words)


def _grammar(text: str, labels: list[str]) -> str:
    from app.services import equipment
    for label in labels:
        e = re.escape(label)
        if re.match(r"(?i)auto\b", label):
            text = re.sub(rf"\bDer (?={e}\b)", "Das ", re.sub(rf"\bden (?={e}\b)", "das ", text))
        elif re.match(r"(?:mein|unser)\b", label, _I) or re.match(r"\w+s\s+\w", label):        # „Papas Golf“
            text = re.sub(rf"\b[Dd](?:er|en) (?={e}\b)", "", re.sub(rf"\bbeim (?={e}\b)", "bei ", re.sub(rf"\bvom (?={e}\b)", "von ", text)))
    return equipment.car_grammar(text, labels)


def answer(text: str, person: str | None) -> str | None:
    from app.modules.vehicles import carfile as C
    from app.services import equipment, premium
    cfg = equipment.config()
    cars = C.items(cfg)
    if not cars:
        return None
    labels = [str(v["label"]) for v in cars]
    named = [v for v in cars if _called(str(v["label"]), text)]
    generic = bool(re.search(_CAR, text, _I))
    kind = next((k for k, rx in _KIND.items() if re.search(rx, text, _I)), None)
    if not kind and not named and not generic:
        return None
    asks, plus = bool(_ASKS.search(text)), premium.has(C.FEATURE)
    data = C.files() if plus else {}
    if not named and re.search(r"\bmein\w*\b", text, _I) and person:
        ids = {p["name"].lower(): p["id"] for p in C.persons()}
        named = [v for v in cars if ids.get(person.lower()) and (data.get(str(v["id"])) or {}).get("owner") == ids[person.lower()]]
    say = lambda s: _grammar(s, labels)  # noqa: E731
    owner = re.search(r"\bwem\s+gehört\b|\bwer\s+(?:kümmert|sorgt)\b|\bkennzeichen\b|\bnummernschild\b", text, _I)
    fact = None if kind or owner else next((k for k, rx in _FACT.items() if re.search(rx, text, _I)), None)
    if fact and (named or generic) and not re.search(r"\bakku\w*|\bbatterie\w*|\bverkauf\w*|\bhaus\b", text, _I):
        if not plus:
            return premium.refusal(C.FEATURE)
        if asks:
            return say(" ".join(_fact(C, fact, str(v["label"]), data.get(str(v["id"])) or {}) for v in named or cars))
        if value := _fact_said(fact, text):
            pool = named or cars
            if len(pool) > 1:
                return f"Sag bitte den Namen dazu: {' oder '.join(str(v['label']) for v in pool)}."
            try:
                f = C.save(str(pool[0]["id"]), {fact: value}, person or "Sprache")
            except C.CarFileError as exc:
                return str(exc)
            return say(f"Notiert, der {pool[0]['label']} " + (f"ist Baujahr {f['built']}." if fact == "built" else f"wurde am {C.reg_text(f['first_reg'])} zugelassen."
                       if len(f["first_reg"]) > 7 else f"wurde {C.reg_text(f['first_reg'])} zugelassen."))
        return None
    km_ask = _KM_ASK.search(text) and asks
    km_said = None if asks or kind or _KM_NOT.search(text) or not _KM_SAID.search(text) else _KM.search(text)
    whats_next = asks and _NEXT.search(text) and (named or generic)

    if kind or owner or km_said or whats_next:
        if kind and _OTHER.search(text) or kind and _REMIND.search(text) and not _LATER.search(text):
            return None
        follow = kind == "service" and asks and re.match(r"\W*und\b", text, _I)       # „Und wann ist die Inspektion?“
        if kind in ("service", "insurance") and not named and not generic and not follow and not any(
                (data.get(str(v["id"])) or {}).get({"service": "service_last", "insurance": "insurance"}[kind]) for v in cars):
            return None                           # „Die Inspektion ist erledigt“ kann auch die Heizung sein
        if kind and not asks and not _month(text):
            if _SHOULD.search(text) or not (_LATER.search(text) or (_ON if kind == "tyres" else _DONE).search(text)):
                return None                       # „Wir brauchen neue Reifen“ erzählt etwas
        if not plus:
            return premium.refusal(C.FEATURE)
        if km_said:
            named = [v for v in named or cars if not str(v.get("odometer_entity") or "").strip()]
            if not named:
                return None
        pool = named or cars
        if asks:
            return say(_told(C, kind, owner, pool, data, bool(re.search(r"\bwann\b|\bbrauch\w*|\bmuss\b|\bmüssen\b", text, _I))))
        if len(pool) > 1 and kind:                # nur bei einem steht das gerade an
            open_ = {h["vehicle_id"] for h in C.all_due(cfg) if h["kind"] == kind}
            pool = [v for v in pool if str(v["id"]) in open_] if len(open_) == 1 else pool
        if len(pool) > 1:
            return f"Sag bitte den Namen dazu: {' oder '.join(str(v['label']) for v in pool)}."
        return say(_change(C, kind, text, pool[0], data.get(str(pool[0]["id"])) or {}, km_said, person))

    # Fragen nach Live-Werten: Ein Auto ohne Verbindung sagt ehrlich, dass es nichts schickt
    chosen = named or (cars if generic and not any(C.connected(v) for v in cars) else [])
    if not chosen or not asks or any(C.connected(v) for v in chosen) or not (km_ask or _LIVE.search(text)):
        return None
    if km_ask:
        if not plus:
            return premium.refusal(C.FEATURE)
        return say(" ".join(_km_line(C, v, data.get(str(v["id"])) or {}) for v in chosen))
    names = " und ".join(f"der {v['label']}" for v in chosen)
    return say(f"{names[:1].upper()}{names[1:]} {'schickt' if len(chosen) == 1 else 'schicken'} mir keine Daten. Tankstand und Standort kenne ich deshalb nicht.")


def _fact_said(fact: str, text: str) -> str | None:
    from app.modules.vehicles import carfile as C
    if fact == "built" and (m := re.search(r"\bbaujahr\s+(?:ist\s+)?((?:19|20)\d\d)\b", text, _I)):
        return m[1]
    if fact == "first_reg":
        months = "|".join(C.MONTHS)
        if m := re.search(rf"\b(?:(\d{{1,2}})\.\s*)?(?:(\d{{1,2}})[./]\s*|({months})\s+)((?:19|20)\d\d)\b", text, _I):
            month = m[2] or [x.lower() for x in C.MONTHS].index(m[3].lower()) + 1
            return f"{m[1]}.{month}.{m[4]}" if m[1] else f"{month}/{m[4]}"
    return None


def _fact(C: Any, fact: str, label: str, f: dict[str, Any]) -> str:
    name = " ".join(x for x in (f.get("make"), f.get("model")) if x)
    reg, today = f.get("first_reg"), C._today()
    if fact == "vin" and f.get("vin"):
        return f"Die FIN vom {label} steht in der App und am Display unter Fahrzeuge. Sie endet auf {' '.join(f['vin'][-4:])}."
    if fact == "model" and name:
        return f"Der {label} ist ein {name}" + (f", Baujahr {f['built']}." if f.get("built") else ".")
    if fact == "first_reg" and reg:
        return f"Der {label} wurde {'am ' if len(reg) > 7 else ''}{C.reg_text(reg)} zugelassen."
    if fact == "built" and f.get("built"):
        return f"Der {label} ist Baujahr {f['built']}."
    if fact == "age" and reg:
        n = (today.year * 12 + today.month - int(reg[:4]) * 12 - int(reg[5:7]) - (len(reg) > 7 and today.day < int(reg[8:])))
        years = "ein Jahr" if n // 12 == 1 else f"{n // 12} Jahre"
        return f"Der {label} ist {years if n >= 12 else 'noch kein Jahr'} alt, zugelassen {'am ' if len(reg) > 7 else ''}{C.reg_text(reg)}."
    if fact in ("age", "first_reg") and f.get("built"):
        return f"Der {label} ist Baujahr {f['built']}. Die Erstzulassung ist nicht eingetragen."
    if fact == "built" and reg:
        return f"Das Baujahr vom {label} ist nicht eingetragen. Zugelassen wurde er {'am ' if len(reg) > 7 else ''}{C.reg_text(reg)}."
    return f"Das ist beim {label} noch nicht eingetragen. Eintragen kannst du es im Admin unter Fahrzeuge."


def _km_line(C: Any, v: dict[str, Any], f: dict[str, Any]) -> str:
    km = C.kilometres(v, f)
    if not km:
        return f"Den Kilometerstand vom {v['label']} kenne ich nicht. Sag zum Beispiel: Der {v['label']} hat 120.000 Kilometer."
    at = f", Stand {km[1].day}. {C.MONTHS[km[1].month - 1]}" if km[1] else ""
    return f"Der {v['label']} hat {C._de(km[0])} Kilometer{at}."


def _told(C: Any, kind: str | None, owner: Any, pool: list[dict[str, Any]], data: dict[str, Any], change: bool = False) -> str:
    names, today, out, unknown = {p["id"]: p["name"] for p in C.persons()}, C._today(), [], []
    for v in pool:
        f, label = data.get(str(v["id"])) or {}, str(v["label"])
        if owner:
            word = owner.group(0).lower()
            if "kenn" in word or "schild" in word:
                said = f"Das Kennzeichen vom {label} ist {f['plate']}." if f.get("plate") else None
            else:
                who, by = names.get(f.get("owner")), names.get(f.get("carer"))
                bits = [f"gehört {who}" if who else "", f"{by} kümmert sich darum" if by else ""]
                said = f"Der {label} {bits[0]}" + (f", und {bits[1]}." if by else ".") if who else f"Um den {label} kümmert sich {by}." if by else None
        elif kind == "tuv":
            stage = C._stage(f["tuv"], today) if f.get("tuv") else None
            said = None if not f.get("tuv") else f"Beim {label} ist der TÜV seit Ende {C._name(f['tuv'], today)} abgelaufen." if stage == "late" else \
                f"Der {label} muss bis Ende {C._name(f['tuv'], today)} zum TÜV."
        elif kind == "service":
            month, limit = C.service_due(f)
            when = " oder ".join(x for x in (f"im {C._name(month, today)}" if month else "", f"bei {C._de(limit)} Kilometern" if limit else "") if x)
            said = f"Beim {label} ist die nächste Inspektion {when} fällig." if when else None
        elif kind == "tyres":
            said = f"Auf dem {label} sind {C.TYRES[f['tyres']]}." if f.get("tyres") else None
            if said and change:                   # „Wann müssen die Sommerreifen wieder drauf?“
                now = any(h["kind"] == "tyres" for h in C.due(v, f, today))
                said += {"all": " Da musst du nicht wechseln.",
                         "winter": " Die Sommerreifen können jetzt drauf." if now else " Sobald es im Frühling mild bleibt, frage ich dich nach den Sommerreifen.",
                         "summer": " Jetzt gehören Winterreifen drauf." if now else " Sobald es im Herbst kalt wird, frage ich dich nach den Winterreifen."}[f["tyres"]]
        elif kind == "insurance":
            said = f"Die Versicherung vom {label} könnt ihr bis zum {f['insurance']} wechseln." if f.get("insurance") else None
        else:
            hints = [h["text"] for h in C.due(v, f, today)]
            dates = [f"{r['label']} {r['value']}" for r in C.rows(v, f, today, {}) if r["label"] in ("TÜV", "Inspektion")]
            said = f"{label}: {' '.join(hints)}" if hints else f"Beim {label} steht gerade nichts an." + (f" Eingetragen ist: {', '.join(dates)}." if dates else "") if f else None
        out.append(said) if said else unknown.append(label)
    if out:
        return " ".join(out)
    example = {"tuv": f"Der {unknown[0]} hat TÜV bis März {today.year + 1}", "tyres": f"Beim {unknown[0]} sind Sommerreifen drauf"}.get(kind or "")
    return "Das ist bei mir noch nicht eingetragen. " + (f"Sag zum Beispiel: {example}." if example else "Eintragen kannst du es im Admin unter Fahrzeuge.")


def _change(C: Any, kind: str | None, text: str, v: dict[str, Any], f: dict[str, Any], km: Any, person: str | None) -> str:
    vid, label, who = str(v["id"]), str(v["label"]), person or "Sprache"
    try:
        if km:
            n = int(km.group(1).replace(".", "")) * (1000 if km.group(2) else 1)
            old = C.kilometres(v, f)
            if old and n < old[0]:
                return f"Zuletzt standen beim {label} {C._de(old[0])} Kilometer. {C._de(n)} wären weniger, deshalb trage ich das nicht ein."
            C.save(vid, {"km": n}, who)
            return f"Notiert, der {label} hat {C._de(n)} Kilometer."
        if _LATER.search(text):
            return C.answer(vid, kind, "later", who)
        if kind == "tuv" and (month := _month(text)):
            if month < f"{C._today():%Y-%m}" and not re.search(r"\bbis\b|abgelaufen", text, _I):
                month = C._add(month, C.TUV_MONTHS)          # „TÜV war im März 2026“
            C.save(vid, {"tuv": month}, who)
            return f"Notiert, der {label} hat TÜV bis {C._name(month)}."
        if kind == "tyres":
            tyres = "winter" if re.search(r"winter", text, _I) else "summer" if re.search(r"sommer", text, _I) else "all" if re.search(r"ganzjahr|allwetter", text, _I) else None
            if _NOT.search(text):
                return C.answer(vid, kind, "later", who)
            if not tyres:
                return "Welche Reifen sind drauf, Sommerreifen, Winterreifen oder Ganzjahresreifen?"
            C.save(vid, {"tyres": tyres}, who)
            return f"Notiert, auf dem {label} sind jetzt {C.TYRES[tyres]}."
        if _NOT.search(text):
            return C.answer(vid, kind, "later", who)
        return C.answer(vid, kind, "done", who)
    except C.CarFileError as exc:
        return str(exc)


def _handle(ctx: SkillContext):
    try:
        said = answer(ctx.message or "", ctx.person_name)
    except Exception as exc:  # noqa: BLE001 — dann der bisherige Weg
        ctx.core.audit.log_warn(source="car_file", message=f"Auto-Akte: Antwort fehlgeschlagen: {type(exc).__name__}: {exc}")
        return None, None
    if said:
        from app.modules.plus import discover
        discover.note("car_file")
    return said, None


SKILL = Skill(name="car_file", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
