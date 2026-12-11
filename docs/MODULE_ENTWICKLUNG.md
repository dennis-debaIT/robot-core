# Module für Erika entwickeln

Diese Anleitung beschreibt, wie ein neues Funktionsmodul für robot-core gebaut
wird, also z. B. „Waschmaschine fertig“, „Webhooks“ oder „Abfall“. Ziel ist,
dass ein Modul **in einem Ordner** liegt und der Core es **ohne Eingriffe** in
`main.py`, `content.py` oder `IntegrationConfigService` findet.

Gute Vorlagen im Code:

| Modul | Zeigt … |
|---|---|
| `app/modules/waste` | das Pilot-Modul: Router, Push-Loop, Konfiguration, Display-Schalter |
| `app/modules/appliances` | Zustandsmaschine mit Neustart-sicherem Zustand, Ansage über das Sprachmodell, Admin-Abschnitt |
| `app/modules/webhooks` | eigene API mit Schlüsseln (nur als Hash gespeichert), Ratenlimit |
| `app/modules/liga`, `pv`, `robots` | umgezogene Altmodule mit Loop, Bereinigung und Display-Schalter |

---

## 1. Modul, Skill oder Dienst?

| Du willst … | Dann … |
|---|---|
| eine Funktion mit eigener Konfiguration, eigenen Endpunkten, eigenem Hintergrund-Loop oder Display-Bereich | **Modul** in `backend/app/modules/<id>/` |
| dass Erika auf einen bestimmten Satz reagiert („Ich habe den Müll rausgebracht“) | **Skill** in `backend/app/skills/NNN_<name>.py` (siehe Abschnitt 9) |
| Logik, die mehrere Module/Skills gemeinsam nutzen (z. B. HA-Zugriff, LLM) | **Dienst** in `backend/app/services/` |

Ein Modul darf Dienste und Skills mitbringen bzw. nutzen. Bestehende Dienste
(`liga_service`, `pv_service`, …) bleiben in `app/services`, wenn sie auch von
anderen Stellen genutzt werden.

---

## 2. Ordnerstruktur

```
backend/app/modules/<id>/
├── __init__.py   # MODULE = ModuleSpec(...)  — Pflicht
├── router.py     # FastAPI-Endpunkte          — optional
├── loop.py       # Hintergrund-Loop(s)        — optional
└── service.py    # Fachlogik                  — optional
```

- `<id>` ist kurz, klein geschrieben, ohne Bindestrich (`appliances`, `webhooks`).
  Sie ist gleichzeitig der Konfig-Schlüssel (`config["<id>"]`) und der
  Display-Schalter (`modules.<id>`).
- Ordner, die mit `_` beginnen, werden ignoriert.
- Ein Modul, das beim Import scheitert, wird **übersprungen und im
  Protokoll vermerkt** — der Core läuft weiter. Trotzdem: Imports schlank
  halten, schwere Abhängigkeiten erst in Funktionen importieren.

---

## 3. Die Modulbeschreibung (`__init__.py`)

```python
"""Beispiel-Modul: kurz beschreiben, was es tut und wo Display/Admin liegen."""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .loop import beispiel_loop
from .router import router


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    section["enabled"] = bool(section.get("enabled", False))
    section["schwelle"] = max(1, min(100, int(section.get("schwelle") or 10)))
    return section


MODULE = ModuleSpec(
    id="beispiel",
    name="Beispiel",
    routers=(router,),
    loops=(beispiel_loop,),
    config_defaults={"enabled": False, "schwelle": 10},
    normalize_config=normalize_config,
    display_enabled=lambda cfg: bool((cfg.get("beispiel") or {}).get("enabled")),
)
```

Alle Felder außer `id` und `name` sind optional.

| Feld | Wirkung |
|---|---|
| `routers` | werden automatisch in die App eingehängt |
| `loops` | async-Funktionen ohne Argumente; starten beim Hochfahren, werden beim Herunterfahren sauber beendet |
| `config_defaults` | Standardwerte für `config["<id>"]`, wenn der Abschnitt fehlt |
| `normalize_config` | bereinigt `config["<id>"]` beim **Lesen und beim Speichern** |
| `display_enabled` | `config -> bool`; erscheint in `/display/state` als `modules.<id>` und im Display als `_enabledModules.<id>` |

---

## 4. Konfiguration

- **Standardwerte** nur in `config_defaults` pflegen — nicht zusätzlich in
  `IntegrationConfigService.default_config()`.
- **`normalize_config` muss robust sein:** jeden Typ annehmen (Strings aus
  Formularen, `None`, kaputte Listen), nie eine Ausnahme werfen, mehrfach
  hintereinander dasselbe Ergebnis liefern. Zahlen begrenzen, Strings
  `strip()`en, unbekannte Einträge verwerfen.
- Beim Speichern (`update_config`) werden **Dicts zusammengeführt, Listen
  ersetzt**. Wer eine Liste (z. B. Geräte) schickt, schickt immer die ganze.
- **Keine Geheimnisse in die Konfiguration.** Sie wird gesichert und kann
  synchronisiert werden. Schlüssel/Tokens gehören in `system_state` — am
  besten nur als Hash (siehe `webhooks/service.py`).
- **Laufzeit-Zustand** (z. B. „Waschmaschine läuft seit …“) nicht in die
  Konfiguration, sondern per `read_state`/`write_state` in `system_state`,
  Schlüssel mit Modul-Präfix (`appliance_state:<geraet>`). So übersteht er
  Neustarts.

Konfiguration lesen:

```python
from app.services.integration_config_service import IntegrationConfigService
cfg = IntegrationConfigService().get_config()
section = cfg.get("beispiel") or {}
```

---

## 5. Endpunkte (`router.py`)

```python
from fastapi import APIRouter, HTTPException

router = APIRouter()

@router.get("/beispiel")
def get_beispiel() -> dict: ...
```

- Pfade mit dem Modulnamen beginnen (`/beispiel`, `/ha/beispiel/...`), damit
  es keine Überschneidungen gibt.
- Die API im LAN hat **keine Anmeldung**. Endpunkte, die von außerhalb des
  Hauses erreichbar sein sollen, brauchen einen eigenen Schlüssel (Header,
  nicht in der URL — URLs landen im Zugriffslog).
- Fehler als `HTTPException` mit verständlicher deutscher `detail`-Meldung.
- Langsame Zugriffe (Home Assistant, Internet) gehören nicht in Endpunkte,
  die das Display alle paar Sekunden abfragt — dafür Cache oder Loop.

---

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

Regeln:

- **Nie** blockierend im Event-Loop arbeiten (HTTP, Datenbank, HA) — immer
  `asyncio.to_thread(...)`.
- Jede Ausnahme abfangen und ins Protokoll schreiben; der Loop darf nicht sterben.
- Erst prüfen, ob das Modul eingeschaltet ist, dann arbeiten.
- Die Logik in eine **reine Funktion** auslagern (Zustand rein, Zustand +
  Ergebnis raus, z. B. `appliances/service.py: step()`), dann ist sie ohne
  HA und Uhr testbar.

---

## 7. Display

**Schalter:** Was `display_enabled` liefert, kommt automatisch als
`_enabledModules.<id>` im Display an. Navigationsknopf oder Widget prüfen
diesen Wert.

**Keine eigenen Abfrage-Intervalle.** Das Display fragt im Leerlauf alles,
was regelmäßig gebraucht wird, über **eine** Sammelabfrage ab
(`GET /display/bundle?parts=…`). Ein neues, regelmäßig abgefragtes Datum
kommt so hinein:

1. Backend: in `app/api/routers/display_bundle.py` → `_parts()` den Teil
   eintragen (bei Modulen im `try/except ImportError`, wie `pv`).
2. Display: in `frontend/display.html` → `_BUNDLE_PARTS` einen Eintrag mit
   `every` (Vielfaches von 2000 ms, damit fällige Teile in dieselbe Anfrage
   fallen), `apply` (bekommt die Daten) und ggf. `when` (nur abfragen, wenn
   sinnvoll, z. B. nur im Leerlauf auf Home) und `single` (Rückfall bei
   Fehler der Sammelabfrage).

Kurze, schnelle Phasen (z. B. Untertitel während eines Gesprächs) dürfen
einzeln abfragen, solange sie im Leerlauf wieder in die Sammelabfrage gehen.

**Offline-Verhalten:** Daten aus dem Internet oder der Cloud über
`app/services/last_good.py` absichern:

```python
from app.services import last_good
last_good.remember("beispiel", daten)                        # nach Erfolg
last_good.mark_failed("beispiel", "Beispiel", "api.beispiel.de", error=str(exc))  # Modul, Ziel
alt = last_good.recall("beispiel", max_age_s=48 * 3600)       # letzter Stand (+ stale, as_of)
```

Das Display zeigt dann den letzten Stand mit „Stand HH:MM Uhr“, und der
Ausfall erscheint im Admin unter „Ausfälle der letzten 30 Tage“.

---

## 8. Admin-Oberfläche

- Neuer Abschnitt in `frontend/local-admin.html` im passenden Reiter (z. B.
  „Benachrichtigungen“) als `<section class="module-card">`.
- Daten beim Klick auf den Reiter laden:
  `document.querySelector('[data-tab-target="tab-…"]')?.addEventListener('click', loadBeispiel);`
- Alle Werte aus dem Backend mit `escapeHtml(...)` ausgeben.
- Funktionen, die per `onclick` aufgerufen werden, im selben Skriptblock
  definieren (wie die vorhandenen).
- Nützlich: Vorschläge aus Home Assistant anbieten (`<datalist>`, siehe
  `/appliances/candidates`) und eine **Probe-Aktion** („Probe-Ansage“).
- Löschen mit zweitem Klick bestätigen lassen (siehe `whDelete`).

---

## 9. Ansagen, Meldungen, Sprache

**Meldung an die Familie** (Glocke, Push, Ansage im Zeitfenster):

```python
from app.services.notification_service import NotificationService
NotificationService().create_manual_notification(text, entity_id="beispiel.x",
                                                 title="Beispiel", quiet=False)
```

`quiet=True` zeigt und pusht nur, ohne Ansage.

**Abwechslungsreiche Formulierungen** über das Sprachmodell — immer mit festem Rückfalltext:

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

- Skills laufen in der Reihenfolge der Dateinamen; `None` heißt „nicht
  zuständig“ und gibt an den nächsten Skill bzw. das Sprachmodell weiter.
- **Lieber nichts tun als falsch handeln:** Fragen, Verneinungen und
  mehrdeutige Sätze nicht als Befehl werten (siehe `155_chores.py`).
- Neuen Skill in `tests/test_skills_registry.py` (`EXPECTED_ORDER`) eintragen.

---

## 10. Plus-Funktionen (kostenpflichtig)

- Paid-Dateien werden im Community-Build in `backend/Dockerfile` gelöscht
  (`EDITION=community`). Neue Plus-Dateien **und deren Tests** dort eintragen.
- Code, der eine Plus-Datei nutzt, importiert sie in `try/except ImportError`
  und verhält sich ohne sie still (kein Fehler, kein Endpunkt).
- Tests für Plus-Code mit `pytest.importorskip("app.services.…")` beginnen.

---

## 11. Tests

- Datei `backend/tests/test_<id>.py`; die Fixture `temp_db` gibt jedem Test
  eine leere Datenbank.
- Reine Logik direkt testen (Zustandsmaschine, Bereinigung, Texterkennung).
- Endpunkte mit einer Mini-App testen, nicht mit der ganzen `app.main`:

  ```python
  from fastapi import FastAPI
  from fastapi.testclient import TestClient
  from app.modules.beispiel.router import router

  app = FastAPI(); app.include_router(router)
  client = TestClient(app)
  ```

- Externe Dienste (HA, Push, Sprachmodell) per `monkeypatch` ersetzen.
- **Nie gegen die echte Datenbank eines Geräts testen.** Auf einem Gerät nur
  in einer Kopie: `cp -a /app /tmp/rcx/app`, dann
  `ROBOT_CORE_DB_PATH=/tmp/rcx/test.db python -m pytest -q tests`.
- Bei Umbauten bestehender Funktionen: Konfiguration, Routen und
  Display-Schalter vorher/nachher auf einer **Kopie** der Gerätedatenbank
  vergleichen — sie müssen identisch sein.

---

## 12. Checkliste

- [ ] Ordner `app/modules/<id>/` mit `MODULE = ModuleSpec(...)`
- [ ] `config_defaults` + robuste `normalize_config`
- [ ] keine Geheimnisse in der Konfiguration, Laufzeit-Zustand in `system_state`
- [ ] Loops: versetzter Start, Arbeit im Thread, Ausnahmen protokolliert
- [ ] Display: Schalter über `display_enabled`, Abfragen über `/display/bundle`
- [ ] Offline: `last_good` für externe Daten
- [ ] Admin: Abschnitt mit `escapeHtml`, Probe-Aktion, Bestätigung beim Löschen
- [ ] Plus? → `Dockerfile`-Liste + `ImportError`-Absicherung
- [ ] Tests grün (ganze Suite), auf einem Gerät nur in der Kopie
- [ ] Eintrag in `CHANGELOG.md` unter `[Unreleased]`
- [ ] **Vor dem Push nachfragen:** ein Push auf `main` wird nachts um 03:00
      an alle Erikas ausgerollt.

---

## Noch nicht im Modul-System

Diese Bereiche sind noch klassisch verdrahtet (`main.py`, `content.py`,
`IntegrationConfigService`) und können nach diesem Muster umziehen:
Lichter, Kameras, Kalender, Nachrichten, Wetter, Fahrzeuge/Kraftstoff/Klingel
(teilen sich `ha_devices.py`), Strom (`energy`, hängt an der PV-Migration),
Aufgaben (`chores`, Plus), Nachrichten zwischen Haushalten (`messages`) und
der Sync.
