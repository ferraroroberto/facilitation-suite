"""Settings → Data structure: ``GET /api/schema`` for the vendored viewer.

The vendored route runs in the event loop's default pool, which this app keeps
free, so this one calls its payload function on a named pool instead. Structure
only: the answer holds no row of data and no path, and reading writes nothing
beside a database. The databases are declared where their paths are resolved
(``server.py``). Auth is the app-wide ``RemoteAuth``.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from fastapi import APIRouter, Request, Response

from app.webapp.route_pools import SESSION_WORK, run_on
from src.schema_routes import SchemaDatabase, database_payload

router = APIRouter()


def _read(databases: Sequence[SchemaDatabase]) -> list[dict[str, Any]]:
    return [database_payload(database) for database in databases]


@router.get("/api/schema")
async def get_schema(request: Request, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return {"databases": await run_on(SESSION_WORK, _read, request.app.state.databases)}
