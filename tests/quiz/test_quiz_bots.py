"""The load bots' target guard (#56, #82): never the live app, never the live public player."""

from __future__ import annotations

import contextlib
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.conftest import write_test_config


@pytest.fixture
def bots(isolated_env: Path):  # noqa: ANN201 — the script module
    import importlib

    write_test_config(Path(os.environ["FS_CONFIG_PATH"]), session_root=str(isolated_env / "sessions"),
                      quiz={"public_port": 0, "public_url": "https://tower.example.ts.net:10000"})
    (isolated_env / "cloudflared.yml").write_text(
        "ingress:\n  - hostname: quiz.example.test\n    service: http://127.0.0.1:8451\n"
        "  - service: http_status:404\n", encoding="utf-8")
    return importlib.import_module("scripts.demos.quiz_bots")


@pytest.mark.parametrize("base", ["https://quiz.example.test/play", "https://QUIZ.example.test",
                                  "https://tower.example.ts.net:10000/play"])
def test_the_live_public_player_is_refused(bots, base: str) -> None:
    with pytest.raises(SystemExit):
        bots.parse_args(["--player-base", base])


@pytest.mark.parametrize("base", ["https://quiz-bots.example.test/play", "https://tower.example.ts.net:10000/fs-bots",
                                  "http://127.0.0.1:18461/play"])
def test_a_temporary_hostname_or_path_is_allowed(bots, base: str) -> None:
    assert bots.parse_args(["--player-base", base]).player_base == base


def test_the_live_ports_are_refused(bots) -> None:
    for argv in (["--port", "8449"], ["--player-port", "8451"]):
        with pytest.raises(SystemExit):
            bots.parse_args(argv)


# ---- the port check and the server tree kill per platform (faked: no port, no process) ----

@pytest.mark.parametrize(("platform", "refused"), [("win32", 10061), ("darwin", 61), ("linux", 111)])
def test_the_port_check_reads_each_platforms_refusal_as_free(
    bots, platform: str, refused: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = [0, refused]

    @contextlib.contextmanager
    def fake_socket() -> Iterator[SimpleNamespace]:
        yield SimpleNamespace(settimeout=lambda _s: None, connect_ex=lambda _address: answers.pop(0))

    monkeypatch.setattr(bots, "socket", SimpleNamespace(socket=fake_socket))
    assert bots._listening(18461) is True, platform
    assert bots._listening(18461) is False, platform


def _server_to_kill(bots, root: Path, monkeypatch: pytest.MonkeyPatch, run) -> tuple[object, list[str]]:  # noqa: ANN001
    """A ``Disposable`` over a fake process, with ``run`` in place of ``subprocess.run``."""
    (root / "server.log").write_text("log", encoding="utf-8")
    calls: list[str] = []
    server = bots.Disposable(root, 18460, 18461)
    server.proc = SimpleNamespace(pid=4321, wait=lambda timeout: calls.append("wait"),
                                  fs_log=SimpleNamespace(close=lambda: calls.append("close")))
    monkeypatch.setattr(bots, "subprocess", SimpleNamespace(run=run, TimeoutExpired=subprocess.TimeoutExpired))
    monkeypatch.setattr(bots, "_listening", lambda _port: False)
    return server, calls


def test_killing_the_server_on_windows_ends_the_whole_tree(
    bots, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[list[str]] = []
    server, calls = _server_to_kill(bots, tmp_path, monkeypatch, lambda cmd, **_: ran.append(cmd))
    server.kill()
    assert ran == [["taskkill", "/F", "/T", "/PID", "4321"]] and calls == ["wait", "close"]
    assert not (tmp_path / "server.log").exists() and list(tmp_path.glob("server-*.log"))


def test_killing_the_server_on_macos_and_linux_fails_loudly(
    bots, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_taskkill(cmd: list[str], **_: object) -> None:
        raise FileNotFoundError(2, "No such file or directory", cmd[0])

    server, calls = _server_to_kill(bots, tmp_path, monkeypatch, no_taskkill)
    with pytest.raises(FileNotFoundError):
        server.kill()
    assert calls == [] and (tmp_path / "server.log").exists()  # never reported as dead


def test_the_live_player_hosts_include_the_tunnel_file(bots) -> None:
    assert "quiz.example.test" in bots.live_player_hosts()
