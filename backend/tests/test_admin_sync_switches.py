"""Admin → Companion-App hat keinen Speichern-Knopf: Jeder Bereich braucht einen Schalter, der selbst speichert."""
import re
from pathlib import Path

import pytest

from app.modules.sync import SYNC_AREAS

PAGE = next((p for up in (1, 2) if (p := Path(__file__).resolve().parents[up] / "frontend" / "local-admin.html").is_file()), None)


@pytest.mark.skipif(PAGE is None, reason="Oberfläche liegt hier nicht bei")
def test_every_area_has_a_switch_that_saves_itself():
    text = PAGE.read_text(encoding="utf-8")
    saved = set(re.findall(r"getElementById\('sync-module-(\w+)'\)\?\.addEventListener\('change', saveSyncConfig\)", text))
    for keys in re.findall(r"for \(const k of \[([^\]]+)\]\) document\.getElementById\('sync-module-' \+ k\)\?\.addEventListener\('change', saveSyncConfig\)", text):
        saved |= set(re.findall(r"\w+", keys))
    assert set(re.findall(r'id="sync-module-(\w+)"', text)) == set(SYNC_AREAS) == saved
