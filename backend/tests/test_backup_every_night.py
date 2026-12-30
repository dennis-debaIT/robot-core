"""Bis zum 30.12.2026 sicherte Erika nur auf Knopfdruck, die Sicherungen waren Wochen alt."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.services import backup_service as b


@pytest.fixture
def house(temp_db, monkeypatch):
    from app.database.db import get_connection
    from app.services.feature_service import FeatureService

    class H:
        plus, key, info, made = True, "LK", {"exists": False}, []
        now = datetime(2026, 12, 30, 4, 10).astimezone()

        def person(self, at):
            with get_connection() as conn:
                conn.execute("DELETE FROM persons")
                conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES ('Tobias', ?, ?)", (at, at))

        def saved(self, hours):
            self.info = {"exists": True, "created_at": (self.now - timedelta(hours=hours)).astimezone(timezone.utc).isoformat(), "size_bytes": 1}

        def run(self):
            return b.auto_backup(self.now)

    h = H()
    h.made = []
    monkeypatch.setattr(FeatureService, "has_feature", lambda self, f: h.plus)
    monkeypatch.setattr(b, "_license_key", lambda: h.key)
    monkeypatch.setattr(b, "_get_sync_token", lambda: "x")
    monkeypatch.setattr(b, "backup_info", lambda: h.info)
    monkeypatch.setattr(b, "_audit", lambda *a, **k: None)
    monkeypatch.setattr(b, "create_backup", lambda: (h.made.append(h.now), b._state(last=h.now.isoformat())))
    h.person("2026-05-01T00:00:00+00:00")
    return h


def test_household_that_already_uses_it(house):
    house.saved(24 * 19)
    assert house.run() and len(house.made) == 1
    house.now += timedelta(minutes=30)
    assert not house.run()                              # in derselben Nacht nicht noch einmal
    house.now += timedelta(hours=8)
    assert not house.run()                              # tagsüber auch nicht
    house.now += timedelta(hours=16)
    house.saved(24)
    assert house.run() and len(house.made) == 2


def test_catches_up_when_the_nights_were_missed(house):
    house.saved(40)
    house.now = house.now.replace(hour=15)
    house.saved(40)
    assert not house.run()
    house.saved(50)
    assert house.run()


def test_new_device_never_overwrites_the_old_backup(house):
    """Neu aufgestellt, mit dem Konto verbunden, aber noch nicht zurückgespielt: Die Datenbank ist jünger als die Sicherung."""
    house.saved(48)
    house.person(house.now.astimezone(timezone.utc).isoformat())
    assert not house.run() and not b.auto_on(house.info)


def test_switch_in_the_admin(house):
    assert not house.run()                              # nie benutzt, nie gefragt: nichts verlässt das Haus
    b.set_auto(True)
    assert b.auto_on(house.info) and house.run()
    b.set_auto(False)
    house.now += timedelta(days=3)
    assert not house.run() and not b.auto_on(house.info)


@pytest.mark.parametrize("change", [{"plus": False}, {"key": ""}])
def test_not_without_plus_or_licence(house, change):
    b.set_auto(True)
    for k, v in change.items():
        setattr(house, k, v)
    assert not house.run()


def test_waits_after_a_failure(house, monkeypatch):
    b.set_auto(True)

    def broken():
        house.made.append(house.now)
        raise RuntimeError("Server weg")
    monkeypatch.setattr(b, "create_backup", broken)
    with pytest.raises(RuntimeError):
        house.run()
    house.now += timedelta(minutes=30)
    assert not house.run() and len(house.made) == 1


def test_broken_database_never_replaces_the_good_backup(temp_db, monkeypatch):
    sent = []
    monkeypatch.setattr(b, "_get_sync_token", lambda: "x")
    monkeypatch.setattr(b, "_upload", sent.append)
    monkeypatch.setattr(b, "_audit", lambda *a, **k: None)
    good = b.snapshot_db(b._db_path())
    assert good and b._sound(good)
    monkeypatch.setattr(b, "snapshot_db", lambda p: good[:4096] + b"\x13" * (len(good) - 4096))
    with pytest.raises(RuntimeError, match="beschädigt"):
        b.create_backup()
    assert not sent
