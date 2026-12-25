"""Webapp process manager — race-safe adopt-or-spawn for the HTTP/2 webapp child.

The same shape as the sister trays:

- ``status()`` — a real ``GET /healthz`` round-trip plus a TCP probe. A port
  open with no answer from ``/healthz`` is reported as wedged, a state of its
  own, never folded into "running".
- ``start()``  — adopts an already-listening *and reachable* webapp (no second
  spawn), refuses to adopt a wedged one, or spawns
  ``python -m app.webapp.serve`` from this venv, under the
  vendored ``cross_process_lock`` so two trays starting at once can't both
  spawn. Before the spawn it runs the cert
  auto-renew (``src.web.certs.ensure_cert_fresh``), resolves where to listen with
  ``app.webapp.bind.app_bind`` (the vendored ``src/remote_bind.py``) and passes its
  ``--host/--port/--ssl-*`` flags.
- ``stop()``   — terminates only a process *this* manager spawned; an
  externally started webapp server is left alone (``tray.bat --restart`` reclaims
  those by port, scoped to this repo's ``.venv``).

Health probes use ``http.client`` directly — one short-lived loopback request
per watchdog tick (60 s), no session needed at that cadence.
"""

from __future__ import annotations

import http.client
import logging
import os
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.tray.single_instance import cross_process_lock
from app.webapp.bind import app_bind, child_env, lan_address
from app.webapp.event_loop import LOOP_FACTORY
from src.configuration.config import AppConfig, load_config
from src.core.process_stop import stop_process
from src.no_window import NO_WINDOW
from src.remote_bind import STATE_TAILNET, Bind
from src.web.certs import cert_hostname, ensure_cert_fresh

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

OWNERSHIP_NONE = "none"
OWNERSHIP_OURS = "ours"
OWNERSHIP_EXTERNAL = "external"


@dataclass(frozen=True)
class WebappManagerConfig:
    """The port comes from ``AppConfig`` (``from_app_config``). The listen address is not
    configured here: ``app.webapp.bind`` resolves it on every start."""

    port: int
    local_port: int = 0
    # hypercorn serves HTTP/2 over the certificate; uvicorn is the HTTP/1.1 fallback.
    server: str = "hypercorn"
    startup_timeout_seconds: float = 20.0
    request_timeout_seconds: float = 1.5
    poll_interval_seconds: float = 0.4

    @classmethod
    def from_app_config(cls, config: AppConfig) -> WebappManagerConfig:
        return cls(port=config.port, local_port=config.local_port, server=config.server)


@dataclass
class WebappStatus:
    running: bool
    ownership: str
    pid: int | None
    port: int
    base_url: str
    detail: str
    # True when the port is open but ``/healthz`` does not answer: a distinct,
    # unconfirmed state, never folded into ``running`` (a port check alone cannot
    # tell wedged from healthy).
    wedged: bool = False


def _stop_child(proc: subprocess.Popen, name: str) -> None:
    """CTRL_BREAK (Windows) → terminate → kill after 5 s. Best-effort."""
    try:
        logger.info("🛑 Stopping %s (pid=%s)", name, proc.pid)
        if sys.platform == "win32":
            try:
                proc.send_signal(signal.CTRL_BREAK_EVENT)
            except Exception:  # noqa: BLE001
                pass
        stop_process(proc, 5)
    except Exception as exc:  # noqa: BLE001
        logger.debug("%s stop failed: %s", name, exc)


class WebappManager:
    """Start / stop / health-check the webapp process."""

    def __init__(self, config: WebappManagerConfig) -> None:
        self.config = config
        self._proc: subprocess.Popen | None = None
        self._bind: Bind | None = None  # what this manager last started the server on
        self._probed_scheme: str | None = None  # the scheme the last answering probe used

    @property
    def base_url(self) -> str:
        """Loopback URL — the health probe and the owner bypass."""
        scheme = self._probed_scheme or (self._bind.scheme if self._bind else "http")
        return f"{scheme}://127.0.0.1:{self.config.port}"

    @property
    def public_url(self) -> str:
        """The URL to open / share from another device: the tailnet name when the served cert
        carries one (no browser warning), this PC's address when the leaf is self-signed (the
        browser asks once to proceed), else the loopback URL — a server that only listens on this
        PC, or one this manager did not start, has no other address to give."""
        bind = self._bind
        if bind is None or not bind.remote:
            return self.base_url
        host = cert_hostname() if bind.state == STATE_TAILNET else None
        host = host or lan_address()
        return f"https://{host}:{self.config.port}" if host else self.base_url

    @property
    def local_url(self) -> str | None:
        """The plain-HTTP loopback URL of the local listener, or ``None`` when it is off."""
        return f"http://127.0.0.1:{self.config.local_port}" if self.config.local_port else None

    @property
    def open_url(self) -> str:
        """The URL to open on *this PC*: the local listener when the app speaks HTTPS (the
        certificate does not name the loopback address, so the loopback HTTPS URL would warn) and
        the listener answers — it is optional, a busy port leaves it down — else ``public_url``."""
        local = self.local_url
        if local and self.base_url.startswith("https") and self.is_local_listener_up():
            return local
        return self.public_url

    @property
    def child_pid(self) -> int | None:
        """The pid of the webapp child this manager spawned and that is still alive, else ``None``.

        ``start(wait=False)`` returns before the child binds, so its status carries no pid yet;
        the tray's respawn guard reads the pid here."""
        proc = self._proc
        return proc.pid if proc is not None and proc.poll() is None else None

    def is_local_listener_up(self) -> bool:
        """A real ``/healthz`` round-trip on the local listener."""
        try:
            conn = http.client.HTTPConnection("127.0.0.1", self.config.local_port,
                                              timeout=self.config.request_timeout_seconds)
            try:
                conn.request("GET", "/healthz")
                return conn.getresponse().status == 200
            finally:
                conn.close()
        except (OSError, http.client.HTTPException):
            return False

    def is_reachable(self) -> bool:
        """A real ``/healthz`` round-trip — a port check cannot see a wedge."""
        host = "127.0.0.1"
        timeout = self.config.request_timeout_seconds
        likely_tls = self.base_url.startswith("https")  # the scheme that answered last is tried first
        for use_tls in (likely_tls, not likely_tls):
            try:
                if use_tls:
                    import ssl

                    ctx = ssl.create_default_context()
                    ctx.check_hostname = False
                    # probe-fake-exempt: comment-only change, the probe itself is untouched
                    # security-exempt: this app's own server on 127.0.0.1, whose certificate names the tailnet host
                    ctx.verify_mode = ssl.CERT_NONE
                    conn: http.client.HTTPConnection = http.client.HTTPSConnection(
                        host, self.config.port, timeout=timeout, context=ctx
                    )
                else:
                    conn = http.client.HTTPConnection(host, self.config.port, timeout=timeout)
                try:
                    conn.request("GET", "/healthz")
                    if conn.getresponse().status == 200:
                        self._probed_scheme = "https" if use_tls else "http"
                        return True
                finally:
                    conn.close()
            except (OSError, http.client.HTTPException):
                continue
        return False

    def is_port_in_use(self) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.2)
            return s.connect_ex(("127.0.0.1", self.config.port)) == 0

    def status(self) -> WebappStatus:
        running_here = self._proc is not None and self._proc.poll() is None
        reachable = self.is_reachable()
        if not reachable and not self.is_port_in_use():
            return WebappStatus(False, OWNERSHIP_NONE, None, self.config.port,
                                self.base_url, "not running")
        if not reachable:
            # Port open, /healthz silent: wedged, not confirmed running either way.
            ownership = OWNERSHIP_OURS if running_here else OWNERSHIP_EXTERNAL
            pid = self._proc.pid if running_here else None
            return WebappStatus(False, ownership, pid, self.config.port, self.base_url,
                                "wedged (listening, /healthz not answering)", wedged=True)
        if running_here:
            return WebappStatus(True, OWNERSHIP_OURS, self._proc.pid, self.config.port,
                                self.base_url, "running (started by this tray)")
        return WebappStatus(True, OWNERSHIP_EXTERNAL, None, self.config.port,
                            self.base_url, "running (external — adopted)")

    def start(self, wait: bool = True) -> WebappStatus:
        # Serialize status()-then-Popen across processes: the loser of a
        # simultaneous start blocks, re-checks, and adopts the now-listening
        # webapp instead of spawning a duplicate. Fails open on a mutex glitch.
        with cross_process_lock(rf"Global\facilitation-suite-webapp-start-{self.config.port}"):
            current = self.status()
            if current.wedged:
                raise RuntimeError(
                    f"webapp on :{self.config.port} is listening but /healthz is not "
                    "answering (wedged) — not adopting it as running; use tray.bat --restart"
                )
            if current.running and current.ownership == OWNERSHIP_OURS:
                logger.info("ℹ️ Webapp already %s", current.detail)
                return current
            if current.running:
                logger.info("🔗 Adopting external webapp at %s", current.base_url)
                return current

            # Auto-renew a Tailscale leaf expiring within ~30 days BEFORE
            # the server binds (scaffold app-onboarding §2a) — never blocks.
            ensure_cert_fresh(sys.executable)
            self._bind = app_bind(load_config())
            self._probed_scheme = None
            cmd = self._build_command(self._bind)
            logger.info("🚀 Starting webapp (%s): %s", self._bind.state, " ".join(cmd))
            env = os.environ.copy()
            env.update(child_env(self._bind))
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"
            popen_kwargs: dict[str, Any] = dict(
                cwd=str(PROJECT_ROOT),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
            )
            if sys.platform == "win32":
                popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | NO_WINDOW
            try:
                self._proc = subprocess.Popen(cmd, **popen_kwargs)
            except FileNotFoundError as exc:
                raise RuntimeError(f"python launcher not found: {exc}") from exc
            except Exception as exc:
                raise RuntimeError(f"failed to launch webapp: {exc}") from exc

            if wait:
                self._wait_until_ready()
            return self.status()

    def restart(self, wait: bool = True) -> WebappStatus:
        status = self.status()
        if status.ownership == OWNERSHIP_EXTERNAL and (status.running or status.wedged):
            raise RuntimeError(
                f"Webapp is {status.detail} and was started externally — use tray.bat --restart"
            )
        if status.running or status.wedged:
            self.stop()
        return self.start(wait=wait)

    def stop(self) -> WebappStatus:
        status = self.status()
        if status.ownership == OWNERSHIP_EXTERNAL:
            logger.info("✋ Leaving external webapp running (not ours)")
            return status
        # Gate on the process handle, not status.running: a wedged process we spawned
        # (port open, /healthz silent) still needs terminating, even though status()
        # no longer folds it into "running".
        if self._proc is None or self._proc.poll() is not None:
            return status
        try:
            _stop_child(self._proc, "webapp")
        finally:
            self._proc = None
        return WebappStatus(False, OWNERSHIP_NONE, None, self.config.port, self.base_url, "stopped")

    def _build_command(self, bind: Bind) -> list[str]:
        return [
            sys.executable, "-m", "app.webapp.serve",
            *bind.serve_args(),
            "--log-level", "warning",
            "--loop", LOOP_FACTORY,
            "--server", self.config.server,
        ]

    def _wait_until_ready(self) -> None:
        deadline = time.time() + self.config.startup_timeout_seconds
        while time.time() < deadline:
            if self._proc is None or self._proc.poll() is not None:
                raise RuntimeError(f"webapp exited before becoming ready (server: {self.config.server})")
            if self.is_reachable():
                logger.info("✅ Webapp ready at %s", self.base_url)
                return
            time.sleep(self.config.poll_interval_seconds)
        raise RuntimeError(
            f"webapp did not become ready within {self.config.startup_timeout_seconds}s"
        )
