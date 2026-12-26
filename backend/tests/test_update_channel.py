"""Freigabe-Zweig und Rückweg: was der Admin über Updates anzeigt (Ablauf auf dem Gerät: tools/test_update.sh)."""
from __future__ import annotations

import subprocess

import pytest


@pytest.fixture
def repo(tmp_path, temp_db, monkeypatch):
    """Gerät mit drei Ständen: A und B freigegeben, C nur auf main."""
    from app.api.routers import system as S
    far, near = tmp_path / "fern", tmp_path / "app"

    def git(where, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "safe.directory=*", *args], cwd=where, check=True, capture_output=True, text=True).stdout.strip()
    far.mkdir()
    git(far, "init", "-q", "-b", "main")
    out = {}
    for name in "ABC":
        git(far, "commit", "-q", "--allow-empty", "-m", name)
        out[name] = git(far, "rev-parse", "HEAD")
        if name == "B":
            git(far, "branch", "stabil")
    git(tmp_path, "clone", "-q", str(far), str(near))
    monkeypatch.setattr(S, "_GIT_DIR", str(near))
    monkeypatch.setattr(S, "_REPO_URL", str(far))
    monkeypatch.setattr(S, "_git", lambda *a, timeout=30: subprocess.run(["git", "-c", "safe.directory=*", *a], cwd=near, capture_output=True, text=True).stdout.strip())
    out["config"] = lambda k, v: git(near, "config", k, v)
    out["drop"] = lambda: git(far, "branch", "-D", "stabil")
    out["S"] = S
    return out


def _on(repo, monkeypatch, name):
    monkeypatch.setenv("GIT_HASH", repo[name])
    return repo["S"].check_for_update()


def test_customers_only_see_released_versions(repo, monkeypatch):
    first = _on(repo, monkeypatch, "A")
    assert first["channel"] == "stabil" and first["update_available"] and first["latest_version"].endswith(".2")
    assert not _on(repo, monkeypatch, "B")["update_available"]           # C ist noch nicht freigegeben
    assert not _on(repo, monkeypatch, "C")["update_available"]           # weiter als die Freigabe: kein Rückschritt


def test_preview_channel_sees_everything(repo, monkeypatch):
    repo["config"]("erika.channel", "main")
    assert _on(repo, monkeypatch, "B")["latest_version"].endswith(".3") and _on(repo, monkeypatch, "B")["update_available"]
    repo["config"]("erika.channel", "quatsch")
    assert _on(repo, monkeypatch, "B")["channel"] == "stabil"


def test_missing_release_branch_offers_nothing(repo, monkeypatch):
    repo["drop"]()
    gone = _on(repo, monkeypatch, "A")
    assert not gone["update_available"] and "nicht erreichbar" in gone["error"]


def test_rollback_is_shown_until_a_newer_version_runs(repo, monkeypatch):
    from app.services import app_admin
    assert _on(repo, monkeypatch, "A")["rolled_back"] is None
    for key, value in (("badcommit", repo["B"]), ("badat", "2026-12-26T03:05:00Z"), ("badcount", "2")):
        repo["config"](f"erika.{key}", value)
    back = repo["S"].get_update_status()["rolled_back"]
    assert back["version"].endswith(".2") and back["tries"] == 2
    row = next(r for r in app_admin.status()["items"] if "Erika-Version" in str(r))
    assert "hat nicht geklappt" in str(row) and "warn" in str(row)
    monkeypatch.setenv("GIT_HASH", repo["B"])                            # läuft inzwischen doch
    assert repo["S"].get_update_status()["rolled_back"] is None


def test_portal_hears_how_the_last_update_ended(repo, monkeypatch):
    from app.modules.remote import agent
    monkeypatch.setenv("GIT_HASH", repo["B"])
    fresh = agent._update()                                              # update.sh lief noch nie in der neuen Fassung
    assert fresh["version"].endswith(".2") and fresh["channel"] == "stabil" and fresh["result"] == fresh["at"] == ""
    for key, value in (("lastresult", "zurueckgenommen"), ("lastreason", "Neue Fassung antwortet nach 3 Minuten nicht"), ("lastat", "2026-12-27T03:05:00Z")):
        repo["config"](f"erika.{key}", value)
    told = agent._hello()["update"]
    assert told["result"] == "zurueckgenommen" and told["reason"].endswith("3 Minuten nicht") and told["at"].startswith("2026-12-27")
    repo["config"]("erika.lastreason", "")
    assert agent._update()["reason"] == ""


def test_device_without_git_still_connects(monkeypatch, temp_db):
    from app.api.routers import system
    from app.modules.remote import agent

    def broken(*_a, **_k):
        raise FileNotFoundError("git")
    monkeypatch.setattr(system, "_current_version", broken)
    assert agent._hello()["update"] == {}


def test_update_service_offers_through_its_own_way(repo, monkeypatch):
    from app.modules.remote import agent
    repo["config"]("erika.quelle", "server")
    offer = {"version": "0.3.99", "commit": repo["C"]}
    monkeypatch.setattr(agent, "offered_update", lambda commit: offer)
    monkeypatch.setattr(repo["S"], "_fetch", lambda *_: pytest.fail("GitHub gefragt"))
    seen = _on(repo, monkeypatch, "A")
    assert seen["update_available"] and seen["latest_version"] == "0.3.99"
    assert agent._update()["channel"] == "server"
    offer["commit"] = "f" * 40                                           # noch nie gesehener Stand
    assert _on(repo, monkeypatch, "A")["update_available"]
    offer["commit"] = repo["A"]
    assert not _on(repo, monkeypatch, "B")["update_available"]           # kein Rückschritt
    offer.clear()                                                        # für dieses Gerät ist nichts freigegeben
    assert not _on(repo, monkeypatch, "A")["update_available"]

    def down(_commit):
        raise RuntimeError("Der Update-Server ist gerade nicht erreichbar.")
    monkeypatch.setattr(agent, "offered_update", down)
    gone = _on(repo, monkeypatch, "A")
    assert not gone["update_available"] and "nicht erreichbar" in gone["error"]


# ── Haken „Automatisch installieren“ ─────────────────────────────────────────

def test_auto_install_is_told_to_the_nightly_run(temp_db, tmp_path, monkeypatch):
    from app.api.routers import system as S
    from app.database.db import get_connection, write_state
    flag = tmp_path / "update.flag"
    flag.write_text("")
    monkeypatch.setattr(S, "_UPDATE_FLAG", str(flag))
    assert S.get_update_settings() == {"interval": "daily", "auto_install": True}        # nie eingestellt
    with get_connection() as conn:
        write_state(conn, "update_settings", {"interval": "6h", "auto_install": False})   # alter Wert, wirkte nie
    assert S.get_update_settings() == {"interval": "6h", "auto_install": True}
    S.publish_auto_install()
    assert flag.read_text() == ""
    S.save_update_settings({"interval": "daily", "auto_install": False})
    assert S.get_update_settings()["auto_install"] is False and '"auto": false' in flag.read_text()
    flag.write_text("{}\n")                      # so hinterlässt es der Knopf „Update installieren“
    S.publish_auto_install()
    assert '"auto": false' in flag.read_text()
    flag.write_text('{"requested_at": "x"}')
    S.publish_auto_install()
    assert "requested_at" in flag.read_text()    # ein angefordertes Update bleibt stehen
    flag.write_text('{"auto": false}')
    S.save_update_settings({"interval": "daily", "auto_install": True})
    assert flag.read_text().strip() == "{}"


def test_updates_come_only_from_our_repository():
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    if not (root / "update.sh").exists():
        return
    for name in ("update.sh", "install.sh", "install-complete.sh"):
        owners = set(re.findall(r"github(?:usercontent)?\.com[:/]([\w-]+)/robot-core", (root / name).read_text(encoding="utf-8")))
        assert owners == {"dennis-debaIT"}, (name, owners)
