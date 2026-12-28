"""Werkzeug: Licht schalten (nur die im Admin freigegebenen Lichter)."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from app.brain.tools import Tool, ToolContext


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9äöüß]+", " ", str(s or "").lower()).strip()


def _switch(args: dict[str, Any], ctx: ToolContext) -> str:
    from app.services.integration_config_service import IntegrationConfigService
    from .service import LightService

    from app.integrations.robot_core import RobotCore
    if ctx.user_message and RobotCore._LIGHT_NEGATION.search(ctx.user_message):
        return ("FEHLER: Die Person hat das Schalten verneint („nicht“/„auf keinen Fall“) — nichts geändert. "
                "Bestätige ihr, dass das Licht bleibt, wie es ist.")
    if ctx.user_message and RobotCore._LIGHT_CONDITION.search(ctx.user_message):
        return ("FEHLER: Die Person will das erst unter einer Bedingung („wenn …“) — nicht sofort geschaltet. "
                "Sag ihr, dass Erika Licht nur zu einer Uhrzeit oder „wenn <Saugroboter> fertig ist“ "
                "selbst schalten kann, und dass sie es so formulieren soll.")
    # „Ist irgendwo noch Licht an?“: das Modell schaltete daraufhin alles aus
    if ctx.user_message and re.match(r"^\W*(?:erika\W+)?(?:und\s+)?(?:ist|sind|brennt|brennen|war|waren|welche\w*|wo|wie|warum|wieso|wer|was|hab\w*|leuchtet)\b", ctx.user_message, re.IGNORECASE) \
            and ctx.user_message.rstrip().endswith("?"):
        return "FEHLER: Das war eine Frage, kein Auftrag, nichts geschaltet. Beantworte sie."
    action = str(args.get("aktion") or "").strip().lower()
    service = {"an": "turn_on", "ein": "turn_on", "aus": "turn_off", "umschalten": "toggle"}.get(action)
    if not service:
        return "FEHLER: aktion muss 'an' oder 'aus' sein."
    try:
        brightness = max(0, min(100, int(args["helligkeit_prozent"])))
    except (KeyError, TypeError, ValueError):
        brightness = None
    # „und Wohnzimmer auf 33%“: das Modell rief „umschalten“ mit 33 Prozent auf, die Lampe ging aus (28.12.2026)
    if service == "toggle":
        if brightness is not None:
            service = "turn_on" if brightness else "turn_off"
        elif ctx.user_message and not re.search(r"\b(?:um(?:schalt|ge)\w*|wechsel\w*|toggle\w*)\b", ctx.user_message, re.IGNORECASE):
            return "FEHLER: Es ist nicht klar, ob an oder aus gemeint ist, nichts geschaltet. Frag nach."
    elif service == "turn_on" and brightness == 0:
        service = "turn_off"
    svc = LightService()
    lights = svc.list_lights(IntegrationConfigService().get_config())
    if not lights:
        return "FEHLER: Es sind keine Lichter freigegeben (Admin → Lichter)."
    wanted = args.get("lichter")
    wanted = wanted if isinstance(wanted, list) else [wanted]
    wanted = [_norm(w) for w in wanted if _norm(w)]
    if not wanted:
        return "FEHLER: Welche Lichter? Verfügbar: " + ", ".join(l["name"] for l in lights)
    from app.modules.floors import service as F
    names = [str(l["name"]) for l in lights]
    everything = any(w in {"alle", "alles", "alle lichter"} for w in wanted)
    # „alle“ bei „oben alles aus“ meint nur oben; „oben“ kommt auch als Name an
    floors = F.pick(ctx.user_message or "", names=names) if everything else F.pick(" ".join(wanted), names=names)
    if floors is not None and (everything or not any(F.strip(w) for w in wanted)):
        targets = F.on_floor(lights, floors)
        if not targets:
            return "FEHLER: Auf dieser Etage ist kein Licht eingetragen (Admin → Geräte → Etagen), nichts geändert."
    elif everything:
        # „Es ist so dunkel hier“: das Modell wählte „alle“, obwohl das niemand gesagt hatte
        if service == "turn_on" and ctx.user_message and not re.search(
                r"\b(?:all\w*|überall|ganze\w*|sämtliche\w*|jede\w*|komplett\w*|lichter|lampen|ja|gern\w*|ok\w*|bitte)\b", ctx.user_message, re.IGNORECASE):
            return "FEHLER: Von allen Lichtern war nicht die Rede, nichts geändert. Frag, in welchem Raum das Licht angehen soll."
        targets = [l for l in lights if not l.get("is_group")] or lights
    else:
        targets = []
        for w in wanted:
            exact = [l for l in lights if _norm(l["name"]) == w]
            hits = exact or [l for l in lights if w in _norm(l["name"]) or _norm(l["name"]) in w]
            if not hits:
                return (f"FEHLER: Kein Licht passt zu „{w}“. Verfügbar: "
                        + ", ".join(l["name"] for l in lights))
            targets.extend(h for h in hits if h not in targets)
    done, failed = [], []

    def switch(light: dict[str, Any]) -> bool:
        payload: dict[str, Any] = {"entity_id": light["entity_id"], "service": service}
        if service == "turn_on" and brightness is not None and light.get("supports_brightness"):
            payload["brightness_pct"] = brightness
        try:
            return bool(svc.control_light(payload).get("success"))
        except Exception:  # noqa: BLE001
            return False

    from app.services import light_memory
    light_memory.remember(targets, lights)          # für „wieder wie vorher“
    # Früher nur die ersten zwölf: bei „alle Lichter aus“ blieb der Rest an, ohne dass Erika es sagte
    with ThreadPoolExecutor(max_workers=6) as pool:
        for light, ok in zip(targets, pool.map(switch, targets)):
            (done if ok else failed).append(str(light["name"]).strip())
    if ctx.core is not None and hasattr(ctx.core, "_set_lights_display_intent"):
        ctx.core._set_lights_display_intent()
    verb = {"turn_on": "eingeschaltet", "turn_off": "ausgeschaltet", "toggle": "umgeschaltet"}[service]
    if service == "turn_on" and brightness and all(t.get("supports_brightness") for t in targets):
        verb = f"auf {brightness} Prozent gestellt"
    parts = []
    if done:
        # Es wird vorgelesen: ab fünf Lampen die Anzahl statt aller Namen
        parts.append(f"OK: {verb}: " + (", ".join(done) if len(done) < 5 else f"{len(done)} Lichter"))
    if failed:
        parts.append("FEHLER bei: " + ", ".join(failed))
    return "; ".join(parts) + "."


def tools(config: dict[str, Any]) -> list[Tool]:
    if not (config.get("lights") or {}).get("enabled", True):
        return []
    return [Tool(
        name="licht_schalten", label="Licht schalten",
        description=("Schaltet Lichter im Haus an oder aus. Namen so, wie die Person sie nennt "
                     "(z. B. 'Wohnzimmer', 'Küche'), oder 'alle'. Passt kein Name, kommt die Liste der Lichter zurück."),
        parameters={"properties": {
            "lichter": {"type": "array", "items": {"type": "string"}, "description": "Namen der Lichter oder ['alle']"},
            "aktion": {"type": "string", "enum": ["an", "aus"], "description": "Bei einer Helligkeit immer 'an'"},
            "helligkeit_prozent": {"type": "integer", "description": "Optional 1–100, auch wenn das Licht schon an ist"},
        }},
        required=("lichter", "aktion"), run=_switch,
    )]
