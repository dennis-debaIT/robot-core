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
