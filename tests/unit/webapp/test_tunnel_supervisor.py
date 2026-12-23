"""The tunnel supervisor follows ``wanted()``: up while on, down once off, respawn with backoff."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import pytest

from src.web import tunnel as tunnel_mod


class _FakeProc:
    pid = 4242

    def __init__(self) -> None:
        self.returncode: Optional[int] = None

    def poll(self) -> Optional[int]:
        return self.returncode


@pytest.fixture
def tunnel(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tunnel_mod.Tunnel:
    config = tmp_path / "cloudflared.yml"
    config.write_text("ingress: []\n", encoding="utf-8")
    spawned: list[_FakeProc] = []

    def popen(*_args, **_kwargs) -> _FakeProc:
        proc = _FakeProc()
        spawned.append(proc)
        return proc

    def stop(proc: _FakeProc, _grace: float) -> None:
        proc.returncode = 0

    monkeypatch.setattr(tunnel_mod.shutil, "which", lambda _b: "cloudflared")
    monkeypatch.setattr(tunnel_mod, "_own_orphans", lambda _p: [])
    monkeypatch.setattr(tunnel_mod.subprocess, "Popen", popen)
    monkeypatch.setattr(tunnel_mod, "stop_process", stop)
    t = tunnel_mod.Tunnel(path=config)
    t.spawned = spawned  # type: ignore[attr-defined]
    return t


def test_off_starts_nothing(tunnel) -> None:
    tunnel._reconcile(False, tunnel_mod.RESPAWN_FIRST_S, 0.0)
    assert tunnel.spawned == [] and not tunnel.running()


def test_on_then_off_starts_once_then_stops(tunnel) -> None:
    state = tunnel._reconcile(True, tunnel_mod.RESPAWN_FIRST_S, 0.0)
    state = tunnel._reconcile(True, *state)
    assert tunnel.running() and len(tunnel.spawned) == 1
    tunnel._reconcile(False, *state)
    assert not tunnel.running() and tunnel.spawned[0].returncode == 0
    # Switched off is not stopped for good: on again starts a new one.
    tunnel._reconcile(True, tunnel_mod.RESPAWN_FIRST_S, 0.0)
    assert len(tunnel.spawned) == 2 and tunnel.running()


def test_a_crash_while_on_waits_then_restarts(tunnel, monkeypatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(tunnel_mod.time, "monotonic", lambda: clock[0])
    state = tunnel._reconcile(True, tunnel_mod.RESPAWN_FIRST_S, 0.0)
    tunnel.spawned[0].returncode = 1
    delay, next_start = tunnel._reconcile(True, *state)
    assert next_start == 1000.0 + tunnel_mod.RESPAWN_FIRST_S and delay == 2 * tunnel_mod.RESPAWN_FIRST_S
    tunnel._reconcile(True, delay, next_start)
    assert len(tunnel.spawned) == 1  # still inside the backoff
    clock[0] = next_start
    tunnel._reconcile(True, delay, next_start)
    assert len(tunnel.spawned) == 2 and tunnel.running()


def test_stop_ends_the_supervisor_for_good(tunnel) -> None:
    tunnel._reconcile(True, tunnel_mod.RESPAWN_FIRST_S, 0.0)
    tunnel.stop()
    assert not tunnel.running() and tunnel.start() is False
