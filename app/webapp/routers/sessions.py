"""Sessions: the ledger, session folders, session.yaml, the offline check."""

from __future__ import annotations

import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, ValidationError

from app.webapp.errors import AppError, require_local
from src.configuration import defaults, features
from src.copilot.retention import purge_recordings
from src.files import library as stage_library
from src.importer.review import read_meta
from src.music import library
from src.quiz.importer import import_kahoot
from src.sessions import readiness
from src.sessions.model import dump_session, parse_session
from src.sessions.offline import check_folder, pin_folder
from src.sessions.playbook import PLAYBOOK_FILE, create_playbook, read_playbook
from src.sessions.store import SessionStore
from src.sessions.theme import FONT_TYPES, font_file, theme_css

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/sessions")


def store(request: Request) -> SessionStore:
    return request.app.state.store


class NewSession(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    workshop: str = Field("", max_length=100)
    folder: str = Field("", max_length=100)
    date: Optional[datetime] = None
    duration_minutes: int = Field(120, ge=1, le=1440)
    root: Optional[str] = None


class AddExisting(BaseModel):
    path: str = Field(min_length=1)


class Duplicate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    folder: str = Field("", max_length=100)
    workshop: Optional[str] = None


class OpenTarget(BaseModel):
    what: str = Field(pattern="^(folder|yaml|playbook)$")


@router.get("")
def list_sessions(request: Request) -> dict[str, Any]:
    st = store(request)
    rows = [st.summary(e) for e in st.entries()]
    return {"sessions": rows, "session_root": str(st.default_root())}


@router.post("", status_code=201)
def create_session(request: Request, body: NewSession) -> dict[str, Any]:
    if body.root:
        require_local(request, "A session folder outside the session root can only be named on this PC")
    st = store(request)
    try:
        look = defaults.load(request.app.state.config)  # a new session starts from the global defaults
        entry = st.create(body.title, body.workshop, body.folder or body.title, date=body.date,
                          duration_minutes=body.duration_minutes, root=body.root, theme=look.theme, font=look.font)
    except OSError as exc:
        logger.error("❌ create session failed: %s", exc)
        raise AppError(500, "folder_error", "The session folder could not be created") from exc
    return st.summary(entry)


@router.post("/add", status_code=201)
def add_existing(request: Request, body: AddExisting) -> dict[str, Any]:
    require_local(request, "A session folder on this PC can only be added from this PC")
    st = store(request)
    return st.summary(st.add_existing(body.path))


@router.post("/{sid}/duplicate", status_code=201)
def duplicate(request: Request, sid: str, body: Duplicate) -> dict[str, Any]:
    st = store(request)
    return st.summary(st.duplicate(sid, body.title, body.folder or body.title, body.workshop))


@router.delete("/{sid}")
def remove(request: Request, sid: str) -> dict[str, Any]:
    store(request).remove(sid)
    return {"removed": sid}


def live_facts(request: Request) -> dict[str, Any]:
    """Facts other services know (reader test, OBS, the blocks switched off here) for the readiness list."""
    facts: dict[str, Any] = {"off": features.off_keys(request.app.state.config)}
    for key in ("reader", "obs"):
        svc = getattr(request.app.state, key, None)
        if svc is not None and hasattr(svc, "readiness"):
            facts[key] = svc.readiness()
    return facts


def session_payload(request: Request, sid: str, *, with_offline: bool = True) -> dict[str, Any]:
    st = store(request)
    entry = st.entry(sid)
    session = st.load(sid)
    folder = Path(entry.path)
    offline = check_folder(folder)
    meta = read_meta(folder / "slides" / "slides.json") or {}
    facts = live_facts(request)
    music = getattr(request.app.state, "music", None)
    if music is not None and "music" not in facts["off"] and library.uses_spotify(session):
        facts["spotify"] = music.spotify_status()  # only then: it asks Spotify (cached 30 s)
    reach = getattr(request.app.state, "quiz_reach", None)
    if reach is not None and "quiz_public" not in facts["off"] and readiness.has_quiz(session):
        facts["quiz_reach"] = reach.current()  # the last check; a stale one reads "unknown"
        if not reach.fresh():
            reach.kick()  # in a background thread: the page never waits on the network
    stage_defaults = defaults.load(request.app.state.config)
    return {
        "summary": st.summary(entry),
        "session": dump_session(session),
        "folder": {
            "path": entry.path,
            "crumbs": list(folder.parts[-6:]),
            "slides": len(meta.get("slides") or []),
            "roster": (folder / "roster.xlsx").is_file(),
            "groups": (folder / "groups.yaml").is_file(),
            "playbook": (folder / PLAYBOOK_FILE).is_file(),
            "offline": offline.as_dict(),
        },
        "readiness": readiness.build(folder, session, offline, facts),
        # The stage look (theme + lettering) against Settings → Stage defaults.
        "look": {"uses_defaults": defaults.uses_defaults(session, stage_defaults),
                 # The same shape as GET /api/settings/defaults: what each "Differs from global" compares to.
                 "defaults": defaults.payload(stage_defaults),
                 "themes": stage_library.themes(request.app.state.config),
                 "fonts": stage_library.fonts(request.app.state.config)},
    }


@router.get("/{sid}")
def get_session(request: Request, sid: str) -> dict[str, Any]:
    """Open a session. Copilot recordings past the retention setting are removed as it opens."""
    payload = session_payload(request, sid)
    purge_recordings(Path(payload["folder"]["path"]), request.app.state.config.copilot.recording_retention_days)
    return payload


@router.put("/{sid}")
def put_session(request: Request, sid: str, body: dict[str, Any]) -> dict[str, Any]:
    raw = body.get("session", body)
    try:
        session = parse_session(raw)
    except (ValueError, ValidationError) as exc:
        raise AppError(422, "invalid_session", "The plan is not valid", str(exc)) from exc
    store(request).save_plan(sid, session)
    hub = getattr(request.app.state, "live", None)
    if hub is not None:
        hub.session_saved(sid)
    return {"session": dump_session(session)}


@router.post("/{sid}/look/reset")
def reset_look(request: Request, sid: str) -> dict[str, Any]:
    """The session's stage theme and lettering back to Settings → Stage defaults (items keep their own)."""
    st = store(request)
    session = defaults.apply(st.load(sid), defaults.load(request.app.state.config))
    st.save(sid, session)
    logger.info("ℹ️ session %s: stage look reset to the defaults", sid)
    hub = getattr(request.app.state, "live", None)
    if hub is not None:
        hub.session_saved(sid)
    return session_payload(request, sid)


@router.get("/{sid}/playbook")
def get_playbook(request: Request, sid: str) -> dict[str, Any]:
    """The session's ``playbook.md`` rendered to safe HTML (``exists`` false and no html when there is none)."""
    return read_playbook(store(request).folder(sid))


@router.post("/{sid}/playbook", status_code=201)
def post_playbook(request: Request, sid: str) -> dict[str, Any]:
    """Create ``playbook.md`` from the generic template; 409 when the session already has one."""
    return create_playbook(store(request).folder(sid))


@router.get("/{sid}/theme.css", include_in_schema=False)
def session_theme(request: Request, sid: str) -> Response:
    """The session's stage font and its own ``theme.css``, for the plan's stage previews."""
    session = store(request).load(sid)
    css = theme_css(session, store(request).folder(sid), f"/api/sessions/{sid}/font",
                    stage_library.library_theme_css(request.app.state.config, session.theme))
    return Response(css, media_type="text/css", headers={"Cache-Control": "no-cache"})


@router.get("/{sid}/font", include_in_schema=False)
def session_font(request: Request, sid: str) -> FileResponse:
    """The font file session.yaml names (``font.file``) — only a font, only when it exists."""
    path = font_file(store(request).load(sid))
    if path is None:
        raise AppError(404, "font_not_found", "This session has no stage font on this PC")
    # Versioned by the theme's URL (?v=<mtime>), so it can be cached for good.
    return FileResponse(path, media_type=FONT_TYPES[path.suffix.lower()], headers={"Cache-Control": "max-age=31536000, immutable"})


class AudioBody(BaseModel):
    path: str = Field(min_length=1)


@router.post("/{sid}/audio")
def import_audio(request: Request, sid: str, body: AudioBody) -> dict[str, Any]:
    """Copy a music file into the session's ``audio/`` (the Plan tab's Music picker).

    It reads a file on this PC, so only this PC may ask (like the file picker)."""
    require_local(request, "The music import reads a file on this PC")
    return library.import_audio(store(request).folder(sid), Path(body.path.strip().strip('"')))


class QuizImportBody(BaseModel):
    path: str = Field(min_length=1)
    title: str = Field("", max_length=200)
    section_id: Optional[str] = None  # add to the end of this section; none = a new section


@router.post("/{sid}/quiz-import")
def quiz_import(request: Request, sid: str, body: QuizImportBody) -> dict[str, Any]:
    """A Kahoot spreadsheet template → the lobby, one quiz item per row and the podium, saved.

    It reads a file on this PC, so only this PC may ask (like the file picker)."""
    require_local(request, "The Kahoot import reads a file on this PC")
    st = store(request)
    session = st.load(sid)
    path = Path(body.path.strip().strip('"'))
    result = import_kahoot(session, path, body.title.strip() or path.stem, body.section_id)
    st.save(sid, session)
    hub = getattr(request.app.state, "live", None)
    if hub is not None:
        hub.session_saved(sid)
    return result


@router.post("/{sid}/pin")
def pin(request: Request, sid: str) -> dict[str, Any]:
    folder = store(request).folder(sid)
    ok, message = pin_folder(folder)
    if not ok:
        raise AppError(422, "pin_failed", message)
    return {"message": message, "offline": check_folder(folder).as_dict()}


@router.post("/{sid}/open")
def open_in_explorer(request: Request, sid: str, body: OpenTarget) -> dict[str, str]:
    """Open the folder (Explorer), session.yaml or playbook.md (default editor) on this PC."""
    require_local(request, "Files open on this PC only")
    folder = store(request).folder(sid)
    target = {"folder": folder, "yaml": folder / "session.yaml", "playbook": folder / PLAYBOOK_FILE}[body.what]
    if body.what == "playbook" and not target.is_file():
        raise AppError(404, "playbook_missing", "This session has no playbook yet")
    if sys.platform != "win32":
        raise AppError(501, "unsupported", "Opening files is only available on Windows")
    try:
        os.startfile(str(target))  # type: ignore[attr-defined]  # noqa: S606 — local shell open
    except OSError as exc:
        logger.warning("⚠️ open %s failed: %s", body.what, exc)
        raise AppError(422, "open_failed", "Windows could not open it") from exc
    return {"opened": body.what}
