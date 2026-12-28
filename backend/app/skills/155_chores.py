"""Hausaufgaben (Aufgaben-Modul, Erika Plus) per Sprache.

- Erledigung eintragen: „Ich habe den Müll rausgebracht“, „Max hat das Bad
  geputzt“, „Spülmaschine ausräumen erledigt“. Eingetragen wird nur, wenn ein
  bekannter Aufgabenname eindeutig erkannt wird UND die Äußerung nach
  „erledigt“ klingt (keine Frage, keine Verneinung, kein „muss noch“).
- Stand abfragen: „Wer führt bei den Hausaufgaben?“, „Wie viele Punkte hat
  Max diese Woche?“, „Welche Hausaufgaben gibt es?“

Plus-only: wird im Community-Build zusammen mit dem Modul app/modules/chores entfernt
(backend/Dockerfile); fehlt das Modul trotzdem, bleibt der Skill stumm.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from app.skills.base import Skill, SkillContext

_PARTICLES = ("zusammen", "heraus", "herein", "staub", "rein", "raus", "weg", "auf", "aus",
              "ein", "mit", "vor", "nach", "ab", "an", "um", "zu")
_DONE_CUE = re.compile(
    r"\b(erledigt|gemacht|fertig|abgehakt|abhaken|eintragen|trag\w*\b.*\bein|"
    r"hab|habe|haben|hat|habt|hast|ist)\b")
# Erledigt-Form nötig: „Ich habe eine Katze“ / „Problem mit dem Gartenschlauch“ sind keine
# Erledigungen (Probelauf 21.12. — haben Katzenklo bzw. Gartenarbeit eingetragen)
_PARTICIPLE = re.compile(r"\b(?:\w*ge\w{2,}(?:t|en)|\w{3,}iert)\b")
_NOT_PARTICIPLE = {"gegen", "gestern", "gerne", "genau", "gerade", "geben", "gehen", "gelegen", "gesehen",
                   "getan", "gewesen", "gehabt", "gesagt", "gefragt", "gedacht", "geht", "gefällt", "gelten"}
_QUESTION_START = re.compile(r"^\s*(wer|wann|wie|was|welche\w*|hat|hast|habt|ist|wurde|soll|muss)\b")
_NEGATION = re.compile(r"\b(nicht|noch nicht|kein|keine|muss noch|müssen noch|sollte?|vergessen)\b")
_CHORE_WORD = re.compile(r"hausaufgab|haushaltsaufgab|\bämtli")
_RANKING = re.compile(r"\b(wer|stand|punkte\w*|rangliste|führt|vorne|gewinnt|liegt)\b")
_POINTS_WEEK = re.compile(r"^\W*wer\s+(?:hat|führt)\b.*\b(?:punkte\w*)\b(?!.*\b(?:liga|tabelle|verein|spiel\w*)\b)"
                          r"|^\W*(?:erika\W+)?wer\s+(?:führt|liegt\s+vorne?)\s+(?:(?:gerade|aktuell|momentan|denn|bei\s+uns)\s+)*diese\s+woche\W*$")
_MOST = re.compile(r"^\W*wer\s+(?:hat|macht)\b.*\b(?:am\s+meisten|mehr)\b.*\b(?:haushalt|geholfen|zu\s*hause|aufgaben|gemacht)\b")
_MINE = re.compile(r"^\W*(?:erika\W+)?was\s+hab(?:e)?\s+ich\b.*\bwoche\b.*\b(?:gemacht|erledigt|geschafft)\W*$")
_TURN = re.compile(r"^\W*wer\s+(?:ist|wäre)\b.*\bmit\s+(?:dem\s+|der\s+|den\s+)?(?P<w>[\wäöüß]+)(?:\s+(?!heute|morgen|dran)[\wäöüß]+)?\s+(?:heute\s+|morgen\s+)?dran\b", re.I)
# Hausarbeit ohne passende Aufgabe: Das Modell sagte „Ich trage das ein“, eingetragen war nichts
_HOUSEWORK = re.compile(r"^\W*(?:erika\W+)?(?:ich|wir)\s+hab(?:e|en)?\b.*\b(?:geschirrspüler|spülmaschine|geschirr|wäsche|waschmaschine|treppe|küche|bad|badezimmer|toilette|klo|wohnzimmer|flur|keller|garage|boden|fenster|betten?|zimmer|tisch|müll|schnee|rasen|garten)\b.*\b(?:ausgeräumt|eingeräumt|geputzt|gesaugt|gewischt|aufgeräumt|aufgehängt|abgehängt|gemacht|gewaschen|gebügelt|abgewaschen|bezogen|gefegt|geschippt|gemäht|gedeckt|abgeräumt|zusammengelegt)\W*$", re.I)
_LIST = re.compile(r"\b(welche|was für|liste|zeig|nenn)\w*\b")
_DUE = re.compile(r"\b(fällig\w*|überfällig\w*|ansteh\w*|zu tun|dran)\b")
_POINTS_PERSON = re.compile(r"wie\s*viele?\s+punkte\s+(hat|habe|haben)\s+(\w+)")


# „ist fertig“ meldet hier das Gerät, niemand hat etwas ausgeräumt
_DEVICE_DONE = re.compile(r"\b(?:spülmaschine|geschirrspüler|waschmaschine|trockner|wäsche|roboter|saugroboter)\b[^,]*\b(?:ist|sind)\s+(?:\w+\s+)?fertig\b")
_MACHINE = re.compile(r"\b(?:\w*roboter|staubsauger|sauger|maschine|automat)\s+(?:hat|haben|ist)\b")
_THIRD = re.compile(r"\b(?:hat|haben)\b")
# gleiches Hauptwort, andere Arbeit: „eingeräumt“ ist nicht „ausräumen“
_OTHER_WORK = re.compile(r"\b(?:repariert|gekauft|bestellt|kaputt\w*|umgeworfen|umgekippt|angestellt|angemacht|eingeschaltet|ausgeschaltet|angeschaltet|gestartet|vergessen)\b")
_WAS_SHOPPING = re.compile(r"\b(?:war|waren)\b(?P<mid>(?:\s+(?!wollt|woll)\w+){0,4}?)\s+einkaufen\b")
_DAYS = ("montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag")
_WEEKDAY = re.compile(rf"\b(?:am|letzten|für)\s+(?P<d>{'|'.join(_DAYS)})\b")
_ASK_DONE = re.compile(r"^\W*(?:erika\W+)?(?:ist|sind|wurde|wurden|hat|habe|haben)\b")
_ASK_MUST = re.compile(r"^\W*(?:erika\W+)?(?:muss|müssen)\b.*\b(?:werden|gemacht|noch)\b")
_ASK_DUE = re.compile(r"^\W*(?:erika\W+)?(?:welche\s+(?:haushalts)?aufgaben\s+(?:sind|stehen|muss|müssen)\b.*\b(?:fällig|offen|an|dran|machen|erledigen|erledigt\s+werden|gemacht\s+werden)"
                      r"|was\s+(?:muss|ist|steht)\b.*\b(?:im\s+haushalt|zu\s*hause|gemacht\s+werden)\b.*)\W*$")
_ASK_VALUE = re.compile(r"\bwie\s*viele?\s+punkte\s+(?:gibt|bringt|bekomm\w*|krieg\w*|zählt)\b")
_ASK_OFTEN = re.compile(r"\bwie\s+oft\s+(?:hab\w*|hat|wurde)\b")
_ASK_TODAY = re.compile(r"^\W*(?:erika\W+)?was\s+hat\b.*\b(?P<when>heute|gestern|diese\s+woche)\b.*\b(?:gemacht|erledigt|geschafft)\W*$")
_ASK_CHAMPION = re.compile(r"\bwochensieger\w*\b|\bhall\s+of\s+fame\b|\bwer\b.*\b(?:am\s+öftesten|am\s+häufigsten|die\s+meisten\s+wochen)\b.*\bgewonnen\b")
_LAST_WEEK_WON = re.compile(r"^\W*(?:erika\W+)?wer\s+hat\s+(?:die\s+)?(?:letzte|vorige|vergangene)\s+woche\s+gewonnen\W*$")
_NEW_TASK = re.compile(r"\b(?:neue|weitere)\s+(?:haus|haushalts)?aufgabe\b(?!\s+(?:von|aus)\b)|\b(?:leg|lege|erstell|erstelle|füg|füge)\b.*\b(?:haus|haushalts)?aufgabe\b")
_DROP_LAST = re.compile(r"\b(?:lösch|lösche|entfern|entferne|streich|streiche|nimm)\b.*\bletzte\w*\s+(?:eintrag|hausaufgabe|erledigung)\b")


def _days_ago(low: str) -> tuple[int, str]:
    """„gestern“ → (1, "gestern"), „am Montag“ → letzter Montag. Ohne Angabe (0, "")."""
    from app.services.situation_service import now_local
    if re.search(r"\bvorgestern\b", low):
        return 2, "vorgestern"
    if re.search(r"\bgestern\b", low):
        return 1, "gestern"
    if m := _WEEKDAY.search(low):
        return (now_local().weekday() - _DAYS.index(m["d"])) % 7, m["d"].capitalize()
    return 0, ""


def _done_said(low: str) -> bool:
    if re.search(r"\b(erledigt|gemacht|fertig|abgehakt|abhaken|eintragen|trag\w*\b.*\bein)\b", low):
        return True
    return any(w not in _NOT_PARTICIPLE for w in _PARTICIPLE.findall(low))


def _words(text: str) -> list[str]:
    return re.findall(r"[a-zäöüß]+", text.lower())


def _variants(word: str) -> set[str]:
    """Partizip-Formen auf den Verbstamm bringen: rausgebracht → rausbracht,
    ausgeräumt → ausräumt, gesaugt → saugt, staubgesaugt → staubsaugt."""
    out = {word}
    if word.startswith("ge") and len(word) > 5:
        out.add(word[2:])
    for p in _PARTICLES:
        if word.startswith(p + "ge") and len(word) > len(p) + 4:
            out.add(p + word[len(p) + 2:])
    return out


def _word_match(task_word: str, said: list[set[str]]) -> bool:
    if _starts_like(task_word, said):
        return True
    # „im Garten gearbeitet“ ist Gartenarbeit: beide Hälften einzeln gesagt
    every = {v for vs in said for v in vs}
    return any(len(v) >= 4 and len(task_word) - len(v) >= 5 and task_word.startswith(v) and any(o != v and o.startswith(task_word[len(v):][:5]) for o in every) for v in every)


def _starts_like(task_word: str, said: list[set[str]]) -> bool:
    n = 4 if len(task_word) <= 7 else 5  # putzen~geputzt, rausbringen~rausgebracht
    if len(task_word) <= 4:
        return any(task_word in vs for vs in said)
    # kurzes Wort passt nicht auf ein langes zusammengesetztes („Katze“ ≠ „Katzenklo“)
    return any(v[:n] == task_word[:n] for vs in said for v in vs if len(v) >= max(n, len(task_word) - 3))


def _clean_name(name: str) -> str:
    """„Zimmer aufräumen (15min)“ → „Zimmer aufräumen“, „30 Minuten Gartenarbeit“ → „Gartenarbeit“."""
    name = re.sub(r"\([^)]*\)", " ", name or "")
    name = re.sub(r"\b(\w{2,4})-\s*/\s*(?:\w+)", " ", name)      # „Wäsche um-/einladen“: siehe _names
    name = re.sub(r"\b\d+\s*(min\w*|std\w*|stunden?)\b", " ", name, flags=re.I)
    return name


def _names(name: str) -> list[str]:
    """„Wäsche um-/einladen“ sind zwei Arbeiten: „Wäsche umladen“ und „Wäsche einladen“."""
    if m := re.search(r"\b(\w{2,4})-\s*/\s*(\w+)", name or ""):
        stem = next((m[2][len(p):] for p in _PARTICLES if m[2].startswith(p) and len(m[2]) > len(p) + 3), m[2])
        return [name.replace(m[0], m[1] + stem), name.replace(m[0], m[2])]
    return [name or ""]


def _other_work(name: str, text: str) -> bool:
    """Nennt der Satz eine andere Arbeit am selben Ding? „Spülmaschine ausräumen“ ↔ „eingeräumt“."""
    if _OTHER_WORK.search(text):
        return True
    task_verbs = [w for w in _words(name) if w.startswith(("aus", "ein", "auf", "ab"))]
    against = {"aus": ("einge", "ange"), "ein": ("ausge",), "auf": ("abge",), "ab": ("aufge",)}
    return any(re.search(rf"\b(?:{'|'.join(against[p])})\w+", text) for w in task_verbs for p in against if w.startswith(p) and p + "ge" not in text)


def match_task(text: str, tasks: list[dict]) -> dict | None:
    """Eindeutig passende Aufgabe.
    1. Alle Wörter (≥3 Zeichen) des Aufgabennamens kommen vor — bei mehreren
       die mit den meisten Wörtern.
    2. Sonst: alle Hauptwörter (großgeschrieben) kommen vor — deckt anderes
       Verb ab („Müll raustragen“ ↔ „Müll rausgebracht“, „Pflanzen gegossen“).
    Bei Gleichstand keine Aufgabe (lieber nichts eintragen als falsch)."""
    said = [_variants(w) for w in _words(text)]

    def pick(hits):
        if not hits:
            return None
        hits.sort(key=lambda h: -h[0])
        if len(hits) > 1 and hits[0][0] == hits[1][0]:
            return False
        return hits[0][1]

    full, nouns = [], []
    for t in tasks:
        for one in _names(t.get("name") or ""):
            tw = [w for w in _words(_clean_name(one)) if len(w) >= 3]
            if tw and all(_word_match(w, said) for w in tw):
                full.append((len(tw), t))
                break
        clean = _clean_name(_names(t.get("name") or "")[0])
        if _other_work(clean, text.lower()):
            continue
        nw = [w.lower() for w in re.findall(r"\b[A-ZÄÖÜ][a-zäöüß]{2,}", clean)]
        if nw and all(_word_match(w, said) for w in nw):
            nouns.append((len(nw), t))
    best = pick(full)
    if best is None:
        best = pick(nouns)
    return best or None


def _persons() -> dict[str, tuple[int, str]]:
    """{name_klein: (id, Anzeigename)}"""
    from app.database.db import get_connection
    with get_connection() as conn:
        rows = conn.execute("SELECT id, name FROM persons").fetchall()
    return {r["name"].strip().lower(): (r["id"], r["name"].strip()) for r in rows if r["name"]}


def _named_person(text: str, persons: dict[str, tuple[int, str]]) -> tuple[int, str] | None:
    low = text.lower()
    for name, val in sorted(persons.items(), key=lambda x: -len(x[0])):
        if re.search(rf"\b{re.escape(name)}\b", low):
            return val
    return None


def _enabled() -> bool:
    try:
        from app.services.integration_config_service import IntegrationConfigService
        return bool((IntegrationConfigService().get_config().get("chores") or {}).get("enabled"))
    except Exception:  # noqa: BLE001
        return False


def _service():
    try:
        from app.modules.chores.service import ChoreService
    except ImportError:
        return None
    from app.services import premium
    return ChoreService() if premium.has("chores") else None


def _recently_logged(task_id: int, person_id: int, days: int = 0) -> bool:
    """Heute: in den letzten zehn Minuten. Nachgetragen: an dem Tag überhaupt."""
    from app.database.db import get_connection
    since = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    if days:
        start, end = _span("tag", -days)
        with get_connection() as conn:
            return conn.execute("SELECT 1 FROM chore_completions WHERE task_id=? AND person_id=? AND completed_at>=? AND completed_at<? LIMIT 1", (task_id, person_id, start, end)).fetchone() is not None
    with get_connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM chore_completions WHERE task_id=? AND person_id=? AND completed_at>=? LIMIT 1",
            (task_id, person_id, since)).fetchone()
    return row is not None


def _pts(n: int) -> str:
    return "1 Punkt" if n == 1 else f"{n} Punkte"


def _pts_dat(n: int) -> str:  # „mit 4 Punkten“
    return "1 Punkt" if n == 1 else f"{n} Punkten"


def _span(unit: str, back: int = 0) -> tuple[str, str]:
    """Anfang und Ende eines Zeitraums (Ortszeit) als UTC; back=-1 ist der vorige."""
    from app.services.situation_service import now_local
    now = now_local()
    day = now.date()
    if unit == "tag":
        a = day + timedelta(days=back)
        b = a + timedelta(days=1)
    elif unit == "woche":
        a = day - timedelta(days=day.weekday() - 7 * back)
        b = a + timedelta(days=7)
    elif unit == "monat":
        n = day.year * 12 + day.month - 1 + back
        a, b = date(n // 12, n % 12 + 1, 1), date((n + 1) // 12, (n + 1) % 12 + 1, 1)
    else:
        a, b = date(day.year + back, 1, 1), date(day.year + back + 1, 1, 1)
    return tuple(datetime(d.year, d.month, d.day, tzinfo=now.tzinfo).astimezone(timezone.utc).isoformat() for d in (a, b))


def _asked_span(low: str) -> tuple[str, int, str] | None:
    """„letzten Monat“ → ("monat", -1, "Letzten Monat")."""
    if m := re.search(r"\b(?P<which>dies|letzt|vorig|vergangen)\w*\s+(?P<u>woche|monat|jahr)\b", low):
        this = m["which"] == "dies"
        word = {"woche": ("Diese Woche", "Letzte Woche"), "monat": ("Diesen Monat", "Letzten Monat"), "jahr": ("Dieses Jahr", "Letztes Jahr")}[m["u"]]
        return m["u"], 0 if this else -1, word[0 if this else 1]
    if m := re.search(r"\b(?:heute|gestern)\b", low):
        return "tag", 0 if m[0] == "heute" else -1, m[0].capitalize()
    return None


def _ranking(unit: str, back: int, label: str) -> str:
    """Punkte eines beliebigen Zeitraums; der Dienst kennt nur die laufende Woche."""
    from app.database.db import get_connection
    with get_connection() as conn:
        rows = conn.execute("SELECT p.name AS name, SUM(COALESCE(t.points,1)) AS pts FROM chore_completions c JOIN persons p ON p.id=c.person_id JOIN chore_tasks t ON t.id=c.task_id "
                            "WHERE c.completed_at>=? AND c.completed_at<? GROUP BY p.id ORDER BY pts DESC, p.name", _span(unit, back)).fetchall()
    if not rows:
        return f"{label} ist {'noch ' if not back else ''}keine Hausaufgabe eingetragen."
    top = [r["name"] for r in rows if r["pts"] == rows[0]["pts"]]
    rest = ", ".join(f"{r['name']} {r['pts']}" for r in rows[len(top):len(top) + 4])
    verb = ("liegt" if len(top) == 1 else "liegen") if not back else ("lag" if len(top) == 1 else "lagen")
    return f"{label} {verb} {_and(top)} vorn mit {'je ' if len(top) > 1 else ''}{_pts_dat(rows[0]['pts'])}" + (f". Dahinter: {rest}." if rest else ".")


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " und " + names[-1]


def _several(text: str, tasks: list[dict], persons: dict[str, tuple[int, str]], speaker: str | None) -> list[tuple[dict, tuple[int, str]]]:
    """„Ich habe den Müll rausgebracht und das Bad geputzt“, „Max und Lena haben das Bad geputzt“: alle Paare aus Aufgabe und Person."""
    me = persons.get((speaker or "").strip().lower())
    out: list[tuple[dict, tuple[int, str]]] = []
    waiting: list[tuple[int, str]] = []
    last: list[tuple[int, str]] = []
    for part in re.split(r"\s*,\s*|\s+(?:und|sowie)\s+", text):
        low = part.lower()
        who = [v for n, v in persons.items() if re.search(rf"\b{re.escape(n)}\b", low)]
        if me and re.search(r"\b(?:ich|wir)\b", low) and me not in who:
            who.append(me)
        task = match_task(low, tasks)
        if not task:
            waiting += who
            continue
        last = [*waiting, *who] or last or ([me] if me else [])
        waiting = []
        out += [(task, p) for p in last if (task["id"], p[0]) not in {(t["id"], q[0]) for t, q in out}]
    return out


def take_back(said: str) -> str | None:
    """„Doch nicht“ nach „Eingetragen: Bad putzen für Max, 3 Punkte.“: nimmt genau diese Einträge zurück."""
    svc = _service()
    if svc is None:
        return None
    from app.database.db import get_connection
    then = datetime.now(timezone.utc) - timedelta(days=_days_ago(said.split(":")[0].lower())[0])
    since = (then - timedelta(minutes=4)).isoformat()
    with get_connection() as conn:
        rows = conn.execute("SELECT c.id, t.name AS task, p.name AS who FROM chore_completions c JOIN chore_tasks t ON t.id=c.task_id JOIN persons p ON p.id=c.person_id "
                            "WHERE c.completed_at>=? AND c.completed_at<=? ORDER BY c.id DESC", (since, then.isoformat())).fetchall()
    from app.services import sync_service
    gone: list[str] = []
    seen: set[tuple[str, str]] = set()
    for r in rows:
        key = (r["task"], r["who"])
        if key in seen or f"{r['task']} für " not in said or not re.search(rf"\b{re.escape(r['who'].strip())}\b", said):
            continue
        seen.add(key)
        ok, sync_id = svc.delete_completion(r["id"])
        if ok:
            sync_service.push_chore_completion_deletion(r["id"], sync_id)
            gone.append(r["task"])
    names = list(dict.fromkeys(reversed(gone)))
    return f"Okay, {_and(names)} {'ist' if len(names) == 1 else 'sind'} wieder ausgetragen." if names else None


def _ranking_reply(svc) -> str:
    stats = svc.overall_weekly_stats()
    persons = stats.get("persons") or []
    if not persons:
        return "Diese Woche wurde noch keine Hausaufgabe eingetragen."
    lead = persons[0]
    top = [p["name"] for p in persons if p["total_points"] == lead["total_points"]]
    others = ", ".join(f"{p['name']} {p['total_points']}" for p in persons[len(top):len(top) + 3])
    text = f"Diese Woche führt {lead['name']} mit {_pts_dat(lead['total_points'])}"
    if len(top) > 1:
        text = f"Diese Woche liegen {_and(top)} gleichauf mit je {_pts_dat(lead['total_points'])}"
    return text + (f". Dahinter: {others}." if others else ".")


def _week_points(svc, pid: int) -> int:
    data = svc.person_completions(pid, "week") or {}
    return int(sum((c.get("task_points") or 1) for c in data.get("completions") or []))


def _person_points_reply(svc, name: str, pid: int) -> str:
    pts = _week_points(svc, pid)
    if not pts:
        return f"{name} hat diese Woche noch keine Hausaufgabe eingetragen."
    return f"{name} hat diese Woche {_pts(pts)}."


def _list_reply(tasks: list[dict]) -> str:
    if not tasks:
        return "Es sind noch keine Hausaufgaben angelegt."
    parts = [f"{t['name']} ({_pts(int(t.get('points') or 1))})" for t in tasks[:12]]
    return "Hausaufgaben: " + ", ".join(parts) + "."


def _due_reply(svc) -> str:
    tasks = svc.tasks_with_due()
    if not any(t.get("interval_days") for t in tasks):
        return "Für keine Hausaufgabe ist ein Rhythmus eingestellt, deshalb ist nichts fällig."
    due = [t for t in tasks if t.get("due_state") in ("today", "overdue")]
    if not due:
        nxt = sorted((t for t in tasks if t.get("due_state") == "ok"), key=lambda t: t["due_date"])
        if nxt:
            d = datetime.fromisoformat(nxt[0]["due_date"]).strftime("%d.%m.")
            return f"Gerade ist keine Hausaufgabe fällig. Als Nächstes: {nxt[0]['name']} am {d}"
        return "Gerade ist keine Hausaufgabe fällig."
    parts = []
    for t in sorted(due, key=lambda t: -int(t.get("days_overdue") or 0))[:8]:
        d = int(t.get("days_overdue") or 0)
        parts.append(t["name"] + (f" (seit {d} Tagen)" if d > 1 else " (seit gestern)" if d == 1 else ""))
    return "Fällig: " + ", ".join(parts) + "."


# „Wer hat die Treppe zuletzt gesaugt?“, „Wann wurde das Katzenklo gemacht?“
_WHO_LAST = re.compile(r"^\W*(?:erika\W+)?(?:wer\s+hat|wann\s+(?:wurde|haben|hat|habe))\b")


def _last_done_reply(svc, text: str) -> str | None:
    task = match_task(text, svc.list_tasks())
    if not task:
        return None
    # „Wann wurde das Zimmer gesaugt?“ ist nicht „Zimmer aufräumen“
    verb = re.search(r"\b(?:ge|staub)(?P<v>saugt|wischt)\b|\bgestaubsaugt\b", text, re.IGNORECASE)
    if verb and re.search(r"\b[a-zäöüß]{3,}(?:en|ern|eln)\b", task["name"]) and not re.search(r"saug|wisch|putz|reinig|boden", task["name"], re.IGNORECASE):
        return None
    from app.database.db import get_connection
    from app.services.situation_service import now_local
    with get_connection() as conn:
        row = conn.execute("SELECT p.name, c.completed_at FROM chore_completions c JOIN persons p ON p.id=c.person_id "
                           "WHERE c.task_id=? ORDER BY c.completed_at DESC LIMIT 1", (task["id"],)).fetchone()
    if not row:
        return f"„{task['name']}“ hat bei mir noch niemand eingetragen."
    now = now_local()
    done = datetime.fromisoformat(str(row["completed_at"]).replace("Z", "+00:00"))
    done = (done if done.tzinfo else done.replace(tzinfo=timezone.utc)).astimezone(now.tzinfo)
    days = (now.date() - done.date()).days
    due = next((t for t in svc.tasks_with_due() if t["id"] == task["id"]), {})
    tail = " Heute ist es wieder fällig." if due.get("due_state") == "today" else " Es ist überfällig." if due.get("due_state") == "overdue" else ""
    when = "heute" if days == 0 else "gestern" if days == 1 else f"vor {days} Tagen, am {done.day}.{done.month}."
    return f"„{task['name']}“ hat zuletzt {row['name']} erledigt, {when.rstrip('.')}.{tail}"


def _drop_last(svc, name: str, pid: int) -> str:
    """Den jüngsten eigenen Eintrag der letzten 24 Stunden löschen, ältere nur am Bildschirm."""
    from app.database.db import get_connection
    from app.services import sync_service
    since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    with get_connection() as conn:
        row = conn.execute("SELECT c.id, t.name FROM chore_completions c JOIN chore_tasks t ON t.id=c.task_id WHERE c.person_id=? AND c.completed_at>=? ORDER BY c.completed_at DESC LIMIT 1", (pid, since)).fetchone()
    if not row:
        return f"Für {name} ist seit gestern keine Hausaufgabe eingetragen. Ältere Einträge kannst du am Bildschirm löschen."
    ok, sync_id = svc.delete_completion(row["id"])
    if ok:
        sync_service.push_chore_completion_deletion(row["id"], sync_id)
    return f"Okay, {row['name']} für {name} ist wieder ausgetragen."


def _how_often(low: str, task: dict, persons: dict[str, tuple[int, str]], speaker: str | None) -> str:
    from app.database.db import get_connection
    who = _named_person(low, persons) or (persons.get((speaker or "").strip().lower()) if re.search(r"\bich\b", low) else None)
    unit = _asked_span(low)
    start, end = _span(unit[0], unit[1]) if unit else ("", "9")
    with get_connection() as conn:
        n = conn.execute("SELECT COUNT(*) FROM chore_completions WHERE task_id=? AND completed_at>=? AND completed_at<? AND (? IS NULL OR person_id=?)", (task["id"], start, end, who and who[0], who and who[0])).fetchone()[0]
    label = unit[2] if unit else "Insgesamt"
    count = "noch nie" if not n and not unit else "gar nicht" if not n else "einmal" if n == 1 else f"{n}-mal"
    return f"{label} ist „{task['name']}“ {count} eingetragen{f' für {who[1]}' if who else ''}."


def _done_by(name: str, pid: int, low: str) -> str | None:
    from app.database.db import get_connection
    unit = _asked_span(low)
    with get_connection() as conn:
        rows = conn.execute("SELECT t.name FROM chore_completions c JOIN chore_tasks t ON t.id=c.task_id WHERE c.person_id=? AND c.completed_at>=? AND c.completed_at<? ORDER BY c.completed_at", (pid, *_span(unit[0], unit[1]))).fetchall()
    names = list(dict.fromkeys(r["name"] for r in rows))
    return f"{unit[2]} hat {name} erledigt: {_and(names[:8])}." if names else None


def _champions(svc) -> str:
    hall = svc.weekly_hall_of_fame()
    if not hall["hall_of_fame"]:
        return "Es gibt noch keine abgeschlossene Woche mit Hausaufgaben."
    last = hall["weeks"][0]
    rows = ", ".join(f"{p['name']} {p['wins']}" for p in hall["hall_of_fame"][:5])
    return f"Gewonnene Wochen: {rows}. Zuletzt gewonnen: {_and([w['name'] for w in last['winners']])}."


def _ambiguous(text: str, tasks: list[dict]) -> list[str]:
    """Aufgaben, die gleich gut passen („Wäsche gewaschen“ bei „Wäsche sortieren“ und „Wäsche umladen“)."""
    said = [_variants(w) for w in _words(text)]
    out = []
    for t in tasks:
        nouns = [w.lower() for w in re.findall(r"\b[A-ZÄÖÜ][a-zäöüß]{2,}", _clean_name(t.get("name") or ""))]
        if nouns and all(_word_match(w, said) for w in nouns):
            out.append(t["name"])
    return out


def _similar(text: str, tasks: list[dict]) -> bool:
    """Kommt ein Hauptwort einer Aufgabe vor? Dann ist sie nur nicht eindeutig, und Erika sagt nicht, es gäbe keine."""
    said = [_variants(w) for w in _words(text)]
    return any(_word_match(w.lower(), said) for t in tasks for w in re.findall(r"\b[A-ZÄÖÜ][a-zäöüß]{2,}", _clean_name(t.get("name") or "")))


def handle_text(text: str, speaker: str | None) -> str | None:
    svc = _service()
    if svc is None:
        return None
    text = _WAS_SHOPPING.sub(lambda m: "hat" + m["mid"] + " eingekauft", text)      # „Ich war einkaufen“
    low = text.lower().strip()
    persons = _persons()

    # ── Abfragen ─────────────────────────────────────────────
    m = _POINTS_PERSON.search(low)
    if m:
        who = m.group(2)
        if who == "ich" and speaker:
            who = speaker.strip().lower()
        if who in persons:  # nur bekannte Personen — „Wie viele Punkte hat Bayern“ bleibt Fußball
            pid, name = persons[who]
            return _person_points_reply(svc, name, pid)
    if _NEW_TASK.search(low):
        return "Neue Hausaufgaben legst du am Computer im Admin unter Alltag, Hausaufgaben an."
    if _DROP_LAST.search(low) and (_CHORE_WORD.search(low) or "erledigung" in low):
        me = persons.get((speaker or "").strip().lower())
        return _drop_last(svc, me[1], me[0]) if me else "Dafür muss ich wissen, wer du bist. Am Bildschirm kannst du jeden Eintrag löschen."
    if _ASK_CHAMPION.search(low) and not re.search(r"\b(?:liga|verein|spiel\w*|turnier)\b", low):
        return _champions(svc)
    if _LAST_WEEK_WON.search(low):
        return _ranking("woche", -1, "Letzte Woche")
    if _ASK_DUE.search(low) and any(t.get("interval_days") for t in svc.list_tasks()):
        return _due_reply(svc)
    if _ASK_VALUE.search(low) and (task := match_task(text, svc.list_tasks())):
        return f"„{task['name']}“ bringt {_pts(int(task.get('points') or 1))}."
    if _ASK_OFTEN.search(low) and (task := match_task(text, svc.list_tasks())):
        return _how_often(low, task, persons, speaker)
    if _ASK_TODAY.search(low) and (named := _named_person(low, persons)) and (reply := _done_by(named[1], named[0], low)):
        return reply
    if (_ASK_DONE.search(low) and _done_said(low) and not re.search(r"\bfertig\b", low) or _ASK_MUST.search(low)) and (reply := _last_done_reply(svc, text)):
        return reply
    if _WHO_LAST.search(low) and (reply := _last_done_reply(svc, text)):
        return reply
    if (span := _asked_span(low)) and span[0] != "tag" and span[:2] != ("woche", 0) and (_MOST.search(low) or _POINTS_WEEK.search(low) or _CHORE_WORD.search(low) and _RANKING.search(low)):
        return _ranking(*span)
    if _MOST.search(low):
        return _ranking_reply(svc)
    if (own := _MINE.search(low)) and speaker and speaker.strip().lower() in persons:
        rows = (svc.person_completions(persons[speaker.strip().lower()][0], "week") or {}).get("completions") or []
        names = list(dict.fromkeys(str(c.get("task_name")) for c in rows if c.get("task_name")))
        if own and "heute" not in low:
            return f"Diese Woche hast du erledigt: {', '.join(names[:8])}." if names else "Diese Woche ist für dich noch keine Hausaufgabe eingetragen."
    if turn := _TURN.search(text):
        last = _last_done_reply(svc, turn["w"].capitalize())
        return "Eine feste Reihenfolge ist bei mir nicht hinterlegt." + (f" {last}" if last else "")
    if _CHORE_WORD.search(low) or _POINTS_WEEK.search(low):
        if _RANKING.search(low):
            named = _named_person(low, persons)
            if named and "punkte" in low:
                return _person_points_reply(svc, named[1], named[0])
            return _ranking_reply(svc)
        if _DUE.search(low):
            return _due_reply(svc)
        if _LIST.search(low):
            return _list_reply(svc.list_tasks())

    # ── Erledigung eintragen ─────────────────────────────────
    if _QUESTION_START.search(low) or text.strip().endswith("?") or _NEGATION.search(low):
        return None
    if not _DONE_CUE.search(low) or not _done_said(low):
        return None
    if _MACHINE.search(low) and not re.search(r"\b(?:ich|wir)\b", low):
        return None
    if _DEVICE_DONE.search(low) and not re.search(r"\b(?:ich|wir|gemacht|erledigt)\b", low) and not _named_person(low, persons):
        return None
    tasks = svc.list_tasks()
    days, day = _days_ago(low)
    head = f"Eingetragen für {day}:" if days else "Eingetragen:"
    if days and re.search(r"\bheute\b", low):
        return "Mehrere Tage kann ich nur einzeln eintragen. Sag mir bitte jeden Tag für sich."
    # „Oma hat …“: kein bekannter Name und nicht „ich“
    stranger = bool(_THIRD.search(low)) and not re.search(r"\b(?:ich|wir|mir|mich)\b", low) and not _named_person(low, persons)
    pairs = [] if stranger else _several(text, tasks, persons, speaker)
    if len(pairs) > 1:
        fresh = [(t, p) for t, p in pairs if not _recently_logged(t["id"], p[0], days)]
        if not fresh:
            return "Das ist alles schon eingetragen."
        for t, p in fresh:
            svc.log_completion(t["id"], p[0], days)
        by: dict[int, tuple[dict, list[str]]] = {}
        for t, p in fresh:
            by.setdefault(t["id"], (t, []))[1].append(p[1])
        points = [int(t.get("points") or 1) for t, _ in fresh]
        if len(by) == 1:
            t, names = next(iter(by.values()))
            return f"{head} {t['name']} für {_and(names)}, {'je ' if len(names) > 1 else ''}{_pts(points[0])}."
        what = _and([t["name"] + " für " + _and(n) for t, n in by.values()])
        return f"{head} {what}, {_pts(sum(points))}."
    task = match_task(low, tasks)
    if not task and _HOUSEWORK.search(text) and len(same := _ambiguous(text, tasks)) > 1:
        return f"Das passt zu mehreren Hausaufgaben: {' oder '.join(f'„{n}“' for n in same[:4])}. Sag zum Beispiel: Trag mir {same[0]} ein."
    if not task and _HOUSEWORK.search(text) and len(same) == 1:
        return f"Sehr schön, danke dir! Punkte gibt es hier nur für „{same[0]}“."
    if not task:
        return "Sehr schön, danke dir! Eine passende Hausaufgabe gibt es dafür nicht, deshalb gibt es keine Punkte." if _HOUSEWORK.search(text) and not _similar(low, tasks) else None
    named = _named_person(low, persons)
    if stranger:            # nicht der sprechenden Person gutschreiben
        return f"Für wen soll ich „{task['name']}“ eintragen? Diese Person kenne ich nicht, eintragen kann ich nur für {_and([v[1] for v in persons.values()])}." if persons else None
    if named:
        pid, who = named
    elif speaker and speaker.strip().lower() in persons:
        pid, who = persons[speaker.strip().lower()]
    else:
        return (f"Für wen soll ich „{task['name']}“ eintragen? "
                f"Sag zum Beispiel: Max hat {task['name']} erledigt.")
    if _recently_logged(task["id"], pid, days):
        return f"„{task['name']}“ ist für {who} {f'{day} ' if day in ('gestern', 'vorgestern') and days else ''}schon eingetragen."
    svc.log_completion(task["id"], pid, days)
    total = _week_points(svc, pid)
    pts = int(task.get("points") or 1)
    tail = f" Diese Woche sind das {_pts(total)}." if total > pts and not days else ""
    return f"{head} {task['name']} für {who}, {_pts(pts)}.{tail}"


def _handle(ctx: SkillContext):
    try:
        return handle_text(ctx.message or ctx.captured, ctx.person_name), None
    except Exception as exc:  # noqa: BLE001
        from app.audit.service import AuditService
        AuditService().log_warn(source="skills.chores", message=f"{type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="chores", reason="core_direct_answer",
              can_handle=lambda ctx: _enabled(), handle=_handle)
