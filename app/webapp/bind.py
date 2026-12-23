"""Where the webapp listens, decided once by the vendored ``src/remote_bind.py``.

The tray's ``WebappManager`` and ``scripts/launcher.py webapp`` both resolve the bind here, pass its
flags to ``app.webapp.serve`` and hand the child the resolved state in the environment, so Settings
can say what the running server does without resolving (and so creating a certificate) again.

The sign-in for other devices is the phone-remote token: ``password_set`` is "a token exists".
"""

from __future__ import annotations

import ipaddress
import os

from app.webapp.feature_gate import remote_token
from src import remote_bind
from src.configuration.config import AppConfig

BIND_STATE_ENV = "FS_BIND_STATE"
UNKNOWN = "unknown"  # the server was not started through the bind rule (a test or a hand launch)


def app_bind(cfg: AppConfig) -> remote_bind.Bind:
    """The bind the config asks for; makes the self-signed certificate when remote access needs one."""
    return remote_bind.resolve_bind(
        cfg.port, remote_access=cfg.remote_access, password_set=bool(remote_token(cfg)))


def child_env(bind: remote_bind.Bind) -> dict[str, str]:
    """The environment entry that tells the server child which state it was started in."""
    return {BIND_STATE_ENV: bind.state}


def running_state() -> str:
    """The bind state this server process was started in, ``unknown`` when it was not told."""
    return os.environ.get(BIND_STATE_ENV, "").strip() or UNKNOWN


def serving_scheme(default: str) -> str:
    """``https`` or ``http`` for the running server; ``default`` when its state is unknown."""
    state = running_state()
    if state == UNKNOWN:
        return default
    return "https" if state in remote_bind.REMOTE_STATES else "http"


def restart_needed(cfg: AppConfig, state: str) -> bool:
    """True when the config now asks for a different reachability than the running server has."""
    if state in (UNKNOWN, remote_bind.STATE_NO_CERT):
        return False
    wants_remote = cfg.remote_access and bool(remote_token(cfg))
    return wants_remote != (state in remote_bind.REMOTE_STATES)


def lan_address() -> str | None:
    """The address a phone on this PC's network opens: the first private IPv4 address, else the first
    other one that is not loopback or link-local; ``None`` when this PC has none."""
    others: list[str] = []
    for name in remote_bind.machine_names():
        try:
            address = ipaddress.IPv4Address(name)
        except ValueError:
            continue
        if address.is_loopback or address.is_link_local:
            continue
        if address.is_private:
            return name
        others.append(name)
    return others[0] if others else None
