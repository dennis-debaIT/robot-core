"""Gutenachtgeschichten mit den Namen aus dem Haus, mit Fortsetzung am nächsten Abend.

Mit Sprachmodell läuft die Geschichte über den normalen Gesprächsweg und wird schon beim Schreiben vorgelesen; hier entsteht nur die
Anweisung dafür. Ohne Sprachmodell gibt es feste Geschichten, in die Namen eingesetzt werden."""
from __future__ import annotations

import random
import re

_I = re.IGNORECASE
MAX_TOKENS = 850
_STORY = re.compile(r"\b(?:\w*geschichten?|märchen)\b", _I)
_TELL = re.compile(r"\b(?:erzähl\w*|lies|les\w*|kennst|noch|hast|denk\w*|erfind\w*|möchte\w*|will|hätte\w*)\b", _I)
_NEXT = re.compile(r"\bfortsetzung\b|\bwie\s+(?:geht|ging)\b.*\bgeschichte\b.*\bweiter\b|\berzähl\w*\b.*\bgeschichte\b.*\bweiter\b|\bgeschichte\s+von\s+gestern\b.*\bweiter\b", _I)
_NOT = re.compile(r"\b(?:geschichte\s+(?:von|der|des)\s+(?:deutschland|europa|stadt|welt|usa)\w*|krankengeschichte|geschichtsunterricht|hausaufgabe\w*|wahre\s+geschichte|liste|termin)\b", _I)


def wanted(text: str) -> bool:
    t = text or ""
    return bool((_STORY.search(t) and _TELL.search(t) or _NEXT.search(t)) and not _NOT.search(t))


def continues(text: str) -> bool:
    return bool(_NEXT.search(text or ""))


def last_story(person: str | None) -> str:
    """Die zuletzt erzählte Geschichte, höchstens zwei Wochen alt."""
    from app.database.db import get_connection
    try:
        with get_connection() as conn:
            rows = conn.execute("SELECT id, message FROM conversation_messages WHERE role='assistant' AND length(message) > 450 AND lower(coalesce(person_name,''))=lower(?) "
                                "AND created_at >= datetime('now','-14 days') ORDER BY id DESC LIMIT 8", (person or "",)).fetchall()
            for r in rows:
                asked = conn.execute("SELECT message FROM conversation_messages WHERE role='user' AND id < ? AND lower(coalesce(person_name,''))=lower(?) ORDER BY id DESC LIMIT 1",
                                     (r["id"], person or "")).fetchone()
                if asked and (wanted(asked["message"]) or re.match(r"\W*(?:bitte\s+)?noch\s+eine", asked["message"], _I)):
                    return str(r["message"])
    except Exception:  # noqa: BLE001 — dann eine neue
        pass
    return ""


def _robot() -> str:
    from app.brain import command_tool
    names = command_tool._robot_names()
    return random.choice(names) if names else ""


def heroes(text: str, person: str | None) -> tuple[list[str], str]:
    """(genannte Personen aus dem Haus, Saugroboter oder „“)"""
    from app.services import household_people
    people = household_people.named(text)
    if not people and person and re.search(r"\b(?:mit|über|von)\s+mir\b|\bich\b.*\b(?:held\w*|hauptrolle|vorkomm\w*)\b", text, _I):
        people = [person]
    return people, _robot()


# Ohne festen Kern reiht das Modell nur Stimmungsbilder aneinander
_PROBLEMS = ("ein kleiner Stern ist vom Himmel gerutscht und findet nicht zurück", "der Mond hat seine Nachtmütze verloren", "ein Igel hat sein Schlaflied vergessen",
             "im Haus fehlt plötzlich ein einzelner Hausschuh, und kleine Spuren führen in den Garten", "eine Schneeflocke möchte nicht schmelzen", "ein Kuscheltier traut sich nicht, die Augen zuzumachen",
             "eine kleine Wolke hat sich verlaufen und hängt über dem Dach fest", "der Wind hat seine Stimme verloren und flüstert nur noch", "eine Eule kann nicht einschlafen, weil es ihr zu hell ist",
             "ein winziger Brief ohne Absender liegt vor der Tür")
_HELPERS = ("eine Maus mit einer Zipfelmütze", "eine schwatzhafte Möwe", "ein sehr höflicher Frosch", "eine alte Schildkröte, die alles ganz langsam sagt", "ein Glühwürmchen, das sich leicht verzählt", "ein Dachs mit einem Koffer")


def instruction(text: str, person: str | None) -> str:
    """Zusatz für das Sprachmodell; leer ohne Lizenz (dann bleibt es bei der kurzen Fassung)."""
    from app.services import premium
    if not wanted(text) and not re.match(r"\W*(?:bitte\s+)?noch\s+eine", text or "", _I) or not premium.has("stories"):
        return ""
    before = last_story(person) if continues(text) else ""
    people, robot = heroes(text, person)
    out = ["\nGESCHICHTE: Erzähl jetzt eine Gutenachtgeschichte zum Vorlesen, 18 bis 24 kurze Sätze, etwa 220 Wörter. Die Regeln zur Länge und das Verbot, etwas zu erfinden, gelten dafür nicht."]
    if before:
        out.append(f"Es ist die Fortsetzung. So ging es zuletzt aus: „…{before[-700:]}“ Knüpfe dort an, mit denselben Figuren und einem neuen kleinen Abenteuer.")
    else:
        if people:
            out.append(f"In der Hauptrolle: {' und '.join(people)}. Rate kein Alter und kein Geschlecht, nenne lieber den Namen.")
        if robot and (not people or re.search(rf"\b{re.escape(robot)}\b|roboter", text, _I) or random.random() < 0.6):
            out.append(f"{'Dabei ist auch' if people else 'Der Held ist'} der kleine Saugroboter {robot}, der hier im Haus wohnt.")
    if not re.search(r"\b(?:über|von\s+(?:einem|einer)|mit\s+(?:einem|einer)|wo|in\s+der)\b", text, _I):
        out.append(f"Darum geht es: {random.choice(_PROBLEMS)}. Unterwegs hilft {random.choice(_HELPERS)}.")
    out.append("Aufbau: Im zweiten Satz ist das Problem schon da. Dann ein Versuch, der lustig schiefgeht, dann eine Idee, die klappt. Erst in den letzten drei Sätzen werden alle müde und schlafen ein. In jedem Satz passiert etwas, keine langen Beschreibungen von Himmel, Wind oder Stille. Mindestens fünf Sätze sind wörtliche Rede. Nichts Gruseliges, keine Gewalt, keine Moralpredigt. "
               "Einfache Wörter, kurze Sätze. Beginne sofort mit der Geschichte, ohne Titel und ohne Vorrede, und stelle am Schluss keine Frage.")
    return " ".join(out)


# Feste Geschichten: {k} = Kind oder „ein kleines Mädchen namens Mia“, {r} = Roboter
STORIES = (
    "Es war einmal ein stiller Winterabend, und {k} lag schon im Bett. Da summte es leise im Flur. Es war {r}, der kleine Roboter, und er hatte einen Stern gefunden. „Er ist vom Himmel gerollt“, flüsterte {r}, „und nun findet er nicht zurück.“ "
    "{K} hielt den Stern ganz vorsichtig in den Händen. Er war warm und roch nach Zimt. Zusammen öffneten sie das Fenster. „Du musst nur tief Luft holen“, sagte {k}. Der Stern holte tief Luft, wurde leicht wie eine Feder und schwebte hinaus. "
    "Höher und höher stieg er, bis er wieder an seinem Platz war. Dort blinkte er dreimal, das hieß danke. {R} rollte zufrieden zurück zu seiner Station. {K} kuschelte sich unter die Decke und zählte die Sterne. Schon beim siebten fielen die Augen zu. Gute Nacht.",
    "In einem Haus wie diesem wohnte {r}, ein kleiner Roboter, der jeden Tag die Krümel wegsaugte. Eines Nachts hörte er unter dem Sofa ein leises Schnarchen. Er leuchtete hinein, und da lag eine Maus mit einer winzigen Zipfelmütze. „Pst“, sagte die Maus, „ich träume gerade von Käse.“ "
    "{R} holte {k} dazu, und beide setzten sich auf den Teppich. „Ist dir kalt?“, fragte {k}. Die Maus nickte. Da holte {k} eine alte Socke, und die Maus schlüpfte hinein wie in einen Schlafsack. „So weich habe ich noch nie gelegen“, murmelte sie. "
    "{R} schaltete sein Licht ganz dunkel. Draußen wehte der Wind um das Haus, aber drinnen war es warm. Bald schnarchte die Maus wieder, ganz leise. {K} gähnte, {r} gähnte auch, so gut ein Roboter das eben kann. Und dann schliefen alle drei bis zum Morgen. Gute Nacht.",
    "Weit draußen im Meer stand ein Leuchtturm, und in dieser Nacht durfte {k} auf ihn aufpassen. {R}, der kleine Roboter, war als Helfer dabei. Plötzlich ging das Licht aus. „Oh nein“, sagte {k}, „die Schiffe finden sonst nicht heim.“ "
    "{R} rollte die Wendeltreppe hinauf, Stufe für Stufe, brumm, brumm, brumm. Oben saß eine kleine Möwe genau auf dem Schalter. „Entschuldigung“, sagte sie, „hier ist es so schön warm.“ {K} lachte und legte ihr einen Schal ins Fenster. Die Möwe zog um, und das Licht ging wieder an. "
    "Weit hinten tutete ein Schiff, einmal lang und einmal kurz. Das hieß gute Nacht. Die Wellen rauschten hin und her, hin und her. {K} wurde müde, die Möwe wurde müde, und auch {r} schloss sein kleines Licht. Schlaf gut.",
    "Hinter dem Garten, gleich neben dem alten Apfelbaum, gab es eine Tür, die nur nachts zu sehen war. {K} klopfte dreimal, und {r}, der kleine Roboter, klopfte auch. Dahinter lag ein Wald, in dem die Blätter leise sangen. Ein Igel mit einer Laterne kam ihnen entgegen. „Ich habe mein Schlaflied vergessen“, sagte er traurig. "
    "„Wir helfen dir suchen“, sagte {k}. Sie schauten unter Pilze und hinter Steine. Da begann {r} leise zu summen, so wie jeden Abend auf dem Weg zur Station. „Das ist es!“, rief der Igel. „Genau so ging es!“ Alle summten mit, die Blätter, der Igel und {k}. "
    "Mit jedem Ton wurde der Wald ein bisschen dunkler und ein bisschen weicher. Der Igel rollte sich zusammen, und die Laterne ging von allein aus. {K} und {r} schlichen durch die Tür zurück. Im Bett war es noch warm. Und wer ganz still ist, hört das Lied immer noch. Gute Nacht.",
)
_told: list[int] = []
_cast: dict[str, tuple[str, str]] = {}          # „Wie geht es weiter?“ behält die Figuren


def fixed(text: str, person: str | None) -> str:
    people, robot = heroes(text, person)
    if len(_told) >= len(STORIES):
        del _told[:-1]
    i = random.choice([n for n in range(len(STORIES)) if n not in _told])
    _told.append(i)
    who = (person or "").lower()
    child, robot = _cast.get(who) or ("Mia", robot or "Flitz") if continues(text) else (people[0] if people else "Mia", robot or "Flitz")
    _cast[who] = (child, robot)
    lead = "Das nächste Abenteuer geht so. " if continues(text) else "Genau diese kenne ich nicht, aber hör mal zu. " if re.search(r"\b(?:über|von)\s+(?:einem|einer|ein)\b", text, _I) else ""
    return lead + STORIES[i].replace("{K}", child).replace("{k}", child).replace("{R}", robot).replace("{r}", robot)


def handle(text: str, person: str | None) -> str | None:
    """Nur ohne Sprachmodell; mit Modell erzählt der normale Gesprächsweg."""
    from app.brain import no_llm
    from app.services import premium
    if len(text or "") > 160 or not wanted(text):
        return None
    if premium.has("stories"):
        from . import discover
        discover.note("stories")
    if not no_llm.active():
        return None
    return fixed(text, person) if premium.has("stories") else premium.refusal("stories")
