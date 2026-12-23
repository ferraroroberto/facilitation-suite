"""The second listener: the player app on ``127.0.0.1:<quiz.public_port>``.

Started inside the main app's lifespan as a task on the **same event loop**,
with the main app's one ``QuizService`` (the player routes call it directly —
no second engine), stopped when the main app stops. ``scripts/launcher.py`` and the
tray stay as they are.

- **Loopback only, always.** Whatever ``config.host`` says, this binds
  ``127.0.0.1``: the only way in from outside is the local ``cloudflared``
  (the Cloudflare tunnel, ``src/web/tunnel.py``) or, as the fallback, Tailscale Funnel.
- **Optional.** A busy port logs one distinct ❌ line and the main app keeps
  serving — the deck must never die because of the quiz. We bind the socket
  ourselves (uvicorn's own bind failure calls ``sys.exit``) with
  ``SO_EXCLUSIVEADDRUSE`` on Windows, after checking that no other process
  holds the port on the wildcard address either (Windows would otherwise let a
  loopback bind sit silently beside someone else's ``0.0.0.0`` listener).
- **Not the signal owner.** The main uvicorn server handles Ctrl+C / SIGTERM;
  this one never installs signal handlers.
- **Out of the access log.** Its request lines are dropped (``QuietPlayerRequests``
  on ``uvicorn.access``): 60 phones polling once a second would flood the log, and
  the polling URL carries each player's secret. The logger is shared with the main
  server, so this filters by path instead of uvicorn's ``access_log=False``, which
  would empty that logger's handlers for the main app too.
- **Bounded.** It holds at most ``MAX_CONNECTIONS`` connections at once (``_CappedHTTPProtocol``);
  the main app shares its loop and must keep room on it.
- ``public_port = 0`` turns it off (the unit tests do; e2e uses a free port).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
import time
from collections.abc import Generator
from typing import Optional

import uvicorn
from fastapi import FastAPI
from uvicorn.protocols.http.auto import AutoHTTPProtocol

from app.webapp.player.server import PREFIX, create_player_app
from src.forms.service import FormsService
from src.quiz.service import QuizService
from src.room.polls import RoomPolls

logger = logging.getLogger(__name__)

HOST = "127.0.0.1"
START_TIMEOUT_S = 5.0
STOP_TIMEOUT_S = 5.0
# Connections the player listener holds open at once; one more is closed as it arrives and the phone
# retries. It shares the main app's selector loop, and Windows select() takes at most 512 sockets per
# call (probed on Python 3.14), so this leaves the rest for the main app.
MAX_CONNECTIONS = 400
LOG_TURNED_AWAY_EVERY_S = 60.0
_EXCLUSIVE = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)  # Windows only
ACCESS_LOGGER = "uvicorn.access"


class _CappedHTTPProtocol(AutoHTTPProtocol):
    """uvicorn's HTTP protocol, closing a connection that arrives while the listener already holds
    ``MAX_CONNECTIONS`` (HTTP and WebSocket alike: uvicorn counts both in ``connections``). Closed
    inside ``connection_made``, so the loop never starts watching its socket."""

    _turned_away = False
    _last_logged = -LOG_TURNED_AWAY_EVERY_S

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        if len(self.connections) >= MAX_CONNECTIONS:
            self._turned_away = True
            transport.close()
            now = time.monotonic()
            if now - _CappedHTTPProtocol._last_logged >= LOG_TURNED_AWAY_EVERY_S:
                _CappedHTTPProtocol._last_logged = now
                logger.warning("⚠️ quiz player listener: %d connections open — new ones are closed until some end "
                               "(logged once a minute)", len(self.connections))
            return
        super().connection_made(transport)

    def connection_lost(self, exc: Optional[Exception]) -> None:
        if not self._turned_away:
            super().connection_lost(exc)


class QuietPlayerRequests(logging.Filter):
    """Drop access-log lines for ``/play…`` (uvicorn's args: client, method, path, version, status)."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        return not (isinstance(args, tuple) and len(args) > 2 and str(args[2]).startswith(PREFIX))


def quiet_player_requests() -> None:
    lg = logging.getLogger(ACCESS_LOGGER)
    if not any(isinstance(f, QuietPlayerRequests) for f in lg.filters):
        lg.addFilter(QuietPlayerRequests())


class EmbeddedServer(uvicorn.Server):
    """A uvicorn server that leaves signal handling to the main server."""

    @contextlib.contextmanager
    def capture_signals(self) -> Generator[None]:
        yield


def _exclusive_socket(family: socket.AddressFamily = socket.AF_INET) -> socket.socket:
    sock = socket.socket(family, socket.SOCK_STREAM)
    if _EXCLUSIVE is not None:
        sock.setsockopt(socket.SOL_SOCKET, _EXCLUSIVE, 1)
    return sock


def bind_player_socket(port: int) -> socket.socket:
    """The listening socket on ``127.0.0.1:port``; ``OSError`` when anyone else holds the port."""
    with _exclusive_socket() as probe:  # someone on 0.0.0.0:port (or 127.0.0.1:port) → busy
        # security-exempt: a port-busy check that never listens and closes at once; the listener binds loopback
        probe.bind(("0.0.0.0", port))
    sock = _exclusive_socket()
    try:
        sock.bind((HOST, port))
        sock.listen(128)
        sock.setblocking(False)
    except OSError:
        sock.close()
        raise
    return sock


class EmbeddedListener:
    """The lifecycle both embedded listeners share: bind our own socket, serve as a task on the main
    loop, wait for the server to come up, stop it cleanly or force it. A subclass supplies its uvicorn
    ``Config`` and its log wording, plus ``_prepare`` / ``_before_stop`` when it has work around the server."""

    label = "listener"  # in every log line: "<label>: ..."
    task_name = "listener"
    off_setting = "port"  # the config key whose 0 turns it off, named in the "off" line
    busy_consequence = ""  # what a busy port costs, in the ❌ line
    path = ""  # the URL path the listener answers on, in the ✅ line
    note = ""  # the one-phrase reach of the listener, in the ✅ line
    log = logger

    def __init__(self, port: int) -> None:
        self.port = port
        self.server: Optional[EmbeddedServer] = None
        self.task: Optional[asyncio.Task[None]] = None

    @property
    def running(self) -> bool:
        return self.server is not None and self.server.started and self.task is not None and not self.task.done()

    def _prepare(self) -> None:
        """Runs once the socket is bound, before the server is built."""

    def _config(self) -> uvicorn.Config:
        raise NotImplementedError

    def _before_stop(self) -> None:
        """Runs first in ``stop``, even when the server never came up."""

    async def start(self) -> bool:
        """Bind and serve; ``False`` (logged) when disabled, busy or not up in time — never raises."""
        if not self.port:
            self.log.info("ℹ️ %s off (%s = 0)", self.label, self.off_setting)
            return False
        try:
            sock = bind_player_socket(self.port)
        except (OSError, OverflowError) as exc:
            self.log.error("❌ %s: %s:%d is busy or unusable (%s) — %s", self.label, HOST, self.port, exc, self.busy_consequence)
            return False
        self._prepare()
        self.server = EmbeddedServer(self._config())
        self.task = asyncio.create_task(self.server.serve(sockets=[sock]), name=self.task_name)
        self.task.add_done_callback(self._on_done)
        deadline = asyncio.get_running_loop().time() + START_TIMEOUT_S
        while not self.server.started and not self.task.done():
            if asyncio.get_running_loop().time() > deadline:
                self.log.error("❌ %s: not serving %s:%d after %.0f s", self.label, HOST, self.port, START_TIMEOUT_S)
                await self.stop()
                return False
            await asyncio.sleep(0.02)
        if not self.running:
            return False
        self.log.info("✅ %s on http://%s:%d%s (%s)", self.label, HOST, self.port, self.path, self.note)
        return True

    def _on_done(self, task: asyncio.Task[None]) -> None:
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            self.log.error("❌ %s crashed: %r", self.label, exc, exc_info=exc)

    async def stop(self) -> None:
        """Ask the server to finish; force it after ``STOP_TIMEOUT_S``."""
        self._before_stop()
        if self.server is None or self.task is None:
            return
        self.server.should_exit = True
        try:
            await asyncio.wait_for(asyncio.shield(self.task), timeout=STOP_TIMEOUT_S)
        except TimeoutError:
            self.log.warning("⚠️ %s: no clean stop in %.0f s — forcing it", self.label, STOP_TIMEOUT_S)
            self.server.force_exit = True
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self.task
        except Exception:  # noqa: BLE001 — already logged by _on_done
            pass
        self.log.info("👋 %s stopped", self.label)
        self.server = None
        self.task = None


class PlayerListener(EmbeddedListener):
    """Owns the player app's uvicorn server for the lifetime of the main app."""

    label = "quiz player listener"
    task_name = "quiz-player-listener"
    off_setting = "quiz.public_port"
    busy_consequence = (
        "the public quiz is OFF; the main app keeps serving. Free the port (only the player app may use it) and restart."
    )
    path = "/play"
    note = "public only through the tunnel"

    def __init__(self, port: int, quiz: QuizService, polls: Optional[RoomPolls] = None,
                 forms: Optional[FormsService] = None) -> None:
        super().__init__(port)
        self.quiz, self.polls, self.forms = quiz, polls, forms
        self.app: Optional[FastAPI] = None

    def _prepare(self) -> None:
        self.app = create_player_app(self.quiz, self.polls, self.forms)
        quiet_player_requests()

    def _config(self) -> uvicorn.Config:
        return uvicorn.Config(
            self.app,
            lifespan="off",
            log_config=None,  # the process's logging is already configured; don't reset it
            access_log=True,  # False would empty the shared uvicorn.access logger (see the module docstring)
            # cloudflared and Funnel forward from loopback with the phone's public IP as the LAST
            # X-Forwarded-For entry (see ratelimit.py); trusted from 127.0.0.1 only, uvicorn takes the
            # rightmost untrusted entry, so request.client is the phone whatever the phone sent.
            proxy_headers=True,
            forwarded_allow_ips="127.0.0.1",
            ws_ping_interval=20.0,
            ws_ping_timeout=20.0,
            http=_CappedHTTPProtocol,
        )

    def _before_stop(self) -> None:
        if self.app is not None:
            self.app.state.detach()  # the quiz stops pushing to this app's sockets
            self.app = None
