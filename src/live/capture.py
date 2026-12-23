"""Captures: which chat messages belong to which activity, and its live result.

**Start** opens a window on the activity; every non-hidden
participant message received while a window is open belongs to it until
**Stop**. Phones in the session room answer into the same stream
(``source: room``, ``src/room/polls.py``); only a phone's newest answer counts (a type with a
``slot`` keeps its newest per slot). A stopped capture can be reopened (a new window; what arrived while
it was stopped stays out). The facilitator's own messages ("You") never
count, unless the presenter's rehearsal switch (``count_own``) is on — it is
never saved, so it starts off after a restart, on every session activation,
and on "Start the session over". Hidden messages are excluded everywhere and
can be un-hidden. So are the session's **excluded senders** (a co-host or
producer account, ``excluded_senders`` in ``session.yaml``, set by clicking a
sender in the presenter's chat): matched as people through the merged names of
``aliases.yaml``, and restored by clicking again.

With the session's ``stop_capture_on_leave`` on, a capture also stops when its
activity is left or its timer ends with ``hide``. A capture still live when the
session is closed (or another goes live) is stopped, so it is always frozen.

At every Stop the result is **frozen**: ``live/captures/<item>.json`` (every
answer with its name and parsed value, plus the result) at once, and
``live/captures/<item>.png`` — the stage exactly as it looked — rendered by
a headless browser from ``/stage?freeze=<item>`` in the background.

Timers: an item timer that starts ``with_capture`` starts with it (and
pauses when the capture stops by hand); a timer that ends with
``stop_capture`` stops it. The other way round, on an activity that
captures, a running timer always means capturing: a timer started, resumed
or given one more minute after 00:00 (re)opens the capture, and resetting
the timer stops it.

State (windows + hidden ids) lives in ``live/captures.json`` so a restarted
server resumes mid-capture.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from src.activities.answers import VERDICTS
from src.activities.registry import options_with_defaults, parser, result_for, slot_for
from src.chat.hub import ChatHub
from src.core.logger import relay
from src.files.atomic_write import atomic_write_text
from src.live.actions import Action, register
from src.live.capture_state import CaptureStatus, advance, capture_status, is_idle, is_live, is_stopped
from src.live.hub import LiveError, LiveHub, now_ms
from src.live.push_latch import PushLatch
from src.no_window import NO_WINDOW
from src.results.aliases import ALIASES_FILE, Excluded, ident, read_aliases
from src.room.model import ROOM_SOURCE

logger = logging.getLogger(__name__)

CAPTURES_FILE = "captures.json"
PREDICTION = "prediction"  # the type whose stopped capture the facilitator reveals a verdict on
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


class CaptureService:
    def __init__(self, live: LiveHub, chat: ChatHub) -> None:
        self.live, self.chat = live, chat
        self.windows: dict[str, list[list[Optional[int]]]] = {}
        self.hidden: set[int] = set()
        # Places fixed by hand on the presenter (map): message id → GeoNames id.
        self.places: dict[int, str] = {}
        # A prediction's revealed verdict (``a``, ``b`` or ``tie``) by item id: what the judge said, set by hand.
        self.reveals: dict[str, str] = {}
        # Rehearsal: the facilitator's own messages count. Deliberately not persisted.
        self.count_own = False
        self._push = PushLatch()
        self._excluded: tuple[Any, Excluded] = (None, Excluded())  # (what it was built from, the senders)
        self._session: Optional[str] = None
        self.freeze_url: Optional[str] = None  # the server's own base URL, for the PNG
        live.extra_state.append(self.state_fields)
        live.item_listeners.append(self._on_item)
        live.timer_end_listeners.append(self._on_timer_end)
        live.timer_listeners.append(self._on_timer)
        live.session_listeners.append(self._on_session)
        live.reset_listeners.append(self._forget)
        live.close_listeners.append(self._on_close)
        chat.listeners.append(self._on_messages)
        register(Action("capture_toggle", "Capture start/stop", lambda h, a: self.toggle()))
        register(Action("space", "Space: lock a quiz question, the capture, else the timer", lambda h, a: self.space(), stream_deck=False))
        register(Action("hide_message", "Hide a chat message", lambda h, a: self.set_hidden(_int(a), True), arg="id", stream_deck=False))
        register(Action("unhide_message", "Show a hidden message", lambda h, a: self.set_hidden(_int(a), False), arg="id", stream_deck=False))
        register(Action("exclude_sender", "Do not count a chat sender (a co-host)",
                        lambda h, a: self.set_excluded(_name(a), True), arg="name", stream_deck=False))
        register(Action("include_sender", "Count an excluded chat sender again",
                        lambda h, a: self.set_excluded(_name(a), False), arg="name", stream_deck=False))
        register(Action("prediction_reveal", "Reveal a prediction's verdict (a, b, tie) or hide it (clear)",
                        lambda h, a: self.reveal(a), arg="verdict", stream_deck=False))
        register(Action("capture_count_own", "Count my own chat messages (rehearsal) on/off",
                        lambda h, a: self.toggle_count_own(), stream_deck=False))

    # ----------------------------------------------------------- queries

    def status(self, item_id: str) -> CaptureStatus:
        return capture_status(self.windows.get(item_id))

    def active_item(self) -> Optional[str]:
        return next((k for k in self.windows if is_live(self.status(k))), None)

    def excluded(self) -> Excluded:
        """The excluded senders as people, with the names merged in ``aliases.yaml``; rebuilt only when
        the list or that file changed."""
        names = tuple(self.live.excluded_senders)
        if not names:
            return Excluded()
        folder = self.live.folder
        try:
            stamp = (folder / ALIASES_FILE).stat().st_mtime_ns if folder is not None else None
        except OSError:
            stamp = None  # no aliases file: no merges
        key = (names, str(folder), stamp)
        if self._excluded[0] != key:
            self._excluded = (key, Excluded(names, read_aliases(folder) if folder is not None else None))
        return self._excluded[1]

    def messages_for(self, item_id: str, *, include_hidden: bool = False) -> list[dict[str, Any]]:
        item = self.live.item_by_id(item_id) or {}
        return select_messages(self.chat.messages, self.windows.get(item_id) or [], hidden=self.hidden,
                               places=self.places, count_own=self.count_own, include_hidden=include_hidden,
                               excluded=self.excluded(), slot=slot_for(item.get("type") or ""))

    def result(self, item: dict[str, Any]) -> Optional[dict[str, Any]]:
        if item.get("kind") != "activity" or not item.get("type"):
            return None
        return result_for(item["type"], self._options_of(item), self.messages_for(item["id"]))

    def _options_of(self, item: dict[str, Any]) -> dict[str, Any]:
        """The item's options, with a prediction's revealed verdict, so every re-aggregation of its
        frozen record (Results, the offline replay) still has it."""
        verdict = self.reveals.get(item["id"])
        return {**(item.get("options") or {}), "revealed": verdict} if verdict else dict(item.get("options") or {})

    def state_fields(self) -> dict[str, Any]:
        self._load()
        cur = self.live.current()
        out: dict[str, Any] = {"hidden": sorted(self.hidden), "count_own": self.count_own, "capture": None,
                               "excluded_senders": list(self.live.excluded_senders)}
        if cur and cur.get("capture"):
            status = self.status(cur["id"])
            counted = self.messages_for(cur["id"])
            every = self.messages_for(cur["id"], include_hidden=True)
            hidden_in = [m["id"] for m in every if m["id"] in self.hidden]
            left_out = [m for m in every if m["id"] not in self.hidden and m["sender"] in self.excluded()]
            out["capture"] = {
                "item_id": cur["id"], "status": status.value, "idle": is_idle(status), "live": is_live(status),
                "stopped": is_stopped(status), "windows": self.windows.get(cur["id"], []),
                "answers": len(counted), "people": len({m.get("player_id") or m["sender"] for m in counted}),
                "room": sum(1 for m in counted if m.get("source") == ROOM_SOURCE), "hidden": len(hidden_in),
                "excluded": len(left_out),
                "result": self.result(cur) if parser(cur["type"] or "") else None,
                "reveal": self.reveals.get(cur["id"]),
            }
        return out

    # ------------------------------------------------------------ actions

    def toggle(self) -> None:
        cur = self.live.current()
        if not cur or not cur.get("capture"):
            raise LiveError(409, "not_capturable", "Space captures answers on an activity — this item has none")
        if is_live(self.status(cur["id"])):
            self.stop(cur["id"], by_hand=True)
        else:
            self.start(cur["id"])

    def space(self) -> None:
        """The Space key: a service's own step first (``LiveHub.space_handlers``: the quiz locks an
        open question), else the capture on an activity that takes answers, else the item's timer."""
        if any(take() for take in self.live.space_handlers):
            return
        cur = self.live.current()
        if cur and cur.get("capture"):
            self.toggle()
        elif cur and cur.get("timer"):
            self.live.timer_toggle()
        else:
            raise LiveError(409, "nothing_to_start", "Space starts a capture or a timer — this item has neither")

    def start(self, item_id: str) -> None:
        other = self.active_item()
        if other and other != item_id:
            self.stop(other, by_hand=True)  # one capture at a time
        advance(self.status(item_id), CaptureStatus.LIVE)
        self.windows.setdefault(item_id, []).append([now_ms(), None])
        reopened = len(self.windows[item_id]) > 1
        logger.info("ℹ️ capture %s %s", "reopened on" if reopened else "started on", item_id)
        self.live.event("capture_reopen" if reopened else "capture_start", item_id=item_id)
        item = self.live.item_by_id(item_id)
        timer = (item or {}).get("timer") or {}
        self._save()
        if timer.get("start") == "with_capture":
            self.live.start_timer_for(item_id)  # commits
        else:
            self.live.commit()

    def stop(self, item_id: str, *, by_hand: bool) -> None:
        if not is_live(self.status(item_id)):
            return
        advance(self.status(item_id), CaptureStatus.STOPPED)
        wins = self.windows[item_id]
        wins[-1][1] = now_ms()
        item = self.live.item_by_id(item_id)
        count = len(self.messages_for(item_id))
        logger.info("ℹ️ capture stopped on %s (%d answers)", item_id, count)
        self.live.event("capture_stop", item_id=item_id, answers=count)
        self._save()
        if item is not None:
            self._freeze(item)
        timer = (item or {}).get("timer") or {}
        if by_hand and timer.get("start") == "with_capture":
            self.live.pause_timer_for(item_id)  # commits
        else:
            self.live.commit()

    def set_hidden(self, message_id: int, hidden: bool) -> None:
        if hidden:
            self.hidden.add(message_id)
        else:
            self.hidden.discard(message_id)
        self.live.event("hide" if hidden else "unhide", message_id=message_id)
        self._save()
        # A frozen capture that contained it is re-frozen so the files match what counts.
        for item_id in list(self.windows):
            if is_stopped(self.status(item_id)) and any(m["id"] == message_id for m in self.messages_for(item_id, include_hidden=True)):
                item = self.live.item_by_id(item_id)
                if item is not None:
                    self._freeze(item)
        self.live.commit()

    def set_excluded(self, name: str, excluded: bool) -> None:
        """Do not count a chat sender anywhere (or count them again): saved in ``session.yaml`` and
        every stopped capture it changes is frozen again, so its files match what counts."""
        name = " ".join(name.split())
        if not name:
            raise LiveError(422, "bad_argument", "the sender's name is empty")
        key = ident(name)
        names = [n for n in self.live.excluded_senders if ident(n) != key]
        if excluded:
            names.append(name)
        stopped = [i for i in self.windows if is_stopped(self.status(i))]
        before = {i: [m["id"] for m in self.messages_for(i)] for i in stopped}
        self.live.set_excluded_senders(names)
        logger.info("ℹ️ capture: a sender is %s", "no longer counted" if excluded else "counted again")
        self.live.event("exclude" if excluded else "include", sender=name)
        for item_id in stopped:
            item = self.live.item_by_id(item_id)
            if item is not None and before[item_id] != [m["id"] for m in self.messages_for(item_id)]:
                self._freeze(item)
        self.live.commit()

    def reveal(self, verdict: Optional[str]) -> None:
        """Show the judge's verdict beside a prediction's split (``a``, ``b``, ``tie``), or take it
        off the stage again (``clear``). Only once the question is closed, so nobody answers after
        seeing a result; the frozen record is made again so the files match the stage."""
        cur = self.live.current()
        if not cur or cur.get("type") != PREDICTION or not cur.get("capture"):
            raise LiveError(409, "not_a_prediction", "A verdict is revealed on a prediction — this item is not one")
        if not is_stopped(self.status(cur["id"])):
            raise LiveError(409, "prediction_open", "Stop the capture first: the question closes before the verdict shows")
        if verdict == "clear":
            self.reveals.pop(cur["id"], None)
        elif verdict in VERDICTS:
            self.reveals[cur["id"]] = str(verdict)
        else:
            raise LiveError(422, "bad_argument", "the verdict is a, b, tie or clear")
        logger.info("ℹ️ prediction %s: verdict %s", cur["id"], self.reveals.get(cur["id"], "hidden"))
        self.live.event("prediction_reveal", item_id=cur["id"], verdict=self.reveals.get(cur["id"]))
        self._save()
        self._freeze(cur)
        self.live.commit()

    def toggle_count_own(self) -> None:
        """The presenter's rehearsal switch: the facilitator's own messages count while on."""
        self.count_own = not self.count_own
        logger.info("ℹ️ capture: own messages %s", "count (rehearsal)" if self.count_own else "do not count")
        self.live.event("count_own", on=self.count_own)
        self.live.commit()

    def place(self, message_id: int, geonameid: str) -> None:
        """Fix an unplaced map answer by hand (the presenter's one-click fix)."""
        self.places[message_id] = geonameid
        self.live.event("place", message_id=message_id, geonameid=geonameid)
        self._save()
        for item_id in list(self.windows):
            if is_stopped(self.status(item_id)) and any(m["id"] == message_id for m in self.messages_for(item_id, include_hidden=True)):
                item = self.live.item_by_id(item_id)
                if item is not None:
                    self._freeze(item)
        self.live.commit()

    # ------------------------------------------------------------- hooks

    def _on_item(self, prev: Optional[dict[str, Any]], cur: dict[str, Any]) -> None:
        if self.live.stop_capture_on_leave and prev is not None and prev["id"] != cur["id"] and is_live(self.status(prev["id"])):
            logger.info("ℹ️ capture on %s stopped: the activity was left", prev["id"])
            self.stop(prev["id"], by_hand=False)
        # Each activity opens with its own "show names" option; the presenter can flip it.
        if cur.get("kind") == "activity" and cur.get("type"):
            opts = options_with_defaults(cur["type"], cur.get("options") or {})
            self.live.names = bool(opts.get("show_names", False))

    def _on_session(self, sid: Optional[str]) -> None:
        self.count_own = False  # every activation starts with the live rule: own messages never count
        self._load()

    def _on_timer(self, event: str, item: dict[str, Any]) -> None:
        if not item.get("capture"):
            return
        if event == "start" and not is_live(self.status(item["id"])):
            self.start(item["id"])
        elif event == "reset" and is_live(self.status(item["id"])):
            self.stop(item["id"], by_hand=False)

    def _on_timer_end(self, item: dict[str, Any], end: str) -> None:
        stops = end == "stop_capture" or (end == "hide" and self.live.stop_capture_on_leave)
        if stops and is_live(self.status(item["id"])):
            self.stop(item["id"], by_hand=False)

    def _on_close(self) -> None:
        """The session is closing: a capture still live is stopped so it is frozen and in the report."""
        for item_id in [k for k in self.windows if is_live(self.status(k))]:
            logger.info("ℹ️ capture on %s stopped: the session closed with it still open", item_id)
            self.stop(item_id, by_hand=False)

    def _on_messages(self, records: list[dict[str, Any]]) -> None:
        active = self.active_item()
        if active is None or self._push.is_scheduled() or self.live.loop is None:
            return
        cur = self.live.current()
        if not cur or cur["id"] != active:
            return
        self._push.push_soon(self.live.loop, self.live.push_state)

    # -------------------------------------------------------- durability

    def _dir(self) -> Optional[Path]:
        return self.live.folder / "live" if self.live.folder is not None else None

    def _load(self) -> None:
        if self.live.session_id == self._session:
            return
        self._session = self.live.session_id
        self.windows, self.hidden, self.places, self.reveals = {}, set(), {}, {}
        d = self._dir()
        if d is None or not (d / CAPTURES_FILE).is_file():
            return
        try:
            data = json.loads((d / CAPTURES_FILE).read_text(encoding="utf-8"))
            self.windows = {k: [list(w) for w in v] for k, v in (data.get("windows") or {}).items()}
            self.hidden = {int(x) for x in data.get("hidden") or []}
            self.places = {int(k): str(v) for k, v in (data.get("places") or {}).items()}
            self.reveals = {str(k): str(v) for k, v in (data.get("reveals") or {}).items() if v in VERDICTS}
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("⚠️ %s unreadable (%s) — captures start empty", CAPTURES_FILE, exc)

    def _forget(self) -> None:
        """After a reset: nothing captured, hidden or placed (the old run is set aside), and the
        rehearsal switch is back off — a "Start the session over" is a real run, not a rehearsal."""
        self._session = None
        self._load()
        self.count_own = False

    def _save(self) -> None:
        d = self._dir()
        if d is None:
            return
        try:
            atomic_write_text(d / CAPTURES_FILE, json.dumps({"windows": self.windows, "hidden": sorted(self.hidden),
                                                          "places": {str(k): v for k, v in self.places.items()},
                                                          "reveals": self.reveals}, indent=1))
        except OSError as exc:
            self.live.write_failed(CAPTURES_FILE, exc)
            return
        self.live.write_ok(CAPTURES_FILE)

    def frozen_path(self, item_id: str, ext: str) -> Optional[Path]:
        d = self._dir()
        return d / "captures" / f"{item_id}.{ext}" if d is not None else None

    def _freeze(self, item: dict[str, Any]) -> None:
        path = self.frozen_path(item["id"], "json")
        if path is None:
            return
        frozen = {
            "item": {**item, "options": self._options_of(item)}, "frozen_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "windows": self.windows.get(item["id"], []),
            "answers": frozen_answers(item, self.messages_for(item["id"], include_hidden=True), self.hidden, self.excluded()),
            "result": self.result(item), "names": self.live.names,
        }
        try:
            atomic_write_text(path, json.dumps(frozen, ensure_ascii=False, indent=1))
        except OSError as exc:
            self.live.write_failed(f"captures/{path.name}", exc)
            return
        self.live.write_ok(f"captures/{path.name}")
        self._render_png(item["id"])

    def _render_png(self, item_id: str) -> None:
        out = self.frozen_path(item_id, "png")
        if out is None or not self.freeze_url or self.live.session_id is None:
            return
        url = f"{self.freeze_url}/stage?freeze={item_id}&session={self.live.session_id}"
        try:
            proc = subprocess.Popen([sys.executable, "-m", "src.live.freeze", url, str(out)], cwd=PROJECT_ROOT,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                                    encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        except OSError as exc:
            logger.error("❌ capture PNG of %s not started: %s", item_id, exc)
            return

        def _relay() -> None:  # the helper logs to stderr only, so it never holds our log open
            relay(proc.stderr, logger)
            proc.wait()

        threading.Thread(target=_relay, name=f"freeze-{item_id}", daemon=True).start()

    def frozen(self, item_id: str) -> Optional[dict[str, Any]]:
        path = self.frozen_path(item_id, "json")
        if path is None or not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("⚠️ capture %s: frozen record unreadable (%s)", item_id, exc)
            return None


def select_messages(messages: list[dict[str, Any]], windows: list[list[Optional[int]]], *, hidden: set[int],
                    places: dict[int, str], count_own: bool = False, include_hidden: bool = False,
                    excluded: Optional[Excluded] = None,
                    slot: Optional[Callable[[dict[str, Any]], str]] = None) -> list[dict[str, Any]]:
    """The messages a capture counts: received inside one of its ``[start, stop)`` windows, not the
    facilitator's own (unless ``count_own``), only a phone's newest room answer (per ``slot``, when the
    activity type has one), not hidden and not
    from an excluded sender (unless ``include_hidden``, which a freeze uses to keep both for the
    report), with any place fixed by hand. Pure, so the offline replay (``src.activities.replay``)
    selects exactly as live did."""
    if not windows:
        return []
    inside = []
    for m in messages:
        if m.get("own") and not count_own:
            continue
        t = m["received_at"]
        if any(s is not None and t >= s and (e is None or t < e) for s, e in windows):
            inside.append(m)
    # One answer per phone and slot: a room answer replaces that phone's earlier ones (chat lines carry no player_id).
    keys = {m["id"]: (m["player_id"], slot(m) if slot else "") for m in inside if m.get("player_id")}
    latest = {key: mid for mid, key in keys.items()}
    out = []
    for m in inside:
        if m.get("player_id") and latest[keys[m["id"]]] != m["id"]:
            continue
        if include_hidden or (m["id"] not in hidden and not (excluded and m["sender"] in excluded)):
            out.append(dict(m, place_id=places[m["id"]]) if m["id"] in places else m)
    return out


def frozen_answers(item: dict[str, Any], messages: list[dict[str, Any]], hidden: set[int],
                   excluded: Optional[Excluded] = None) -> list[dict[str, Any]]:
    """A frozen record's answers: every selected message (hidden and excluded ones too, flagged) with its parsed value."""
    mod = parser(item.get("type") or "")
    opts = options_with_defaults(item.get("type") or "", item.get("options") or {})
    answers = []
    for m in messages:
        parsed = None
        left_out = bool(excluded) and m["sender"] in excluded and m["id"] not in hidden
        if mod is not None and m["id"] not in hidden and not left_out:
            try:
                parsed = mod.parse(m, opts)
            except Exception:  # noqa: BLE001 — a parser crash leaves this answer unparsed, not the freeze failed
                logger.exception("❌ capture %s: parse failed on message %s", item["id"], m["id"])
        answers.append({"id": m["id"], "sender": m["sender"], "text": m["text"], "time": m["time"],
                        "received_at": m["received_at"], "hidden": m["id"] in hidden, "parsed": parsed,
                        **({"excluded": True} if left_out else {})})
    return answers


def _name(arg: Optional[str]) -> str:
    if not arg or not arg.strip():
        raise LiveError(422, "bad_argument", "the sender's name is empty")
    return arg


def _int(arg: Optional[str]) -> int:
    try:
        return int(str(arg))
    except (TypeError, ValueError) as exc:
        raise LiveError(422, "bad_argument", "message id must be a number") from exc
