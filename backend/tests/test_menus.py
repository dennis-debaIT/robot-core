"""Menüs: Jeder Punkt der Display-Leiste und jede Admin-Seite hat ihren Platz."""
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
FRONT = next(p for p in (BACKEND / "frontend", BACKEND.parent / "frontend") if (p / "display.html").is_file())
DISPLAY = (FRONT / "display.html").read_text(encoding="utf-8")
ADMIN = (FRONT / "local-admin.html").read_text(encoding="utf-8")


def test_every_bar_button_is_single_or_in_one_group():
    bar = DISPLAY[DISPLAY.index('<div class="nav-bar">'):DISPLAY.index("TEXT INPUT OVERLAY")]
    buttons = set(re.findall(r'id="nav-([a-z]+)"', bar)) - {"mic"}
    single = re.findall(r"'(\w+)'", re.search(r"_NAV_SINGLE = \[(.*?)\]", DISPLAY).group(1))
    groups = re.search(r"_NAV_GROUPS = \{(.*?)\};", DISPLAY).group(1)
    grouped = re.findall(r"'(\w+)'", groups)
    assert sorted(single + grouped) == sorted(buttons)
    names = re.findall(r"(\w+): \[", groups)
    assert len(single) + len(names) <= 7
    assert all(f'id="navgroup-{n}"' in bar and f'id="navpop-{n}"' in bar for n in names)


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
