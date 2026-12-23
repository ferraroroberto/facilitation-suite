"""Thin launcher — the one entrypoint ``tray.bat`` / ``scripts/webapp.bat`` invoke.

Usage:
    python scripts/launcher.py            # same as `tray`
    python scripts/launcher.py tray       # tray icon owning the webapp (config.json port, :8449)
    python scripts/launcher.py webapp     # foreground server (dev / headless box), same bind

Puts the repository root (the parent of ``scripts/``) on ``sys.path`` so the
top-level packages (``app``, ``src``, ``scripts``) resolve without an outer
namespace — the folder is the root of its own repository.
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))


def main(argv: list[str]) -> int:
    from src.configuration.config import load_config
    from src.core.logger import configure_logging, log_path

    command = argv[1] if len(argv) > 1 else "tray"
    # One writer per log file: the tray and the webapp child it spawns never share one.
    configure_logging(log_file=log_path("tray") if command == "tray" else None)
    config = load_config()

    if command == "tray":
        from app.tray.tray import run_tray

        return run_tray(config)

    if command == "webapp":
        import os

        from app.webapp.bind import app_bind, child_env
        from app.webapp.event_loop import selector_loop_factory
        from app.webapp.serve import run
        from src.web.certs import ensure_cert_fresh

        ensure_cert_fresh()  # renew a Tailscale leaf expiring soon, before the bind
        bind = app_bind(config)
        os.environ.update(child_env(bind))
        run(
            bind.host,
            bind.port,
            certfile=str(bind.cert) if bind.cert else None,
            keyfile=str(bind.key) if bind.key else None,
            log_level="info",
            server=config.server,
            loop_factory=selector_loop_factory,
        )
        return 0

    print(f"unknown command {command!r} — use: tray | webapp", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
