"""The clean tree ratchet's start smoke: boot a disposable server from this checkout.

The ratchet gives it a free port and an empty folder, waits for ``/healthz`` and stops it.
Config, ledger, data, secrets, usage log and runtime data all live in that folder. Every block
that reaches a device, an account or another service is off, the quiz player and local
listeners are not bound, and the startup update check has no remote to reach.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from app.webapp import serve
from src.configuration import features
from src.configuration.config import CONFIG_SAMPLE_PATH

LOOP_FACTORY = "app.webapp.event_loop:selector_loop_factory"


def prepare(data_dir: Path, port: int) -> dict[str, str]:
    """Write the disposable config under ``data_dir``; return the environment the server needs."""
    cfg = json.loads(CONFIG_SAMPLE_PATH.read_text(encoding="utf-8"))
    cfg.update(port=port, local_port=0, remote_access=False, session_root=str(data_dir / "sessions"),
               features=dict.fromkeys(features.KEYS, False))
    cfg["quiz"]["public_port"] = 0
    cfg["copilot"].update(hub_url="", capture="off")
    config = data_dir / "config.json"
    # runtime-write-exempt: inside the clean tree ratchet's own temporary folder, removed on exit
    config.write_text(json.dumps(cfg), encoding="utf-8")
    return {
        "FS_CONFIG_PATH": str(config),
        "FS_LEDGER_PATH": str(data_dir / "sessions.local.yaml"),
        "FS_DATA_DIR": str(data_dir / "data"),
        "FS_USAGE_DB": str(data_dir / "data" / "usage.sqlite3"),
        "FS_ENV_PATH": str(data_dir / ".env"),
        "FACILITATION_SUITE_DATA_DIR": str(data_dir / "runtime"),
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "remote.origin.url",
        "GIT_CONFIG_VALUE_0": (data_dir / "no-remote").as_uri(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Boot a disposable server for the clean tree ratchet.")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    os.environ.update(prepare(args.data_dir.resolve(), args.port))
    for key in ("SPOTIFY_CLIENT_ID", "SPOTIFY_REFRESH_TOKEN", "SPOTIFY_DEVICE_NAME"):
        os.environ.pop(key, None)
    return serve.main(["--host", "127.0.0.1", "--port", str(args.port), "--loop", LOOP_FACTORY])


if __name__ == "__main__":
    sys.exit(main())
