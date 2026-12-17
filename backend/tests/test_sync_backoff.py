"""Relay- und Einkaufslisten-Loop: exponentielle Pause, wenn der Sync-Server
nicht erreichbar ist, sofort zurück auf den Normaltakt nach einem Erfolg."""
from __future__ import annotations

import asyncio

import pytest

from app.modules.sync import loop


class _Stop(Exception):
    pass


def test_backoff_sequence_and_reset():
    b = loop.Backoff(1.0)
    assert [b.failure() for _ in range(8)] == [2, 4, 8, 16, 32, 60, 60, 60]
    assert b.success() == 1.0
    assert b.failure() == 2
    s = loop.Backoff(3.0)
    assert [s.failure() for _ in range(6)] == [6, 12, 24, 48, 60, 60]


def _run_with_fake_sleep(monkeypatch, coro_fn, n_sleeps: int) -> list[float]:
    sleeps: list[float] = []

    async def fake_sleep(sec):
        sleeps.append(sec)
        if len(sleeps) >= n_sleeps:
            raise _Stop()

    monkeypatch.setattr(loop.asyncio, "sleep", fake_sleep)
    with pytest.raises(_Stop):
        asyncio.run(coro_fn())
    return sleeps


def test_shopping_loop_backs_off_and_resets(temp_db, monkeypatch):
    from app.services import sync_service as s
    from app.services.integration_config_service import IntegrationConfigService
    outcomes = iter([False, False, False, True, False])
    monkeypatch.setattr(s, "get_credentials", lambda: ("https://sync.test", "tok"))
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: {"sync": {"modules": {"shopping": True}}})
    monkeypatch.setattr(s, "push_unsynced", lambda: 0)
    monkeypatch.setattr(s, "get_last_sync_time", lambda: None)

    def pull(since=None):
        s.last_items_pull_ok = next(outcomes)
        return 0

    monkeypatch.setattr(s, "pull_and_merge", pull)
    sleeps = _run_with_fake_sleep(monkeypatch, lambda: loop.shopping_fast_sync_loop(3), 6)
    assert sleeps == [20, 6, 12, 24, 3, 6]
    s.last_items_pull_ok = True


def test_relay_loop_backs_off_and_resets(temp_db, monkeypatch):
    from app.modules.sync import erika_relay
    from app.services import sync_service as s
    from app.services.integration_config_service import IntegrationConfigService
    outcomes = iter([False] * 7 + [True])
    monkeypatch.setattr(s, "get_credentials", lambda: ("https://sync.test", "tok"))
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: {})
    monkeypatch.setattr(erika_relay, "active_areas", lambda cfg=None: {"chat"})

    def poll(cfg=None):
        erika_relay.last_poll_ok = next(outcomes)
        return 0

    monkeypatch.setattr(erika_relay, "poll", poll)
    sleeps = _run_with_fake_sleep(monkeypatch, lambda: loop.erika_relay_loop(1.0), 9)
    assert sleeps == [36, 2, 4, 8, 16, 32, 60, 60, 1.0]
    erika_relay.last_poll_ok = True


def test_relay_loop_idle_when_no_area_active(temp_db, monkeypatch):
    from app.modules.sync import erika_relay
    from app.services.integration_config_service import IntegrationConfigService
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: {})
    monkeypatch.setattr(erika_relay, "active_areas", lambda cfg=None: set())
    sleeps = _run_with_fake_sleep(monkeypatch, lambda: loop.erika_relay_loop(1.0), 3)
    assert sleeps == [36, 10, 10]
