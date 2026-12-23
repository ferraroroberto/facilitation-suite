"""Hermetic unit-test fixtures: every test runs against temp config, ledger and data dirs."""

from __future__ import annotations

import builtins
import json
import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from tests.host._synthetic_host import synthetic_host  # noqa: F401 -- registers the fixture

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_CONFIG = REPO_ROOT / "config" / "config.sample.json"
TEST_CLIENT_HOST = "testserver"


def write_test_config(path: Path, **overrides: object) -> Path:
    """A copy of the committed sample with ``overrides`` applied (OBS off, the reader never started by
    going live, the quiz player and local listeners off — a test never binds the real :8451 or :8456;
    the copilot asks no hub, opens no audio device and draws no overlay window)."""
    cfg = json.loads(SAMPLE_CONFIG.read_text(encoding="utf-8"))
    cfg["features"]["obs"] = False
    cfg["reader"]["start_on_live"] = False
    cfg["quiz"]["public_port"] = 0
    cfg["local_port"] = 0
    cfg["copilot"].update(hub_url="", capture="off")
    cfg["copilot"]["overlay"]["enabled"] = False
    cfg.update(overrides)
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Point config, ledger, data and .env at a temp dir so no test touches real files."""
    root = tmp_path / "env"
    root.mkdir()
    write_test_config(root / "config.json", session_root=str(root / "sessions"))
    monkeypatch.setenv("FS_CONFIG_PATH", str(root / "config.json"))
    monkeypatch.setenv("FS_LEDGER_PATH", str(root / "sessions.local.yaml"))
    monkeypatch.setenv("FS_DATA_DIR", str(root / "data"))
    monkeypatch.setenv("FS_USAGE_DB", str(root / "data" / "usage.sqlite3"))  # never the real usage log
    monkeypatch.setenv("FS_ENV_PATH", str(root / ".env"))  # never the real secrets file
    for key in ("SPOTIFY_CLIENT_ID", "SPOTIFY_REFRESH_TOKEN", "SPOTIFY_DEVICE_NAME"):
        monkeypatch.delenv(key, raising=False)
    # The public quiz-link check never leaves this PC in a test: no public DNS, no edge, and
    # never this checkout's real tunnel config.
    from src.quiz import reach
    from src.web import tunnel

    def offline(*_: object) -> None:
        raise reach.DnsError("tests are offline")

    monkeypatch.setattr(reach, "resolve_public", offline)
    monkeypatch.setattr(reach, "ping_edge", lambda *_: "tests are offline")
    monkeypatch.setattr(tunnel, "CONFIG_PATH", root / "cloudflared.yml")
    # The startup update check never fetches this checkout's remote in a test, and the "Update
    # automatically" setting is never the real one: an app started here would pull the checkout.
    monkeypatch.setenv("FACILITATION_SUITE_DATA_DIR", str(root / "runtime"))
    from src import self_restart

    monkeypatch.setattr(
        self_restart, "inspect_update", lambda *_, **__: {"state": "unknown", "reason": "tests are offline"},
    )
    # Starlette's TestClient names every request "testserver"; a test's loopback client stands
    # for this PC, so that name is one of this PC's here.
    from app.webapp import errors

    names = errors.this_pc_names() | {TEST_CLIENT_HOST}
    monkeypatch.setattr(errors, "this_pc_names", lambda: names)
    yield root


@pytest.fixture
def fail_append_once(monkeypatch: pytest.MonkeyPatch) -> Callable[[str], None]:
    """``fail_append_once("events.jsonl")``: the next append to a file of that name fails, as when
    OneDrive holds it open while it uploads; the one after goes through."""
    real_open = builtins.open
    armed: set[str] = set()

    def flaky_open(file, mode="r", *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202 — builtins.open
        if "a" in mode and isinstance(file, (str, os.PathLike)) and Path(file).name in armed:
            armed.discard(Path(file).name)
            raise PermissionError(13, "The file is in use by another process", str(file))
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", flaky_open)
    return armed.add


@pytest.fixture
def client(isolated_env: Path):
    """A TestClient over a freshly built app (loopback client address)."""
    from fastapi.testclient import TestClient

    from app.webapp.server import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as c:
        yield c


def paired_remote(app, host: str = "100.64.0.9"):  # noqa: ANN001, ANN201 — FastAPI app → TestClient
    """A TestClient from another device that holds the phone-remote token (the app gets one first)."""
    from fastapi.testclient import TestClient

    with TestClient(app, client=("127.0.0.1", 50000)) as pc:
        pc.post("/api/settings/remote/token")
    return TestClient(app, client=(host, 5000), headers={"Authorization": f"Bearer {app.state.config.remote.token}"})
