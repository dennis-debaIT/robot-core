"""Strom-Modul: Netzbezug, Einspeisung und Stromkosten aus Home-Assistant-Sensoren.

* ``router.py`` – ``/ha/energy/history`` (Tage/Monate, Kosten inkl. Grundpreis)

Konfiguration: ``config["energy"]`` (Tarife, bis zu 12 Sensoren, einer davon
als Netzbezug). Die einmalige Übernahme der alten PV-Netzbezugs-Einstellungen
erledigt ``IntegrationConfigService.get_config`` (braucht ``pv`` und den
gespeicherten Rohzustand).

Die Tarif-Helfer werden auch vom PV-Modul benutzt.
"""
from __future__ import annotations

import re
from typing import Any

from app.modules import ModuleSpec

from .router import router


def sanitize_tariff_ct(value: Any) -> float:
    try:
        ct = float(value)
    except (TypeError, ValueError):
        ct = 0.0
    if ct != ct:  # NaN
        ct = 0.0
    return round(max(0.0, min(ct, 200.0)), 2)


def sanitize_tariff_eur_year(value: Any) -> float:
    try:
        eur = float(value)
    except (TypeError, ValueError):
        eur = 0.0
    if eur != eur:  # NaN
        eur = 0.0
    return round(max(0.0, min(eur, 10000.0)), 2)


def sanitize_energy_sensors(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    sensors: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    grid_seen = False
    for item in value[:12]:
        if not isinstance(item, dict):
            continue
        entity_id = str(item.get("entity_id") or "").strip()
        role = str(item.get("role") or "device").strip().lower()
        # "vehicle": Verbrauch eines E-Autos aus den Fahrzeugdaten (geladene
        # Akku-Prozent × Akkukapazität) statt aus einem Leistungssensor —
        # für Häuser ohne Wallbox-Messung (z.B. Laden an der Steckdose).
        vehicle_id = re.sub(r"[^A-Za-z0-9_.-]+", "", str(item.get("vehicle_id") or ""))[:60]
        if role == "vehicle":
            if not vehicle_id:
                continue
            entity_id = ""
        elif not entity_id:
            continue
        label = str(item.get("label") or "").strip()[:40] or entity_id or vehicle_id
        if role == "vehicle":
            pass
        elif role == "grid" and not grid_seen:
            grid_seen = True
        else:
            role = "device"
        slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "sensor"
        sensor_id = slug
        suffix = 2
        while sensor_id in used_ids:
            sensor_id = f"{slug}-{suffix}"
            suffix += 1
        used_ids.add(sensor_id)
        # Nur für "device"-Sensoren sinnvoll (z.B. Wallbox-Standby von
        # echtem Laden trennen) — beim signierten Netzbezugs-Sensor muss
        # jeder Wert mitgezählt werden, daher dort immer 0.
        min_power_w = 0.0
        if role == "device":
            try:
                min_power_w = max(0.0, min(float(item.get("min_power_w") or 0), 50000.0))
            except (TypeError, ValueError):
                min_power_w = 0.0
        sensor = {
            "id": sensor_id, "label": label, "entity_id": entity_id, "role": role,
            "min_power_w": min_power_w,
        }
        if role == "vehicle":
            sensor["vehicle_id"] = vehicle_id
        if role == "grid":                      # echte Zählerstände in kWh, genauer als die Momentanleistung
            for key in ("import_counter", "export_counter"):
                if chosen := str(item.get(key) or "").strip():
                    sensor[key] = chosen
        sensors.append(sensor)
    return sensors


def normalize_config(energy: dict[str, Any]) -> dict[str, Any]:
    energy["enabled"] = bool(energy.get("enabled", False))
    energy["show_pv_savings"] = bool(energy.get("show_pv_savings", True))
    energy["show_autarkie"] = bool(energy.get("show_autarkie", True))
    tariffs = energy.get("tariffs") if isinstance(energy.get("tariffs"), dict) else {}
    tariffs["feed_in_ct"] = sanitize_tariff_ct(tariffs.get("feed_in_ct"))
    tariffs["grid_price_ct"] = sanitize_tariff_ct(tariffs.get("grid_price_ct"))
    tariffs["base_price_eur_year"] = sanitize_tariff_eur_year(tariffs.get("base_price_eur_year"))
    tariffs["extra_fees_eur_year"] = sanitize_tariff_eur_year(tariffs.get("extra_fees_eur_year"))
    tariffs["advance_eur_month"] = sanitize_tariff_eur_year(tariffs.get("advance_eur_month"))      # Abschlag, für den Stromcheck
    # Teil der festen Gebühren, der getrennt bezahlt wird (PV-Miete): gehört nicht in Abschlag und Nachzahlung
    tariffs["separate_eur_month"] = sanitize_tariff_eur_year(tariffs.get("separate_eur_month"))
    start = re.match(r"\s*(\d{1,2})\.\s*(\d{1,2})\.?", str(tariffs.get("billing_start") or ""))
    tariffs["billing_start"] = f"{int(start[1]):02d}.{int(start[2]):02d}." if start and 1 <= int(start[1]) <= 31 and 1 <= int(start[2]) <= 12 else ""
    energy["tariffs"] = tariffs
    energy["sensors"] = sanitize_energy_sensors(energy.get("sensors"))
    return energy


MODULE = ModuleSpec(
    id="energy",
    name="Strom",
    routers=(router,),
    config_defaults={
        "enabled": False,
        "show_pv_savings": True,
        "show_autarkie": True,
        "tariffs": {"feed_in_ct": 0.0, "grid_price_ct": 0.0, "base_price_eur_year": 0.0, "extra_fees_eur_year": 0.0},
        "sensors": [],
    },
    normalize_config=normalize_config,
    display_enabled=lambda cfg: bool((cfg.get("energy") or {}).get("enabled", False))
    and bool((cfg.get("energy") or {}).get("sensors")),
)
