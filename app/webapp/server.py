"""FastAPI webapp — the facilitation-suite server on :8449.

Pages (``app/webapp/routers/pages.py``):

    GET /            → the app (Sessions · Plan · Groups · Results tabs, Settings)
    GET /presenter   → the presenter cockpit (second monitor)
    GET /stage       → the stage (full-screen on the display OBS captures)
    WS  /ws          → the live session: state snapshots out, intents in
                       (``app/webapp/routers/live.py``, ``src/live/hub.py``)
    /api/chat/…      → the Zoom chat: the reader process posts here (loopback
                       only), views read it (``src/chat/``)
    /api/quiz/…      → the quiz's join QR code (``app/webapp/routers/quiz.py``)
    /api/copilot/…   → the live copilot's overlay settings, local-only switch and injected
                       transcript (``src/copilot/``; the overlay window is ``app/tray/overlay/``)
    GET /healthz     → liveness
    GET /api/version → build identity (git_sha captured at import, schema version)

At startup the lifespan takes the session that was live when the server
stopped live again (``LiveHub.resume_last``; off with ``live.resume_on_start``).

The lifespan also runs the **quiz player listener** — a second, separate app on
``127.0.0.1:<quiz.public_port>`` (``app/webapp/player/``), the only surface the
Cloudflare tunnel publishes (``src/web/tunnel.py``, run by the tray). It shares this
loop and the one ``QuizService``, never this app's routes. A second listener serves *this*
app in plain HTTP on ``127.0.0.1:<local_port>`` (``app/webapp/local_listener.py``): what the
tray opens on this PC, with no certificate and no tailnet hop.

Static assets carry one fleet hash (``?v=``, ``src/web/static_versioning.py``) and are cached for good
under it (``app/webapp/assets.py``); the pages stay ``no-cache``, so a restart with changed assets
moves every URL and a stale asset cannot be served.

Errors are one JSON envelope everywhere — ``{"error": {"code", "message",
"detail"?}}``.

Run through the vendored launch module with the pinned selector loop (Windows proactor
wedges on an aborted client):

    python -m app.webapp.serve --host 0.0.0.0 --port 8449 \
        --loop app.webapp.event_loop:selector_loop_factory
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from app.tray.overlay.process import OverlayProcess
from app.webapp import features_wiring
from app.webapp.assets import CachingStaticFiles
from app.webapp.auth import RemoteAuth, redact_server_logs, require_authenticated
from app.webapp.bind import serving_scheme
from app.webapp.errors import error_response
from app.webapp.feature_gate import remote_token
from app.webapp.local_listener import LocalListener
from app.webapp.pairing import PairingTickets
from app.webapp.player.listener import PlayerListener
from app.webapp.route_pools import PROCESSES, run_on
from app.webapp.routers import (
    actions,
    activities,
    chat,
    copilot,
    data_structure,
    forms,
    groups,
    live,
    pages,
    quiz,
    rebuild,
    recorded,
    results,
    sessions,
    settings,
    slides,
    wrapup,
)
from app.webapp.security_headers import SecurityHeaders
from src.activities.registry import STAGE_DIR as ACTIVITY_STAGE_DIR
from src.build_info import build_identity
from src.chat.hub import ChatHub
from src.chat.process import ReaderProcess
from src.compression import StreamSafeGZipMiddleware
from src.configuration import features
from src.configuration.config import data_dir, load_config, profiles
from src.copilot.after_call import AfterCall
from src.copilot.service import CopilotService
from src.core.errors import DomainError
from src.core.logger import configure_logging
from src.forms.model import FORM_TYPE
from src.forms.service import FormsService
from src.health_routes import health_router
from src.importer.service import Importer
from src.live.actions import Action, register
from src.live.capture import CaptureService
from src.live.hub import LiveError, LiveHub
from src.music.service import MusicService
from src.music.spotify_login import Login as SpotifyLogin
from src.obs.service import ObsService
from src.quiz.chat import ChatAnswers
from src.quiz.cues import QuizCues
from src.quiz.reach import OK as REACH_OK
from src.quiz.reach import QuizReach
from src.quiz.service import QUIZ_TYPES, QuizService
from src.request_timing import RequestTimingMiddleware
from src.results.analysis_run import AnalysisRuns
from src.room.controls import control_of
from src.room.polls import JOIN_TYPE, RoomPolls
from src.room.service import RoomService
from src.runtime_data import runtime_data_dir, runtime_db_path
from src.schema_routes import SchemaDatabase
from src.self_restart import TRAY_RESTART, RestartTarget, restart_router
from src.sessions.store import SessionStore
from src.usage_log import usage_router
from src.web.certs import cert_paths
from src.web.static_versioning import AssetVersions

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"
THEMES_DIR = Path(__file__).resolve().parents[2] / "assets" / "themes"
BUILD = build_identity()
ASSETS = AssetVersions({"/static": STATIC_DIR, "/themes": THEMES_DIR, "/activities": ACTIVITY_STAGE_DIR})
# An overlay started only for Settings' sample stops this long after it, unless Copilot is on by then.
OVERLAY_SAMPLE_KEEP_S = 60
OVERLAY_WATCH_S = 15  # how often a dead overlay is noticed while Copilot is on and wants it
LAST_LIVE_FILE = "live.json"  # data/: the session that is live, for the resume at startup
USAGE_DB_FILE = "usage.sqlite3"  # the usage log (views and control ids only), in the runtime-data dir
USAGE_DB_ENV = "FS_USAGE_DB"  # full-path override; the test harnesses point it at a temp file


async def _keep_overlay_up(app: FastAPI) -> None:
    """While Copilot is on with the overlay enabled, start the overlay again if it is gone (a crash, a kill)."""
    while True:
        await asyncio.sleep(OVERLAY_WATCH_S)
        cfg = app.state.config
        if (features.enabled(cfg, "copilot") and app.state.copilot.on and cfg.copilot.overlay.enabled
                and not app.state.overlay.running()):
            await run_on(PROCESSES, app.state.overlay.start)


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    cfg = app.state.config
    app.state.live.bind(asyncio.get_running_loop())
    monitor = asyncio.create_task(app.state.chat.monitor())
    app.state.obs.start()
    player = PlayerListener(cfg.quiz.public_port, app.state.quiz, app.state.polls, app.state.forms)
    app.state.player = player
    if features.enabled(cfg, "quiz_public"):
        await player.start()  # optional: a busy port is logged, never fatal
    local = LocalListener(cfg.local_port, app)
    app.state.local_listener = local
    await local.start()  # optional too: the tray falls back to the HTTPS URL
    reach = asyncio.create_task(app.state.quiz_reach.run_periodic(), name="quiz-reach")
    overlay_watch = asyncio.create_task(_keep_overlay_up(app), name="overlay-watch")
    # After every service is wired and the loop bound (timers, the quiz, the music): the session
    # that was live when the server stopped comes back by itself.
    if cfg.live.resume_on_start:
        app.state.live.resume_last()
    else:
        logger.info("ℹ️ live: resume at startup is off (config live.resume_on_start) — go live by hand")
    logger.info("✅ facilitation-suite up — build %s · port %d · config %s", BUILD["git_sha"], cfg.port, cfg.source)
    yield
    reach.cancel()
    overlay_watch.cancel()
    await local.stop()
    await player.stop()
    monitor.cancel()
    app.state.obs.stop()
    await run_on(PROCESSES, app.state.music.close)
    await run_on(PROCESSES, app.state.reader_process.stop)
    app.state.copilot.stop()
    await run_on(PROCESSES, app.state.overlay.stop)
    logger.info("👋 facilitation-suite stopping")


def _install_error_handlers(app: FastAPI) -> None:
    # Any DomainError (AppError and every src/ module's error) → the one JSON envelope.
    @app.exception_handler(DomainError)
    async def _domain_error(request: Request, exc: DomainError) -> Response:
        return error_response(exc.status, exc.code, str(exc), exc.detail)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> Response:
        return error_response(422, "validation_error", "invalid request", exc.errors())

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> Response:
        code = "not_found" if exc.status_code == 404 else "http_error"
        return error_response(exc.status_code, code, str(exc.detail))


class _NoteServerAddress:
    """Reports the address each HTTP request arrived on. Plain ASGI, not ``@app.middleware("http")``:
    that wrapper re-streams every body in chunks, which hides a body's size from the compression middleware."""

    def __init__(self, app: ASGIApp, note: Callable[[str, int], None]) -> None:
        self.app = app
        self.note = note

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            server = scope.get("server")
            if server and server[1]:
                self.note(scope["scheme"], server[1])
        await self.app(scope, receive, send)


def _install_chat(app: FastAPI) -> None:
    """The chat hub and its reader process: the reader runs while a session is
    live (when the config enables it) and can be started by hand for a test."""
    cfg = app.state.config
    live = app.state.live
    chat_hub = ChatHub(live)
    scheme = serving_scheme("https" if cert_paths() else "http")  # the reader falls back to the other scheme itself
    # Each start reads the chosen source from the live config: the presenter's switch saves it.
    proc = ReaderProcess(f"{scheme}://127.0.0.1:{cfg.port}", source=lambda: app.state.config.reader.source)

    capture = CaptureService(live, chat_hub)
    capture.freeze_url = f"{scheme}://127.0.0.1:{cfg.port}"
    app.state.capture = capture

    app.state.server_url = capture.freeze_url

    def note_address(scheme: str, port: int) -> None:
        # The reader, the freeze renderer and the overlay must reach the port this server
        # really listens on (a dev or test instance can differ from the config).
        proc.server_url = capture.freeze_url = app.state.server_url = f"{scheme}://127.0.0.1:{port}"

    app.add_middleware(_NoteServerAddress, note=note_address)
    chat_hub.process_running = proc.running
    chat_hub.chosen_source = proc.source
    app.state.chat = chat_hub
    app.state.reader = chat_hub  # readiness facts (sessions router)
    app.state.reader_process = proc

    def on_session(sid: Optional[str]) -> None:
        chat_hub.sync_session()
        current = app.state.config  # at call time: Settings may have switched the reader since startup
        if sid and features.enabled(current, "chat_reader") and current.reader.start_on_live and not proc.running():
            proc.start()
        elif sid is None and proc.running() and live.loop is not None:
            live.loop.run_in_executor(PROCESSES, proc.stop)

    live.session_listeners.append(on_session)


def _install_copilot(app: FastAPI) -> None:
    """The live copilot (``src/copilot/``) and its overlay window process (``app/tray/overlay/``): the
    overlay runs while Copilot is on, or for a short while after Settings asks for a sample."""
    live = app.state.live
    copilot = CopilotService(live, lambda: app.state.config.copilot)
    overlay = OverlayProcess(lambda: app.state.server_url)
    copilot.overlay_running = overlay.running

    def in_background(fn: Callable[[], None]) -> None:
        if live.loop is not None:
            live.loop.run_in_executor(PROCESSES, fn)
        else:
            fn()

    def follow(on: bool) -> None:
        if on and app.state.config.copilot.overlay.enabled:
            in_background(overlay.start)
        elif not on:
            in_background(overlay.stop)

    def idle_after_sample(asked_at: Optional[int]) -> None:
        if not copilot.on and copilot.sample_at == asked_at:  # no later sample, Copilot still off
            in_background(overlay.stop)

    def sample() -> None:
        # The route starts the overlay itself (it reports whether it came up); this only schedules the idle stop.
        if live.loop is not None:
            live.loop.call_later(OVERLAY_SAMPLE_KEEP_S, idle_after_sample, copilot.sample_at)

    copilot.listeners.append(follow)
    copilot.on_sample = sample
    register(Action("copilot_toggle", "Copilot on/off", lambda hub, arg: copilot.toggle(), feature="copilot"))
    app.state.copilot = copilot
    app.state.overlay = overlay


def _install_obs(app: FastAPI) -> None:
    """OBS follows each item's profile; its state rides on every live snapshot."""
    live = app.state.live

    obs = ObsService(lambda: app.state.config, on_change=live.push_state_threadsafe)
    app.state.obs = obs
    live.zones = lambda: {k: v["zone"] for k, v in profiles(app.state.config).items()}
    live.item_listeners.append(lambda prev, cur: obs.switch(cur.get("profile")))
    live.session_listeners.append(lambda sid: obs.switch((live.current() or {}).get("profile")) if sid else None)
    live.extra_state.append(lambda: {"obs": obs.snapshot()})

    def by_hand(hub: LiveHub, name: Optional[str]) -> None:
        if name not in profiles(app.state.config):
            raise LiveError(404, "unknown_profile", f"No OBS profile {name!r} (camera_strip, camera_pip, screen_only)")
        obs.switch(name)

    register(Action("obs_profile", "Switch the OBS profile", by_hand, arg="name", feature="obs"))


def _install_music(app: FastAPI) -> None:
    """Music on this PC's audio output, synced to item timers (``src/music/``)."""
    app.state.music = MusicService(app.state.live)
    # Settings → Music → Connect Spotify: the same PKCE login as scripts/spotify_login.py.
    app.state.spotify_login = SpotifyLogin(on_saved=app.state.music.spotify_login_saved)


def _install_quiz(app: FastAPI) -> None:
    """The live quiz game: players, phases, answers and scores (``src/quiz/service.py``), its
    Zoom-chat fallback (``src/quiz/chat.py``; own messages count only in the capture's rehearsal mode)
    and the public-link check (``src/quiz/reach.py``: when a session phones join (a quiz, a poll or a
    Join slide) goes live, then every few minutes while it does, and on demand — always in a worker thread)."""
    # The session room (one PIN and QR per live session) the quiz and every later activity join through.
    app.state.room = RoomService(app.state.live)
    service = QuizService(app.state.live, room=app.state.room)
    # With the public quiz link switched off there is no public address to show or put in the QR.
    service.public_url = lambda: app.state.config.quiz.public_url if features.enabled(app.state.config, "quiz_public") else ""
    service.listener_up = lambda: bool(getattr(app.state, "player", None) and app.state.player.running)
    service.output_device = app.state.music.output_device  # the Sounds chip's device state
    app.state.quiz = service
    live = app.state.live
    # Phones in the room answer the poll on stage into the same capture as the chat (src/room/polls.py).
    app.state.polls = RoomPolls(live, app.state.room, app.state.chat, app.state.capture)

    def phones_join(it: dict[str, Any]) -> bool:  # a quiz, a poll slide, a Join slide or a form: phones use the link
        return it.get("type") in QUIZ_TYPES or it.get("type") in (JOIN_TYPE, FORM_TYPE) or control_of(it) is not None

    def public_live() -> bool:  # the live session has an item phones join: the public link is checked every few minutes
        if not features.enabled(app.state.config, "quiz_public"):
            return False
        return live.session_id is not None and any(phones_join(it) and not it.get("hidden") for it in live.items)

    reach = QuizReach(lambda: (app.state.config.quiz.public_url, app.state.config.quiz.public_port),
                      wanted=public_live, on_change=live.push_state_threadsafe)
    service.reach = reach.current
    # The stage's join badge and Join slide show the QR only while the link is reachable (src/room/polls.py).
    app.state.polls.join_url = service.join_url
    app.state.polls.reachable = lambda: reach.current()["state"] == REACH_OK
    live.session_listeners.append(lambda sid: reach.kick() if sid and public_live() else None)
    app.state.quiz_reach = reach
    # Private feedback forms: answers only backstage and in a CSV, never on a socket (src/forms/service.py).
    app.state.forms = FormsService(live, app.state.room)
    app.state.forms.public_url = lambda: service.public_url()  # the quiz's public address, read on each call
    app.state.forms.reachable = lambda: app.state.polls.reachable()
    app.state.polls.form_join = app.state.forms.join_state
    app.state.quiz_chat = ChatAnswers(service, app.state.chat, count_own=lambda: app.state.capture.count_own,
                                       is_excluded=lambda sender: sender in app.state.capture.excluded())


def create_app() -> FastAPI:
    configure_logging()
    app = FastAPI(title="facilitation-suite", version="0.1.0", lifespan=_lifespan)
    app.state.config = load_config()
    app.state.build = BUILD
    app.state.assets = ASSETS
    store = SessionStore(app.state.config)
    app.state.store = store
    app.state.importer = Importer(load=store.load, save=store.save, folder=store.folder)
    app.state.live = LiveHub(store, last_live=data_dir() / LAST_LIVE_FILE)
    app.state.last_action = None  # the latest /api/actions press (the presenter's Stream Deck chip)
    app.state.live.extra_state.append(lambda: {"last_action": app.state.last_action})
    # Light/dark for the app, the presenter and the remote: every open page follows it.
    app.state.live.extra_state.append(lambda: {"appearance": app.state.config.appearance})
    # What a click on the stage does: the stage window reads it from the snapshot.
    app.state.live.extra_state.append(lambda: {"stage_click": settings.stage_click_state(app.state.config)})
    _install_chat(app)
    _install_copilot(app)
    app.state.after_call = AfterCall(lambda: app.state.config.copilot)
    app.state.analysis = AnalysisRuns(lambda: app.state.config.copilot)
    _install_obs(app)
    _install_music(app)
    _install_quiz(app)
    features_wiring.install(app)
    # The quiz's phase sounds through the music service (after both: it hears the quiz's changes).
    app.state.quiz_cues = QuizCues(app.state.live, app.state.quiz, app.state.music)
    _install_error_handlers(app)
    # Inside the auth layer, so a refused request is not timed: every /api/ answer carries Server-Timing
    # and a slow one is logged with where its time went.
    app.add_middleware(RequestTimingMiddleware)
    # Outside every route layer: other devices need the phone-remote token before anything else runs.
    app.state.pairing = PairingTickets()
    app.add_middleware(RemoteAuth, get_token=lambda: remote_token(app.state.config),
                       redeem_ticket=lambda t: app.state.pairing.redeem(t))
    # Around the auth gate, so a refusal and a 304 carry the hardening headers too.
    app.add_middleware(SecurityHeaders)
    # Added last, so the outermost layer: gzips the pages, JS/CSS and JSON for a phone on cellular and
    # leaves a 304, an auth refusal and the websocket alone. No route here is SSE or MJPEG, so no bypass.
    app.add_middleware(StreamSafeGZipMiddleware, bypass_paths=())
    redact_server_logs()
    app.mount("/static", CachingStaticFiles(directory=str(STATIC_DIR), prefix="/static", versions=ASSETS), name="static")
    # Stage themes (public, repo-level): the stage follows the session theme, not the fleet design.
    app.mount("/themes", CachingStaticFiles(directory=str(THEMES_DIR), prefix="/themes", versions=ASSETS), name="themes")
    # The fleet's standard liveness and build identity routes (vendored).
    app.include_router(health_router(service="facilitation-suite", identity=BUILD, extra={"app": "facilitation-suite", "asset_hash": ASSETS.fleet_hash, "schema_version": pages.SCHEMA_VERSION}))
    app.include_router(pages.router)
    app.include_router(sessions.router)
    app.include_router(slides.router)
    app.include_router(activities.router)
    app.include_router(live.router)
    app.include_router(chat.router)
    app.include_router(copilot.router)
    app.include_router(groups.router)
    app.include_router(results.router)
    app.include_router(recorded.router)
    app.include_router(rebuild.router)
    app.include_router(wrapup.router)
    app.include_router(settings.router)
    app.include_router(actions.router)
    app.include_router(quiz.router)
    app.include_router(forms.router)
    # Records which views and controls the owner uses: the vendored usage log, an fsync-heavy
    # SQLite file that lives under the fleet runtime-data root, not the repo. Behind RemoteAuth
    # like every route; the quiz player app (app/webapp/player/) never mounts it.
    usage_db = runtime_db_path("facilitation-suite", USAGE_DB_FILE, env_var=USAGE_DB_ENV, create=True)
    app.include_router(usage_router(usage_db))
    # Settings → Data structure: every SQLite file the app writes, by the path that writes it.
    app.state.databases = (SchemaDatabase(id="usage", label="Usage log", path=usage_db),)
    app.include_router(data_structure.router)
    # The build readout's restart sheet runs this repo's own `tray.bat --restart`, for this PC and any
    # paired phone (the same gate as every route); the quiz player app never mounts it.
    app.include_router(restart_router(
        targets=[RestartTarget("app", "Restart app", TRAY_RESTART)],
        status_dir=runtime_data_dir("facilitation-suite") / "restart",
        guard=require_authenticated,
        startup_target="app",
    ))
    return app


# Module-level app for ``uvicorn app.webapp.server:app``.
app = create_app()
