"""Settings → Data structure: ``GET /api/schema`` over this app's own SQLite files.

The reading itself is the vendored ``src/schema_routes.py`` (tested upstream); this pins what is this
app's: which databases are listed, by the path that writes them, who may ask, and that asking sends
no row and leaves no file beside a database.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from tests.conftest import paired_remote

SID = "11111111-2222-3333-4444-555555555555"
EVENT = {"session_id": SID, "device_class": "desktop", "os_class": "windows", "events": [{"kind": "session_start"}]}


def test_the_usage_log_is_listed_with_no_row_and_nothing_is_written_beside_it(
    client: TestClient, isolated_env: Path,
) -> None:
    data = isolated_env / "data"
    assert client.post("/api/usage/events", json=EVENT).status_code == 200
    # The writer is closed, so the file is a WAL database no process has open: the case where a plain
    # read-only open would create -wal and -shm beside it.
    before = {path.name: path.read_bytes() for path in data.glob("usage.sqlite3*")}
    assert list(before) == ["usage.sqlite3"]

    reply = client.get("/api/schema")

    assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store"
    (usage,) = reply.json()["databases"]
    assert (usage["id"], usage["label"], usage["state"]) == ("usage", "Usage log", "ok")
    assert [table["name"] for table in usage["tables"]] == ["events"]
    assert SID not in reply.text and "session_start" not in reply.text and "usage.sqlite3" not in reply.text
    assert {path.name: path.read_bytes() for path in data.glob("usage.sqlite3*")} == before


def test_a_usage_log_not_written_yet_is_unknown_and_stays_absent(client: TestClient, isolated_env: Path) -> None:
    (usage,) = client.get("/api/schema").json()["databases"]
    assert (usage["state"], usage["reason"], usage["tables"]) == ("unknown", "missing", None)
    assert not list((isolated_env / "data").glob("usage.sqlite3*"))


def test_another_device_needs_the_phone_token(isolated_env: Path) -> None:
    from app.webapp.server import create_app

    app = create_app()
    with TestClient(app, client=("100.64.0.7", 40000)) as stranger:
        assert stranger.get("/api/schema").status_code == 401
    with paired_remote(app) as phone:
        assert phone.get("/api/schema").status_code == 200
