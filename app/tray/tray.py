"""System-tray launcher — owns the facilitation-suite webapp lifecycle behind a tray icon.

Launched by ``tray.bat`` (idempotent start; ``--restart`` is the orphan-proof
reclaim-then-start owned by the shared ``tray_lifecycle.ps1``). Menu:

    Open facilitation-suite      — open the app (the tailnet HTTPS URL when the served
                        cert names it, else the loopback URL)
    Copy URL          — clipboard that same URL (paste it on the phone)
    Restart webapp    — stop + start so a fresh build is picked up
    Status            — toast with the webapp (and quiz tunnel) state
    --
    Quit              — stop the webapp and the tunnel, and exit

When ``webapp/cloudflared.yml`` exists the tray also runs the quiz player's
Cloudflare tunnel (``src/web/tunnel.py``): an owned-and-cycled child that dies with
the tray on ``tray.bat --restart`` and is started again if it exits.

Self-heal (vendored ``app/tray/watchdog.py``):
the initial spawn retries with backoff on a background thread, a health
watchdog splits *starting* (our own child is alive inside its startup window →
back off), *dead* (not listening → respawn) and *wedged* (listening,
``/healthz`` silent → alert only). Every spawn goes through one
``RespawnGuard``, so a slow boot never leaves two webapp copies on the port, and
every attempt leaves a breadcrumb in ``webapp/watchdog.log`` — the only durable
trail under ``pythonw``, which has no ``sys.stderr``.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

from app.tray.single_instance import SingleInstance
from app.tray.watchdog import (
    DEFAULT_STARTUP_RETRY_DELAYS_S,
    BreadcrumbLog,
    HealthWatchdog,
    RespawnGuard,
    RespawnOutcome,
    retry_with_backoff,
)
from app.webapp.manager import WebappManager, WebappManagerConfig
from src.configuration import features
from src.configuration.config import AppConfig
from src.core.logger import log_path
from src.no_window import NO_WINDOW
from src.web import tunnel_switch
from src.web.tunnel import Tunnel

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
TRAY_ICON = PROJECT_ROOT / "assets" / "tray" / "facilitation-suite.ico"
FALLBACK_ICON = PROJECT_ROOT / "app" / "webapp" / "static" / "icons" / "icon-512.png"
# Gitignored (*.log). Best-effort writes, rotates past ~1 MB.
WATCHDOG_LOG = PROJECT_ROOT / "webapp" / "watchdog.log"
MUTEX_NAME = r"Global\facilitation-suite-tray"
# `clip` copies a short URL and answers in well under a second, so a child still
# alive after 10 s is wedged and must not stall the tray menu thread.
CLIP_TIMEOUT_S = 10


def _build_icon():
    """Lazy-import Pillow so plain CLI use never drags it in.

    Load the pixels and close the file: ``Image.open`` alone keeps the handle
    for the image's lifetime (the tray's), which locks the .ico against a
    ``git pull`` that updates it.
    """
    from PIL import Image

    for path in (TRAY_ICON, FALLBACK_ICON):
        if path.exists():
            with Image.open(path) as im:
                im.load()
                return im.copy()
    return Image.new("RGB", (32, 32), (10, 10, 10))


def _clipboard_copy(text: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        p = subprocess.run(
            ["clip"], input=text, text=True, check=False,
            encoding="utf-8", creationflags=NO_WINDOW,
            timeout=CLIP_TIMEOUT_S,
        )
        return p.returncode == 0
    except subprocess.TimeoutExpired:
        logger.warning("clip did not finish within %ss; clipboard not set", CLIP_TIMEOUT_S)
        return False
    except OSError as exc:
        logger.debug("clip failed: %s", exc)
        return False


def _notify(title: str, message: str) -> None:
    """Windows toast when ``winotify`` is present; always logged."""
    logger.info("🔔 %s: %s", title, message)
    if sys.platform != "win32":
        return
    try:
        from winotify import Notification  # type: ignore

        Notification(app_id="facilitation-suite", title=title, msg=message).show()
    except Exception as exc:  # noqa: BLE001 — optional dependency
        logger.debug("winotify unavailable: %s", exc)


class TrayApp:
    """Owns the webapp behind the tray icon; one instance per process."""

    def __init__(self, config: AppConfig, instance: SingleInstance) -> None:
        self.config = config
        self.instance = instance  # held for the tray's lifetime (named mutex)
        self.manager = WebappManager(WebappManagerConfig.from_app_config(config))
        self.wd_log = BreadcrumbLog(WATCHDOG_LOG)
        self.guard = RespawnGuard(self.wd_log)  # owns the one webapp child this tray spawned
        self.watchdog_stop = threading.Event()
        self.watchdog = HealthWatchdog(
            probe=self.manager.is_reachable,
            on_wedge=self._on_wedge,
            on_recover=self._on_recover,
        )
        self.starter_exc: BaseException | None = None
        self.tunnel = Tunnel(log_file=log_path("cloudflared"))

    # -- webapp lifecycle ---------------------------------------------------

    def tunnel_wanted(self) -> bool:
        """Whether the quiz's Cloudflare tunnel should be up now: switched on (webapp/tunnel_switch.json,
        off by default) and the public quiz link on in Settings, Available features."""
        return tunnel_switch.tunnel_wanted() and features.enabled(self.config, "quiz_public")

    def _on_start_attempt_failed(self, attempt: int, exc: BaseException) -> None:
        self.wd_log(f"webapp start attempt {attempt} failed: {exc}")
        logger.warning("⚠️ webapp start attempt %d failed: %s", attempt, exc)

    def _spawn(self) -> int:
        """Spawn the webapp without waiting for readiness and return the child's pid.

        A start that raised on its readiness timeout would lose the pid of a child
        that is still booting; readiness is the watchdog probe's job.
        """
        self.manager.start(wait=False)
        pid = self.manager.child_pid
        if pid is None:
            raise RuntimeError("webapp start spawned no child process")
        return pid

    def _spawn_or_adopt(self) -> None:
        if self.manager.status().running:
            self.wd_log(f"adopting the webapp already answering at {self.manager.base_url}")
            return
        self.guard.respawn(self._spawn)

    def _start(self) -> None:
        try:
            retry_with_backoff(
                self._spawn_or_adopt,
                DEFAULT_STARTUP_RETRY_DELAYS_S,
                self._on_start_attempt_failed,
            )
            self.wd_log(f"webapp spawned for {self.manager.base_url}")
            _notify("facilitation-suite starting", self.manager.public_url)
        except Exception as exc:  # noqa: BLE001 — exhausted: loud, never silent
            self.starter_exc = exc
            self.wd_log(f"webapp start FAILED permanently: {exc}")
            logger.error("❌ webapp start failed after retries: %s", exc)
            _notify("facilitation-suite start failed", str(exc))

    def _on_wedge(self, count: int) -> None:
        if self.guard.is_starting():
            # Our own child is still booting (slow after an unclean reboot): a spawn
            # now would leave two copies on one port.
            self.wd_log(f"webapp pid {self.guard.pid} still starting ({count} failed probes)")
            self.watchdog.rearm()
            return
        if self.manager.is_port_in_use():
            # Wedged: listening but not answering. Alert only — auto-killing a
            # stuck process can mask what is actually wrong.
            msg = f"webapp on :{self.config.port} listening but not answering /healthz ({count} probes)"
            self.wd_log(f"WEDGE {msg} -- use tray.bat --restart")
            logger.error("❌ %s", msg)
            _notify("facilitation-suite webapp wedged", "Listening but not answering — use tray.bat --restart")
            return
        # Dead: not listening at all — the guard stops our old child, then respawns.
        self.wd_log(f"webapp not listening ({count} consecutive failures) -- respawning")
        try:
            if self.guard.respawn(self._spawn) is RespawnOutcome.SPAWNED:
                self.wd_log("webapp respawned")
                _notify("facilitation-suite webapp respawned", self.manager.base_url)
        except Exception as exc:  # noqa: BLE001
            self.wd_log(f"webapp respawn failed: {exc}")
            logger.error("❌ webapp respawn failed: %s", exc)
            _notify("facilitation-suite respawn failed", str(exc))
        self.watchdog.rearm()  # re-evaluate next tick either way

    def _on_recover(self) -> None:
        self.guard.mark_healthy()
        self.wd_log("webapp health recovered")
        logger.info("✅ webapp answering /healthz again")
        _notify("facilitation-suite webapp recovered", self.manager.base_url)

    # -- menu actions ---------------------------------------------------------

    def open_local(self, icon, item) -> None:  # noqa: ARG002
        webbrowser.open(self.manager.open_url)

    def copy_local(self, icon, item) -> None:  # noqa: ARG002
        url = self.manager.public_url
        _notify("Copied URL" if _clipboard_copy(url) else "URL", url)

    def restart_webapp(self, icon, item) -> None:  # noqa: ARG002
        def _do_restart() -> None:
            try:
                _notify("facilitation-suite", "Restarting webapp…")
                try:
                    self.manager.restart(wait=True)
                finally:
                    # Tracked even when readiness timed out: that child is still alive.
                    pid = self.manager.child_pid
                    if pid is not None:
                        self.guard.track(pid)
                self.wd_log("webapp restarted from tray menu")
                _notify("facilitation-suite webapp restarted", self.manager.public_url)
            except Exception as exc:  # noqa: BLE001
                logger.error("❌ webapp restart failed: %s", exc)
                _notify("Restart failed", str(exc))

        threading.Thread(target=_do_restart, daemon=True).start()

    def show_status(self, icon, item) -> None:  # noqa: ARG002
        s = self.manager.status()
        tunnel = "quiz tunnel running" if self.tunnel.running() else "quiz tunnel off"
        _notify("facilitation-suite status", f"{s.detail} · {s.base_url} · {tunnel}")

    def quit_app(self, icon, item) -> None:  # noqa: ARG002
        logger.info("👋 Tray quit requested")
        self.watchdog_stop.set()
        self.tunnel.stop()
        try:
            self.manager.stop()
        except Exception as exc:  # noqa: BLE001
            logger.warning("⚠️ stop failed: %s", exc)
        self.instance.release()
        icon.stop()

    # -- run ------------------------------------------------------------------

    def run(self) -> int:
        import pystray  # type: ignore
        from pystray import Menu, MenuItem

        # Background so the icon appears while uvicorn boots (retry schedule
        # could otherwise hold the tray for up to ~50 s).
        threading.Thread(target=self._start, daemon=True).start()
        threading.Thread(
            target=self.watchdog.run, args=(self.watchdog_stop,), daemon=True
        ).start()
        threading.Thread(target=self.tunnel.supervise, args=(self.tunnel_wanted,), name="tunnel", daemon=True).start()

        menu = Menu(
            MenuItem("Open facilitation-suite", self.open_local, default=True),
            MenuItem("Copy URL", self.copy_local),
            Menu.SEPARATOR,
            MenuItem("Restart webapp", self.restart_webapp),
            MenuItem("Status", self.show_status),
            Menu.SEPARATOR,
            MenuItem("Quit", self.quit_app),
        )
        icon = pystray.Icon("facilitation-suite", icon=_build_icon(), title="facilitation-suite", menu=menu)
        icon.run()
        return 1 if self.starter_exc is not None else 0


def run_tray(config: AppConfig) -> int:
    """Run the tray icon; returns when the user picks Quit."""
    try:
        import pystray  # noqa: F401 — import-check only; TrayApp.run() re-imports
    except ImportError as exc:
        logger.error("❌ pystray not installed (%s); pip install -r requirements.txt", exc)
        return 1

    # In-process single-instance guard: tray.bat's
    # CIM pre-check can let two near-simultaneous launches through; the
    # guarantee lives in this named mutex, held for the tray's lifetime.
    instance = SingleInstance(MUTEX_NAME)
    if not instance.acquired:
        logger.info("ℹ️ Another facilitation-suite tray is already running; exiting.")
        return 0
    return TrayApp(config, instance).run()
