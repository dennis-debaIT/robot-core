"""
Home Assistant Provider — Kalender und Gerätestatus.

Liest Umgebungsvariablen:
  ROBOT_HA_URL       z.B. http://192.168.1.246:8123
  ROBOT_HA_TOKEN     Long-Lived Access Token (empfohlen)
  ROBOT_HA_USERNAME  (veraltet, wird ignoriert)
  ROBOT_HA_PASSWORD  (veraltet, wird ignoriert)
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

from app.services import http_pool
from app.services.homeassistant_runtime_config_service import HomeAssistantRuntimeConfigService

_DE_WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
_DE_MONTHS   = ["Januar", "Februar", "März", "April", "Mai", "Juni",
                 "Juli", "August", "September", "Oktober", "November", "Dezember"]


def _de_date(dt: datetime) -> str:
    return f"{_DE_WEEKDAYS[dt.weekday()]}, {dt.day:02d}. {_DE_MONTHS[dt.month - 1]}"


class HomeAssistantProvider:
    def __init__(self, base_url: str | None = None, token: str | None = None) -> None:
        runtime = HomeAssistantRuntimeConfigService.to_public_payload()
        self._base_url: str = base_url or runtime["base_url"]
        self._token: str | None = token or runtime["token"] or None

    # ── Auth ────────────────────────────────────────────────

    def _get(self, path: str) -> Any | None:
        if not self._token:
            return None
        from app.services.health_service import mark_attempt, mark_success
        mark_attempt("ha")
        url = f"{self._base_url}/api{path}"
        try:
            # Keep-Alive-Pool statt einer neuen Verbindung pro Abfrage
            # (Display-Polling erzeugte sonst hunderte Verbindungen pro Minute)
            _, _, raw = http_pool.request(
                "GET", url, None,
                {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"},
                timeout=8,
            )
            result = json.loads(raw.decode())
            mark_success("ha")
            return result
        except Exception as exc:
            from app.audit.service import AuditService
            AuditService().log_warn(source="homeassistant", message=f"HA-API GET fehlgeschlagen ({path}): {type(exc).__name__}: {exc}")
            return None

    def _post(self, path: str, payload: Any) -> Any | None:
        if not self._token:
            return None
        url = f"{self._base_url}/api{path}"
        try:
            data = json.dumps(payload).encode()
            _, _, raw = http_pool.request(
                "POST", url, data,
                {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"},
                timeout=15,
            )
            text = raw.decode()
            return json.loads(text) if text.strip() else None      # /template ohne Treffer liefert nichts
        except Exception as exc:
            from app.audit.service import AuditService
            AuditService().log_warn(source="homeassistant", message=f"HA-API POST fehlgeschlagen ({path}): {type(exc).__name__}: {exc}")
            return None

    # ── Lichtsteuerung ───────────────────────────────────────

    def get_lights(self) -> list[dict]:
        """Alle Licht- und Schalter-Entities + Gruppen mit aktuellem Status."""
        states = self._get("/states")
        if not isinstance(states, list):
            return []
        lights = []
        robots = tuple(f"{s['entity_id'].split('.', 1)[1].split('_')[0]}_" for s in states if str(s.get("entity_id") or "").startswith(("vacuum.", "lawn_mower.")))
        for s in states:
            eid = s.get("entity_id", "")
            is_light  = eid.startswith("light.")
            is_switch = eid.startswith("switch.")
            if not is_light and not is_switch:
                continue
            # Kamera/Sicherheits/Roboter-Switches ausschließen (keine Lichtsteuerung)
            _SWITCH_EXCLUDE = (
                "ring", "camera", "doorbell",
                "motion_detection", "bewegungserkennung",
                "siren", "alarm", "chime", "live_ansicht",
                # ring-mqtt Switches
                "ding_sound", "motion_sound", "motion_warning",
                "event_stream", "live_stream", "snooze",
                # Roboter: allgemeine Wörter, die Namen im Haus kommen aus ihren Entitäten
                "landroid", "worx", "mower", "vacuum", "robot",
            )
            if is_switch and (any(kw in eid.lower() for kw in _SWITCH_EXCLUDE) or f"{eid.split('.', 1)[-1]}_".startswith(robots)):
                continue
            attrs = s.get("attributes", {})
            members = attrs.get("entity_id")  # Nur bei Gruppen vorhanden
            brightness = attrs.get("brightness") if is_light else None
            color_modes = attrs.get("supported_color_modes", [])
            lights.append({
                "entity_id": eid,
                "name": attrs.get("friendly_name", eid.split(".", 1)[-1]),
                "state": s.get("state", "off"),
                "brightness_pct": round(brightness / 255 * 100) if brightness else 0,
                "is_group": isinstance(members, list),
                "members": members if isinstance(members, list) else [],
                "supports_brightness": is_light and "brightness" in attrs,
                "supports_color": is_light and any(m in color_modes for m in ("hs", "rgb", "xy", "rgbw", "rgbww")),
                "supports_color_temp": is_light and "color_temp" in color_modes,
                "color_mode": attrs.get("color_mode"),
                "rgb_color": attrs.get("rgb_color"),
                "color_temp": attrs.get("color_temp"),
                "color_temp_kelvin": attrs.get("color_temp_kelvin"),
                "min_mireds": attrs.get("min_mireds"),
                "max_mireds": attrs.get("max_mireds"),
                "min_color_temp_kelvin": attrs.get("min_color_temp_kelvin"),
                "max_color_temp_kelvin": attrs.get("max_color_temp_kelvin"),
            })
        # Gruppen zuerst, dann Einzellampen alphabetisch
        lights.sort(key=lambda x: (not x["is_group"], x["name"].lower()))
        from app.modules.lights import warm
        return warm.decorate(lights)

    _LIGHT_CMD = re.compile(
        r"\b(?:schalte?|mach[e]?|dreh[e]?|tu[e]?|dimm[e]?|stell[e]?)\b.{0,60}\b(?:licht(?:er)?|lampe[n]?|aus|ein|an)\b"
        r"|\b(?:licht(?:er)?|lampe[n]?)\b.{0,40}\b(?:an|ein|aus|\d+\s*(?:prozent\b|%))"
        r"|\ball[e]?\s+(?:licht(?:er)?|lampe[n]?|aus|an|ein)\b"
        r"|\b(?:licht(?:er)?|lampe[n]?)\s+(?:aus|an|ein)\b"
        r"|\b(?:alles?|alle)\s+(?:aus|an|ein)\b",
        re.IGNORECASE | re.DOTALL,
    )
    _BRIGHTNESS_RE = re.compile(r"(\d+)\s*(?:%|prozent)", re.IGNORECASE)

    # Farbnamen → RGB-Werte (None = Farbtemperatur)
    _COLOR_MAP: dict[str, tuple | str] = {
        "rot":           (255, 0, 0),
        "grün":          (0, 200, 0),
        "blau":          (0, 0, 255),
        "gelb":          (255, 220, 0),
        "orange":        (255, 140, 0),
        "lila":          (150, 0, 200),
        "violett":       (148, 0, 211),
        "pink":          (255, 80, 160),
        "magenta":       (255, 0, 200),
        "türkis":        (0, 200, 200),
        "cyan":          (0, 200, 220),
        "weiß":          (255, 255, 255),
        "warm":          "warm",
        "warmweiß":      "warm",
        "gemütlich":     "warm",
        "kalt":          "cool",
        "kaltweiß":      "cool",
        "tageslichtweiß":"cool",
        "neutral":       "neutral",
    }
    _COLOR_RE = re.compile(
        r"\b(rot|grün|blau|gelb|orange|lila|violett|pink|magenta|türkis|cyan|weiß"
        r"|warm(?:weiß)?|gemütlich|kalt(?:weiß)?|tageslichtweiß|neutral)\b",
        re.IGNORECASE,
    )

    _LIGHT_STOP = frozenset({
        "schalte", "schalten", "mach", "mache", "machen", "dreh", "drehe",
        "stell", "stelle", "dimm", "dimme", "bitte", "mal", "doch", "auch",
        "das", "die", "der", "den", "dem", "eine", "einen", "einem",
        "im", "in", "von", "zu", "bei", "mit", "auf", "uhr",
        "licht", "lichter", "lampe", "lampen", "ein", "an", "aus",
        "prozent", "hell", "heller", "dunkler", "wärmer", "kälter", "kühler", "etwas", "bisschen", "dimmen", "alle", "alles", "gesamt",
        "und", "sowie", "außerdem",
        "ausschalten", "einschalten", "anschalten", "anmachen", "ausmachen", "abschalten",
        "eingeschaltet", "ausgeschaltet", "immer", "wieder", "gerade", "jetzt", "noch", "lass", "lasse",
        "kannst", "du", "dir", "mir", "uns", "gerne", "super", "wäre", "das", "dort", "hier",
    })

    @staticmethod
    def _word_hits_name(word: str, name: str) -> bool:
        """Wort passt auf ein Namenswort (ganz oder als Anfang) — nicht irgendwo mittendrin:
        „immer“ darf nicht „Arbeitszimmer“ treffen (Probelauf 21.12.)."""
        for tok in re.findall(r"[a-zäöüß0-9]+", (name or "").lower()):
            if word == tok or (len(word) >= 4 and (tok.startswith(word) or (len(tok) >= 4 and word.startswith(tok)))):
                return True
        return False

    def _find_lights(self, seg: str, lights: list) -> list[dict]:
        """Alle in einem Satzteil genannten Lampen/Gruppen („Flur … Tresenlicht auch aus“).
        Je Wort die passende Gruppe, sonst Einzellampe."""
        words = [w for w in re.findall(r"[A-Za-zÄÖÜäöüß]{3,}", seg.lower())
                 if w not in self._LIGHT_STOP and w not in self._COLOR_MAP]
        out: list[dict] = []
        for w in words:
            for pool in ([l for l in lights if l["is_group"]], [l for l in lights if not l["is_group"]]):
                hits = [l for l in pool if self._word_hits_name(w, l["name"])]
                if hits:
                    best = min(hits, key=lambda l: len(l["name"] or ""))   # „Flur“ vor „Flur1“
                    if best not in out:
                        out.append(best)
                    break
        return out

    _LIGHT_BUT = re.compile(r"\b(?:außer|ausser|bis\s+auf)\b")
    _ROOM_WORD = re.compile(r"\b(?:im|in\s+der|in\s+dem|auf\s+(?:der|dem)|am)\s+((?:gäste|bade?|schlaf|kinder|wohn|ess|arbeits|spiel|hobby)(?:zimmer|bad)|bad|gästewc|wc|klo|küche|waschküche|keller|büro|garage|garten|dachboden|treppenhaus|terrasse|balkon|flur|diele|hauswirtschaftsraum)\b")
    # „lass … so / wie es ist / in Ruhe“; „Lasso“ und „lassen“ am Ende sind Hörfehler davon. „lass an“ und „lass aus“ schalten.
    _LEAVE_ALONE = re.compile(r"\blass(?:e|en)?\b(?=.*\b(?:so|wie\s+(?:es|sie|er)\s+(?:ist|sind)|in\s+ruhe)\b)|\b(?:so|wie\s+(?:es|sie|er)\s+(?:ist|sind)|in\s+ruhe)\s+lassen\b|\blasso\b|(?<!an )(?<!aus )\blass\s+so\b|(?<!an )(?<!aus )(?<!an)(?<!aus)\blassen\W*$")
    _LIGHT_EXCEPT = re.compile(r"\b(?:außer|ausser|bis\s+auf|aber|ohne|lass|lasse|lassen)\b(?P<rest>.*)$")

    def _extract_light_settings(self, seg: str) -> dict:
        """Extrahiert Helligkeit, Farbe und Aktion aus einem Segment."""
        bri = self._BRIGHTNESS_RE.search(seg)
        brightness_pct = min(100, int(bri.group(1))) if bri else None
        seg = re.sub(r"\bnicht\s+(?:mehr\s+)?(?:ganz\s+)?(?:so|zu)\s+(hell|grell|dunkel)\b", lambda m: "heller" if m[1] == "dunkel" else "dunkler", seg)
        seg = re.sub(r"\b(?:(?:etwas|bisschen)\s+)?(wärmer|kälter|kühler)\w*\b", lambda m: "warm" if m[1] == "wärmer" else "kalt", seg)      # „Mach das Licht wärmer“
        way = re.search(r"\b(heller|dunkler|runter\s*dimmen)\b", seg) or re.search(r"\b(dimm\w*)\b", seg)      # „Dimm das Licht“ schaltete nur ein
        size = 0
        if way:
            size = 50 if re.search(r"\b(?:viel|deutlich)\s+(?:heller|dunkler)\b", seg) else 15 if re.search(r"\b(?:bisschen|wenig|minimal|tick)\b", seg) else 25
            if brightness_pct and not re.search(r"\bauf\s+\d", seg):      # „10 Prozent dunkler“ stellte auf 10 Prozent
                size, brightness_pct = brightness_pct, None
        cm = self._COLOR_RE.search(seg)
        color_name = cm.group(1).lower() if cm else None
        color_value = self._COLOR_MAP.get(color_name) if color_name else None
        is_off = bool(re.search(r"\b(aus|ausschalten|ausmachen|abschalten)\b", seg)) \
                 or brightness_pct == 0
        is_on = bool(re.search(r"\b(ein|an|einschalten|anmachen|anschalten)\b", seg)) \
                or (brightness_pct and brightness_pct > 0) or color_value is not None
        return {
            "brightness_pct": brightness_pct,
            "color_name": color_name,
            "color_value": color_value,
            "is_off": is_off,
            "is_on": is_on,
            # „etwas dunkler“ ist kein Einschaltbefehl
            "step": 0 if brightness_pct or is_off or not way else size if way.group(1) == "heller" else -size,
        }

    def _build_svc_data(self, settings: dict, target: dict) -> tuple[str, dict, str]:
        """Gibt (service, svc_data, action_label) zurück."""
        s = settings
        is_off, is_on = s["is_off"], s["is_on"]
        brightness_pct, color_name, color_value = s["brightness_pct"], s["color_name"], s["color_value"]
        service = "turn_off" if is_off else "turn_on"
        data: dict = {}
        action_parts: list[str] = []
        domain = target["entity_id"].split(".")[0]
        if s.get("step") and domain == "light" and str(target.get("state")).lower() == "on":
            now = int(target.get("brightness_pct") or 0)
            if s["step"] < 0 and now and now + s["step"] < 1:      # Home Assistant schaltet sonst ganz aus
                less = max(1, now // 2)
                return "turn_on", {"brightness_pct": less}, f"auf {less}%"
            return "turn_on", {"brightness_step_pct": s["step"]}, ("viel " if abs(s["step"]) >= 50 else "etwas ") + ("dunkler" if s["step"] < 0 else "heller")
        if is_off:                          # Helligkeit oder Farbe zusammen mit „aus“ lehnt Home Assistant ganz ab
            return service, data, "aus"
        if is_on and brightness_pct and domain == "light" and target.get("supports_brightness"):
            data["brightness_pct"] = brightness_pct
            action_parts.append(f"{brightness_pct}%")
        if is_on and color_name in ("warm", "warmweiß") and domain == "light" and not s.get("every"):
            from app.modules.lights import warm
            if mine := warm.data_for(target["entity_id"]):      # so hat der Haushalt Warmweiß für diese Lampe eingestellt
                mine["brightness_pct"] = brightness_pct or mine["brightness_pct"]
                return service, mine, f"auf warmweiß, {mine['brightness_pct']}%"
        if color_name == "weiß" and not target.get("supports_color"):
            color_value = "neutral"
        white = isinstance(color_value, str) and target.get("supports_color_temp")      # Lampen, die nur warm und kalt können
        if is_on and color_value is not None and domain == "light" and (target.get("supports_color") or white):
            if isinstance(color_value, tuple):
                data["rgb_color"] = list(color_value)
                action_parts.append(color_name or "")
            elif color_value == "warm":
                data["color_temp_kelvin"] = 2700
                action_parts.append("warmweiß")
            elif color_value == "cool":
                data["color_temp_kelvin"] = 6000
                action_parts.append("kaltweiß")
            elif color_value == "neutral":
                data["color_temp_kelvin"] = 4000
                action_parts.append("neutralweiß")
            if "color_temp_kelvin" in data:
                low, high = target.get("min_color_temp_kelvin") or 0, target.get("max_color_temp_kelvin") or 99999
                data["color_temp_kelvin"] = max(low, min(high, data["color_temp_kelvin"]))
        if action_parts:
            label = "auf " + ", ".join(action_parts)
        elif color_name and not is_off:
            label = "an, die Farbe lässt sich dort nicht ändern"
        else:
            label = "an"
        return service, data, label

    _WISH_END = re.compile(r"\b\d{1,3}\s*(?:%|prozent\b)|\b(?:aus|ein|an(?!\s+(?:der|dem|den)\b))(?:schalten|machen)?\b")

    def _split_wishes(self, seg: str, lights: list[dict]) -> list[str]:
        """„im Flur auf 1 % das Tresenlicht aus“ → zwei Wünsche. Gesprochen fehlt das Komma oft."""
        out, start = [], 0
        for m in self._WISH_END.finditer(seg):
            head, tail = seg[start:m.end()], seg[m.end():]
            if self._WISH_END.search(tail) and self._find_lights(head, lights) and self._find_lights(tail, lights):
                out.append(head.strip())
                start = m.end()
        return out + [seg[start:].strip()]

    def _send_lights(self, calls: list[tuple[str, str, dict]], lights: list[dict]) -> list[str]:
        """Schickt die Befehle ab und nennt die Lampen, bei denen es nicht geklappt hat."""
        names = {l["entity_id"]: " ".join(str(l["name"]).split()) for l in lights}
        return [names.get(data["entity_id"], data["entity_id"]) for domain, service, data in calls
                if self.call_service(domain, service, data) is False]

    @staticmethod
    def _not_reached(failed: list[str]) -> str:
        if not failed:
            return ""
        return f"Bei {' und '.join(failed[:4])} hat es nicht geklappt, Home Assistant hat den Befehl nicht bestätigt."

    def floor_state(self, query: str, lights: list[dict]) -> str | None:
        """„Ist oben noch Licht an?“ — ``None``, wenn nicht nach einer ganzen Etage gefragt ist."""
        from app.modules.floors import service as F
        floors = F.pick(query, names=[l["name"] for l in lights])
        if floors is None or self._find_lights(F.strip(query.lower()), lights):
            return None
        rows = F.on_floor(lights, floors)
        if not rows:
            return F.missing(query, "kein Licht")
        where = F.spoken(query)
        on = [" ".join(str(l["name"]).split()) for l in rows if str(l.get("state")).lower() == "on"]
        return f"{where[0].upper()}{where[1:]} ist noch an: {', '.join(on[:6])}." if on else f"{where[0].upper()}{where[1:]} sind alle Lichter aus."

    def _whole_floor(self, query: str, floors: list[str], lights: list[dict], settings: dict, keep: list[dict]) -> str | None:
        """„Unten alles aus“, auch „außer in der Küche“."""
        from app.modules.floors import service as F
        from app.services import light_memory
        if not settings["is_on"] and not settings["is_off"] and not settings.get("step"):
            return None
        rows = F.on_floor(lights, floors)
        if not rows:
            return F.missing(query, "kein Licht")
        targets = [l for l in rows if l not in keep]
        if settings["brightness_pct"] or settings["color_name"]:      # „auf 30 Prozent“ darf keine Steckdose einschalten
            targets = [l for l in targets if l["entity_id"].startswith("light.")]
        if settings.get("step") or re.search(r"\bdimm", query) and any(str(l.get("state")).lower() == "on" for l in targets):
            # heller/dunkler gilt nur, was schon brennt
            targets = [l for l in targets if str(l.get("state")).lower() == "on"]
        where = F.spoken(query)
        where = where[0].upper() + where[1:]
        if not targets:
            return f"{where} brennt gerade kein Licht."
        light_memory.remember(targets, lights, step=bool(settings.get("step")))
        said, calls = "", []
        for t in targets:
            service, data, label = self._build_svc_data(settings, t)
            said = label if len(label) > len(said) else said
            calls.append((t["entity_id"].split(".")[0], service, {"entity_id": t["entity_id"], **data}))
        failed = self._send_lights(calls, lights)
        if len(failed) == len(calls):
            return self._not_reached(failed)
        out = f"{where} alle Lichter {said}" + (", außer " + " und ".join(str(k["name"]).strip() for k in keep) if keep else "") + "."
        if settings["is_off"]:
            known = F.light_floors(lights)
            inside = {str(m) for l in lights if l.get("is_group") for m in l.get("members") or []}
            left = [str(l["name"]).strip() for l in lights if l.get("is_group") and not known[l["entity_id"]][0]
                    and l["entity_id"] not in inside and str(l.get("state")).lower() == "on"]
            if left:
                out += f" Noch an und keiner Etage zugeordnet: {', '.join(left[:4])}."
        return f"{out} {self._not_reached(failed)}".strip()

    def execute_light_command(self, query: str) -> str | None:
        """
        Lichtsteuerung per Sprache.
        Unterstützt: ein/aus, Helligkeit, Farben, alle Lichter, Raumname,
        Einzellampen und Multi-Target in einem Satz.
        """
        from app.services.light_words import amounts
        query = amounts(query)
        if not self._LIGHT_CMD.search(query):
            return None

        q = query.lower()
        lights = self.get_lights()
        if not lights:
            return None                 # sonst hieß es „Alle Lichter aus.“, obwohl es keine gibt

        # „Stehlampe aus und das Wohnzimmer lass so“ schaltete auch das Wohnzimmer aus (27.12.2026)
        clauses = [c for c in re.split(r",\s*|\s+und\s+", q) if c.strip()]
        kept = [c for c in clauses if self._LEAVE_ALONE.search(c)]
        if kept:
            names = [l["name"] for c in kept for l in self._find_lights(self._LEAVE_ALONE.sub(" ", c), lights)]
            rest = [c for c in clauses if c not in kept]
            done = self.execute_light_command(("" if "licht" in " ".join(rest) else "licht ") + " und ".join(rest)) if rest else ""
            if done is None or not names:
                return None if not done else done
            return f"{done} {' und '.join(names)} {'bleibt' if len(names) == 1 else 'bleiben'} so.".strip()

        from app.modules.floors import service as F
        floors = F.pick(q, names=[l["name"] for l in lights])
        if floors is not None:
            parts = [p for p in re.split(r"\s*(?:,|\bund\b)\s*", q) if p]
            acts = [re.findall(r"\b(aus|an|ein)(?:schalten|machen)?\b", p) for p in parts]
            if len({w == "aus" for a in acts for w in a}) > 1:       # „unten aus und oben an“: jede Hälfte für sich
                if len(parts) > 1 and all(len(a) == 1 for a in acts) and all(F.pick(p) for p in parts):
                    said = [self.execute_light_command(p if "licht" in p else f"licht {p}") for p in parts]
                    return " ".join(s for s in said if s) or None
                return "Das waren mir zwei Wünsche auf einmal. Sag sie mir bitte nacheinander."
            exc = self._LIGHT_BUT.search(q)
            head, tail = (q[:exc.start()], q[exc.end():]) if exc else (q, "")
            here = F.pick(head)
            if here is None:                          # „alle Lichter aus außer oben“
                rest = F.on_floor(lights, floors)
                if not rest:
                    return F.missing(q, "kein Licht")
                everything = [l for l in lights if l["is_group"]] or lights
                others = [l for l in everything if l not in rest]
                settings = self._extract_light_settings(head + " " + F.strip(tail))
                if not (settings["is_on"] or settings["is_off"]) or not others:
                    return None
                service, data, label = self._build_svc_data({**settings, "every": True}, others[0])
                from app.services import light_memory
                light_memory.remember(others, lights)
                failed = self._send_lights([(t["entity_id"].split(".")[0], service, {
                    "entity_id": t["entity_id"], **(data if t["entity_id"].startswith("light.") else {})}) for t in others], lights)
                if len(failed) == len(others):
                    return self._not_reached(failed)
                return f"Alle Lichter {label}, nur {F.spoken(tail)} nicht. {self._not_reached(failed)}".strip()
            keep = self._find_lights(F.strip(tail), lights) if tail else []
            if tail and not keep:
                return None                           # Ausnahme nicht verstanden → lieber nichts schalten
            if not self._find_lights(F.strip(head), lights):
                return self._whole_floor(q, floors, lights, self._extract_light_settings(q), keep)

        # "alle Lichter" — vor Multi-Split prüfen
        # „überall aus außer im Flur“ schaltete sonst nur den Flur aus
        if floors is None and (re.search(r"\b(all[e]?s?|gesamt\w*|überall|sämtliche)\b", q) or self._LIGHT_BUT.search(q)):
            s = self._extract_light_settings(q)
            if not s["is_on"] and not s["is_off"]:
                return None
            targets = [l for l in lights if l["is_group"]] or lights
            exc = self._LIGHT_EXCEPT.search(q)
            keep = self._find_lights(exc.group("rest"), lights) if exc else []
            if exc and not keep:
                return None   # Ausnahme nicht verstanden → lieber nicht alles schalten
            keep_names = [str(k["name"]).lower() for k in keep]
            targets = [t for t in targets if t not in keep
                       and not any(self._word_hits_name(n, t["name"]) for n in keep_names)]
            service, data, label = self._build_svc_data({**s, "every": True}, targets[0] if targets else {})
            from app.services import light_memory
            light_memory.remember(targets, lights)
            failed = self._send_lights([(t["entity_id"].split(".")[0], service, {"entity_id": t["entity_id"], **data}) for t in targets], lights)
            if failed and len(failed) == len(targets):
                return self._not_reached(failed)
            but = ", außer " + " und ".join(k["name"] for k in keep) if keep else ""
            return f"Alle Lichter {label}{but}. {self._not_reached(failed)}".strip()

        # Multi-Target: Komma oder "und" zwischen Räumen
        raw_segments = [w for p in re.split(r",\s*|\s+und\s+", q) if p.strip() for w in self._split_wishes(p.strip(), lights)]

        # Globale Aktion aus dem Gesamtsatz (für Segmente ohne explizite Angabe)
        global_settings = self._extract_light_settings(q)
        global_is_off = global_settings["is_off"]
        global_is_on  = global_settings["is_on"] or (not global_is_off)

        results: list[str] = []
        unknown: list[str] = []
        spoken: dict[str, str] = {}
        changed: list[dict] = []
        calls: list[tuple[str, str, dict]] = []
        wishes = [self._extract_light_settings(seg) for seg in raw_segments]
        for i, seg in enumerate(raw_segments):
            s = wishes[i]
            if not s["is_on"] and not s["is_off"] and not s["brightness_pct"]:
                # „im Wohnzimmer und Esszimmer auf 100%“: Das Wohnzimmer ging nur an
                then = next((w for w in wishes[i + 1:] if w["is_on"] or w["is_off"] or w["brightness_pct"]), None)
                if then and then["brightness_pct"] and not then["is_off"]:
                    s = {**s, "is_on": True, "brightness_pct": then["brightness_pct"]}
            # Aktion aus globalem Kontext erben wenn Segment selbst keine hat
            if not s["is_on"] and not s["is_off"]:
                s["is_off"] = global_is_off
                s["is_on"]  = global_is_on
            if not s["is_on"] and not s["is_off"]:
                continue
            if not s.get("step") and not s["brightness_pct"]:
                s["step"] = global_settings.get("step", 0)
            pool, spot = lights, floors and (F.pick(seg) or floors)
            if spot:                                  # „Flur oben“: nur dort suchen, und wo keine Etage bekannt ist
                where = F.light_floors(lights)
                pool = [l for l in lights if where[l["entity_id"]][0] in spot] or [l for l in lights if not where[l["entity_id"]][0]]
                pool += [l for l in lights if not where[l["entity_id"]][0] and l not in pool]
                seg = F.strip(seg)
                if not self._find_lights(seg, pool) and (hit := self._find_lights(seg, lights)):
                    results.append(f"{hit[0]['name']} gibt es {F.spoken(q)} nicht")
                    continue
            found = self._find_lights(seg, pool)
            if not found and (m := self._ROOM_WORD.search(seg)):
                unknown.append(m.group(1))            # „im Flur aus und das im Bad auch“: Das Bad fiel stillschweigend weg
            for target in found:
                if s.get("step", 0) < 0 and str(target.get("state")).lower() != "on":
                    results.append(f"{target['name']} ist schon aus")
                    continue
                service, data, label = self._build_svc_data(s, target)
                sd = {"entity_id": target["entity_id"]}
                sd.update(data)
                calls.append((target["entity_id"].split(".")[0], service, sd))
                changed.append(target)
                results.append(f"{target['name']} {label}")
                spoken[results[-1]] = target["entity_id"]

        if calls:
            from app.services import light_memory
            light_memory.remember(changed, lights, step=bool(global_settings.get("step")))      # für „wieder wie vorher“
            bad = [c[2]["entity_id"] for c in calls if self._send_lights([c], lights)]
            failed = [" ".join(str(l["name"]).split()) for l in lights if l["entity_id"] in bad]
            results = [r for r in results if spoken.get(r) not in bad]
            if failed and not results:
                return self._not_reached(failed)
        else:
            failed = []
        if not results:
            return None
        miss = f" Ein Licht für {' und '.join(w.capitalize() for w in unknown)} kenne ich nicht." if unknown else ""
        if failed:
            return f"Lichter gesetzt: {', '.join(results)}. {self._not_reached(failed)}{miss}"
        if len(results) == 1:
            return (f"Licht {' '.join(results[0].split())}." if calls or not floors else f"{results[0]}.") + miss
        return "Lichter gesetzt: " + ", ".join(results) + "." + miss

    def call_service(self, domain: str, service: str, data: dict) -> bool:
        """Ruft einen HA-Service auf (z.B. light.turn_on)."""
        return self.call_service_detail(domain, service, data)[0]

    def call_service_detail(self, domain: str, service: str, data: dict) -> tuple[bool, str, str]:
        """Wie call_service, sagt aber auch, WARUM es nicht geklappt hat:
        (ok, art, detail) mit art "" | "no_token" | "timeout" | "http" | "connection"."""
        if not self._token:
            return False, "no_token", ""
        from app.services import switch_log
        switch_log.record(domain, service, data)
        url = f"{self._base_url}/api/services/{domain}/{service}"
        slow = service == "reload_config_entry"         # antwortet erst, wenn das Gerät wieder da ist
        try:
            body = json.dumps(data).encode()
            status, _, _ = http_pool.request(
                "POST", url, body,
                {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"},
                timeout=40 if slow else 8,
            )
            if status in (200, 201):
                return True, "", ""
            return False, "http", f"HTTP {status}"
        except Exception as exc:
            from app.audit.service import AuditService
            if not (slow and isinstance(exc, TimeoutError)):      # ob es half, prüft der Aufrufer
                AuditService().log_warn(source="homeassistant", message=f"HA-Service-Aufruf fehlgeschlagen ({domain}.{service}): {type(exc).__name__}: {exc}")
            if isinstance(exc, http_pool.HTTPError):
                text = (exc.body or b"").decode("utf-8", "replace").strip()
                try:
                    msg = json.loads(text).get("message") or text
                except Exception:  # noqa: BLE001
                    msg = text
                return False, "http", f"HTTP {exc.code}" + (f": {str(msg)[:200]}" if msg else "")
            if isinstance(exc, TimeoutError) or "timed out" in str(exc).lower():
                return False, "timeout", str(exc)[:200]
            return False, "connection", f"{type(exc).__name__}: {str(exc)[:200]}"

    def get_config_entries(self) -> list[dict] | None:
        """Eingerichtete Integrationen (HA-Konfigurationseinträge) mit Zustand.
        None, wenn HA nicht erreichbar ist oder der Zugang fehlt."""
        if not self._token:
            return None
        try:
            _, _, raw = http_pool.request(
                "GET", f"{self._base_url}/api/config/config_entries/entry", None,
                {"Authorization": f"Bearer {self._token}"}, timeout=8,
            )
            data = json.loads(raw.decode())
        except Exception as exc:  # noqa: BLE001
            from app.audit.service import AuditService
            AuditService().log_warn(source="homeassistant", message=f"HA-Integrationsliste nicht abrufbar: {type(exc).__name__}: {exc}")
            return None
        return data if isinstance(data, list) else None

    _LOG_EXC_RE = re.compile(r"^\s*([A-Za-z_][\w.]*(?:Error|Exception))\b:?\s*(.*)$")

    def recent_log_error(self, keyword: str, max_age_s: int = 300) -> str:
        """Letzte Fehlermeldung zu `keyword` (z.B. "dreame") aus dem HA-Log der
        letzten Minuten — z.B. "TypeError: ... unexpected keyword argument ...".
        HA gibt bei Integrationsfehlern per REST nur "500" zurück; der echte
        Grund steht nur im Log. Leer, wenn nichts Passendes gefunden wurde."""
        if not self._token:
            return ""
        raw = b""
        # HA OS: Protokoll über den Supervisor (/api/error_log gibt dort 404);
        # sonst (HA Container/Core) das klassische error_log.
        for path, extra in (("/api/hassio/core/logs", {"Accept": "text/plain", "Range": "entries=:-600:"}),
                            ("/api/error_log", {})):
            try:
                _, _, raw = http_pool.request(
                    "GET", f"{self._base_url}{path}", None,
                    {"Authorization": f"Bearer {self._token}", **extra}, timeout=8,
                )
                break
            except Exception:  # noqa: BLE001
                raw = b""
        if not raw:
            return ""
        text = re.sub(r"\x1b\[[0-9;]*m", "", raw.decode("utf-8", "replace"))   # Farbcodes
        lines = text.replace("\x1b", "").splitlines()[-600:]
        kw = keyword.lower()
        now = datetime.now()
        for i in range(len(lines) - 1, -1, -1):
            line = lines[i]
            if " ERROR " not in line or kw not in line.lower():
                continue
            try:
                ts = datetime.strptime(line[:19], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue
            if abs((now - ts).total_seconds()) > max_age_s:
                return ""
            # Traceback folgt: die letzte Ausnahme-Zeile davor nehmen, die nicht
            # selbst wieder ein neuer Log-Eintrag ist.
            exc_line = ""
            for nxt in lines[i + 1:i + 80]:
                if re.match(r"^\d{4}-\d{2}-\d{2} ", nxt):
                    break
                m = self._LOG_EXC_RE.match(nxt)
                if m:
                    exc_line = f"{m.group(1).rsplit('.', 1)[-1]}: {m.group(2)}".strip().rstrip(":")
            if exc_line:
                return exc_line[:240]
            msg = line.split(" ERROR ", 1)[1]
            msg = re.sub(r"^\([^)]*\)\s*", "", msg)            # "(MainThread) "
            msg = re.sub(r"^\[[^\]]*\]\s*", "", msg)          # "[custom_components.x] "
            return msg.strip()[:240]
        return ""

    # ── Search-Provider Interface ────────────────────────────

    _CALENDAR_PATTERN = re.compile(
        r"\b(was\s+liegt\s+(heute|morgen|diese\s+woche)?\s*an"
        r"|liegt\s+(?:\w+\s+){0,5}an\b"
        r"|was\s+(?:haben\s+wir|passiert|ist|steht)\s+(?:heute|morgen|diese\s+woche|am\s+wochenende)"
        r"|steht\s+(?:\w+\s+){0,5}an\b"
        r"|ansteh\w+"                              # "ansteht", "anstehend", "anstehen"
        r"|(?:\w+\s+){0,3}(?:heute|morgen)\s+(?:\w+\s+){0,3}an(?=\W*$|\s+termin)"
        r"|anstehende?\s+termine?"
        r"|(?:meine\s+)?termine?(?:\s+(?:heute|morgen|diese\s+woche))?"
        r"|kalender|verabredung|geburtstag(?=\s+(?:heute|morgen|diese\s+woche))"
        r"|was\s+(?:gibt\s+es|gibt'?s|kommt)\s+(?:heute|morgen|diese\s+woche|als\s+nächstes)"
        r"|nächste[rn]?\s+termin"
        r"|hab(?:e)?\s+ich\s+(?:heute|morgen|diese\s+woche)\s+(?:etwas|was|einen?\s+termin))\b",
        re.IGNORECASE,
    )

    # Eintragen/Löschen kann die Vorlage nicht — das macht das Sprachmodell mit Werkzeug,
    # statt nur die Terminliste vorzulesen (Probelauf 21.12.)
    _CALENDAR_WRITE = re.compile(r"\b(?:erstell\w*|anleg\w*|leg\w*\s+(?:\w+\s+){0,4}an|trag\w*\s+(?:\w+\s+){0,6}ein"
                                 r"|\w*eintrag\w*|lösch\w*|entfern\w*|verschieb\w*|änder\w*|neue[nr]?\s+termin)\b",
                                 re.IGNORECASE)
    _CALENDAR_NOT_ME = re.compile(r"\b(?:wann\s+(?:hat|wurde|ist)\s+(?!\s*(?:ich|wir|mein))\w+.{0,30}geburtstag"
                                  r"|im\s+internet|wer\s+hat\s+am|(?:wie\s+lange|seit\s+wann)\s+(?:war|ist|lief|läuft|brannte|brennt)"
                                  r"|(?:licht|lampe|fernseher|heizung)\w*\s+(?:heute\s+)?an)\b", re.IGNORECASE)
    _WEEKDAYS = ("montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag")

    def can_handle(self, query: str) -> bool:
        if self._CALENDAR_WRITE.search(query) or self._CALENDAR_NOT_ME.search(query):
            return False
        return bool(self._CALENDAR_PATTERN.search(query))

    def search(self, query: str) -> dict[str, Any] | None:
        """Liefert Kalendereinträge aus HA als Suchkontext für den LLM —
        kurz und auf den gefragten Zeitraum (heute / morgen / Woche)."""
        selected = None
        try:
            from app.services.integration_config_service import IntegrationConfigService
            cal_cfg = IntegrationConfigService().get_config().get("calendar") or {}
            selected = [c for c in (cal_cfg.get("selected_calendars") or []) if c] or None
        except Exception:  # noqa: BLE001
            pass
        q = query.lower()
        # „übermorgen“ läuft wie ein genannter Wochentag, nur mit eigener Überschrift
        after_next = bool(re.search(r"\bübermorgen\b", q))
        if after_next:
            from datetime import date, timedelta
            q = re.sub(r"\bübermorgen\b", self._WEEKDAYS[(date.today() + timedelta(days=2)).weekday()], q)
        next_week = bool(re.search(r"\b(?:nächste\w?|kommende\w?)\s+woche\b", q))
        data = self.get_display_data(days=14, selected_calendars=selected) if next_week \
            else self.get_display_data(selected_calendars=selected)
        if not data:
            return None

        days = data.get("days", [])
        date_str = data.get("date", "heute")
        period = self._period_snippet(days, q, next_week)
        if period:
            snippet, chosen = period
            card = None
            try:
                from app.search.providers.cards import calendar_card
                card = calendar_card(chosen, "week")
            except Exception:  # noqa: BLE001 — Karte ist Beiwerk
                pass
            return {"snippet": snippet, "title": f"Kalender {date_str}", "url": f"{self._base_url}/lovelace",
                    "is_stable": False, "provider": "calendar", "focus": "week", "card": card}

        focus_tomorrow = bool(re.search(r"\bmorgen\b", q))
        focus_week = bool(re.search(r"\bwoche\b|\bwochenende\b|\bnächsten\s+tage", q))
        focus = "tomorrow" if focus_tomorrow else ("week" if focus_week else "today")
        wd = next((w for w in self._WEEKDAYS if re.search(rf"\b{w}\b", q)), None)
        if wd and not focus_tomorrow and not re.search(r"\bheute\b", q):
            # „Welche Termine habe ich am Samstag?“ — nur dieser Tag (in den nächsten 7 Tagen)
            day = next((d for d in days if str(d.get("weekday") or "").lower() == wd), None)
            label = "Übermorgen" if after_next else f"Am {wd[:1].upper()}{wd[1:]}"
            snippet = (self.calendar_snippet([{**day, "label": "heute"}], "today").replace("Heute:", f"{label}:", 1)
                       if day else f"{label} sind keine Termine eingetragen.")
            if day and snippet.startswith("Heute stehen"):
                snippet = f"{label} sind keine Termine eingetragen."
        else:
            snippet = self.calendar_snippet(days, focus)
        card = None
        try:
            from app.search.providers.cards import calendar_card
            card = calendar_card(days, focus)
        except Exception:  # noqa: BLE001 — Karte ist Beiwerk
            pass

        return {
            "snippet": snippet,
            "title": f"Kalender {date_str}",
            "url": f"{self._base_url}/lovelace",
            "is_stable": False,
            "provider": "calendar",
            "focus": focus,
            "card": card,
        }

    @classmethod
    def _period_snippet(cls, days: list[dict], q: str, next_week: bool) -> tuple[str, list[dict]] | None:
        """„am Wochenende“ → nur Samstag und Sonntag, „nächste Woche“ → nur die Kalenderwoche danach."""
        from datetime import date, timedelta
        weekend = "wochenende" in q
        if not (weekend or next_week):
            return None
        today = date.today()
        monday = today - timedelta(days=today.weekday())
        if next_week:
            first, last = monday + timedelta(days=7), monday + timedelta(days=13)
            name = "Nächste Woche"
        else:
            first, last = max(today, monday + timedelta(days=5)), monday + timedelta(days=6)
            name = "Am Wochenende"
        chosen = [{**d, "label": d.get("weekday") or d.get("label")} for d in days
                  if first.isoformat() <= str(d.get("date_key") or "") <= last.isoformat()]
        text = cls.calendar_snippet(chosen, "week", max_week_days=7) if chosen else ""
        if not text or text.startswith("In den nächsten Tagen"):
            return f"{name} sind keine Termine eingetragen.", chosen
        return f"{name}: {text}", chosen

    @staticmethod
    def calendar_snippet(days: list[dict], focus: str = "today", max_week_days: int = 5) -> str:
        """Kurze Kalender-Antwort: 'Heute: 07:00–12:00 Kurs, 20:00 Radio.'"""
        from app.services.summary_service import spoken_title  # "A | B" → "A, B" (wird vorgelesen)

        def items(day: dict) -> str:
            out = []
            seen = set()
            for ev in day.get("events") or []:
                title = spoken_title(str(ev.get("title") or "").strip())
                t = str(ev.get("time") or "")
                allday = not t or t.lower() in ("ganztags", "allday", "all day", "00:00")
                key = (title.lower(), "" if allday else t)
                if not title or key in seen:
                    continue
                seen.add(key)
                if allday:
                    out.append(f"ganztägig {title}")
                else:
                    end = f"–{ev['end_time']}" if ev.get("end_time") else ""
                    out.append(f"{t}{end} {title}")
            return ", ".join(out)

        by_label = {str(d.get("label") or "").lower(): d for d in days}
        today, tomorrow = by_label.get("heute"), by_label.get("morgen")
        if focus == "tomorrow":
            text = items(tomorrow) if tomorrow else ""
            return f"Morgen: {text}." if text else "Morgen sind keine Termine eingetragen."
        if focus == "week":
            parts = []
            for d in days:
                text = items(d)
                if text:
                    parts.append(f"{d.get('label')}: {text}")
                if len(parts) >= max_week_days:
                    break
            return ". ".join(parts) + "." if parts else "In den nächsten Tagen sind keine Termine eingetragen."
        text = items(today) if today else ""
        snippet = f"Heute: {text}." if text else "Heute stehen keine Termine an."
        tom = items(tomorrow) if tomorrow else ""
        if tom:
            snippet += f" Morgen: {tom}."
        return snippet

    # ── Kraftstoffpreise (Tankerkönig via HA) ────────────────

    def get_fuel_prices(self) -> dict[str, Any] | None:
        """
        Liest Kraftstoffpreise aus HA-Sensoren (Tankerkönig-Integration).
        Sucht automatisch nach Sensoren mit 'diesel', 'e10', 'super' im Entity-ID
        oder 'tankerkoenig' und numerischem State mit Einheit €/L.
        """
        states = self._get("/states")
        if not isinstance(states, list):
            return None

        _FUEL_KEYWORDS = {
            "diesel", "e10", "e5", "super", "benzin", "lpg", "autogas",
            "adblue", "ad_blue", "tankerkoenig", "tanke",
        }
        _FUEL_TYPES = {
            "diesel": "Diesel",
            "e10":    "E10",
            "e5":     "E5",
            "lpg":    "LPG",
            "autogas": "LPG",
            "adblue": "AdBlue",
            "ad_blue": "AdBlue",
            "super":  "Super",
            "benzin": "Benzin",
        }

        entries: list[dict] = []
        for state in states:
            entity_id = (state.get("entity_id") or "").lower()
            attrs = state.get("attributes") or {}
            unit = (attrs.get("unit_of_measurement") or "").lower()
            name = attrs.get("friendly_name") or entity_id

            # Filter: Preis-Sensor mit €/L Einheit oder bekanntem Keyword
            has_keyword = any(kw in entity_id for kw in _FUEL_KEYWORDS)
            has_unit = "€" in unit or "eur" in unit
            if not (has_keyword or has_unit):
                continue

            raw = state.get("state", "")
            try:
                price = round(float(raw), 3)
            except (ValueError, TypeError):
                continue
            if price <= 0 or price > 5.0:  # Plausibilitätscheck
                continue

            # Kraftstofftyp erkennen
            fuel_type = "Kraftstoff"
            for key, label in _FUEL_TYPES.items():
                if key in entity_id or key in name.lower():
                    fuel_type = label
                    break

            entries.append({
                "entity_id": entity_id,
                "name": name,
                "fuel_type": fuel_type,
                "price": price,
                "unit": "€/L",
                "last_changed": state.get("last_changed", ""),
            })

        if not entries:
            return None

        # Nach Kraftstofftyp gruppieren, dann nach Preis sortieren
        grouped: dict[str, list[dict]] = {}
        for e in entries:
            grouped.setdefault(e["fuel_type"], []).append(e)
        for lst in grouped.values():
            lst.sort(key=lambda x: x["price"])

        # Diesel bevorzugt anzeigen
        diesel = grouped.get("Diesel", [])
        cheapest_diesel = diesel[0] if diesel else None

        return {
            "grouped": grouped,
            "diesel": diesel,
            "cheapest_diesel": cheapest_diesel,
            "updated_at": (cheapest_diesel or (diesel[0] if diesel else entries[0])).get("last_changed", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
        }

    # ── Kalender ─────────────────────────────────────────────

    def list_calendars(self) -> list[dict]:
        result = self._get("/calendars")
        return result if isinstance(result, list) else []

    _WASTE_WORDS = ("abfall", "müll", "mull", "waste", "tonne", "entsorgung")

    @classmethod
    def is_waste_calendar(cls, cal: dict, waste_entity: str = "") -> bool:
        """Müll-/Abfuhrkalender? (eigener Abfall-Bereich, nicht im normalen Kalender)"""
        entity = str(cal.get("entity_id") or "")
        if waste_entity and entity == waste_entity:
            return True
        text = f"{entity} {cal.get('name') or ''}".lower()
        return any(w in text for w in cls._WASTE_WORDS)

    def _filter_calendars(self, calendars: list[dict], selected: list[str] | None,
                          exclude: list[str] | None) -> list[dict]:
        """Auswahl anwenden; Müllkalender fallen raus, außer sie sind
        ausdrücklich gewählt (z. B. vom Abfall-Bereich selbst)."""
        if selected:
            calendars = [c for c in calendars if c.get("entity_id") in selected]
        if exclude:
            calendars = [c for c in calendars if c.get("entity_id") not in exclude]
        waste_entity = ""
        try:
            from app.services.integration_config_service import IntegrationConfigService
            waste_entity = str(((IntegrationConfigService().get_config().get("waste") or {})
                                .get("calendar_entity")) or "").strip()
        except Exception:  # noqa: BLE001
            pass
        chosen = set(selected or [])
        return [c for c in calendars
                if c.get("entity_id") in chosen or not self.is_waste_calendar(c, waste_entity)]

    def get_events_upcoming(self, days: int = 7, selected_calendars: list[str] | None = None,
                            exclude_calendars: list[str] | None = None) -> list[dict]:
        # last_fetch_ok: False, wenn HA nicht (vollständig) geantwortet hat —
        # dann ist eine leere Liste kein „keine Termine", sondern ein Aussetzer.
        self.last_fetch_ok = False
        calendars = self.list_calendars()
        if not calendars:
            return []
        self.last_fetch_ok = True
        calendars = self._filter_calendars(calendars, selected_calendars, exclude_calendars)
        if not calendars:
            return []

        now   = datetime.now(timezone.utc)
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end   = start + timedelta(days=days)
        fmt   = "%Y-%m-%dT%H:%M:%S"

        all_events: list[dict] = []
        for cal in calendars:
            entity = cal.get("entity_id", "")
            if not entity:
                continue
            params = urllib.parse.urlencode({
                "start": start.strftime(fmt),
                "end":   end.strftime(fmt),
            })
            data = self._get(f"/calendars/{entity}?{params}")
            if not isinstance(data, list):
                self.last_fetch_ok = False
                continue
            for ev in data:
                ev["_calendar"] = cal.get("name", entity)
                ev["_entity_id"] = entity
                all_events.append(ev)

        def sort_key(ev: dict) -> str:
            s = ev.get("start", {})
            return s.get("dateTime", s.get("date", ""))

        all_events.sort(key=sort_key)
        return all_events

    def get_month_events(self, year: int, month: int, selected_calendars: list[str] | None = None,
                         exclude_calendars: list[str] | None = None) -> list[dict]:
        """Alle Ereignisse eines Kalendermonats."""
        import calendar as _cal
        calendars = self.list_calendars()
        if not calendars:
            return []
        calendars = self._filter_calendars(calendars, selected_calendars, exclude_calendars)
        if not calendars:
            return []
        last_day = _cal.monthrange(year, month)[1]
        start = datetime(year, month, 1, tzinfo=timezone.utc)
        end   = datetime(year, month, last_day, 23, 59, 59, tzinfo=timezone.utc)
        fmt   = "%Y-%m-%dT%H:%M:%S"
        all_events: list[dict] = []
        for cal in calendars:
            entity = cal.get("entity_id", "")
            if not entity:
                continue
            params = urllib.parse.urlencode({"start": start.strftime(fmt), "end": end.strftime(fmt)})
            data = self._get(f"/calendars/{entity}?{params}")
            if not isinstance(data, list):
                continue
            for ev in data:
                ev["_calendar"] = cal.get("name", entity)
                ev["_entity_id"] = entity
                all_events.append(ev)
        return all_events

    def get_display_data(self, days: int = 7, selected_calendars: list[str] | None = None,
                         exclude_calendars: list[str] | None = None) -> dict[str, Any] | None:
        """Strukturierte Kalender-Daten für Display-Ausgabe."""
        events    = self.get_events_upcoming(days=days, selected_calendars=selected_calendars,
                                             exclude_calendars=exclude_calendars)
        from app.modules.calendar.events import features, ref
        known     = features() if events else {}
        now_local = datetime.now()
        today     = now_local.date()
        tomorrow  = today + timedelta(days=1)

        next_event: dict | None = None
        days_dict: dict[str, dict] = {}

        for ev in events:
            start_raw = ev.get("start", {})
            is_allday = "date" in start_raw and "dateTime" not in start_raw

            if is_allday:
                date_str = start_raw.get("date", "")[:10]
                try:
                    ev_date = datetime.strptime(date_str, "%Y-%m-%d").date()
                except Exception:
                    continue
                start_str = "Ganztags"
            else:
                try:
                    dt_str = start_raw["dateTime"][:19]
                    dt     = datetime.fromisoformat(dt_str)
                    ev_date   = dt.date()
                    start_str = dt.strftime("%H:%M")
                    if dt > now_local and next_event is None:
                        next_event = {
                            "time":     start_str,
                            "title":    ev.get("summary", "–"),
                            "location": ev.get("location") or "",
                            "description": ev.get("description") or "",
                            "calendar": ev.get("_calendar", ""),
                            **ref(ev, ev.get("_entity_id", ""), known),
                            "start":    start_raw.get("dateTime") or "",
                            "end":      (ev.get("end") or {}).get("dateTime") or (ev.get("end") or {}).get("date") or "",
                            "weekday":  _DE_WEEKDAYS[dt.weekday()],
                            "date":     f"{dt.day:02d}. {_DE_MONTHS[dt.month - 1]}",
                        }
                except Exception:
                    continue

            # Vorbei? Nicht mehr zeigen. HA liefert alles, was in den Abfragezeitraum
            # hineinreicht — z.B. eine Feier Sa 10:30 bis So 00:30 noch den ganzen Sonntag.
            # Läuft ein Termin von früher noch, steht er unter „Heute".
            end_raw0 = ev.get("end") or {}
            try:
                if is_allday:
                    end_day = datetime.strptime(str(end_raw0.get("date") or "")[:10], "%Y-%m-%d").date()
                    if end_day <= today:          # Ende ist exklusiv
                        continue
                elif end_raw0.get("dateTime"):
                    end_dt0 = datetime.fromisoformat(end_raw0["dateTime"][:19])
                    if end_dt0 <= now_local:
                        continue
                    if ev_date < today:
                        start_str = f"bis {end_dt0:%H:%M}" if end_dt0.date() == today else "läuft"
            except (ValueError, TypeError):
                pass
            if ev_date < today:
                ev_date = today

            date_key = ev_date.isoformat()
            if date_key not in days_dict:
                if ev_date == today:
                    label = "Heute"
                elif ev_date == tomorrow:
                    label = "Morgen"
                else:
                    label = _DE_WEEKDAYS[ev_date.weekday()]
                days_dict[date_key] = {
                    "date_key": date_key,
                    "label":    label,
                    "date":     f"{ev_date.day:02d}. {_DE_MONTHS[ev_date.month - 1]}",
                    "weekday":  _DE_WEEKDAYS[ev_date.weekday()],
                    "events":   [],
                }

            # Endzeit
            end_raw = ev.get("end", {})
            end_str = ""
            if not is_allday and "dateTime" in end_raw:
                try:
                    end_dt = datetime.fromisoformat(end_raw["dateTime"][:19])
                    end_str = end_dt.strftime("%H:%M")
                except Exception:
                    pass

            days_dict[date_key]["events"].append({
                "time":        start_str,
                "end_time":    end_str,
                "title":       ev.get("summary", "–"),
                "location":    ev.get("location") or "",
                "description": ev.get("description") or "",
                "calendar":    ev.get("_calendar", ""),
                "is_allday":   is_allday,
                **ref(ev, ev.get("_entity_id", ""), known),
                # Rohwerte für das Detail-Popup (mehrtägig: echtes Ende)
                "start":       start_raw.get("dateTime") or start_raw.get("date") or "",
                "end":         end_raw.get("dateTime") or end_raw.get("date") or "",
            })

        days = [days_dict[k] for k in sorted(days_dict.keys())]
        total = sum(len(d["events"]) for d in days)

        return {
            "date":        _de_date(now_local),
            "days":        days,
            "next_event":  next_event,
            "total_count": total,
        }

    # ── PV Statistiken ──────────────────────────────────────────

    def get_state(self, entity_id: str) -> dict | None:
        return self._get(f"/states/{entity_id}")

    async def get_pv_statistics(
        self,
        statistic_ids: list[str],
        start: datetime,
        end: datetime,
        period: str,
        types: list[str],
    ) -> dict[str, list[dict]]:
        """Liefert HA-Langzeitstatistiken über die WebSocket-API (kein REST-Äquivalent)."""
        if not self._token:
            return {}
        from app.services.ha_websocket_service import get_statistics_during_period
        return await get_statistics_during_period(
            self._base_url, self._token, statistic_ids,
            start.isoformat(), end.isoformat(), period, types,
        )

    def get_history_many(self, entity_ids: list[str], start: datetime, end: datetime,
                         chunk_hours: int = 24) -> dict[str, list[dict]]:
        """Wie get_history, aber mehrere Sensoren mit einer Abfrage je Zeitstück."""
        fmt = "%Y-%m-%dT%H:%M:%S%z"
        out: dict[str, list[dict]] = {e: [] for e in entity_ids}
        chunk_start = start
        while chunk_start < end:
            chunk_end = min(chunk_start + timedelta(hours=chunk_hours), end)
            params = urllib.parse.urlencode({
                "filter_entity_id": ",".join(entity_ids),
                "end_time": chunk_end.strftime(fmt),
                "no_attributes": "true",
            })
            result = self._get(f"/history/period/{chunk_start.strftime(fmt)}?{params}")
            for rows in result if isinstance(result, list) else []:
                eid = rows[0].get("entity_id") if isinstance(rows, list) and rows else None
                if eid in out:
                    out[eid].extend(rows)
            chunk_start = chunk_end
        return out

    def get_history(self, entity_id: str, start: datetime, end: datetime, chunk_hours: int = 2) -> list[dict]:
        """Rohe Zustandshistorie eines Sensors — in chunk_hours-Chunks um Truncation zu vermeiden."""
        fmt = "%Y-%m-%dT%H:%M:%S%z"
        all_states: list[dict] = []
        chunk_start = start
        while chunk_start < end:
            chunk_end = min(chunk_start + timedelta(hours=chunk_hours), end)
            params = urllib.parse.urlencode({
                "filter_entity_id": entity_id,
                "end_time": chunk_end.strftime(fmt),
                "no_attributes": "true",
            })
            path = f"/history/period/{chunk_start.strftime(fmt)}?{params}"
            result = self._get(path)
            if isinstance(result, list) and result:
                chunk = result[0] if isinstance(result[0], list) else result
                all_states.extend(chunk)
            chunk_start = chunk_end
        return all_states

    # ── Kameras (Ring) ──────────────────────────────────────────

    @staticmethod
    def _norm_cam_name(name: str) -> str:
        return (
            name.replace("ä", "a")
                .replace("ö", "o")
                .replace("ü", "u")
                .replace("ß", "ss")
        )

    @staticmethod
    def _match_info_sensor(cam_name: str, info_sensors: dict[str, str]) -> str | None:
        """Findet den passenden Info-Sensor per Longest-Prefix-Match.

        camera.garten_live_ansicht → cam_name="garten_live_ansicht"
        Keys sortiert nach Länge (längster zuerst): ["garten", ...]
        "garten_live_ansicht".startswith("garten") → info_sensors["garten"]
        """
        for key in sorted(info_sensors, key=len, reverse=True):
            if cam_name == key or cam_name.startswith(key + "_"):
                return info_sensors[key]
        return None

    def get_cameras(self) -> list[dict]:
        """Alle camera.* Entities mit MJPEG-Stream- und Snapshot-URL."""
        states = self._get("/states")
        if not isinstance(states, list):
            return []
        # sensor.*_info States indexieren (Ring-Kamera-Info mit lastUpdate)
        info_sensors: dict[str, str] = {}
        for s in states:
            eid = s.get("entity_id", "")
            if eid.startswith("sensor.") and eid.endswith("_info"):
                key = self._norm_cam_name(eid.removeprefix("sensor.").removesuffix("_info"))
                ts = s.get("state", "") or ""
                if ts and ts not in ("unavailable", "unknown", ""):
                    info_sensors[key] = ts
        cameras = []
        for s in states:
            eid = s.get("entity_id", "")
            if not eid.startswith("camera."):
                continue
            attrs  = s.get("attributes", {})
            token  = attrs.get("access_token", "")
            cam_name = self._norm_cam_name(eid.removeprefix("camera."))
            last_update = (
                self._match_info_sensor(cam_name, info_sensors)
                or s.get("last_updated")
                or s.get("last_changed", "")
            )
            cameras.append({
                "entity_id":    eid,
                "name":         attrs.get("friendly_name", eid.split(".", 1)[-1]),
                "state":        s.get("state", "unavailable"),
                "stream_url":   f"{self._base_url}/api/camera_proxy_stream/{eid}?token={token}" if token else None,
                "snapshot_url": f"{self._base_url}/api/camera_proxy/{eid}?token={token}" if token else None,
                "last_changed": last_update,
                "supported_features": attrs.get("supported_features"),
            })
        cameras.sort(key=lambda x: x["name"].lower())
        return cameras

    def get_doorbell_sensors(self) -> list[dict]:
        """Ring Klingel-Sensoren für Echtzeit-Erkennung (ring-mqtt + native Ring Integration)."""
        from app.services.door_events import is_bell
        from app.services.integration_config_service import IntegrationConfigService
        states = self._get("/states")
        if not isinstance(states, list):
            return []
        configs = ((IntegrationConfigService().get_config().get("cameras") or {}).get("camera_configs") or {}).values()
        chosen = {str(c.get("doorbell_sensor") or "") for c in configs}
        result = []
        for s in states:
            eid = s.get("entity_id", "")
            # ganze Wörter: „ding“ steckt auch in „loading“, und dann klingelte es auf dem Display
            if not eid.startswith("binary_sensor.") or eid not in chosen and not is_bell(s):
                continue
            attrs = s.get("attributes", {})
            result.append({
                "entity_id":    eid,
                "name":         attrs.get("friendly_name", eid),
                "state":        s.get("state", "off"),
                "last_changed": s.get("last_changed", ""),
            })
        return result
