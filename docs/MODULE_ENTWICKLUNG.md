# Module für Erika entwickeln

Diese Anleitung beschreibt, wie ein Funktionsmodul für robot-core gebaut wird,
also z. B. „Waschmaschine fertig“, „Webhooks“ oder „Abfall“. Ein Modul liegt
**komplett in einem Ordner**: Backend, Einstellungen, Hintergrund-Loops und
auch die Oberflächen für Display und Admin. Der Core findet es beim Start
selbst, ohne Änderungen an `main.py`, `content.py`, `IntegrationConfigService`,
`display.html` oder `local-admin.html`.

Teil A ist ein Tutorial zum Mitmachen: das Modul „Hallo Welt“. Im Admin gibst
du einen Text ein, und er erscheint als Widget auf dem Display. Teil B ist das
Nachschlagewerk für alles Weitere.

Gute Vorlagen im Code:

| Modul | Zeigt … |
|---|---|
| `app/modules/waste` | Router, Push-Loop, Konfiguration, Display-Schalter |
| `app/modules/appliances` | Zustandsmaschine mit neustartsicherem Zustand, Ansage über das Sprachmodell |
| `app/modules/webhooks` | eigene API mit Schlüsseln (nur als Hash gespeichert), Ratenlimit |
| `app/modules/chores` | Plus-Modul, das der Community-Build komplett entfernt |
| `app/modules/lights`, `sync` | mehrere Hintergrund-Loops |
| `app/modules/news`, `weather`, `vehicles` | Offline-Stand über `last_good` |

---

# Teil A: Tutorial „Hallo Welt“

Ziel: Im Admin gibt es eine Seite **Erweiterungen → Hallo Welt** mit einem
Schalter und einem Textfeld. Der Text erscheint auf dem Display als Widget,
das du im Layout-Editor links oder rechts platzierst. Änderungen kommen ohne
Neuladen am Display an.

Am Ende sieht der Ordner so aus:

```
backend/app/modules/hallo/
├── __init__.py      # Modulbeschreibung, Einstellungen
├── router.py        # Endpunkt GET /hallo
└── web/
    ├── admin.js     # Admin-Seite
    └── display.js   # Display-Widget
backend/tests/test_hallo.py
```

## Schritt 1: Modulbeschreibung (`__init__.py`)

```python
"""Hallo-Welt-Modul: ein Text aus dem Admin erscheint als Widget auf dem Display."""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .router import router

MAX_LEN = 200


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    section["enabled"] = bool(section.get("enabled", False))
    text = " ".join(str(section.get("text") or "").split())  # Zeilenumbrüche/Mehrfach-Leerzeichen weg
    section["text"] = text[:MAX_LEN] or "Hallo Welt!"
    return section


MODULE = ModuleSpec(
    id="hallo",
    name="Hallo Welt",
    routers=(router,),
    config_defaults={"enabled": False, "text": "Hallo Welt!"},
    normalize_config=normalize_config,
    display_enabled=lambda cfg: bool((cfg.get("hallo") or {}).get("enabled")),
    widgets=(("hallo", "Hallo Welt"),),
)
```

Das passiert damit automatisch:

- **`config_defaults`**: Fehlt `config["hallo"]`, gelten diese Werte.
- **`normalize_config`** läuft bei jedem Lesen und Speichern. Hier wird der
  Text aufgeräumt (keine Zeilenumbrüche, höchstens 200 Zeichen, nie leer).
  Was auch immer der Admin schickt, im Backend kommt nur Sauberes an.
- **`display_enabled`** landet im Display als `_enabledModules.hallo`. Ist er
  `false`, bleibt das Widget leer.
- **`widgets`** macht „Hallo Welt“ im Layout-Editor wählbar
  (Admin → Design → Layout).

## Schritt 2: Endpunkt (`router.py`)

```python
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.services.integration_config_service import IntegrationConfigService

router = APIRouter()


@router.get("/hallo")
def get_hallo() -> dict[str, Any]:
    section = IntegrationConfigService().get_config().get("hallo") or {}
    return {"enabled": bool(section.get("enabled")), "text": section.get("text", "")}
```

Das Display holt sich den Text hier ab. Der Router wird automatisch
eingehängt, weil er in `routers=(router,)` steht.

## Schritt 3: Admin-Seite (`web/admin.js`)

```javascript
// Admin-Seite „Hallo Welt“ (erscheint links unter „Erweiterungen“)
ErikaAdmin.registerPage({
  id: 'hallo',
  title: 'Hallo Welt',
  icon: '👋',
  async render(el) {
    const cfg = await ErikaAdmin.getConfig('hallo');
    const esc = ErikaAdmin.escapeHtml;
    el.innerHTML = `
      <section class="module-card">
        <label style="display:flex;align-items:center;gap:10px;margin-bottom:12px;">
          <input id="hallo-enabled" type="checkbox" style="width:auto;" ${cfg.enabled ? 'checked' : ''}>
          <span>Auf dem Display anzeigen</span>
        </label>
        <label class="field-block">
          <span class="field-label">Text</span>
          <input id="hallo-text" class="field-input" type="text" maxlength="200" value="${esc(cfg.text)}">
        </label>
      </section>
      <div class="stack-actions" style="align-items:center;padding:0 18px 18px;">
        <button type="button" class="primary" id="hallo-save">Speichern</button>
        <span id="hallo-status" style="font-size:0.8rem;color:var(--muted);margin-left:10px;"></span>
      </div>`;
    el.querySelector('#hallo-save').addEventListener('click', async () => {
      const status = el.querySelector('#hallo-status');
      status.textContent = 'Speichere…';
      try {
        const saved = await ErikaAdmin.saveConfig('hallo', {
          enabled: el.querySelector('#hallo-enabled').checked,
          text: el.querySelector('#hallo-text').value,
        });
        el.querySelector('#hallo-text').value = saved.text;   // bereinigt vom Backend
        status.textContent = 'Gespeichert ✓';
      } catch (e) {
        status.textContent = 'Fehler: ' + e.message;
      }
    });
  },
});
```

- `ErikaAdmin.registerPage(...)` legt links in der Seitenleiste unter
  **Erweiterungen** einen Eintrag an. `render(el)` wird bei jedem Klick
  darauf aufgerufen und füllt die Seite.
- `ErikaAdmin.getConfig('hallo')` / `saveConfig('hallo', {...})` lesen bzw.
  speichern `config["hallo"]`. Beim Speichern wird nur dieser Abschnitt
  zusammengeführt, und `normalize_config` räumt auf. Zurück kommt der bereinigte
  Stand.
- **Alles, was vom Backend kommt, mit `ErikaAdmin.escapeHtml(...)` ausgeben.**
  Sonst könnte ein Text wie `<img onerror=…>` im Admin Code ausführen.
- Klassen wie `module-card`, `field-block`, `field-input` und `primary` sind
  die vorhandenen Admin-Stile.

## Schritt 4: Display-Widget (`web/display.js`)

```javascript
// Display-Widget „Hallo Welt“ (im Admin unter Design → Layout platzieren)
ErikaDisplay.registerWidget('hallo', {
  label: 'Hallo Welt',
  module: 'hallo',          // sichtbar nur, wenn display_enabled des Moduls true liefert
  compact: true,            // natürliche Höhe statt Restplatz
  async load() {
    try {
      const r = await fetch('/hallo', { cache: 'no-store' });
      return r.ok ? await r.json() : null;
    } catch {
      return null;
    }
  },
  render(data) {
    if (!data?.text) return '';
    return `<div style="font-size:1.5rem;font-weight:600;padding:10px 0;">👋 ${ErikaDisplay.escapeHtml(data.text)}</div>`;
  },
});
```

- `load()` holt die Daten, `render(data)` liefert das HTML. Das Display ruft
  beides beim Aufbau der Seitenleisten auf, nach jeder Änderung der
  Einstellungen (alle Displays bekommen das über die Konfig-Version mit) und
  regelmäßig.
- `module: 'hallo'` verknüpft das Widget mit dem Schalter aus
  `display_enabled`.
- `compact: true` heißt natürliche Höhe. Mit `false` füllt das Widget den
  Restplatz der Spalte (wie Wetter oder Kalender).
- Auch hier: **Texte immer mit `ErikaDisplay.escapeHtml(...)`.**

## Schritt 5: Test (`backend/tests/test_hallo.py`)

```python
from __future__ import annotations

import importlib

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.modules.hallo import normalize_config


def test_normalize_cleans_text():
    assert normalize_config({}) == {"enabled": False, "text": "Hallo Welt!"}
    c = normalize_config({"enabled": "ja", "text": "  Hallo\n   Familie  " + "x" * 300})
    assert c["enabled"] is True
    assert c["text"].startswith("Hallo Familie x") and len(c["text"]) == 200


def test_endpoint_returns_saved_text(temp_db):
    from app.services.integration_config_service import IntegrationConfigService
    IntegrationConfigService().update_config({"hallo": {"enabled": True, "text": "Moin!"}})
    app = FastAPI()
    app.include_router(importlib.import_module("app.modules.hallo.router").router)
    assert TestClient(app).get("/hallo").json() == {"enabled": True, "text": "Moin!"}
```

`temp_db` gibt dem Test eine eigene, leere Datenbank.

## Schritt 6: Ausprobieren

1. Tests laufen lassen, **auf einem Gerät nur in einer Kopie** (siehe
   Abschnitt 11):
   `ROBOT_CORE_DB_PATH=/tmp/rcx/test.db python -m pytest -q tests/test_hallo.py`
2. Container neu bauen bzw. Backend neu starten. Danach im Protokoll
   nachsehen, ob es eine Meldung „Modul 'hallo' konnte nicht geladen werden“
   gibt. Ein kaputtes Modul wird übersprungen, statt den Core zu stoppen.
3. Admin öffnen → **Erweiterungen → Hallo Welt**: Haken setzen, Text
   eingeben, **Speichern**.
4. Admin → **Design → Layout**: Bei „+ Widget hinzufügen…“ links oder rechts
   **Hallo Welt** wählen, Layout speichern.
5. Das Display zeigt den Text nach wenigen Sekunden, ohne Neuladen. Ein neuer
   Text im Admin erscheint ebenso, und ohne Haken bleibt das Widget leer.

Nicht vergessen: Eintrag in `CHANGELOG.md` und vor dem Push nachfragen, denn
ein Push auf `main` wird nachts an alle Erikas ausgerollt.

---

# Teil B: Nachschlagewerk

## 1. Modul, Skill oder Dienst?

| Du willst … | Dann … |
|---|---|
| eine Funktion mit eigener Konfiguration, eigenen Endpunkten, eigenem Hintergrund-Loop oder Display-/Admin-Bereich | **Modul** in `backend/app/modules/<ordner>/` |
| dass Erika auf einen bestimmten Satz reagiert („Ich habe den Müll rausgebracht“) | **Skill** in `backend/app/skills/NNN_<name>.py` (siehe Abschnitt 9) |
| Logik, die mehrere Module/Skills gemeinsam nutzen (z. B. HA-Zugriff, LLM, Sync-Server-Client) | **Dienst** in `backend/app/services/` |

Ein Modul darf Dienste und Skills nutzen. Dienste, die auch andere Stellen
brauchen (`pv_service`, `liga_service`, `sync_service`, …), bleiben in
`app/services`.

## 2. Ordnerstruktur

```
backend/app/modules/<ordner>/
├── __init__.py   # MODULE = ModuleSpec(...)       — Pflicht
├── router.py     # FastAPI-Endpunkte               — optional
├── loop.py       # Hintergrund-Loop(s)             — optional
├── service.py    # Fachlogik                       — optional
└── web/
    ├── display.js  # Display-Widget(s)             — optional
    └── admin.js    # Admin-Seite                   — optional
```

- Die **ID** (`ModuleSpec.id`) ist kurz, klein geschrieben, ohne Bindestrich.
  Sie ist der Konfig-Schlüssel (`config["<id>"]`), der Display-Schalter
  (`_enabledModules.<id>`) und der Pfad der Oberflächen
  (`/modules/web/<id>/…`). Normalerweise gleich dem Ordnernamen. Ausnahme ist
  `fuel` mit der ID `fuel_prices`, weil der Konfig-Schlüssel älter ist.
- Ordner, die mit `_` beginnen, werden ignoriert.
- Unter `web/` werden **nur** `display.js` und `admin.js` ausgeliefert, alles
  andere ist von außen nicht erreichbar.
- Ein Modul, das beim Import scheitert, wird **übersprungen und im
  Protokoll vermerkt**. Der Core läuft weiter. Trotzdem: Imports schlank
  halten, schwere Abhängigkeiten erst in Funktionen importieren.
- **Zirkuläre Imports vermeiden:** Core-Code (z. B. `IntegrationConfigService`)
  importiert Modulcode nur innerhalb von Funktionen. Beim Import von
  `app.modules.x.service` läuft immer erst `app/modules/x/__init__.py`, und
  das lädt den Router.

## 3. Die Modulbeschreibung (`ModuleSpec`)

Alle Felder außer `id` und `name` sind optional.

| Feld | Wirkung |
|---|---|
| `routers` | werden automatisch in die App eingehängt |
| `loops` | async-Funktionen ohne Pflicht-Argumente; starten beim Hochfahren, werden beim Herunterfahren sauber beendet |
| `config_defaults` | Standardwerte für `config["<id>"]`, wenn der Abschnitt oder einzelne Schlüssel fehlen |
| `normalize_config` | bereinigt `config["<id>"]` beim **Lesen und beim Speichern**; der Rückgabewert ersetzt den Abschnitt |
| `display_enabled` | `config -> bool`; erscheint in `/display/state` als `modules.<id>` und im Display als `_enabledModules.<id>` |
| `widgets` | `(("widget_id", "Bezeichnung"), …)`: Display-Widgets, die im Layout-Editor wählbar sind |
| `context` | `config -> Text oder None`: **eine** Zeile mit den Details für das Lagebild; das Sprachmodell holt sie bei Bedarf über „nachschlagen“ (siehe Abschnitt 9) |
| `highlight` | `config -> Text oder None`: Kurzlage für **jedes** Gespräch, nur Auffälliges oder Dringendes, sonst `None` (siehe Abschnitt 9) |
| `tools` | `config -> [Tool]`: Werkzeuge, mit denen Erika im Gespräch selbst handelt, z. B. Termin eintragen oder Licht schalten (siehe Abschnitt 9) |

## 4. Konfiguration

- **Standardwerte** nur in `config_defaults` pflegen, nicht zusätzlich in
  `IntegrationConfigService.default_config()`.
- **`normalize_config` muss robust sein:** jeden Typ annehmen (Strings aus
  Formularen, `None`, kaputte Listen), nie eine Ausnahme werfen, mehrfach
  hintereinander dasselbe Ergebnis liefern. Zahlen begrenzen, Strings
  `strip()`en, unbekannte Einträge verwerfen.
- `normalize_config` sieht **nur den eigenen Abschnitt**. Übernahmen aus
  anderen Abschnitten (alte Speicherorte) gehören als kleiner, kommentierter
  Block in `IntegrationConfigService.get_config`. Beispiele sind
  `system.weather → weather`, `ev → vehicles.items` und `pv → energy`.
- Beim Speichern (`update_config`) werden **Dicts zusammengeführt, Listen
  ersetzt**. Wer eine Liste (z. B. Geräte) schickt, schickt immer die ganze.
- **Keine Geheimnisse in die Konfiguration.** Sie wird gesichert und kann
  synchronisiert werden. Schlüssel und Tokens gehören in `system_state`, am
  besten nur als Hash (siehe `webhooks/service.py`).
- **Laufzeit-Zustand** (z. B. „Waschmaschine läuft seit …“) nicht in die
  Konfiguration, sondern per `read_state`/`write_state` in `system_state`,
  Schlüssel mit Modul-Präfix (`appliance_state:<geraet>`). So übersteht er
  Neustarts.

Konfiguration lesen:

```python
from app.services.integration_config_service import IntegrationConfigService
section = IntegrationConfigService().get_config().get("beispiel") or {}
```

## 5. Endpunkte (`router.py`)

- Pfade mit dem Modulnamen beginnen (`/beispiel`, `/ha/beispiel/...`), damit
  es keine Überschneidungen gibt.
- Die API im LAN hat **keine Anmeldung**. Endpunkte, die von außerhalb des
  Hauses erreichbar sein sollen, brauchen einen eigenen Schlüssel im Header,
  nicht in der URL, denn URLs landen im Zugriffslog.
- Fehler als `HTTPException` mit verständlicher deutscher `detail`-Meldung.
- Langsame Zugriffe (Home Assistant, Internet) gehören nicht in Endpunkte,
  die das Display alle paar Sekunden abfragt. Dafür Cache oder Loop nutzen.

## 6. Hintergrund-Loops (`loop.py`)

```python
import asyncio

async def beispiel_loop() -> None:
    from app.audit.service import AuditService
    audit = AuditService()
    await asyncio.sleep(60)          # Start versetzt, nicht alle Loops gleichzeitig

    def _tick() -> None:             # blockierende Arbeit im Thread
        try:
            ...
        except Exception as exc:     # noqa: BLE001
            audit.log_error(source="beispiel_loop", message=f"{type(exc).__name__}: {exc}")

    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(30)
```

- **Nie** blockierend im Event-Loop arbeiten (HTTP, Datenbank, HA), immer
  `asyncio.to_thread(...)`.
- Jede Ausnahme abfangen und ins Protokoll schreiben; der Loop darf nicht sterben.
- Erst prüfen, ob das Modul eingeschaltet ist, dann arbeiten.
- Die Logik in eine **reine Funktion** auslagern (Zustand rein, Zustand und
  Ergebnis raus, z. B. `appliances/service.py: step()`). Dann ist sie ohne HA
  und Uhr testbar.

## 7. Display (`web/display.js`)

```javascript
ErikaDisplay.registerWidget('<widget_id>', {
  label: 'Bezeichnung',   // Überschrift der Spalte
  module: '<modul_id>',   // Schalter: _enabledModules.<modul_id>
  compact: true,          // true = natürliche Höhe, false = füllt Restplatz
  async load() { ... },   // Daten holen (Fehler abfangen, null zurückgeben)
  render(data, size) { return '<div>…</div>'; },   // '' = nichts anzeigen
});
```

- Die ID muss in `ModuleSpec.widgets` stehen, sonst lässt der Layout-Editor
  das Widget nicht zu.
- `ErikaDisplay.escapeHtml(text)` für alles, was aus dem Backend kommt.
- Das Display lädt `display.js` einmal beim Start. Nach einem Update lädt
  es sich in einer ruhigen Minute selbst neu.

**Keine eigenen Abfrage-Intervalle.** Das Display fragt im Leerlauf alles,
was regelmäßig gebraucht wird, über **eine** Sammelabfrage ab
(`GET /display/bundle?parts=…`). Widgets werden beim Aufbau der Spalten
geladen. Braucht ein Modul wirklich ein eigenes, regelmäßig abgefragtes Datum:

1. Backend: in `app/api/routers/display_bundle.py` → `_parts()` den Teil
   eintragen (bei Modulen im `try/except ImportError`, wie `pv`).
2. Display: in `frontend/display.html` → `_BUNDLE_PARTS` einen Eintrag mit
   `every` (Vielfaches von 2000 ms), `apply`, ggf. `when` und `single`.

**Offline-Verhalten:** Daten aus dem Internet oder der Cloud über
`app/services/last_good.py` absichern:

```python
from app.services import last_good
last_good.remember("beispiel", daten)                        # nach Erfolg
last_good.mark_failed("beispiel", "Beispiel", "api.beispiel.de", error=str(exc))  # Modul, Ziel
alt = last_good.recall("beispiel", max_age_s=48 * 3600)       # letzter Stand (+ stale, as_of)
```

Das Display zeigt dann den letzten Stand mit „Stand HH:MM Uhr“, und der
Ausfall erscheint im Admin unter „Ausfälle der letzten 30 Tage“. Ab 30 Minuten
Ausfall kommt außerdem ein Push (Modul `outage_alerts`). Dasselbe Modul meldet
Roboter und Kameras, die länger als eine Stunde nicht erreichbar sind (`devices.py`).

## 8. Admin (`web/admin.js`)

```javascript
ErikaAdmin.registerPage({
  id: '<modul_id>', title: 'Titel', icon: '🧩',
  async render(el) { ... },        // füllt die Seite, bei jedem Öffnen
});
await ErikaAdmin.getConfig('<modul_id>');             // config[<modul_id>]
await ErikaAdmin.saveConfig('<modul_id>', {...});     // speichert, liefert bereinigten Stand
ErikaAdmin.escapeHtml(text);
```

- Die Seite erscheint links unter **Erweiterungen**. Die Gruppe ist nur
  sichtbar, wenn mindestens ein Modul eine Admin-Seite hat.
- Vorhandene Stile nutzen: `module-card`, `field-block`, `field-label`,
  `field-input`, Knöpfe `primary`/`secondary`.
- Nützlich: Vorschläge aus Home Assistant anbieten (`<datalist>`, siehe
  `/appliances/candidates`) und eine **Probe-Aktion** („Probe-Ansage“).
- Löschen mit zweitem Klick bestätigen lassen (siehe `whDelete`).

Ältere Module (Lichter, Kalender, News, …) haben ihre Admin-Seiten noch fest
in `local-admin.html`. Neue Module nutzen `web/admin.js`.

## 9. Ansagen, Meldungen, Sprache

**Lagebild fürs Gespräch** (`app/services/situation_service.py`) hat zwei
Stufen, damit nicht jede Anfrage alles mitschickt:

- **Kurzlage** in jedem Gespräch: Datum, Uhrzeit, laufende Timer, Erinnerungen
  der nächsten 12 Stunden und je Modul `ModuleSpec.highlight`, also nur, was
  gerade auffällt oder drängt: Termin in den nächsten 3 Stunden, Müll heute
  oder morgen, Aufgabe fällig, Akku unter 20 %, Roboter putzt. Sonst `None`.
  Aus der Kurzlage gibt Erika von sich aus Hinweise.
- **Details** über das Werkzeug „nachschlagen“: je Modul die volle Zeile aus
  `ModuleSpec.context`, z. B. Wettervorhersage, alle Termine der Woche oder
  das Fahrzeug mit Standort-Adresse. Damit beantwortet Erika „Brauche ich
  morgen einen Schirm?“ oder „Wo ist der Dacia?“. Während des Nachschlagens
  gibt `situation_service.is_lookup()` `True` zurück; ein Modul darf dann
  Aufwändigeres liefern, etwa die Adresse per Geocoding.
- Ist „nachschlagen“ im Admin abgeschaltet, bekommt jedes Gespräch wie früher
  die vollen Zeilen.

Regeln für beide Zeilen (Beispiele: `weather/context.py`,
`calendar/context.py`, `vehicles/context.py`):

- **Schnell:** nur Cache, letzter Stand oder die Funktion hinter einem
  Display-Endpunkt. Die Kurzlage hat zusammen 1,5 s, das Nachschlagen 8 s;
  was länger braucht, fehlt diesmal und wird beim nächsten Mal nachgereicht.
- **Kurz und sachlich:** eine Zeile, höchstens 600 Zeichen, nur Fakten, mit
  Einheit. Keine Beschreibungen, Links, E-Mail-Adressen oder Geheimnisse,
  denn das Sprachmodell kann in der Cloud laufen.
- **Ehrlich:** Fehlen Daten, lieber `None` oder „gerade keine Messwerte“ als
  eine Vermutung. Ein alter Stand wird als solcher benannt.
- Ist das Modul ausgeschaltet, `None` zurückgeben.

Im Admin unter **Erweiterungen → Lagebild & Aktionen** lässt sich das
Lagebild ganz oder je Quelle abschalten. Dort gibt es auch eine Vorschau.

**Aktionen (Werkzeuge):** Das Sprachmodell kann im Gespräch selbst handeln,
egal wie etwas formuliert ist („Wir brauchen noch Milch“, „Denk dran, dass
…“). Ein Modul bietet dafür Werkzeuge an (`ModuleSpec.tools`, Beispiele:
`calendar/tools.py`, `lights/tools.py`, `chores/tools.py`):

```python
from app.brain.tools import Tool, ToolContext

def _run(args: dict, ctx: ToolContext) -> str:
    ...                                   # ctx.person_name, ctx.core
    return "OK: Waschmaschine gestartet."  # oder "FEHLER: …"

def tools(config: dict) -> list[Tool]:
    if not (config.get("beispiel") or {}).get("enabled"):
        return []
    return [Tool(name="beispiel_starten", label="Beispiel starten",
                 description="Wann das Modell das Werkzeug nutzen soll …",
                 parameters={"properties": {"wert": {"type": "string", "description": "…"}}},
                 required=("wert",), run=_run)]
```

- **Jeden Parameter beschreiben.** Ohne Beschreibung füllt das Modell ihn
  öfter falsch aus.
- **Ergebnis als kurzer Satz** mit `OK:` oder `FEHLER:` am Anfang, nie eine
  Ausnahme. Bei `OK` bestätigt Erika mit genau diesem Satz, ohne zweite
  Anfrage, um das Groq-Kontingent zu schonen. Er muss also für sich verständlich
  sein. Bei `FEHLER` bekommt das Modell das Ergebnis und kann nachfragen,
  etwa wenn kein Licht passt: Dann gibt das Werkzeug die verfügbaren Namen
  zurück.
- **Schnell beim Anbieten:** `tools(config)` läuft bei jedem Gespräch, darf
  also nicht Home Assistant fragen. Namen erst beim Ausführen auflösen.
- **Nur, was im Haushalt sicher ist.** Jede Ausführung steht im Protokoll und
  lässt sich im Admin einzeln abschalten.

**Meldung an die Familie** (Glocke, Push, Ansage im Zeitfenster):

```python
from app.services.notification_service import NotificationService
NotificationService().create_manual_notification(text, entity_id="beispiel.x",
                                                 title="Beispiel", quiet=False)
```

`quiet=True` zeigt und pusht nur, ohne Ansage.

**Abwechslungsreiche Formulierungen** über das Sprachmodell, immer mit festem
Rückfalltext:

```python
from app.services import narration
key = "beispiel:geraet"
text = narration.generate(system, prompt, avoid=narration.recent(key)) or "Fester Rückfalltext."
narration.record(key, text)
```

Im Prompt nur Fakten nennen, die stimmen; das Modell soll nichts erfinden.

**Sprachbefehle** als Skill `backend/app/skills/NNN_<name>.py`:

```python
from app.skills.base import Skill, SkillContext

def _handle(ctx: SkillContext):
    return antwort_oder_None, None

SKILL = Skill(name="beispiel", reason="core_direct_answer",
              can_handle=lambda ctx: modul_eingeschaltet(), handle=_handle)
```

- Skills laufen in der Reihenfolge der Dateinamen. `None` heißt „nicht
  zuständig“ und gibt an den nächsten Skill bzw. das Sprachmodell weiter.
- **Lieber nichts tun als falsch handeln:** Fragen, Verneinungen und
  mehrdeutige Sätze nicht als Befehl werten (siehe `155_chores.py`).
- Neuen Skill in `tests/test_skills_registry.py` (`EXPECTED_ORDER`) eintragen.
- Nutzt der Skill ein Plus-Modul, importiert er es in `try/except ImportError`
  und bleibt ohne Modul stumm.

## 10. Plus-Funktionen (kostenpflichtig)

- Der Community-Build löscht Plus-Teile in `backend/Dockerfile`
  (`EDITION=community`): ganze Modulordner per `rm -rf`
  (z. B. `app/modules/chores`) oder einzelne Dateien (z. B.
  `app/modules/pv/stats.py`). Neue Plus-Teile **und ihre Tests** dort eintragen.
- Code, der einen Plus-Teil nutzt, importiert ihn in `try/except ImportError`
  und verhält sich ohne ihn still (kein Fehler, kein Endpunkt). Ein Beispiel
  ist `pv/__init__.py`, das den Statistik-Router nur einhängt, wenn er da ist.
- Tests für Plus-Code mit `pytest.importorskip("app.modules.…")` beginnen
  oder im Dockerfile mit löschen.

## 11. Tests

- Datei `backend/tests/test_<id>.py`. Die Fixture `temp_db` gibt jedem Test
  eine leere Datenbank.
- Reine Logik direkt testen (Zustandsmaschine, Bereinigung, Texterkennung).
- Endpunkte mit einer Mini-App testen, nicht mit der ganzen `app.main`. Den
  Router per `importlib.import_module("app.modules.<x>.router")` holen, denn
  `from app.modules.<x> import router` liefert das Router-Objekt aus
  `__init__.py`, nicht das Modul.
- Externe Dienste (HA, Push, Sprachmodell) per `monkeypatch` ersetzen.
- **Nie gegen die echte Datenbank eines Geräts testen.** Auf einem Gerät nur
  in einer Kopie: `cp -a /app /tmp/rcx/app`, dann
  `ROBOT_CORE_DB_PATH=/tmp/rcx/test.db python -m pytest -q tests`.
- Bei Umbauten bestehender Funktionen: Konfiguration, Routen und
  Display-Schalter vorher und nachher auf einer **Kopie** der
  Gerätedatenbank vergleichen. Sie müssen identisch sein.

## 12. Checkliste

- [ ] Ordner `app/modules/<ordner>/` mit `MODULE = ModuleSpec(...)`
- [ ] `config_defaults` und robuste `normalize_config`
- [ ] keine Geheimnisse in der Konfiguration, Laufzeit-Zustand in `system_state`
- [ ] Loops: versetzter Start, Arbeit im Thread, Ausnahmen protokolliert
- [ ] Display: `web/display.js` mit `escapeHtml`, Widget in `ModuleSpec.widgets`,
      Schalter über `display_enabled`
- [ ] Admin: `web/admin.js` mit `escapeHtml`, Probe-Aktion, Bestätigung beim Löschen
- [ ] Offline: `last_good` für externe Daten
- [ ] Lagebild: `context`-Zeile (Details) und `highlight` (nur Auffälliges), schnell, kurz, ohne Geheimnisse
- [ ] Aktionen: `tools` mit beschriebenen Parametern, Ergebnis `OK:`/`FEHLER:`
- [ ] Plus? → `Dockerfile`-Liste und `ImportError`-Absicherung
- [ ] Tests grün (ganze Suite), auf einem Gerät nur in der Kopie
- [ ] Eintrag in `CHANGELOG.md` unter `[Unreleased]`
- [ ] **Vor dem Push nachfragen:** Ein Push auf `main` wird nachts um 03:00
      an alle Erikas ausgerollt.

## 13. Was im Kern bleibt

Alle Funktionsbereiche sind Module (`app/modules/`): Abfall, Geräte fertig,
Hausaufgaben, Kalender, Kameras/Klingel, Kraftstoff, Fahrzeuge, Lichter,
Liga, Nachrichten, News, PV, Roboter, Strom, Sync, Turnier, Wetter, Webhooks,
Drucker, Ausfall-Push, Protokoll-Pflege und Lagebild.

Im Kern bleiben, weil alles darauf aufbaut: Gespräch/Sprachmodell
(`conversation`, `integrations/robot_core.py`), Sprache (STT/TTS), Skills,
Personen, Erinnerungen und Timer, Notizen, Benachrichtigungen, Layout und
Design, Lizenz, Backup, Updates, Admin-PIN, der Sync-Server-Client
(`services/sync_service.py`) sowie die Einstellungen für Home Assistant,
Standort, Aufmerksamkeit/Begrüßung und Insights. Ebenfalls noch im Kern sind
die Admin- und Display-Oberflächen der älteren Module, die fest in
`local-admin.html`/`display.html` stehen. Sie können nach und nach nach
`web/` umziehen.
