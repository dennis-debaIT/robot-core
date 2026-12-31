"""Marke und Modell aus HSN und TSN (Fahrzeugschein, Felder 2.1 und 2.2), ohne Internet.

``car_types.tsv.gz`` enthält je Zeile ``HSN+TSN<Tab>Marke<Tab>Modell``. Quelle: Kraftfahrt-Bundesamt, Verzeichnis der Hersteller
und Typen (SV 4.2). Erneuern: neues PDF laden und ``tools/kba_typen.py`` laufen lassen. Rund 30.000 Zeilen: Gelesen wird nur beim
Nachschlagen und nichts davon bleibt im Speicher (Zielgerät mit 4 GB)."""
from __future__ import annotations

import gzip
import re
from pathlib import Path

SOURCE = "Kraftfahrt-Bundesamt"
FILE = Path(__file__).with_name("car_types.tsv.gz")


def tsn_key(text: str) -> str:
    """O oder 0, I oder 1? Eine TSN besteht nur aus Buchstaben („AAO“) oder nur aus Ziffern („419“), gedruckt sehen beide gleich aus."""
    text = re.sub(r"\s", "", str(text or "")).upper()[:3]
    return text.translate(str.maketrans("01", "OI") if re.search(r"[A-HJ-NP-Z]", text) else str.maketrans("OI", "01"))


def clean(hsn: str, tsn: str) -> tuple[str, str]:
    """„0035“ und „AVH000123“ → („0035“, „AVH“). In der HSN stehen nur Ziffern."""
    return re.sub(r"\s", "", str(hsn or "")).upper().replace("O", "0"), tsn_key(tsn)


def lookup(hsn: str, tsn: str) -> dict[str, str] | None:
    hsn, tsn = clean(hsn, tsn)
    if not re.fullmatch(r"\d{4}", hsn) or not re.fullmatch(r"[A-Z0-9]{3}", tsn) or not FILE.exists():
        return None
    key = f"{hsn}{tsn}\t"
    with gzip.open(FILE, "rt", encoding="utf-8") as rows:
        for row in rows:
            if row.startswith(key):
                make, model = (row.rstrip("\n").split("\t") + ["", ""])[1:3]
                return {"make": make, "model": model}
    return None
