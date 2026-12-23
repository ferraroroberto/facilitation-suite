"""Groups: the roster, presence, the three breakout rounds, Zoom exports.

The "who are you with?" reveal is added to the plan by the Plan tab itself
(unsaved, like any other edit), so it needs no route here."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.webapp.errors import AppError, require_local
from app.webapp.route_pools import SESSION_WORK, run_on
from src.files.atomic_write import atomic_write_text
from src.groups import roster as rs
from src.sessions.store import SessionStore

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/sessions/{sid}")

Round = Literal["pairs", "g4a", "g4b"]


class RosterBody(BaseModel):
    path: str = Field(min_length=1)


class PresenceBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    present: bool


class ShuffleBody(BaseModel):
    seed: Optional[int] = None


def _store(request: Request) -> SessionStore:
    return request.app.state.store


def _folder(request: Request, sid: str) -> Path:
    return _store(request).folder(sid)


def _changed(request: Request, sid: str) -> None:
    """Rounds feed the live "who are you with?" reveal: reload a live session."""
    hub = getattr(request.app.state, "live", None)
    if hub is not None:
        hub.session_saved(sid)


@router.get("/groups")
def get_groups(request: Request, sid: str) -> dict[str, Any]:
    return rs.payload(_folder(request, sid))


@router.post("/roster")
def import_roster(request: Request, sid: str, body: RosterBody) -> dict[str, Any]:
    require_local(request, "The roster import reads a file on this PC")
    folder = _folder(request, sid)
    rs.import_roster(folder, Path(body.path.strip().strip('"')))
    return rs.payload(folder)


@router.put("/groups/presence")
def presence(request: Request, sid: str, body: PresenceBody) -> dict[str, Any]:
    folder = _folder(request, sid)
    rs.set_present(folder, body.name, body.present)
    return rs.payload(folder)


@router.post("/groups/shuffle")
async def shuffle(request: Request, sid: str, body: ShuffleBody) -> dict[str, Any]:
    folder = _folder(request, sid)
    await run_on(SESSION_WORK, rs.shuffle, folder, body.seed)  # up to 120 000 tries: off the event loop
    _changed(request, sid)
    return rs.payload(folder)


@router.get("/groups/zoom.csv")
def zoom_csv(request: Request, sid: str, round: Round = "pairs") -> Response:  # noqa: A002 — the API's word
    folder = _folder(request, sid)
    people, state = rs.roster_state(folder)
    if not state.get("rounds"):
        raise AppError(409, "not_shuffled", "Shuffle the groups first")
    text, missing = rs.zoom_csv(people, state["rounds"][round])
    if text is None:
        raise AppError(409, "missing_emails", f"{len(missing)} present participants have no email", missing)
    try:
        atomic_write_text(folder / "exports" / f"zoom-rooms-{round}.csv", text)
    except OSError as exc:
        logger.warning("⚠️ could not keep a copy of the Zoom CSV in exports/: %s", exc)
    return Response(text, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="zoom-rooms-{round}.csv"'})

