"""Settings shared by every session: the available features, OBS connection and profiles, the chat reader,
the phone remote, the appearance (light/dark) of the facilitator's screens, the defaults new sessions start
from with the stage library, and the Spotify account (status and the Connect button, this PC only)."""

from __future__ import annotations

import asyncio
import logging
import secrets
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, ValidationError

from app.webapp.bind import lan_address, restart_needed, running_state
from app.webapp.errors import AppError, is_local, require_local
from app.webapp.feature_gate import remote_token, require
from app.webapp.route_pools import OUTBOUND, PROCESSES, SETTINGS_WRITES, run_on
from src import remote_bind
from src.configuration import defaults, features
from src.configuration import settings as settings_file
from src.configuration.config import AppConfig, load_config, profiles
from src.configuration.env_file import get_value
from src.files import library
from src.music.spotify import CLIENT_ID_KEY, REFRESH_KEY
from src.obs.connection_state import is_connecting, is_off
from src.sessions.model import StageFont
from src.sessions.theme import FONT_TYPES, lettering_css, stage_font_file
from src.web.certs import cert_hostname

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/settings")
FeatureKey = Literal["chat_reader", "obs", "copilot", "music", "quiz_public", "remote"]  # src.configuration.features.KEYS


class ObsPatch(BaseModel):
    host: Optional[str] = Field(None, min_length=1, max_length=200)
    port: Optional[int] = Field(None, ge=1, le=65535)
    password: Optional[str] = Field(None, max_length=200)  # written, never read back


class ProfilePatch(BaseModel):
    scene: Optional[str] = Field(None, max_length=200)
    zone: Optional[list[float]] = Field(None, min_length=4, max_length=4)
    clear_zone: bool = False  # "no camera zone"


class AppearanceBody(BaseModel):
    appearance: Literal["system", "light", "dark"]  # src.configuration.config.APPEARANCES


class StageDefaultsPatch(BaseModel):
    theme: Optional[str] = Field(None, min_length=1, max_length=120)
    font: Optional[dict[str, Any]] = None  # a session.yaml ``font`` block; null = the theme's lettering


class MusicDefaultsPatch(BaseModel):
    fade_in_s: Optional[float] = Field(None, ge=0, le=defaults.MAX_FADE_S)
    fade_out_s: Optional[float] = Field(None, ge=0, le=defaults.MAX_FADE_S)


class DefaultsPatch(BaseModel):
    stage: Optional[StageDefaultsPatch] = None
    music: Optional[MusicDefaultsPatch] = None


class LibraryFile(BaseModel):
    path: str = Field(min_length=1, max_length=1000)


class StageClickPatch(BaseModel):
    advance: Optional[bool] = None
    restore_camera: Optional[bool] = None


class SettingsPatch(BaseModel):
    obs: Optional[ObsPatch] = None
    profiles: Optional[dict[str, ProfilePatch]] = None
    stage_click: Optional[StageClickPatch] = None


def remote_payload(request: Request) -> dict[str, Any]:
    """Whether the phone remote is on, where this server really listens (the bind state it was
    started in and what that means for the owner), the app's base URL for other devices and, for
    this PC only, the pairing link.

    The link exists only while the server is reachable from other devices: the tailnet name when
    its certificate carries one, else this PC's address (the self-signed leaf). A server started
    without the bind rule (a test, a hand launch) has an ``unknown`` state and hands out no link."""
    cfg = request.app.state.config
    token = remote_token(cfg)
    state = running_state()
    reachable = state in remote_bind.REMOTE_STATES
    host = ((cert_hostname() if state == remote_bind.STATE_TAILNET else None) or lan_address()) if reachable else None
    server_port = (request.scope.get("server") or ("", cfg.port))[1]
    on_local_listener = bool(cfg.local_port) and server_port == cfg.local_port
    base = f"https://{host}:{cfg.port}" if host else f"{request.url.scheme}://127.0.0.1:{cfg.port if on_local_listener else server_port}"
    link = f"{base}/remote?pair={request.app.state.pairing.current()}" if token and host and is_local(request.scope) else None
    return {"enabled": bool(token), "https": reachable, "bind_state": state, "hint": remote_bind.hint(state),
            "restart_needed": restart_needed(cfg, state), "base_url": base, "link": link}


def stage_click_state(cfg: Any) -> dict[str, Any]:
    """What a click on the stage does, for the Settings card and the live snapshot (the stage
    window follows a change at once, with no reload)."""
    return {"advance": cfg.stage_click.advance, "restore_camera": cfg.stage_click.restore_camera}


def payload(request: Request) -> dict[str, Any]:
    cfg = request.app.state.config
    obs = request.app.state.obs
    return {
        "remote": remote_payload(request),
        "features": features.status(cfg),
        "obs": {"host": cfg.obs.host, "port": cfg.obs.port, "password_set": bool(cfg.obs.password)},
        "obs_state": obs.snapshot(),
        "scenes": list(obs.scenes),
        "profiles": profiles(cfg),
        "reader": {"source": cfg.reader.source, "window_title": cfg.reader.window_title,
                   "teams_title": cfg.reader.teams_title, "meet_title": cfg.reader.meet_title, "poll_ms": cfg.reader.poll_ms},
        "appearance": cfg.appearance,
        "stage_click": stage_click_state(cfg),
        "source": cfg.source,
    }


@router.get("")
def get_settings(request: Request) -> dict[str, Any]:
    return payload(request)


@router.put("")
async def put_settings(request: Request, body: SettingsPatch) -> dict[str, Any]:
    require_local(request, "Settings can only be changed on this PC")
    patch: dict[str, Any] = {}
    if body.obs:
        patch["obs"] = body.obs.model_dump(exclude_none=True)
    if body.profiles:
        known = profiles(request.app.state.config)
        out: dict[str, Any] = {}
        for key, p in body.profiles.items():
            if key not in known:
                raise AppError(404, "unknown_profile", f"No OBS profile {key!r}")
            entry: dict[str, Any] = {}
            if p.scene is not None:
                entry["scene"] = p.scene.strip()
            if p.clear_zone:
                entry["zone"] = None
            elif p.zone is not None:
                z = p.zone
                if not (0 <= z[0] < z[2] <= 1 and 0 <= z[1] < z[3] <= 1):
                    raise AppError(422, "bad_zone", "A camera zone is left, top, right, bottom as fractions (0–1), right > left, bottom > top")
                entry["zone"] = [round(v, 4) for v in z]
            out[key] = entry
        patch["profiles"] = out
    if body.stage_click:
        patch["stage_click"] = body.stage_click.model_dump(exclude_none=True)
    if patch:
        request.app.state.config = await run_on(SETTINGS_WRITES, settings_file.update, patch)
        if "obs" in patch or "profiles" in patch:
            request.app.state.obs.reconnect()
        hub = request.app.state.live
        if "profiles" in patch and hub.session_id:
            hub.session_saved(hub.session_id)  # new zones on the stage
        if "stage_click" in patch:
            hub.push_state_threadsafe()  # the open stage follows at once
    return payload(request)


@router.get("/appearance")
def get_appearance(request: Request) -> dict[str, Any]:
    """The saved appearance. Open pages get the same value in the live snapshot (on connect and on
    every change); this is for a page that needs it without the socket."""
    return {"appearance": request.app.state.config.appearance}


@router.put("/appearance")
async def put_appearance(request: Request, body: AppearanceBody) -> dict[str, Any]:
    """Light, dark or the OS's choice for the app, the presenter and the phone remote, on every
    device at once. Not PC-only: the paired phone's own sun/moon button sets it too."""
    request.app.state.config = await run_on(SETTINGS_WRITES, settings_file.update, {"appearance": body.appearance})
    request.app.state.live.push_state()  # on the loop: every open page switches now
    return {"appearance": request.app.state.config.appearance}


@router.post("/obs/test")
async def test_obs(request: Request) -> dict[str, Any]:
    """Reconnect to OBS now and report what happened (within a few seconds)."""
    obs = request.app.state.obs
    before = obs.attempts
    obs.reconnect()
    for _ in range(60):  # the attempt itself times out after 3 s
        await asyncio.sleep(0.1)
        if is_off(obs.state) or (obs.attempts > before and not is_connecting(obs.state)):
            break
    return payload(request)


@router.get("/features")
def get_features(request: Request) -> dict[str, Any]:
    """Every feature block: on or off here, whether it can run on this machine, and why not."""
    return {"features": features.status(request.app.state.config)}


@router.put("/features")
async def put_features(request: Request, body: dict[FeatureKey, bool]) -> dict[str, Any]:
    """Switch feature blocks on or off for this machine; a block switched off stops its work at once."""
    require_local(request, "Features can only be switched on this PC")
    if not body:
        raise AppError(422, "no_features", "Name at least one feature: " + ", ".join(features.KEYS))
    request.app.state.config = await run_on(SETTINGS_WRITES, settings_file.update, {"features": dict(body)})
    await request.app.state.apply_features()
    logger.info("ℹ️ features: %s", ", ".join(f"{k} {'on' if v else 'off'}" for k, v in body.items()))
    return payload(request)


@router.post("/remote/token", dependencies=[Depends(require("remote"))])
async def new_remote_token(request: Request) -> dict[str, Any]:
    """A fresh phone-remote token: turns the remote on, or unpairs every phone that had the old one."""
    require_local(request, "The phone link can only be made on this PC")
    request.app.state.config = await run_on(
        SETTINGS_WRITES, settings_file.update, {"remote": {"token": secrets.token_urlsafe(24)}})
    request.app.state.pairing.clear()
    logger.info("✅ phone remote: new token (every earlier pairing is void)")
    return payload(request)


@router.delete("/remote/token", dependencies=[Depends(require("remote"))])
async def remote_off(request: Request) -> dict[str, Any]:
    """Turn the phone remote off: no other device gets in."""
    require_local(request, "The phone remote can only be switched off on this PC")
    request.app.state.config = await run_on(SETTINGS_WRITES, settings_file.update, {"remote": {"token": ""}})
    request.app.state.pairing.clear()
    logger.info("ℹ️ phone remote switched off")
    return payload(request)


# ---------------------------------------------------------------- defaults

DEFAULT_FONT_URL = "/api/settings/defaults/font"
DEFAULT_FAMILY = "Default Font"


def defaults_payload(cfg: AppConfig) -> dict[str, Any]:
    return {**defaults.payload(defaults.load(cfg)), "library": library.payload(cfg)}


@router.get("/defaults")
def get_defaults(request: Request) -> dict[str, Any]:
    """What new sessions start from (stage theme + lettering, music fades) and the stage library."""
    return defaults_payload(request.app.state.config)


def _write_defaults(body: DefaultsPatch) -> tuple[AppConfig, dict[str, Any]]:
    """Save ``body`` over the current defaults: the new config and the payload to answer with.

    Runs whole on ``SETTINGS_WRITES``: the defaults are written as one block, so they are read
    from the file this write replaces (``app.state.config`` lags a save that is still queued)."""
    cfg = load_config()
    now = defaults.load(cfg)
    theme, font, fade_in, fade_out = now.theme, now.font, now.fade_in_s, now.fade_out_s
    if body.stage is not None:
        if body.stage.theme is not None:
            if not library.known_theme(cfg, body.stage.theme):
                raise AppError(422, "unknown_theme", f"No stage theme {body.stage.theme!r}")
            theme = body.stage.theme
        if "font" in body.stage.model_fields_set:
            try:
                font = defaults.normal_font(StageFont.model_validate(body.stage.font)) if body.stage.font else None
            except ValidationError as exc:
                raise AppError(422, "invalid_font", "The lettering is not valid", str(exc)) from exc
    if body.music is not None:
        fade_in = body.music.fade_in_s if body.music.fade_in_s is not None else fade_in
        fade_out = body.music.fade_out_s if body.music.fade_out_s is not None else fade_out
    new = defaults.Defaults(theme=theme, font=font, fade_in_s=fade_in, fade_out_s=fade_out)
    saved = settings_file.update({"defaults": defaults.to_config(new)}, replace=("defaults",))
    return saved, defaults_payload(saved)


@router.put("/defaults")
async def put_defaults(request: Request, body: DefaultsPatch) -> dict[str, Any]:
    """Change the defaults. Only new sessions take them; an existing session keeps its own look."""
    require_local(request, "Defaults can only be changed on this PC")
    request.app.state.config, answer = await run_on(SETTINGS_WRITES, _write_defaults, body)
    return answer


@router.post("/library/{kind}")
def add_to_library(request: Request, kind: Literal["font", "theme"], body: LibraryFile) -> dict[str, Any]:
    """Copy a font file or a stage theme (.css) on this PC into the stage library."""
    require_local(request, "The stage library can only be changed on this PC")
    added = library.add(request.app.state.config, kind, body.path)
    return {**defaults_payload(request.app.state.config), "added": {"name": added.name, "path": str(added)}}


@router.get("/defaults/font.css", include_in_schema=False)
def default_font_css(request: Request) -> Response:
    """The default lettering as CSS for Settings' own sample only (never a stage canvas)."""
    font = defaults.load(request.app.state.config).font
    css = lettering_css(font, DEFAULT_FONT_URL, scope=".stage-canvas.defaults-sample",
                       family=DEFAULT_FAMILY, complete=True)
    return Response(css, media_type="text/css", headers={"Cache-Control": "no-cache"})


@router.get("/defaults/font", include_in_schema=False)
def default_font(request: Request) -> FileResponse:
    path = stage_font_file(defaults.load(request.app.state.config).font)
    if path is None:
        raise AppError(404, "font_not_found", "The default lettering has no font file on this PC")
    return FileResponse(path, media_type=FONT_TYPES[path.suffix.lower()], headers={"Cache-Control": "max-age=31536000, immutable"})


# ---------------------------------------------------------------- Spotify


def spotify_payload(account: dict[str, Any], login: dict[str, Any]) -> dict[str, Any]:
    """The account for Settings → Music: states and names only — never the client id or a token."""
    return {**account, "client_id_set": bool(get_value(CLIENT_ID_KEY)), "logged_in": bool(get_value(REFRESH_KEY)),
            "login": login}


async def checked_spotify(request: Request, *, fresh: bool = False) -> dict[str, Any]:
    """The account asked in a worker thread, beside the login as it stood before that."""
    # Login first: one that reads done here saved its token before the account is checked. Read
    # afterwards, a login ending mid-check reads done beside the account from before it.
    login = request.app.state.spotify_login.snapshot()
    account = await run_on(OUTBOUND, request.app.state.music.spotify_account, fresh=fresh)
    return spotify_payload(account, login)


@router.get("/spotify", dependencies=[Depends(require("music"))])
async def get_spotify(request: Request) -> dict[str, Any]:
    """The Spotify account's state (asks Spotify at most every 30 s, in a worker thread)."""
    return await checked_spotify(request)


@router.post("/spotify/check", dependencies=[Depends(require("music"))])
async def check_spotify(request: Request) -> dict[str, Any]:
    """Ask Spotify now."""
    return await checked_spotify(request, fresh=True)


@router.post("/spotify/connect", dependencies=[Depends(require("music"))])
async def connect_spotify(request: Request) -> dict[str, Any]:
    """Start the Spotify login on this PC: the browser opens Spotify's consent page; the page
    polls GET /api/settings/spotify until ``login.state`` is ``done`` or ``failed``."""
    require_local(request, "Spotify can only be connected on this PC")
    await run_on(PROCESSES, request.app.state.spotify_login.start)
    account = {"state": "unknown", "detail": "Waiting for the Spotify login", "device": "", "checked_at": None}
    return spotify_payload(account, request.app.state.spotify_login.snapshot())
