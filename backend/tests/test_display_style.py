"""Darstellung Standard/Clean (Admin → Design)."""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.routers import theme as theme_router
from app.services.theme_service import ThemeService

pytestmark = pytest.mark.usefixtures("temp_db")


def test_default_is_standard():
    assert ThemeService().get_style() == "standard"
    assert theme_router.get_display_style() == {"style": "standard", "options": ["standard", "clean"]}


def test_save_clean_reaches_effective_theme():
    assert theme_router.save_display_style({"style": "clean"}) == {"style": "clean"}
    eff = ThemeService().get_effective_theme()
    assert eff["style"] == "clean"
    # Farben bleiben vollständig erhalten
    assert eff["bg"] and eff["accent"] and eff["text"]
    theme_router.save_display_style({"style": "standard"})
    assert ThemeService().get_effective_theme()["style"] == "standard"


@pytest.mark.parametrize("bad", ["fancy", "", None, 1, {"x": 1}])
def test_unknown_style_rejected(bad):
    with pytest.raises(HTTPException) as exc:
        theme_router.save_display_style({"style": bad})
    assert exc.value.status_code == 400
    assert ThemeService().get_style() == "standard"


def test_saving_colors_keeps_style():
    svc = ThemeService()
    svc.save_style("clean")
    svc.save_theme(svc.get_theme())
    assert svc.get_effective_theme()["style"] == "clean"
    svc.save_style("standard")


def test_clean_stylesheet_is_served_and_scoped():
    from fastapi.testclient import TestClient

    from app.main import app

    r = TestClient(app).get("/display-clean.css")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/css")
    # Jede Regel muss auf html.style-clean beschränkt sein, sonst würde
    # das Standard-Design mit verändert.
    import re
    css = re.sub(r"/\*.*?\*/", "", r.text, flags=re.S)
    for selector_block in re.findall(r"([^{}]+)\{", css):
        for sel in selector_block.split(","):
            assert sel.strip().startswith("html.style-clean"), sel.strip()


def test_night_flag_follows_schedule(monkeypatch):
    from app.services import feature_service

    svc = ThemeService()
    monkeypatch.setattr(ThemeService, "_is_night", staticmethod(lambda schedule: True))
    monkeypatch.setattr(feature_service.FeatureService, "has_feature", lambda self, f: True)

    # Zeitplan aus → kein Abend
    svc.save_schedule({"enabled": False})
    assert svc.get_effective_theme()["night"] is False

    # Zeitplan an + Nachtspanne → Abend
    svc.save_schedule({"enabled": True, "day_start": "06:00", "night_start": "22:00"})
    assert svc.get_effective_theme()["night"] is True

    # Tagsüber → kein Abend
    monkeypatch.setattr(ThemeService, "_is_night", staticmethod(lambda schedule: False))
    assert svc.get_effective_theme()["night"] is False

    # Ohne Plus → nie Abend
    monkeypatch.setattr(ThemeService, "_is_night", staticmethod(lambda schedule: True))
    monkeypatch.setattr(feature_service.FeatureService, "has_feature", lambda self, f: False)
    assert svc.get_effective_theme()["night"] is False
