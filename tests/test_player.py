"""The public quiz player listener (#49): a separate app on loopback, started by
the main app's lifespan, serving ``/play*`` only — and optional, so a busy port
never takes the main app down."""

from __future__ import annotations

import json
import os
import socket
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

import pytest
from fastapi.testclient import TestClient
from starlette.routing import Mount
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from app.webapp.player import listener
from app.webapp.player.server import STATIC_DIR as PLAYER_STATIC
from app.webapp.player.server import create_player_app
from tests.conftest import write_test_config

LISTENER_LOG = "app.webapp.player.listener"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _get(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status, r.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def _with_player_port(root: Path, port: int) -> None:
    write_test_config(Path(os.environ["FS_CONFIG_PATH"]), session_root=str(root / "sessions"),
                      quiz={"public_port": port, "public_url": ""})


@pytest.fixture
def player(isolated_env: Path) -> Iterator[tuple[TestClient, str]]:
    """The main app (in-process) with its player listener on a real free port."""
    from app.webapp.server import create_app

    port = _free_port()
    _with_player_port(isolated_env, port)
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as main:
        yield main, f"127.0.0.1:{port}"


def test_player_app_routes_are_play_only(client) -> None:
    app = create_player_app(client.app.state.quiz)
    paths = [r.path for r in app.routes]
    assert paths, "the player app has no routes"
    assert all(p == "/play" or p.startswith("/play/") for p in paths), paths
    # One mount: its own static folder (never the main app's /static or anything shared with :8449).
    mounts = [r for r in app.routes if isinstance(r, Mount)]
    assert [(m.path, Path(m.app.directory).resolve()) for m in mounts] == [("/play/static", PLAYER_STATIC.resolve())]
    assert PLAYER_STATIC.resolve().is_relative_to(Path(__file__).resolve().parents[1] / "app" / "webapp" / "player")
    assert app.openapi_url is None and app.docs_url is None and app.redoc_url is None
    app.state.detach()


def test_listener_serves_the_player_app_only(player) -> None:
    main, addr = player
    assert main.app.state.player.running
    status, html = _get(f"http://{addr}/play")
    assert status == 200 and "<title>Join</title>" in html
    status, body = _get(f"http://{addr}/play/api/ping")
    assert status == 200 and json.loads(body)["ok"] is True
    with connect(f"ws://{addr}/play/ws", open_timeout=5) as ws:
        ws.send(json.dumps({"op": "ping", "t": 1}))
        assert json.loads(ws.recv(timeout=5))["type"] == "pong"

    # Nothing of the main app is reachable through the player port…
    for path in ("/presenter", "/stage", "/", "/remote", "/api/sessions", "/api/version", "/healthz",
                 "/static/css/tokens.css", "/docs", "/openapi.json"):
        assert _get(f"http://{addr}{path}")[0] == 404, path
    with pytest.raises(InvalidStatus):
        connect(f"ws://{addr}/ws", open_timeout=5)
    # …and the main app itself is untouched.
    assert main.get("/healthz").json() == {"ok": True, "service": "facilitation-suite"}
    assert main.get("/play").status_code == 404


@pytest.mark.windows_only
def test_listener_stops_with_the_main_app(isolated_env: Path) -> None:
    from app.webapp.server import create_app

    port = _free_port()
    _with_player_port(isolated_env, port)
    with TestClient(create_app(), client=("127.0.0.1", 50000)):
        assert _get(f"http://127.0.0.1:{port}/play")[0] == 200
    with socket.socket() as s:  # the port is free again once the main app stopped
        s.bind(("127.0.0.1", port))


@pytest.mark.parametrize("holder", ["127.0.0.1", "0.0.0.0"])
def test_busy_port_is_logged_and_the_main_app_keeps_serving(isolated_env: Path, caplog, holder: str) -> None:
    from app.webapp.server import create_app

    with socket.socket() as squatter:
        squatter.bind((holder, 0))
        squatter.listen()
        port = squatter.getsockname()[1]
        _with_player_port(isolated_env, port)
        with caplog.at_level("ERROR", logger=LISTENER_LOG), TestClient(create_app(), client=("127.0.0.1", 50000)) as main:
            assert not main.app.state.player.running
            assert main.get("/healthz").json() == {"ok": True, "service": "facilitation-suite"}
    errors = [r.getMessage() for r in caplog.records if r.name == LISTENER_LOG and r.levelname == "ERROR"]
    assert len(errors) == 1
    assert "❌ quiz player listener" in errors[0] and f":{port} is busy" in errors[0]


def test_port_zero_turns_the_listener_off(client, caplog) -> None:
    assert client.app.state.player.running is False
    assert client.app.state.config.quiz.public_port == 0


def test_quiz_config_defaults_and_sample() -> None:
    from src.configuration.config import CONFIG_SAMPLE_PATH, AppConfig

    assert AppConfig().quiz.public_port == 8451
    assert AppConfig().quiz.public_url == ""
    sample = json.loads(CONFIG_SAMPLE_PATH.read_text(encoding="utf-8"))
    assert sample["quiz"] == {"public_port": 8451, "public_url": ""}


# ---- the port-holder probe per platform (faked sockets: nothing is bound) ----

# (platform, SO_EXCLUSIVEADDRUSE where the OS has it, that OS's "address already in use")
BIND_PLATFORMS = [("win32", -5, 10048), ("darwin", None, 48), ("linux", None, 98)]


class _BindSocket:
    def __init__(self, held: Optional[str], code: int) -> None:
        self.held, self.code = held, code
        self.options: list[tuple[int, int, int]] = []
        self.bound: Optional[tuple[str, int]] = None
        self.closed = False
        self.listening = False

    def setsockopt(self, level: int, name: int, value: int) -> None:
        self.options.append((level, name, value))

    def bind(self, address: tuple[str, int]) -> None:
        if address[0] == self.held:
            raise OSError(self.code, "address already in use")
        self.bound = address

    def listen(self, _backlog: int) -> None:
        self.listening = True

    def setblocking(self, _flag: bool) -> None:
        pass

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> _BindSocket:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def _fake_sockets(monkeypatch: pytest.MonkeyPatch, exclusive: Optional[int], code: int,
                  held: Optional[str] = None) -> list[_BindSocket]:
    made: list[_BindSocket] = []

    def make(*_: object) -> _BindSocket:
        made.append(_BindSocket(held, code))
        return made[-1]

    monkeypatch.setattr(listener, "_EXCLUSIVE", exclusive)
    monkeypatch.setattr(listener, "socket", SimpleNamespace(
        socket=make, AF_INET=socket.AF_INET, SOCK_STREAM=socket.SOCK_STREAM, SOL_SOCKET=socket.SOL_SOCKET))
    return made


@pytest.mark.parametrize(("platform", "exclusive", "code"), BIND_PLATFORMS)
def test_a_free_player_port_is_probed_on_the_wildcard_then_held_on_loopback(
    platform: str, exclusive: Optional[int], code: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = _fake_sockets(monkeypatch, exclusive, code)
    sock = listener.bind_player_socket(8451)
    probe, held = made
    assert probe.bound == ("0.0.0.0", 8451) and probe.closed
    assert sock is held and held.bound == ("127.0.0.1", 8451) and not held.closed
    assert held.listening and not probe.listening  # the wildcard socket never accepts anything
    wanted = [] if exclusive is None else [(socket.SOL_SOCKET, exclusive, 1)]
    assert probe.options == held.options == wanted, platform


@pytest.mark.parametrize(("platform", "exclusive", "code"), BIND_PLATFORMS)
@pytest.mark.parametrize(("holder", "sockets"), [("0.0.0.0", 1), ("127.0.0.1", 2)])
def test_a_held_player_port_raises_and_leaves_no_socket_open(
    platform: str, exclusive: Optional[int], code: int, holder: str, sockets: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = _fake_sockets(monkeypatch, exclusive, code, held=holder)
    with pytest.raises(OSError) as busy:
        listener.bind_player_socket(8451)
    assert busy.value.errno == code, platform
    assert len(made) == sockets and all(s.closed for s in made)
