"""``WebappManager``: the wedged state (port open, ``/healthz`` silent) must stay distinct
from both running and not-running — never adopted as healthy by ``status()`` or ``start()``,
and still terminated by ``stop()``/``restart()`` when it is a process this manager owns."""

from __future__ import annotations

import contextlib
import socket
import subprocess
import sys
from collections.abc import Iterator
from types import SimpleNamespace

import pytest

from app.webapp import manager as manager_module
from app.webapp.manager import (
    OWNERSHIP_EXTERNAL,
    OWNERSHIP_NONE,
    OWNERSHIP_OURS,
    WebappManager,
    WebappManagerConfig,
)
from src.no_window import NO_WINDOW


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def manager() -> WebappManager:
    return WebappManager(WebappManagerConfig(host="127.0.0.1", port=_free_port()))


@pytest.fixture
def owned_process():
    """A real, long-lived child process standing in for a spawned-but-wedged webapp —
    never bound to the manager's port, so the port-open/reachable signals stay fully
    mocked and deterministic."""
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"], creationflags=NO_WINDOW
    )
    try:
        yield proc
    finally:
        proc.kill()
        proc.wait(timeout=5)


def test_status_not_running_when_port_closed(manager: WebappManager) -> None:
    status = manager.status()
    assert status == manager.status()  # stable across calls
    assert not status.running and not status.wedged
    assert status.ownership == OWNERSHIP_NONE


def test_status_wedged_external_when_port_open_but_healthz_silent(
    manager: WebappManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager, "is_reachable", lambda: False)
    monkeypatch.setattr(manager, "is_port_in_use", lambda: True)
    status = manager.status()
    assert status.wedged and not status.running
    assert status.ownership == OWNERSHIP_EXTERNAL
    assert status.pid is None


def test_status_wedged_ours_when_we_own_the_process(
    manager: WebappManager, monkeypatch: pytest.MonkeyPatch, owned_process
) -> None:
    manager._proc = owned_process
    monkeypatch.setattr(manager, "is_reachable", lambda: False)
    monkeypatch.setattr(manager, "is_port_in_use", lambda: True)
    status = manager.status()
    assert status.wedged and not status.running
    assert status.ownership == OWNERSHIP_OURS
    assert status.pid == owned_process.pid


def test_status_running_when_healthz_answers(
    manager: WebappManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager, "is_reachable", lambda: True)
    status = manager.status()
    assert status.running and not status.wedged
    assert status.ownership == OWNERSHIP_EXTERNAL


def test_start_refuses_to_adopt_a_wedged_webapp(
    manager: WebappManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager, "is_reachable", lambda: False)
    monkeypatch.setattr(manager, "is_port_in_use", lambda: True)
    spawned = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: spawned.append(1))
    with pytest.raises(RuntimeError, match="wedged"):
        manager.start()
    assert not spawned  # never silently adopted, and never spawns a second uvicorn on top


def test_stop_terminates_a_wedged_process_we_own(
    manager: WebappManager, monkeypatch: pytest.MonkeyPatch, owned_process
) -> None:
    manager._proc = owned_process
    monkeypatch.setattr(manager, "is_reachable", lambda: False)
    monkeypatch.setattr(manager, "is_port_in_use", lambda: True)
    status = manager.stop()
    assert not status.running and not status.wedged
    assert status.ownership == OWNERSHIP_NONE
    owned_process.wait(timeout=5)
    assert owned_process.poll() is not None  # actually terminated, not left running


def test_restart_stops_a_wedged_process_before_starting_fresh(
    manager: WebappManager, monkeypatch: pytest.MonkeyPatch, owned_process
) -> None:
    manager._proc = owned_process
    reachable = {"value": False}
    # Tied to the real process, not a free-standing flag: once stop() actually
    # terminates `owned_process`, the port genuinely frees up.
    monkeypatch.setattr(manager, "is_reachable", lambda: reachable["value"])
    monkeypatch.setattr(manager, "is_port_in_use", lambda: owned_process.poll() is None)

    real_popen = subprocess.Popen

    def _fake_popen(*_args: object, **_kwargs: object) -> subprocess.Popen:
        reachable["value"] = True  # the fresh process answers /healthz at once
        return real_popen(
            [sys.executable, "-c", "import time; time.sleep(60)"], creationflags=NO_WINDOW
        )

    monkeypatch.setattr(subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(manager, "_wait_until_ready", lambda: None)
    new_status = manager.restart()
    owned_process.wait(timeout=5)
    assert owned_process.poll() is not None  # the wedged original was terminated
    assert new_status.running and new_status.ownership == OWNERSHIP_OURS
    manager._proc.kill()
    manager._proc.wait(timeout=5)


def test_restart_refuses_a_wedged_external_process(
    manager: WebappManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager, "is_reachable", lambda: False)
    monkeypatch.setattr(manager, "is_port_in_use", lambda: True)
    with pytest.raises(RuntimeError, match="externally"):
        manager.restart()


def test_child_pid_names_the_live_spawned_child_only(manager: WebappManager, owned_process) -> None:
    assert manager.child_pid is None
    manager._proc = owned_process
    assert manager.child_pid == owned_process.pid
    owned_process.kill()
    owned_process.wait(timeout=5)
    assert manager.child_pid is None


@pytest.mark.parametrize(("platform", "refused"), [("win32", 10061), ("darwin", 61), ("linux", 111)])
def test_the_port_probe_reads_each_platforms_refusal_as_free(
    platform: str, refused: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers, asked = [0, refused], []  # connect_ex: 0 for a listener, else that OS's "connection refused"

    @contextlib.contextmanager
    def fake_socket(*_: object) -> Iterator[SimpleNamespace]:
        yield SimpleNamespace(settimeout=lambda _s: None,
                              connect_ex=lambda address: asked.append(address) or answers.pop(0))

    monkeypatch.setattr(manager_module, "socket", SimpleNamespace(
        socket=fake_socket, AF_INET=socket.AF_INET, SOCK_STREAM=socket.SOCK_STREAM))
    probe = WebappManager(WebappManagerConfig(host="0.0.0.0", port=8449))
    assert probe.is_port_in_use() is True, platform
    assert probe.is_port_in_use() is False, platform
    assert asked == [("127.0.0.1", 8449)] * 2  # a wildcard bind is asked on loopback


@pytest.mark.parametrize(
    ("host", "named"), [("127.0.0.1", False), ("::1", False), ("localhost", False), ("0.0.0.0", True)]
)
def test_only_a_bind_other_devices_reach_is_given_the_certificate_name(
    host: str, named: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager_module, "cert_hostname", lambda: "pc.example.ts.net")
    monkeypatch.setattr(manager_module, "cert_paths", lambda: None)
    bound = WebappManager(WebappManagerConfig(host=host, port=8449))
    assert bound.public_url == ("https://pc.example.ts.net:8449" if named else bound.base_url)


@pytest.mark.parametrize(
    ("host", "authority"), [("127.0.0.1", "127.0.0.1"), ("::1", "[::1]"), ("0.0.0.0", "127.0.0.1")]
)
def test_the_loopback_url_brackets_an_ipv6_host(
    host: str, authority: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager_module, "cert_paths", lambda: None)
    bound = WebappManager(WebappManagerConfig(host=host, port=8449))
    assert bound.base_url == f"http://{authority}:8449"


@pytest.mark.parametrize("server", ["hypercorn", "uvicorn"])
def test_a_child_that_exits_during_startup_is_reported_with_its_configured_server(server: str) -> None:
    dead = WebappManager(WebappManagerConfig(host="127.0.0.1", port=8449, server=server))
    with pytest.raises(RuntimeError, match=rf"exited before becoming ready \(server: {server}\)"):
        dead._wait_until_ready()
