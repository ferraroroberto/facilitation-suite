"""Project configuration — ``config/config.json`` with a committed sample twin.

The real file is gitignored (it carries this machine's paths); the committed
``config/config.sample.json`` documents every key. A missing real file falls
back to the sample so a fresh clone boots, and every key has a code-level
default so a partial file never crashes startup.

Environment overrides (the test harness and the e2e instance use them so the
gate never reads or writes the real files):

- ``FS_CONFIG_PATH`` — the config file.
- ``FS_LEDGER_PATH`` — the sessions ledger (default ``sessions.local.yaml``).
- ``FS_DATA_DIR``    — the machine-local ``data/`` dir (logs, caches).
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any

from src import remote_bind
from src.configuration import features

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = PROJECT_ROOT / "config"
CONFIG_PATH = CONFIG_DIR / "config.json"
CONFIG_SAMPLE_PATH = CONFIG_DIR / "config.sample.json"
DEFAULT_LEDGER_PATH = PROJECT_ROOT / "sessions.local.yaml"
DEFAULT_PORT = 8449
DEFAULT_PLAYER_PORT = 8451
DEFAULT_LOCAL_PORT = 8456
# Light/dark for the facilitator's screens — the app, the presenter and the
# phone remote, never the stage or /play (they follow the session theme): one
# value for every open page on every device.
APPEARANCES = ("system", "light", "dark")
SERVERS = ("hypercorn", "uvicorn")


@dataclass(frozen=True)
class ObsConfig:
    """obs-websocket v5 (built into OBS 28+). ``password`` is a secret: it lives
    in the gitignored config only and is never logged. Whether OBS is used at all is the
    ``obs`` feature (``src/configuration/features.py``)."""

    host: str = "127.0.0.1"
    port: int = 4455
    password: str = ""


@dataclass(frozen=True)
class ReaderConfig:
    """The chat reader process (``python -m src.chat.reader``). ``source`` is
    ``"zoom"`` (the popped-out chat: ``window_class`` + ``window_title``),
    ``"teams"`` (a window whose title carries ``teams_title``) or ``"meet"``
    (a window whose title names ``meet_title``, showing the chat panel named
    ``meet_panel`` — Meet's English labels; another UI language needs its own). Whether it
    runs at all is the ``chat_reader`` feature (``src/configuration/features.py``); ``start_on_live`` starts it
    when a session goes live (off only in the test harnesses, which must not spawn a real reader)."""

    start_on_live: bool = True
    source: str = "zoom"
    poll_ms: int = 500
    window_class: str = "ZConfChatPopupContainerWndClass"
    window_title: str = "Meeting chat"
    teams_title: str = "Microsoft Teams"
    meet_title: str = "Meet"
    meet_panel: str = "In-call messages"


@dataclass(frozen=True)
class RemoteConfig:
    """The phone remote: other devices need this bearer token. A
    secret — gitignored config only, never logged. Empty: only this PC gets in."""

    token: str = ""


@dataclass(frozen=True)
class QuizConfig:
    """The public quiz player listener: a separate app on
    ``127.0.0.1:public_port`` that only the Cloudflare tunnel (or, as the
    fallback, Tailscale Funnel) publishes. ``0`` turns it off (the tests do).
    ``public_url`` is the address players open, e.g. ``https://quiz.<domain>`` —
    empty until the tunnel is set up."""

    public_port: int = DEFAULT_PLAYER_PORT
    public_url: str = ""


@dataclass(frozen=True)
class LiveConfig:
    """The live session across a server restart: ``resume_on_start`` takes
    the session that was live when the server stopped (a crash, ``tray.bat
    --restart``) live again at startup — never one the presenter closed."""

    resume_on_start: bool = True


OVERLAY_MODES = ("full", "cue")
OVERLAY_POSITIONS = ("top-left", "top-center", "top-right", "center", "bottom-left", "bottom-center", "bottom-right")
OVERLAY_SHAPES = ("rounded", "pill", "square")
COPILOT_CAPTURE = ("devices", "files", "off")


@dataclass(frozen=True)
class OverlayConfig:
    """The copilot's overlay window (``app/tray/overlay/``): always on top, click-through, invisible until
    a hint arrives. ``mode`` ``full`` shows the hints in it; ``cue`` shows only a small flashing icon
    and leaves the words to the presenter's notes. ``screen`` is a monitor's device name
    (``\\\\.\\DISPLAY2``); empty or unknown means the primary monitor."""

    enabled: bool = True
    mode: str = "full"
    screen: str = ""
    position: str = "top-center"
    margin: int = 24
    shape: str = "rounded"
    width: int = 760
    font: str = "Segoe UI"
    font_size: int = 30
    text_color: str = "#ffffff"
    background: str = "#111418"
    opacity: int = 88  # percent
    show_seconds: int = 12


@dataclass(frozen=True)
class CopilotConfig:
    """The live copilot (``src/copilot/``): two channels recorded and transcribed through the hub,
    hints from an LLM through the hub. ``capture`` is ``devices`` (the mic and the loopback of the
    call's output), ``files`` (``feed_dir``'s ``me.wav`` and ``them.wav`` played in at real-time pace,
    for a dry run) or ``off`` (only an injected transcript, as in the tests). An empty ``hub_url``
    asks nothing of any hub. ``local_model`` answers alone in a session switched to local only."""

    hub_url: str = "http://127.0.0.1:8000"
    capture: str = "devices"
    feed_dir: str = ""
    mic_device: str = ""  # a name fragment; empty = Windows' default input
    call_device: str = ""  # the output whose sound is looped back; empty = the default output
    transcribe_model: str = "whisper"
    hint_models: list[str] = field(default_factory=lambda: ["claude_haiku", "gemini_flash_lite"])
    local_model: str = "agentic_light"
    hint_timeout_s: int = 20
    hint_interval_s: int = 45
    hint_ttl_s: int = 120
    context_minutes: int = 4
    summary_interval_s: int = 300  # how often the rolling summary folds in the new lines
    drift_hint_minutes: int = 5  # behind the plan by this much: a computed drift hint (0 = never)
    hint_calls_per_hour: int = 60  # the hint requests in any sliding hour (0 = no cap)
    summary_calls_per_hour: int = 15  # the summary refreshes in any sliding hour (0 = no cap)
    # The session analysis (src/results/analysis_run.py): a whole session in one call, so a stronger model and a long budget.
    analysis_models: list[str] = field(default_factory=lambda: ["claude_sonnet", "gemini_pro"])
    analysis_timeout_s: int = 600
    recording_retention_days: int = 0  # recordings (live/copilot/*.wav) older than this are removed on open (0 = keep)
    silence_dbfs: int = -50
    min_chunk_s: int = 20
    max_chunk_s: int = 45
    silence_ms: int = 600
    overlay: OverlayConfig = field(default_factory=OverlayConfig)


@dataclass(frozen=True)
class StageClickConfig:
    """What a click on the stage window does: ``advance`` goes on to the next item, as in a
    slideshow. Off by default — a stray click must not move the presentation on; the arrow keys
    and a clicker still do. With ``advance`` off, ``restore_camera`` (on by default) makes a click
    re-apply the item's OBS profile — back to the slide's camera layout after the facilitator
    switched OBS by hand."""

    advance: bool = False
    restore_camera: bool = True


# OBS profiles: each item's profile picks an OBS scene, and the
# stage keeps that profile's camera zone empty. Zones are fractions of the
# 1920×1080 canvas (x0, y0, x1, y1); the strip matches the house slides' grey box.
# The PiP is OBS's corner scene: a 16:9 camera flush in the top-right corner, about 503 × 283 px
# (the text beside it centres on this zone, so the zone must be where the camera really is).
DEFAULT_PROFILES: dict[str, dict[str, Any]] = {
    "camera_strip": {"label": "Camera strip", "scene": "", "zone": [0.583, 0.23, 0.983, 0.77]},
    "camera_pip": {"label": "Camera PiP", "scene": "", "zone": [0.738, 0.0, 1.0, 0.262]},
    "screen_only": {"label": "Screen only", "scene": "", "zone": None},
}
# The corner zone this app shipped before the PiP zone was corrected: inset from the corner, about 40 px
# below the real camera's middle. A saved config still holding exactly it was never customised
# (Settings writes the default back when a profile is saved), so it follows the new default.
LEGACY_PIP_ZONE = [0.72, 0.04, 0.98, 0.3]


@dataclass(frozen=True)
class AppConfig:
    # On: the app is reachable from a phone once a phone-remote token exists (src/remote_bind.py decides the
    # bind); off: this PC only. There is no host setting: the bind rule is the one place that decides it.
    remote_access: bool = True
    port: int = DEFAULT_PORT
    # Plain HTTP on 127.0.0.1 only, serving the same app: what the tray opens on this PC, so the
    # presenter and the stage need no certificate and no tailnet hop. 0 turns it off.
    local_port: int = DEFAULT_LOCAL_PORT
    # Default parent folder for new sessions: <session_root>/<workshop>/<session>.
    session_root: str = ""
    appearance: str = "system"  # one of APPEARANCES
    # hypercorn serves HTTP/2 over the certificate; uvicorn is the HTTP/1.1 fallback.
    server: str = "hypercorn"
    obs: ObsConfig = field(default_factory=ObsConfig)
    reader: ReaderConfig = field(default_factory=ReaderConfig)
    remote: RemoteConfig = field(default_factory=RemoteConfig)
    quiz: QuizConfig = field(default_factory=QuizConfig)
    live: LiveConfig = field(default_factory=LiveConfig)
    stage_click: StageClickConfig = field(default_factory=StageClickConfig)
    copilot: CopilotConfig = field(default_factory=CopilotConfig)
    profiles: dict[str, Any] = field(default_factory=dict)
    # What every new session starts from — the stage theme and lettering, the music
    # fades; parsed and checked by src/configuration/defaults.py.
    defaults: dict[str, Any] = field(default_factory=dict)
    # Every block's on/off from src/configuration/features.py, resolved at load (legacy obs/reader switches included).
    features: dict[str, bool] = field(default_factory=lambda: dict(features.DEFAULTS))
    source: str = "defaults"


def session_root(cfg: AppConfig) -> Path:
    """The folder new sessions go under (``session_root``, else ``~/facilitation-sessions``)."""
    root = cfg.session_root.strip()
    return Path(root) if root else Path.home() / "facilitation-sessions"


def _zone(value: Any, fallback: Any) -> Any:
    if value is None:
        return None
    if (isinstance(value, list) and len(value) == 4 and all(isinstance(v, (int, float)) for v in value)
            and 0 <= value[0] < value[2] <= 1 and 0 <= value[1] < value[3] <= 1):
        return [float(v) for v in value]
    logger.warning("⚠️ config: profile zone %r is not [x0, y0, x1, y1] within 0–1 — using the default", value)
    return fallback


def profiles(cfg: AppConfig) -> dict[str, dict[str, Any]]:
    """The three OBS profiles: code defaults overlaid with the config's own values."""
    out: dict[str, dict[str, Any]] = {}
    for key, base in DEFAULT_PROFILES.items():
        mine = cfg.profiles.get(key) if isinstance(cfg.profiles.get(key), dict) else {}
        out[key] = {
            "label": str(mine.get("label") or base["label"]),
            "scene": str(mine.get("scene") or ""),
            "zone": _zone(mine["zone"], base["zone"]) if "zone" in mine else base["zone"],
        }
        if key == "camera_pip" and out[key]["zone"] == LEGACY_PIP_ZONE:
            out[key]["zone"] = base["zone"]
    return out


def _build[T](cls: type[T], raw: Any) -> T:
    """Dataclass from a JSON object: known keys only, nested dataclasses too,
    a wrong-typed value falls back to the default (logged, never fatal)."""
    if not isinstance(raw, dict):
        return cls()
    defaults = cls()
    kwargs: dict[str, Any] = {}
    for f in fields(cls):  # type: ignore[arg-type]
        if f.name not in raw:
            continue
        value = raw[f.name]
        current = getattr(defaults, f.name)
        if is_dataclass(current):
            kwargs[f.name] = _build(type(current), value)
        elif isinstance(value, type(current)) and not (isinstance(value, bool) and not isinstance(current, bool)):
            kwargs[f.name] = value
        else:
            logger.warning("⚠️ config: %s.%s has the wrong type (%r) — using the default", cls.__name__, f.name, value)
    return cls(**kwargs)


def config_path() -> Path:
    override = os.environ.get("FS_CONFIG_PATH", "").strip()
    return Path(override) if override else CONFIG_PATH


def ledger_path() -> Path:
    override = os.environ.get("FS_LEDGER_PATH", "").strip()
    return Path(override) if override else DEFAULT_LEDGER_PATH


def data_dir() -> Path:
    override = os.environ.get("FS_DATA_DIR", "").strip()
    return Path(override) if override else PROJECT_ROOT / "data"


def env_path() -> Path:
    """The secrets file (``.env``, gitignored): Spotify's client id and refresh token."""
    override = os.environ.get("FS_ENV_PATH", "").strip()
    return Path(override) if override else PROJECT_ROOT / ".env"


def load_config() -> AppConfig:
    """The real config, else the sample, else code defaults — said once in the log."""
    path = config_path()
    candidates = [path] if os.environ.get("FS_CONFIG_PATH") else [path, CONFIG_SAMPLE_PATH]
    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            raw = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.error("❌ config: cannot read %s (%s) — trying the next source", candidate, exc)
            continue
        cfg = _build(AppConfig, raw)
        appearance = cfg.appearance
        if appearance not in APPEARANCES:
            logger.warning("⚠️ config: appearance %r is not one of %s — using system", appearance, ", ".join(APPEARANCES))
            appearance = "system"
        server = cfg.server
        if server not in SERVERS:
            logger.warning("⚠️ config: server %r is not one of %s — using hypercorn", server, ", ".join(SERVERS))
            server = SERVERS[0]
        resolved = features.resolve(raw if isinstance(raw, dict) else {})
        remote_access = cfg.remote_access
        if isinstance(raw, dict) and "remote_access" not in raw and remote_bind.is_loopback(raw.get("host")):
            # An older config kept the app on this PC with a loopback "host"; that choice stays.
            logger.info("ℹ️ config: the loopback \"host\" keeps remote access off; set \"remote_access\" instead")
            remote_access = False
        return AppConfig(**{**cfg.__dict__, "appearance": appearance, "server": server, "features": resolved,
                            "remote_access": remote_access, "source": str(candidate)})
    logger.warning("⚠️ config: no config file found — running on code defaults")
    return AppConfig()
