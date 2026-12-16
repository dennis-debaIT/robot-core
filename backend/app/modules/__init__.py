"""Modul-System: ein Ordner pro Funktionsmodul.

Jedes Unterpaket von ``app.modules`` beschreibt sich selbst über eine
``MODULE = ModuleSpec(...)``-Konstante in seinem ``__init__.py``. Der Core
findet die Module beim Start automatisch (wie ``app/skills``) — ein neues Modul
braucht keine Einträge in ``main.py``, ``content.py`` oder der zentralen
Konfiguration mehr.

Was ein Modul mitbringen kann (alles optional außer ``id``/``name``):

* ``routers``          – FastAPI-Router, werden in die App eingehängt
* ``loops``            – Hintergrund-Loops (async, ohne Argumente); der Core
                         startet sie beim Hochfahren und beendet sie sauber
* ``config_defaults``  – Standardwerte für ``config[<id>]``
* ``normalize_config`` – bereinigt ``config[<id>]`` beim Lesen und Speichern
* ``display_enabled``  – ``config -> bool``: landet in ``/display/state`` →
                         ``modules.<id>`` und im Display in ``_enabledModules.<id>``
* ``widgets``          – ``((widget_id, Bezeichnung), …)``: Display-Widgets,
                         die im Layout-Editor wählbar sind
* ``context``          – ``config -> str | None``: eine Zeile mit den Details
                         für das Lagebild (``app/services/situation_service.py``);
                         das Sprachmodell holt sie über das Werkzeug
                         „nachschlagen“; ``None`` = nichts zu sagen
* ``highlight``        – ``config -> str | None``: Kurzlage, kommt in JEDES
                         Gespräch — nur Auffälliges/Dringendes (Termin gleich,
                         Müll morgen, Akku knapp), sonst ``None``; muss schnell
                         sein (Cache/letzter Stand)
* ``tools``            – ``config -> [Tool]``: Werkzeuge, mit denen das
                         Sprachmodell im Gespräch handelt (``app/brain/tools.py``)
* Ordner ``web/``      – ``display.js`` und ``admin.js`` werden von Display
                         bzw. Admin automatisch geladen (``/modules/web``)

Anleitung für neue Module: ``docs/MODULE_ENTWICKLUNG.md``.

Ein Modul, das beim Import scheitert, wird protokolliert und übersprungen —
es reißt den Core nicht mit.
"""
from __future__ import annotations

import importlib
import logging
import pkgutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

log = logging.getLogger(__name__)

Config = dict[str, Any]


@dataclass(frozen=True)
class ModuleSpec:
    id: str
    name: str
    routers: tuple[Any, ...] = ()
    loops: tuple[Callable[[], Awaitable[None]], ...] = ()
    config_defaults: Config = field(default_factory=dict)
    normalize_config: Callable[[Config], Config] | None = None
    display_enabled: Callable[[Config], bool] | None = None
    widgets: tuple[tuple[str, str], ...] = ()
    context: Callable[[Config], str | None] | None = None
    highlight: Callable[[Config], str | None] | None = None
    tools: Callable[[Config], list[Any]] | None = None


_modules: list[ModuleSpec] | None = None
_dirs: dict[str, Path] = {}

# Dateien, die ein Modul aus seinem Ordner web/ ans Display/den Admin liefert
WEB_FILES = ("display.js", "admin.js")


def all_modules() -> list[ModuleSpec]:
    """Alle gefundenen Module (einmalig geladen, alphabetisch nach Ordner)."""
    global _modules
    if _modules is None:
        _modules = _discover()
    return _modules


def _discover() -> list[ModuleSpec]:
    found: list[ModuleSpec] = []
    seen: set[str] = set()
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda i: i.name):
        if not info.ispkg or info.name.startswith("_"):
            continue
        try:
            pkg = importlib.import_module(f"{__name__}.{info.name}")
        except Exception:  # noqa: BLE001 — ein kaputtes Modul darf den Core nicht stoppen
            log.exception("Modul '%s' konnte nicht geladen werden", info.name)
            _audit_error(info.name)
            continue
        spec = getattr(pkg, "MODULE", None)
        if not isinstance(spec, ModuleSpec):
            log.warning("Modul '%s' hat keine MODULE-Beschreibung — übersprungen", info.name)
            continue
        if spec.id in seen:
            log.warning("Modul-ID '%s' doppelt — '%s' übersprungen", spec.id, info.name)
            continue
        seen.add(spec.id)
        found.append(spec)
        _dirs[spec.id] = Path(pkg.__file__).parent
    return found


def module_dir(module_id: str) -> Path | None:
    """Ordner eines geladenen Moduls (ID kann vom Ordnernamen abweichen)."""
    all_modules()
    return _dirs.get(module_id)


def web_file(module_id: str, name: str) -> Path | None:
    """``web/<name>`` eines Moduls, nur für die erlaubten Dateinamen."""
    if name not in WEB_FILES:
        return None
    base = module_dir(module_id)
    if base is None:
        return None
    path = base / "web" / name
    return path if path.is_file() else None


def widget_ids() -> set[str]:
    """Alle Display-Widgets, die Module anbieten."""
    return {wid for m in all_modules() for wid, _label in m.widgets}


def _audit_error(name: str) -> None:
    try:
        from app.audit.service import AuditService
        AuditService().log_error(source="modules", message=f"Modul '{name}' konnte nicht geladen werden (Details im Container-Log)")
    except Exception:  # noqa: BLE001
        pass


def apply_config_defaults(config: Config) -> Config:
    """Ergänzt fehlende Modul-Abschnitte in einer Default-Konfiguration."""
    import copy
    for m in all_modules():
        if m.config_defaults:
            config.setdefault(m.id, copy.deepcopy(m.config_defaults))
    return config


def normalize_config(config: Config) -> Config:
    """Lässt jedes Modul seinen Konfig-Abschnitt bereinigen."""
    for m in all_modules():
        if m.normalize_config is None:
            continue
        section = config.get(m.id)
        if not isinstance(section, dict):
            section = {}
        try:
            config[m.id] = m.normalize_config(section)
        except Exception:  # noqa: BLE001
            log.exception("normalize_config von Modul '%s' fehlgeschlagen", m.id)
    return config


def display_flags(config: Config) -> dict[str, bool]:
    """``{modul_id: aktiv}`` für den Display-Status (``/display/state``)."""
    flags: dict[str, bool] = {}
    for m in all_modules():
        if m.display_enabled is None:
            continue
        try:
            flags[m.id] = bool(m.display_enabled(config))
        except Exception:  # noqa: BLE001
            flags[m.id] = False
    return flags
