"""Antwort auf „Was kannst du?“ mit echten Räumen, Robotern und Geräten dieses Haushalts."""
from __future__ import annotations

import random
import re
import time

_ASK = re.compile(r"^\W*(?:hey\s+|hallo\s+)?(?:erika\W+)?(?:und\s+)?(?:sag\s+mal\W+)?(?:"
                  r"was\s+kannst\s+du(?:\s+(?:so|denn|eigentlich|alles|noch|mir|für\s+(?:mich|uns)|hier|machen|tun|überhaupt))*"
                  r"|was\s+kannst\s+du\b.{0,25}\b(?:machen|tun)"
                  r"|(?:wobei|womit|wie)\s+kannst\s+du\s+(?:mir|uns)\s+(?:\w+\s+)?helfen"
                  r"|was\s+hast\s+du\s+(?:so\s+|alles\s+)*drauf|welche\s+(?:befehle|funktionen|fähigkeiten)\b.{0,30}"
                  r"|was\s+(?:kann|darf)\s+ich\s+(?:dich\s+)?(?:alles\s+)?fragen)\W*$", re.IGNORECASE)
_MORE = re.compile(r"^\W*(?:und\s+)?(?:was\s+(?:noch|sonst(?:\s+noch)?)|(?:sonst\s+)?noch\s+(?:was|etwas|mehr)|mehr|weiter)\W*$", re.IGNORECASE)
MORE_S = 300
_told: dict[str, tuple[float, list[str]]] = {}


def examples() -> list[tuple[str, str]]:
    """[(Bereich, Beispielsatz)] — nur, was hier eingerichtet ist."""
    from app.brain.command_tool import _house, _robot_names
    from app.services.integration_config_service import IntegrationConfigService
    cfg = IntegrationConfigService().get_config() or {}
    on = lambda key: bool((cfg.get(key) or {}).get("enabled", True)) if isinstance(cfg.get(key), dict) else False  # noqa: E731
    robots, scenes, cars = _house()
    rooms = [r for _, rs in robots for r in rs]
    out: list[tuple[str, str]] = []
    if on("lights") or "lights" not in cfg:
        lamps = _lamps()
        out.append(("Licht", f"Licht {random.choice(lamps)} auf 30 Prozent" if lamps else "Mach das Licht aus"))
        out.append(("Licht nach Uhrzeit", "Schalte um 22 Uhr das Licht aus"))
    if rooms and (names := _robot_names()):
        out.append(("Saugroboter", f"{random.choice([r for r in rooms])} muss gesaugt werden"))
        out.append(("Saugroboter", f"Schick {random.choice(names)} nach Hause"))
    out += [("Einkaufsliste", "Wir brauchen noch Milch und Eier"), ("Erinnerungen", "Erinnere mich morgen um 8 an die Wäsche"),
            ("Timer", "Stell einen Timer auf 10 Minuten"), ("Notizen", "Schreib dir auf, dass der Monteur Freitag kommt")]
    if on("calendar"):
        out.append(("Kalender", "Was steht am Wochenende an?"))
    if on("weather"):
        out.append(("Wetter", "Brauche ich morgen einen Schirm?"))
    if cars:
        out.append(("Auto", f"Wie weit komme ich noch mit dem {cars[0]}?"))
        out.append(("Auto", f"Sag Bescheid, wenn der {cars[0]} voll ist"))
    if on("pv"):
        out.append(("Strom", "Wie viel Strom haben wir gestern verbraucht?"))
    from app.services import premium
    if on("waste") and premium.has("waste"):
        out.append(("Müll", "Wann kommt die nächste Mülltonne?"))
    if on("radio") or "radio" not in cfg:
        out.append(("Radio", "Spiel Radio Hamburg"))
    if scenes:
        out.append(("Lichtszenen", f"Aktiviere die Szene {scenes[0]}"))
    return out


def _lamps() -> list[str]:
    try:
        from app.search.providers.homeassistant import HomeAssistantProvider
        lights = HomeAssistantProvider().get_lights()
    except Exception:  # noqa: BLE001
        return []
    good = [x for x in lights if re.fullmatch(r"[A-ZÄÖÜ][a-zäöüß]{2,}", str(x.get("name") or ""))]
    return [str(x["name"]) for x in ([x for x in good if x.get("is_group")] or good)]


def answer(person: str | None, text: str) -> str | None:
    key = (person or "").lower()
    at, told = _told.get(key, (0.0, []))
    more = bool(_MORE.match(text or "")) and time.monotonic() - at < MORE_S
    if not more and not _ASK.match(text or ""):
        return None
    pool = [e for e in examples() if not more or e[1] not in told and e[0] not in told]
    random.shuffle(pool)
    picked: list[tuple[str, str]] = []
    for area, line in pool:
        if area not in (a for a, _ in picked):
            picked.append((area, line))
        if len(picked) == 3:
            break
    if not picked:
        _told.pop(key, None)
        return "Das war im Großen und Ganzen alles. Und plaudern kannst du mit mir natürlich auch."
    said = [f"„{line}“" for _, line in picked]
    listed = " oder ".join([", ".join(said[:-1]), said[-1]] if len(said) > 1 else said)
    _told[key] = (time.monotonic(), (told if more else []) + [x for e in picked for x in e])
    if more:
        return f"Du kannst zum Beispiel auch sagen: {listed}."
    areas = list(dict.fromkeys(a for a, _ in picked))
    lead = random.choice(("Ich helfe euch im Haus", "Ich kümmere mich um vieles hier im Haus", "Eine ganze Menge"))
    return f"{lead}, etwa bei {', '.join(areas[:-1])} und {areas[-1]}. Sag zum Beispiel: {listed}. Frag „was noch?“, dann nenne ich dir mehr."
