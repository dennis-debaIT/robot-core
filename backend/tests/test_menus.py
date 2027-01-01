"""Menüs: Jeder Punkt der Display-Leiste und jede Admin-Seite hat ihren Platz."""
import re
from pathlib import Path

import pytest

from app.services.theme_service import NAV_ITEMS, ThemeService

BACKEND = Path(__file__).resolve().parents[1]
FRONT = next(p for p in (BACKEND / "frontend", BACKEND.parent / "frontend") if (p / "display.html").is_file())
DISPLAY = (FRONT / "display.html").read_text(encoding="utf-8")
ADMIN = (FRONT / "local-admin.html").read_text(encoding="utf-8")


def test_every_bar_button_has_a_group_and_can_be_chosen():
    bar = DISPLAY[DISPLAY.index('<div class="nav-bar">'):DISPLAY.index("TEXT INPUT OVERLAY")]
    buttons = set(re.findall(r'id="nav-([a-z]+)"', bar)) - {"mic", "home"}
    groups = re.findall(r"'(\w+)'", re.search(r"_NAV_GROUPS = \{(.*?)\};", DISPLAY).group(1))
    assert sorted(groups) == sorted(buttons) == sorted(NAV_ITEMS)
    names = re.findall(r"(\w+): '", re.search(r"_NAV_NAMES = \{(.*?)\};", ADMIN, re.S).group(1))
    assert sorted(names) == sorted(NAV_ITEMS)
    for g in ("family", "house", "more"):
        assert all(f'id="{i}"' in bar for i in (f"navgroup-{g}", f"navpop-{g}", f"nav-group-{g}", f"{g}-badge"))


def test_choice_for_the_bar(temp_db):
    t = ThemeService()
    assert t.get_nav() is None
    assert t.save_nav(["robots", "lights"]) == ["robots", "lights"] == t.get_nav()
    for bad in (["robots", "robots"], ["quatsch"], "robots", list(NAV_ITEMS)):
        with pytest.raises(ValueError):
            t.save_nav(bad)
    assert t.get_nav() == ["robots", "lights"]
    assert t.save_nav(None) is None


def test_admin_sections_name_existing_pages_and_place_every_module_page():
    block = ADMIN[ADMIN.index("const _SECTIONS = ["):ADMIN.index("let _currentSection")]
    tabs = re.findall(r"\['(tab-[\w-]+)'", block)
    assert len(tabs) == len(set(tabs))
    pages = set(re.findall(r'<article id="(tab-[\w-]+)"', ADMIN))
    modules = set()
    for f in (BACKEND / "app" / "modules").glob("*/web/admin.js"):
        modules |= {"tab-addon-" + i for i in re.findall(r"registerPage\(\{\s*id: '([\w-]+)'", f.read_text(encoding="utf-8"))}
    assert set(tabs) <= pages | modules
    assert pages | modules <= set(tabs)
