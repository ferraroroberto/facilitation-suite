"""The live session: one server-owned state, pushed to every view over ``/ws``.

The stage, the presenter (and the phone remote and the Stream Deck)
only send **intents** (``next``, ``timer_toggle``, …, see ``actions.py``);
this hub is the only thing that mutates the state, and it pushes a full
snapshot to every connected client after each change. Snapshots are small
(positions, clocks, timers — never slide images), so there are no deltas to
get out of order.

Threading: every mutation runs on the server's event loop. The one entry
point called from a worker thread — ``session_saved`` (the Plan tab's PUT) —
hops onto the loop with ``call_soon_threadsafe``.

Clocks are wall-clock epochs in milliseconds; each snapshot carries
``server_now`` so a client can correct for its own clock skew.

Timers are per item: an item's timer state is created when it is
first started and lives until reset. A timer keeps running when the
presenter moves on (like a real kitchen timer), but its end behaviour
``advance`` only fires while its item is still on stage. Other services hear
when a timer starts running (a start, a resume, a minute added after 00:00),
when it is paused and when it is reset — the capture follows the start and
the reset, the music (``src/music/``) all three.

Durability: the position, clocks and timers are mirrored to
``live/state.json`` so a restarted server resumes where it was (other
services add their own sections through ``persisted`` — the music — and read
them back from ``restored`` when the session goes live again), and every
item change, clock and timer event is appended to ``live/events.jsonl``
(which drives the session PDF order). A failed write is logged,
kept in memory and surfaced on the presenter as ``write_error``; the state is
written again two seconds later, an append-only log (events, chat, quiz —
``src/files/jsonl.py``) writes the kept records first with its next append, and the
warning goes once every file that failed has been written again (OneDrive
holding the file open while it uploads is the usual cause).

Resume after a restart: the session that is live is also named in a
machine-local pointer (``data/live.json``), removed when the presenter closes
it; ``state.json`` says ``"live": false`` once closed. At startup
``resume_last()`` takes that session live again — only when both the pointer
and its ``state.json`` say it was still live, so a closed session never comes
back by itself. ``config.live.resume_on_start`` turns it off.

Reset (the presenter, after a rehearsal): the whole ``live/`` folder is set
aside as ``live-<date>-<time>/`` — nothing is deleted — and the session
starts over at its first item with no clocks, timers, captures or chat.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from src.core.errors import DomainError
from src.files.atomic_write import atomic_write_text
from src.files.jsonl import JsonlAppender
from src.files.write_target import outside_code
from src.groups.roster import RosterError, load_groups
from src.importer.review import read_meta
from src.live.plan import build_run
from src.live.timer_mode import TimerMode, TimerState, restore_timer, timer_mode
from src.sessions.model import Session
from src.sessions.store import SessionError, SessionStore

logger = logging.getLogger(__name__)

STATE_FILE = "state.json"
EVENTS_FILE = "events.jsonl"
ROLES = ("stage", "presenter", "remote", "app", "overlay")


def now_ms() -> int:
    return int(time.time() * 1000)


def _rounds(folder: Path) -> Optional[dict[str, Any]]:
    try:
        return load_groups(folder).get("rounds")
    except RosterError as exc:
        logger.warning("⚠️ live: %s — the reveal shows no rooms", exc)
        return None


class LiveError(DomainError):
    """A live intent that cannot run now (or a session that cannot go live)."""


@dataclass(eq=False)
class Client:
    role: str
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=256))
    width: int = 0
    height: int = 0

    def push(self, message: dict[str, Any]) -> None:
        try:
            self.queue.put_nowait(message)
        except asyncio.QueueFull:
            # A client that stopped reading gets a fresh snapshot, not a backlog.
            while not self.queue.empty():
                self.queue.get_nowait()
            self.queue.put_nowait(message)


class LiveHub:
    def __init__(self, store: SessionStore, last_live: Optional[Path] = None) -> None:
        self.store = store
        # The machine-local pointer to the session that is live (None: not kept — unit tests).
        self.last_live = last_live
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.clients: set[Client] = set()
        self.session_id: Optional[str] = None
        self.folder: Optional[Path] = None
        self.session_title = ""
        self.duration_minutes = 0
        # From session.yaml: the senders no capture counts, and whether leaving an activity stops its capture.
        self.excluded_senders: list[str] = []
        self.stop_capture_on_leave = False
        self.checklist: dict[str, bool] = {}
        self.run: dict[str, Any] = {"items": [], "sections": [], "planned_minutes": 0}
        self.plan_rev = 0
        self.index = 0
        self.blackout = False
        self.names = False
        self.clock_started_at: Optional[int] = None
        self.section_entered: dict[str, int] = {}
        self.timers: dict[str, TimerState] = {}
        self._timer_handles: dict[str, asyncio.TimerHandle] = {}
        # The session files whose last write failed → the warning each shows (the newest wins).
        self._write_failures: dict[str, str] = {}
        self._events = JsonlAppender(EVENTS_FILE, self.write_failed, self.write_ok)
        self._state_retry = False  # a retry of a failed state write is scheduled
        self.rev = 0
        # Step hooks: later services (capture, OBS) subscribe to item changes and timer ends.
        self.item_listeners: list[Callable[[Optional[dict[str, Any]], dict[str, Any]], None]] = []
        self.timer_end_listeners: list[Callable[[dict[str, Any], str], None]] = []
        # ("start" | "pause" | "reset", item): a timer began running, was paused, or was reset.
        self.timer_listeners: list[Callable[[str, dict[str, Any]], None]] = []
        self.extra_state: list[Callable[[], dict[str, Any]]] = []
        # Run after every snapshot push: views outside ``/ws`` (the room's phones) follow the live state.
        self.push_listeners: list[Callable[[], None]] = []
        # Sections of state.json other services own: name → what to write now (the music).
        self.persisted: dict[str, Callable[[], Any]] = {}
        # Those sections as a session going live finds them — only while its session listeners
        # run, and only when it was not closed (a restart, not the presenter's Close).
        self.restored: dict[str, Any] = {}
        self.session_listeners: list[Callable[[Optional[str]], None]] = []
        # The live session was reset: services drop what they hold of the old run.
        self.reset_listeners: list[Callable[[], None]] = []
        # The live session is about to close or be replaced: services settle what they hold open.
        self.close_listeners: list[Callable[[], None]] = []
        # A service that steps through the item on stage takes ``next`` while it has steps left
        # (the quiz: question → reveal → leaderboard) by returning True; else the plan moves on.
        self.next_handlers: list[Callable[[], bool]] = []
        # The same for ``prev``: a service with a step to take back (the quiz podium) returns True.
        self.prev_handlers: list[Callable[[], bool]] = []
        # The same for the Space key (the ``space`` action): a service that owns what Space means
        # on the item on stage (the quiz: lock an open question) returns True; else capture/timer.
        self.space_handlers: list[Callable[[], bool]] = []
        # The camera zone of each OBS profile (Settings); the defaults until the server wires it.
        self.zones: Callable[[], dict[str, Any]] = lambda: {}
        # Whether a feature block (src/configuration/features.py) is on; every block is until the server wires the config.
        self.feature_on: Callable[[str], bool] = lambda key: True

    # ------------------------------------------------------------------ setup

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    # ---------------------------------------------------------------- queries

    @property
    def items(self) -> list[dict[str, Any]]:
        return self.run["items"]

    def current(self) -> Optional[dict[str, Any]]:
        return self.items[self.index] if self.items and 0 <= self.index < len(self.items) else None

    def item_by_id(self, item_id: str) -> Optional[dict[str, Any]]:
        return next((it for it in self.items if it["id"] == item_id), None)

    def plan_message(self) -> dict[str, Any]:
        return {
            "type": "plan",
            "rev": self.plan_rev,
            "active": self.session_id is not None,
            "session": {"id": self.session_id, "title": self.session_title, "duration_minutes": self.duration_minutes},
            "run": self.run,
        }

    def snapshot(self) -> dict[str, Any]:
        cur = self.current()
        stages = [c for c in self.clients if c.role == "stage"]
        state: dict[str, Any] = {
            "active": self.session_id is not None,
            "session_id": self.session_id,
            "plan_rev": self.plan_rev,
            "index": self.index,
            "item_id": cur["id"] if cur else None,
            "count": len(self.items),
            "blackout": self.blackout,
            "names": self.names,
            "clock": {"started_at": self.clock_started_at, "duration_minutes": self.duration_minutes,
                      "planned_minutes": self.run.get("planned_minutes", 0)},
            "section_entered": dict(self.section_entered),
            "timers": {k: v.as_dict() for k, v in self.timers.items()},
            "stages": [{"w": c.width, "h": c.height} for c in stages],
            "presenters": sum(1 for c in self.clients if c.role == "presenter"),
            "write_error": self.write_error,
            "rev": self.rev,
        }
        for extra in self.extra_state:
            state.update(extra())
        return {"type": "state", "server_now": now_ms(), "state": state}

    # ------------------------------------------------------------ connections

    def connect(self, role: str) -> Client:
        client = Client(role=role if role in ROLES else "app")
        self.clients.add(client)
        client.push(self.plan_message())
        client.push(self.snapshot())
        logger.info("ℹ️ live: %s connected (%d clients)", client.role, len(self.clients))
        if client.role == "stage":
            self._broadcast_state()
        return client

    def disconnect(self, client: Client) -> None:
        self.clients.discard(client)
        logger.info("ℹ️ live: %s disconnected (%d clients)", client.role, len(self.clients))
        if client.role == "stage":
            self._broadcast_state()

    def hello(self, client: Client, width: int, height: int) -> None:
        client.width, client.height = int(width), int(height)
        self._broadcast_state()

    def broadcast(self, message: dict[str, Any]) -> None:
        for c in list(self.clients):
            c.push(message)

    def _broadcast_state(self) -> None:
        self.broadcast(self.snapshot())
        for fn in self.push_listeners:
            try:
                fn()
            except Exception:  # noqa: BLE001 — a phone view's bug must never stop the presenter's push
                logger.exception("❌ live: a push listener failed")

    def push_state(self) -> None:
        """Bump the revision and push a fresh snapshot without saving ``state.json`` —
        something outside it changed (OBS, the reader, a capture, a write error clearing)."""
        self.rev += 1
        self._broadcast_state()

    def commit(self) -> None:
        """After every mutation: bump the revision, persist, push to everyone."""
        self.rev += 1
        self._save_state()
        self._broadcast_state()

    # ------------------------------------------------------------- lifecycle

    def activate(self, sid: str, *, resumed: bool = False) -> None:
        if sid == self.session_id:
            return
        try:
            folder = self.store.folder(sid)
            session = self.store.load(sid)
        except SessionError as exc:
            raise LiveError(exc.status, exc.code, str(exc)) from exc
        if self.session_id is not None:
            self._closing()  # going live over another session closes that one first
        self._cancel_timer_handles()
        self.session_id, self.folder = sid, folder
        self._take_session(session)
        self.run = build_run(session, read_meta(folder / "slides" / "slides.json"), _rounds(folder), self.zones())
        self.plan_rev += 1
        self.index, self.blackout, self.names = 0, False, False
        self.clock_started_at, self.section_entered, self.timers = None, {}, {}
        self._write_failures.clear()
        self._events.forget()
        self._restore_state()
        logger.info("✅ live: session %s is live (%d items, resumed at %d)", sid, len(self.items), self.index + 1)
        cur = self.current()
        # The item on stage when it goes live (the PDF order starts here; later moves are "item" events).
        self.event("session_live", items=len(self.items), index=self.index, item_id=cur["id"] if cur else None,
                    kind=cur["kind"] if cur else None, **({"resumed": True} if resumed else {}))
        try:
            for fn in self.session_listeners:
                fn(sid)
        finally:
            self.restored = {}
        self.broadcast(self.plan_message())
        self.commit()
        self._point_to(sid)

    def deactivate(self) -> None:
        if self.session_id is None:
            return
        logger.info("ℹ️ live: session %s is no longer live", self.session_id)
        self._closing()
        self.event("session_closed")
        self._save_state(closed=True)
        self._point_to(None)
        self._cancel_timer_handles()
        self.session_id, self.folder = None, None
        self.run = {"items": [], "sections": [], "planned_minutes": 0}
        self.plan_rev += 1
        self.index = 0
        self.timers, self.section_entered, self.clock_started_at = {}, {}, None
        for fn in self.session_listeners:
            fn(None)
        self.broadcast(self.plan_message())
        self.push_state()

    def _closing(self) -> None:
        for fn in self.close_listeners:
            try:
                fn()
            except Exception:  # noqa: BLE001 — one service failing to settle must not keep the session open
                logger.exception("❌ live: closing session %s — a service failed to settle", self.session_id)

    def _take_session(self, session: Session) -> None:
        """What a loaded ``session.yaml`` sets on the live hub (at activation and after a plan save)."""
        self.session_title, self.duration_minutes = session.title, session.duration_minutes
        self.excluded_senders = list(session.excluded_senders)
        self.stop_capture_on_leave = session.stop_capture_on_leave
        self.checklist = dict(session.checklist)

    def edit_session(self, change: Callable[[Session], None], code: str, message: str,
                     error: type[DomainError] = LiveError) -> None:
        """Apply ``change`` to the live session's ``session.yaml``. A save that fails raises ``error``
        500 ``code`` with ``message``, so a caller mirrors the change in memory only once it is on disk."""
        if self.session_id is None:
            raise error(409, "not_live", "No session is live")
        try:
            self.store.edit(self.session_id, change)
        except (SessionError, OSError) as exc:
            logger.error("❌ live: %s (%s)", message, exc)
            raise error(500, code, message) from exc

    def set_excluded_senders(self, names: list[str]) -> None:
        """Save the excluded senders in ``session.yaml`` (the file first: a failed save changes nothing)."""
        def change(session: Session) -> None:
            session.excluded_senders = names

        self.edit_session(change, "excluded_not_saved", "The excluded senders could not be saved to session.yaml")
        self.excluded_senders = list(names)

    def reset(self) -> None:
        """Start the live session over — the run so far is kept as ``live-<stamp>/``."""
        if self.session_id is None or self.folder is None:
            raise LiveError(409, "not_live", "No session is live")
        live = self._live_dir()
        kept = self.folder / f"live-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        if live is not None and live.is_dir():
            try:
                live.rename(kept)
            except OSError as exc:
                logger.error("❌ live: reset failed, %s could not be set aside (%s)", live, exc)
                raise LiveError(500, "reset_failed", f"The run so far could not be set aside ({exc}) — nothing was reset") from exc
        prev = self.current()
        self._cancel_timer_handles()
        self.index, self.blackout, self.names = 0, False, False
        self.clock_started_at, self.section_entered, self.timers = None, {}, {}
        self._write_failures.clear()
        self._events.forget()
        for fn in self.reset_listeners:
            fn()
        self.plan_rev += 1  # every view rebuilds (the presenter reloads its chat)
        logger.info("✅ live: session %s reset — the run so far is in %s", self.session_id, kept.name)
        cur = self.current()
        self.event("session_live", items=len(self.items), index=0, item_id=cur["id"] if cur else None,
                    kind=cur["kind"] if cur else None, reset=kept.name)
        if cur:
            for fn in self.item_listeners:
                fn(prev, cur)
        self.broadcast(self.plan_message())
        self.commit()

    def push_state_threadsafe(self) -> None:
        """``push_state`` from a worker thread: hop onto the loop, a no-op before it exists."""
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self.push_state)

    def session_saved(self, sid: str) -> None:
        """Called from the Plan tab's save (a worker thread): reload if it is live."""
        if sid != self.session_id or self.loop is None:
            return
        self.loop.call_soon_threadsafe(self._reload, sid)

    def _reload(self, sid: str) -> None:
        if sid != self.session_id or self.folder is None:
            return
        try:
            session = self.store.load(sid)
        except SessionError as exc:
            logger.warning("⚠️ live: reload of %s failed (%s) — keeping the previous plan", sid, exc)
            return
        cur = self.current()
        self._take_session(session)
        self.run = build_run(session, read_meta(self.folder / "slides" / "slides.json"), _rounds(self.folder), self.zones())
        self.plan_rev += 1
        found = self.item_by_id(cur["id"]) if cur else None
        self.index = found["index"] if found else min(self.index, max(0, len(self.items) - 1))
        logger.info("ℹ️ live: plan reloaded (%d items, at %d)", len(self.items), self.index + 1)
        self.broadcast(self.plan_message())
        self.commit()

    # -------------------------------------------------------------- movement

    def goto(self, index: int) -> None:
        if not self.items:
            raise LiveError(409, "not_live", "No session is live")
        index = max(0, min(int(index), len(self.items) - 1))
        if index == self.index:
            return
        prev = self.current()
        self.index = index
        cur = self.items[index]
        self._enter_section(cur["section_id"])
        timer = cur.get("timer")
        if timer and timer.get("start") == "on_enter" and timer_mode(self.timers.get(cur["id"])) is TimerMode.IDLE:
            self._timer_start(cur)
        self.event("item", item_id=cur["id"], index=index, kind=cur["kind"])
        for fn in self.item_listeners:
            fn(prev, cur)
        self.commit()

    def _step(self, direction: int) -> Optional[int]:
        """The index of the next (``+1``) or previous (``-1``) item that is not hidden, or ``None``."""
        i = self.index + direction
        while 0 <= i < len(self.items):
            if not self.items[i].get("hidden"):
                return i
            i += direction
        return None

    def next(self) -> None:
        if any(take() for take in self.next_handlers):
            return
        target = self._step(1)
        if target is not None:
            self.goto(target)

    def prev(self) -> None:
        if any(take() for take in self.prev_handlers):
            return
        target = self._step(-1)
        if target is not None:
            self.goto(target)

    def goto_section(self, number: int) -> None:
        secs = self.run["sections"]
        if not 1 <= number <= len(secs) or secs[number - 1]["first_index"] is None:
            raise LiveError(404, "no_section", f"No section {number} with items")
        self.goto(secs[number - 1]["first_index"])

    def toggle_blackout(self) -> None:
        self.blackout = not self.blackout
        self.event("blackout", on=self.blackout)
        self.commit()

    def toggle_names(self) -> None:
        self.names = not self.names
        self.commit()

    # ---------------------------------------------------------------- clocks

    def _enter_section(self, section_id: str) -> None:
        if self.clock_started_at is not None and section_id not in self.section_entered:
            self.section_entered[section_id] = now_ms()

    def clock_start(self) -> None:
        if self.clock_started_at is not None:
            return
        self.clock_started_at = now_ms()
        cur = self.current()
        if cur:
            self.section_entered = {cur["section_id"]: self.clock_started_at}
        self.event("clock_start")
        self.commit()

    def clock_reset(self) -> None:
        self.clock_started_at = None
        self.section_entered = {}
        self.event("clock_reset")
        self.commit()

    # ---------------------------------------------------------------- timers

    def _timer_item(self) -> dict[str, Any]:
        cur = self.current()
        if not cur:
            raise LiveError(409, "not_live", "No session is live")
        if not cur.get("timer"):
            raise LiveError(409, "no_timer", "This item has no timer — add one in the Plan tab")
        return cur

    def _timer_start(self, item: dict[str, Any]) -> None:
        t = self.timers.get(item["id"])
        mode = timer_mode(t)
        if mode is TimerMode.RUNNING:
            return
        if mode is not TimerMode.PAUSED:  # never started, or ran out: a fresh run
            t = TimerState(total=int(item["timer"]["seconds"]))
            self.timers[item["id"]] = t
        t.running_since = now_ms()
        self._schedule_end(item["id"])
        self.event("timer_start", item_id=item["id"], remaining=round(t.remaining(now_ms())))
        self._timer_heard("start", item)

    def _timer_heard(self, event: str, item: dict[str, Any]) -> None:
        for fn in self.timer_listeners:
            fn(event, item)

    def _timer_pause(self, item_id: str) -> None:
        t = self.timers.get(item_id)
        if timer_mode(t) is not TimerMode.RUNNING:
            return
        t.elapsed += (now_ms() - t.running_since) / 1000
        t.running_since = None
        self._cancel_handle(item_id)
        self.event("timer_pause", item_id=item_id, remaining=round(t.remaining(now_ms())))
        item = self.item_by_id(item_id)
        if item is not None:
            self._timer_heard("pause", item)

    def start_timer_for(self, item_id: str) -> None:
        """Start an item's timer from another service (capture start)."""
        item = self.item_by_id(item_id)
        if item and item.get("timer") and timer_mode(self.timers.get(item_id)) is not TimerMode.RUNNING:
            self._timer_start(item)
            self.commit()

    def pause_timer_for(self, item_id: str) -> None:
        if timer_mode(self.timers.get(item_id)) is TimerMode.RUNNING:
            self._timer_pause(item_id)
            self.commit()

    def timer_toggle(self) -> None:
        item = self._timer_item()
        if timer_mode(self.timers.get(item["id"])) is TimerMode.RUNNING:
            self._timer_pause(item["id"])
        else:
            self._timer_start(item)
        self.commit()

    def timer_add_minute(self) -> None:
        item = self._timer_item()
        t = self.timers.get(item["id"])
        if t is None:
            t = self.timers[item["id"]] = TimerState(total=int(item["timer"]["seconds"]))
        restarted = timer_mode(t) is TimerMode.DONE
        if restarted:
            # "One more minute" after the end: a fresh minute, running.
            t.total, t.elapsed, t.done = 60, 0.0, False
            t.running_since = now_ms()
        else:
            t.total += 60
        if timer_mode(t) is TimerMode.RUNNING:
            self._schedule_end(item["id"])
        self.event("timer_add_minute", item_id=item["id"])
        if restarted:
            self._timer_heard("start", item)
        self.commit()

    def timer_reset(self) -> None:
        item = self._timer_item()
        self._cancel_handle(item["id"])
        self.timers.pop(item["id"], None)
        self.event("timer_reset", item_id=item["id"])
        self._timer_heard("reset", item)
        self.commit()

    def _schedule_end(self, item_id: str) -> None:
        self._cancel_handle(item_id)
        t = self.timers[item_id]
        if self.loop is None:
            return
        delay = max(0.0, t.remaining(now_ms()))
        self._timer_handles[item_id] = self.loop.call_later(delay, self._timer_end, item_id)

    def _cancel_handle(self, item_id: str) -> None:
        h = self._timer_handles.pop(item_id, None)
        if h is not None:
            h.cancel()

    def _cancel_timer_handles(self) -> None:
        for h in self._timer_handles.values():
            h.cancel()
        self._timer_handles = {}

    def _timer_end(self, item_id: str) -> None:
        self._timer_handles.pop(item_id, None)
        t = self.timers.get(item_id)
        item = self.item_by_id(item_id)
        if item is None or timer_mode(t) is not TimerMode.RUNNING:
            return
        if t.remaining(now_ms()) > 0.05:  # a minute was added meanwhile
            self._schedule_end(item_id)
            return
        t.elapsed, t.running_since, t.done = float(t.total), None, True
        end = (item.get("timer") or {}).get("end", "keep")
        logger.info("ℹ️ live: timer of %s ended (%s)", item_id, end)
        self.event("timer_end", item_id=item_id, end=end)
        for fn in self.timer_end_listeners:
            fn(item, end)
        if end == "chime":
            self.broadcast({"type": "chime", "item_id": item_id})
        if end == "advance" and self.current() is item and (target := self._step(1)) is not None:
            self.goto(target)
            return
        self.commit()

    # ------------------------------------------------------------ durability

    def _live_dir(self) -> Optional[Path]:
        return self.folder / "live" if self.folder is not None else None

    @property
    def write_error(self) -> Optional[str]:
        """The warning the views show while a session file could not be written (the newest failure)."""
        return next(reversed(self._write_failures.values()), None)

    def write_failed(self, what: str, exc: OSError) -> None:
        """A session-folder write failed: log it once and show it on the views (``write_error``)."""
        msg = f"Could not write {what} in the session folder — kept in memory"
        if self._write_failures.pop(what, None) is None:
            logger.error("❌ live: %s (%s)", msg, exc)
        self._write_failures[what] = msg

    def write_ok(self, what: str) -> bool:
        """A session-folder write succeeded: its warning goes (True when there was one)."""
        if self._write_failures.pop(what, None) is None:
            return False
        logger.info("✅ live: %s written again — the session folder is writable", what)
        return True

    def event(self, event: str, **fields: Any) -> None:
        """Append one timestamped record to the session's ``live/events.jsonl``."""
        live = self._live_dir()
        if live is None:
            return
        rec = {"at": datetime.now(UTC).isoformat(timespec="milliseconds"), "event": event, **fields}
        self._events.append(live / EVENTS_FILE, [rec])

    def _save_state(self, *, closed: bool = False) -> None:
        live = self._live_dir()
        cur = self.current()
        if live is None:
            return
        data = {
            "session_id": self.session_id, "live": not closed, "item_id": cur["id"] if cur else None,
            "blackout": self.blackout,
            "names": self.names, "clock_started_at": self.clock_started_at, "section_entered": self.section_entered,
            "timers": {k: v.as_dict() for k, v in self.timers.items()},
        }
        for name, get in self.persisted.items():
            data[name] = get()
        try:
            atomic_write_text(live / STATE_FILE, json.dumps(data, indent=1))
        except OSError as exc:
            self.write_failed(STATE_FILE, exc)
            if self.loop is not None and not self._state_retry:
                self._state_retry = True
                self.loop.call_later(2.0, self._retry_state)
            return
        self.write_ok(STATE_FILE)

    def _retry_state(self) -> None:
        """A failed write of the state, tried once more; the views hear when it clears."""
        self._state_retry = False
        had = self.write_error
        self._save_state()
        if had != self.write_error:
            self.push_state()

    def _restore_state(self) -> None:
        live = self._live_dir()
        if live is None:
            return
        try:
            data = json.loads((live / STATE_FILE).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("⚠️ live: %s unreadable (%s) — starting from the first item", STATE_FILE, exc)
            return
        # Other services' sections come back only after a restart: never after the presenter's Close.
        self.restored = {name: data.get(name) for name in self.persisted} if data.get("live") is True else {}
        found = self.item_by_id(data.get("item_id") or "")
        self.index = found["index"] if found else 0
        self.blackout = bool(data.get("blackout"))
        self.names = bool(data.get("names"))
        self.clock_started_at = data.get("clock_started_at")
        self.section_entered = dict(data.get("section_entered") or {})
        for item_id, raw in (data.get("timers") or {}).items():
            if self.item_by_id(item_id) is None:
                continue
            t = restore_timer(item_id, raw)
            if t is None:
                continue
            self.timers[item_id] = t
            if timer_mode(t) is TimerMode.RUNNING:
                self._schedule_end(item_id)

    # ---------------------------------------------------------------- resume

    def _point_to(self, sid: Optional[str]) -> None:
        """Name the live session in the machine-local pointer (``None``: remove it)."""
        if self.last_live is None:
            return
        try:
            if sid is None:
                self.last_live.unlink(missing_ok=True)
            else:
                outside_code(self.last_live).parent.mkdir(parents=True, exist_ok=True)
                atomic_write_text(self.last_live, json.dumps(
                    {"session_id": sid, "since": datetime.now(UTC).isoformat(timespec="seconds")}))
        except OSError as exc:
            logger.warning("⚠️ live: %s not updated (%s) — a restart may not resume this session", self.last_live, exc)

    def resume_last(self) -> Optional[str]:
        """At startup: take the session that was live when the server stopped live again.

        Only when the pointer names it, it is still in the ledger and its ``state.json``
        says it was live (not closed). Returns the session id, or None (logged why)."""
        if self.last_live is None or self.session_id is not None:
            return None
        try:
            sid = str(json.loads(self.last_live.read_text(encoding="utf-8"))["session_id"])
        except FileNotFoundError:
            logger.info("ℹ️ live: no session was live when the server stopped — nothing to resume")
            return None
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.warning("⚠️ live: %s unreadable (%s) — nothing resumed", self.last_live, exc)
            return None
        try:
            folder = self.store.folder(sid)
            data = json.loads((folder / "live" / STATE_FILE).read_text(encoding="utf-8"))
        except SessionError as exc:
            logger.warning("⚠️ live: the last live session %s is gone (%s) — nothing resumed", sid, exc)
            return None
        except (OSError, ValueError) as exc:
            logger.warning("⚠️ live: the last live session %s has no readable %s (%s) — nothing resumed",
                           sid, STATE_FILE, exc)
            return None
        if not isinstance(data, dict) or data.get("live") is not True:
            logger.info("ℹ️ live: the last live session %s was closed — not resumed", sid)
            self._point_to(None)
            return None
        try:
            self.activate(sid, resumed=True)
        except LiveError as exc:
            logger.error("❌ live: resuming session %s failed (%s) — go live by hand", sid, exc)
            return None
        logger.info("ℹ️ live: session %s resumed after a restart, at item %d of %d", sid, self.index + 1, len(self.items))
        return sid
