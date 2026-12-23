"""The server's side of the chat: messages in, reader health, live pushes.

Messages come from the reader process (Zoom or the simulator) over loopback
HTTP. While a session is live they are appended to its ``live/chat.jsonl``
(one JSON object per line, append-only) and pushed to every view
as ``{"type": "chat", "messages": [...]}``; the full list is loaded back from
the file when the session goes live again, so a restart loses nothing. A
failed append keeps its messages and writes them first with the next one.

A phone's poll answer from the session room (``src/room/polls.py``) is stored
the same way, as a message with ``source: room`` and the phone's
``player_id``, so captures, hiding, excluded senders and the offline replay
treat it like a chat line.

Reader health is its own small state machine, reported on the presenter as
one chip: ``off`` (no reader), ``reading``, ``window_not_found``, ``error``,
``simulating`` — as the reader reports them — and ``stale``, decided here
when the last heartbeat is more than 3 s old. A monitor task re-evaluates it
every second so a dead reader turns the chip red without anyone asking.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from src.chat.parse import Row, new_rows
from src.files.jsonl import JsonlAppender, read_jsonl
from src.live.hub import LiveHub, now_ms
from src.room.model import ROOM_SOURCE

logger = logging.getLogger(__name__)

CHAT_FILE = "chat.jsonl"
STALE_AFTER_MS = 3000
# A row typed this long before it reaches the server is more likely history
# posted again than a slow read (a reader scan takes seconds, not minutes).
OLD_ROW_MINUTES = 5
TIME_PARTS_RE = re.compile(r"^(\d{1,2}):(\d{2})(?::\d{2})?\s*([AaPp][Mm])?$")


def minute_of_day(hhmm: str) -> Optional[int]:
    """Zoom's ``HH:MM``, ``HH:MM:SS`` (saved chat) or ``h:MM PM`` → minutes since midnight; None if it is none of them."""
    m = TIME_PARTS_RE.match(hhmm.strip())
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2))
    if m.group(3):
        hour = hour % 12 + (12 if m.group(3).lower() == "pm" else 0)
    return hour * 60 + minute


def _flag_old_batch(rows: list[Row], source: str) -> None:
    """Leave a trace when a batch of new rows starts well before now: the sign of
    a reader posting the window's history again instead of what was just typed."""
    first = next(((r.time, t) for r in rows if (t := minute_of_day(r.time)) is not None), None)
    if first is None:
        return
    now = time.localtime()
    age = (now.tm_hour * 60 + now.tm_min - first[1]) % (24 * 60)
    if age > OLD_ROW_MINUTES:
        logger.warning("⚠️ chat: a batch of %d new rows from %s starts at %s, %d min ago — likely history posted again",
                       len(rows), source, first[0], age)


class ChatHub:
    def __init__(self, live: LiveHub) -> None:
        self.live = live
        self.messages: list[dict[str, Any]] = []
        self._last_id = 0  # the highest message id stored: the next one is always above it
        self._session: Optional[str] = None
        self._seen_batches: deque[str] = deque(maxlen=2000)
        self.beat: dict[str, Any] = {}
        self.last_beat_ms: Optional[int] = None
        self.last_read_ms: Optional[int] = None
        self.tested: Optional[dict[str, Any]] = None
        self._state = "off"
        self.process_running: Callable[[], bool] = lambda: False
        self.chosen_source: Callable[[], str] = lambda: "zoom"  # the presenter's Zoom · Teams · Meet switch
        self.listeners: list[Callable[[list[dict[str, Any]]], None]] = []
        self._log = JsonlAppender(CHAT_FILE, live.write_failed, live.write_ok)
        live.extra_state.append(self.state_fields)
        live.reset_listeners.append(self.forget)

    # ------------------------------------------------------------- session

    def _file(self) -> Optional[Path]:
        return self.live.folder / "live" / CHAT_FILE if self.live.folder is not None else None

    def sync_session(self) -> None:
        """Follow the live session: load its chat.jsonl when it changes."""
        sid = self.live.session_id
        if sid == self._session:
            return
        self._session = sid
        self._log.forget()
        path = self._file()
        # A damaged line (a crash mid-write) skips only itself; ids continue
        # after the highest one read, so a new message never reuses one.
        self.messages = read_jsonl(path) if path is not None else []
        self._last_id = max((m["id"] for m in self.messages if isinstance(m, dict) and isinstance(m.get("id"), int)), default=0)
        if path is None or not path.is_file():
            return
        logger.info("ℹ️ chat: %d messages loaded for session %s", len(self.messages), sid)

    def forget(self) -> None:
        """After a reset: the chat log starts empty (the old one is set aside with the run)."""
        self._session = None
        self.sync_session()

    def _append_file(self, records: list[dict[str, Any]]) -> None:
        path = self._file()
        if path is None or not records:
            return
        had = self.live.write_error
        self._log.append(path, records)
        if had != self.live.write_error:  # the views hear when the warning comes or goes
            self.live.push_state()

    # ------------------------------------------------------------ messages

    def ingest(self, batch: str, rows: list[dict[str, Any]], *, baseline: bool, source: str) -> list[dict[str, Any]]:
        """Store the new rows of one reader batch; returns the stored records."""
        self.sync_session()
        if batch and batch in self._seen_batches:
            return []
        if batch:
            self._seen_batches.append(batch)
        incoming = [Row(str(r.get("sender", "")), str(r.get("text", "")), str(r.get("time", ""))) for r in rows]
        if baseline:
            # What is already in the window when a reader starts is history; only
            # rows that line up *after* what this session stored are new.
            same = [Row(m["sender"], m["text"], m["time"]) for m in self.messages if m.get("source") == source]
            fresh = new_rows(same, incoming)[0] if same else []
            logger.info("ℹ️ chat: baseline of %d rows from %s — %d new after the stored ones", len(incoming), source, len(fresh))
            received = now_ms()
            pairs = [(r, received) for r in fresh]
        else:
            pairs = [(r, int(raw.get("received_at") or now_ms())) for r, raw in zip(incoming, rows, strict=True)]
            _flag_old_batch(incoming, source)
        records = []
        for r, received in pairs:
            self._last_id += 1
            rec = {"id": self._last_id, "sender": r.sender, "text": r.text, "time": r.time,
                   "received_at": received, "at": datetime.now(UTC).isoformat(timespec="milliseconds"), "source": source,
                   # Zoom shows the facilitator's own messages as "You"; they are never answers.
                   "own": r.sender == "You"}
            records.append(rec)
        if records:
            self.last_read_ms = now_ms()
            self._store(records)
        return records

    def add_room(self, sender: str, text: str, *, player_id: str, item_id: str, key: Optional[str]) -> dict[str, Any]:
        """A phone's answer from the session room, stored as one more message (``source: room``), so
        every capture parser counts it next to the chat. ``player_id`` lets a later answer of the same
        phone (in the same slot, for a type that has one) replace this one
        (``select_messages``); ``key`` is the phone's retry key."""
        self.sync_session()
        self._last_id += 1
        received = now_ms()
        rec = {"id": self._last_id, "sender": sender, "text": text,
               "time": datetime.now().strftime("%H:%M"), "received_at": received,
               "at": datetime.now(UTC).isoformat(timespec="milliseconds"), "source": ROOM_SOURCE, "own": False,
               "player_id": player_id, "item_id": item_id, **({"key": key} if key else {})}
        self._store([rec])
        return rec

    def _store(self, records: list[dict[str, Any]]) -> None:
        """Keep new records, append them to ``chat.jsonl``, tell the listeners and push them to every view."""
        self.messages.extend(records)
        self._append_file(records)
        for fn in self.listeners:
            fn(records)
        self.live.broadcast({"type": "chat", "messages": records, "count": len(self.messages)})

    def since(self, after_id: int = 0) -> list[dict[str, Any]]:
        self.sync_session()
        return [m for m in self.messages if m["id"] > after_id]

    # -------------------------------------------------------------- health

    def heartbeat(self, payload: dict[str, Any]) -> None:
        self.beat = payload
        self.last_beat_ms = now_ms()
        if payload.get("state") == "reading":
            self.last_read_ms = self.last_beat_ms
            # A tiny push each second keeps "updated … s ago" honest on the presenter.
            self.live.broadcast({"type": "reader_beat", "last_read_ms": self.last_read_ms})
            if self.tested is None or self.tested.get("source") != payload.get("source"):
                self.tested = {"at": self.last_beat_ms, "rows": payload.get("rows", 0), "source": payload.get("source")}
                logger.info("✅ chat reader test passed: the %s was read (%s rows)", self.chat_noun(), payload.get("rows"))
        self.refresh()

    def reader_state(self) -> tuple[str, str]:
        age = now_ms() - self.last_beat_ms if self.last_beat_ms is not None else None
        reported = self.beat.get("state") if self.beat else None
        if reported == "stopped" or (age is None and not self.process_running()):
            return "off", "The chat reader is not running"
        if age is None:
            return "starting", "The chat reader is starting"
        if age > STALE_AFTER_MS:
            if not self.process_running():
                return "off", "The chat reader stopped"
            return "stale", f"No word from the chat reader for {age // 1000} s"
        return str(reported or "starting"), str(self.beat.get("detail") or "")

    def refresh(self) -> None:
        """Push a snapshot when the reader's state changed."""
        state = self.reader_state()[0]
        if state != self._state:
            logger.info("ℹ️ chat reader: %s → %s", self._state, state)
            self._state = state
            self.live.push_state()

    async def monitor(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            try:
                self.refresh()
            except Exception:  # noqa: BLE001 — the monitor must outlive any one bad tick
                logger.exception("❌ chat monitor tick failed")

    def state_fields(self) -> dict[str, Any]:
        state, detail = self.reader_state()
        self.sync_session()
        return {"reader": {"state": state, "detail": detail, "source": self.beat.get("source"), "chosen": self.chosen_source(),
                           "last_read_ms": self.last_read_ms, "pending": self.beat.get("pending", 0)},
                "chat_count": len(self.messages)}

    def chat_noun(self) -> str:
        """What the chosen source reads: Zoom's popped-out chat window, the Teams meeting chat or Meet's chat panel."""
        return {"teams": "meeting chat", "meet": "Meet chat panel"}.get(self.chosen_source(), "popped-out chat")

    def readiness(self) -> dict[str, Any]:
        source = self.chosen_source()
        if self.tested and self.tested.get("source") == source:
            at = time.strftime("%H:%M", time.localtime(self.tested["at"] / 1000))
            return {"tested": True, "source": source,
                    "detail": f"Read the {self.chat_noun()} at {at} ({self.tested['rows']} messages in it)"}
        state, detail = self.reader_state()
        return {"tested": False, "source": source, "detail": detail if state != "off" else ""}
