"""The live quiz: the game engine wired to the live hub, persisted to ``live/quiz.jsonl``.

Wired like ``CaptureService``: it hears items change, sessions go live and
resets, adds ``quiz`` to every ``/ws`` snapshot and registers its actions. It
also takes the hub's ``next`` while a question has phases left, and the
hub's ``next`` and ``prev`` while a podium has places to reveal or hide.

**Game scope.** A ``quiz_lobby`` item and the ``quiz`` items after it, in run
order, up to the next ``quiz_podium`` (or the next lobby), are one game. The
first time the stage reaches any item of that scope a game opens:
``<lobby id>-1``. Coming back to the lobby later resumes that same game —
nothing is ever discarded by moving around; ``new_game()`` (``quiz_new_game``
on the lobby) starts ``<lobby id>-2`` for a replay. A ``quiz`` item outside
any scope is shown as a plain item.

**Phases and ``next``.** Entering a question for the first time opens it
(``question``, deadline = now + its time limit). Then ``next`` (every control
surface's "next") steps ``question → reveal → leaderboard`` and only from
``leaderboard`` moves on to the next plan item — except the **last question
of a game that ends on a podium**: its reveal's ``next`` moves on at
once, so the stage goes straight to the podium (at step 0) and never shows
the final top 5 before the podium reveals them, as Kahoot does
(``state.quiz.podium_follows`` says the game ends on one; ``prev`` from the
podium's step 0 comes back to that reveal). An older ``quiz.jsonl`` that
shows that leaderboard replays as written. Time up (plus
``engine.GRACE_MS``) or ``quiz_lock`` reveals by themselves — and so does
every active player answering, about ``EARLY_CLOSE_MS`` after the last one
does, while the lobby's "end questions when everyone has answered" option is
on (default). All three share the one reveal path (``time_up``), so a
lock is a lock whatever brought it forward. On the
**podium** ``next`` reveals one place at a time — 3rd, 2nd, then 1st
(only the places that exist with fewer than three players) — and only once
1st shows moves on; ``prev`` hides the last place shown, and with none shown
goes to the previous item. The step (``podium_step`` in ``state.quiz``, with
``podium_places``) is a ``podium`` record, so a restart keeps it; entering
the podium from another phase of the game starts it at 0. On a lobby and
every other item ``next`` and ``prev`` behave exactly as before.
**Space** (the ``space`` action) on a question that is still open locks it
(the same as ``quiz_lock``); anywhere else Space is the capture or the timer
as before. Off the podium ``prev`` is never taken: it goes to the previous
item. Leaving a question while it is still open locks it (answers only count while the stage
shows the question); coming back shows its reveal or leaderboard again, never
a second chance to answer.

**Durability.** Every join, resume, kick, answer and phase change is one
record in ``live/quiz.jsonl`` (see ``engine.py``); phase changes also go to
``live/events.jsonl`` (``quiz_phase``) for the session timeline. When a
session goes live, the games are rebuilt by replaying ``quiz.jsonl`` — scores
are derived, never stored — and a question whose time ran out while the
server was down is revealed at once. A failed write keeps the record in
memory, shows ``write_error`` and is written with the next record.

**In-process API** for the player page and the chat fallback.
Every call must run on the live hub's event loop (an ``async``
route, or ``loop.call_soon_threadsafe``) — the engine takes no lock:

- ``join(nickname, game_id=None, key=None, *, source="phone") -> JoinResult``
  — ``joined`` with ``player_id`` + ``secret`` (keep both on the phone), or
  ``no_game`` / ``closed``. A retry with the same ``key`` returns the same
  player. The chat fallback joins its players with ``source="chat"``.
  Raises ``QuizError`` 422 ``bad_nickname`` for an empty nickname.
- ``resume(player_id, secret) -> JoinResult`` — ``resumed`` (same player,
  same score), ``unknown_player`` (also for a wrong secret) or ``kicked``.
- ``answer(player_id, secret, item_id, choice, elapsed_ms=None) ->
  AnswerResult`` — ``accepted`` (a retry of the same answer gets the same
  ack), ``duplicate``, ``too_late``, ``not_open``, ``unknown_player`` or
  ``kicked``. ``choice`` is 1–4; ``elapsed_ms`` is the time since the buttons
  rendered on that phone. Raises ``QuizError`` 422 ``bad_choice`` for a
  choice that is not one of the question's answers.
- ``answer_trusted(player_id, item_id, choice, elapsed_ms=None)`` — the
  same without the secret, for in-process callers that own the identity
  (the chat fallback). Never reachable from a public route.
- ``kick(player_id)``, ``lock()``, ``new_game()`` — the host's controls
  (also the actions ``quiz_kick/<id>``, ``quiz_lock``, ``quiz_new_game``).
- ``player_view(player_id, secret) -> Optional[dict]`` — what that phone
  shows; ``None`` for an unknown player or a wrong secret. On a question it
  carries ``question``, ``tiles`` (the answer numbers) and ``answers`` (their
  texts, in tile order) — all shown on the stage anyway; ``correct`` (the
  answer numbers) and ``answer.correct`` only once the question has closed.
  ``rank`` never arrives before the stage reveals that place: on the podium,
  and on the last question of a game that ends on one, a withheld rank is
  ``rank_pending: true`` instead. ``lang`` is the session's language (``en`` | ``es``): the phone says
  everything in it, as the stage does.
- ``language() -> str`` — the live session's language (``en`` with none
  live); the player page asks it before joining (``/play/api/ping``).
- ``join_pin(pin, nickname, key=None) -> JoinResult`` — join the session
  room (``src/room/``) with that PIN and the game on stage with that
  nickname: ``wrong_pin`` when the PIN is not the open room's, else
  ``join``'s own states. The player's id and secret are the room member's,
  so the same phone keeps one identity across every game of the run.
- ``change_listeners`` — callables run after every change to a game (every
  record: a join, an answer, a phase…) and when the live session changes, so
  a player socket can push.
- ``open_question()`` — the game, scope and question taking answers on
  stage now; the chat fallback (``chat.py``) reads it.

**Join PIN.** The PIN is the session room's (``src/room/service.py``, kept in
``live/room.jsonl``, so it survives a restart): every game of the run, a
replay included, is joined with it. ``pin`` records in an older ``quiz.jsonl``
are replayed but no longer join. ``state.quiz`` carries the PIN
with ``join_url`` (``quiz.public_url`` + ``/play?pin=…``, ``None`` while the
public URL is not configured), ``listener`` (the player listener is up) and
``reach`` (the last public-link check, ``reach.py``: ``state`` ok |
listener_down | tunnel_down | public_unreachable | not_configured | unknown, ``label``,
``detail``, ``checked_at``). The server sets ``public_url``, ``listener_up``
and ``reach``.

``state.quiz`` also carries ``accept_chat``: the lobby's "answers typed in
the chat count too" switch for this game (default on).

**Sounds chip.** ``state.quiz.sounds`` (present whenever a quiz item is
on stage, valid or not) is ``{have, total, missing, device, device_detail}`` —
how many of the four cue files (``src/quiz/cues.py``) are in ``audio/``, which
are missing (by short name: ``lobby``, ``countdown``, ``reveal``, ``podium``),
and the output-device state (``ok`` | ``none`` | ``unknown`` —
``MusicService.output_device``). Cached per plan revision (``sound_cues()``):
computed when the session goes live or the plan is saved, never per snapshot.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from src.activities.registry import options_with_defaults
from src.files.jsonl import JsonlAppender, read_jsonl
from src.live.actions import Action, register
from src.live.hub import LiveError, LiveHub, now_ms
from src.live.push_latch import PushLatch
from src.quiz.engine import (
    CLOSED,
    GRACE_MS,
    JOINED,
    NO_GAME,
    NOT_OPEN,
    PHONE,
    RESUMED,
    UNKNOWN_PLAYER,
    AnswerResult,
    Game,
    clean_name,
)
from src.quiz.model import QuizError, QuizQuestion, question_from_item
from src.room.model import JOINED as ROOM_JOINED
from src.room.service import RoomJoin, RoomService

logger = logging.getLogger(__name__)

QUIZ_FILE = "quiz.jsonl"
LOBBY, QUESTION, PODIUM = "quiz_lobby", "quiz", "quiz_podium"
QUIZ_TYPES = (LOBBY, QUESTION, PODIUM)
WRONG_PIN = "wrong_pin"  # join_pin: the PIN is not the open session room's
EARLY_CLOSE_MS = 1000  # grace after the last active player answers, before an early reveal


@dataclass
class Scope:
    """One game's items in the current run: its lobby, its questions in order, its podium."""

    lobby_id: str
    order: list[str] = field(default_factory=list)  # the valid questions' item ids
    questions: dict[str, QuizQuestion] = field(default_factory=dict)
    invalid: dict[str, str] = field(default_factory=dict)  # item id → why it cannot be played
    podium_id: Optional[str] = None

    @property
    def podium_follows(self) -> bool:
        """The game ends on a podium."""
        return self.podium_id is not None

    def goes_to_podium(self, item_id: str) -> bool:
        """``item_id`` is the last question of a game that ends on a podium: its reveal's Next
        goes straight to the podium, with no leaderboard to give the podium away."""
        return self.podium_follows and bool(self.order) and item_id == self.order[-1]


@dataclass
class JoinResult:
    state: str
    game_id: Optional[str] = None
    player_id: Optional[str] = None
    secret: Optional[str] = None
    name: Optional[str] = None

    def as_dict(self) -> dict[str, Any]:
        return {"state": self.state, "game_id": self.game_id, "player_id": self.player_id,
                "secret": self.secret, "name": self.name}


def scopes_of(items: list[dict[str, Any]]) -> dict[str, Scope]:
    """Item id → its game's scope, for every lobby, question and podium of the run ``items``.

    The one reading of the plan's game scopes: the live service and the
    session results (``results.py``) both call it.
    """
    out: dict[str, Scope] = {}
    scope: Optional[Scope] = None
    for it in items:
        if it.get("hidden"):  # a hidden item can be jumped to, but it is not part of a game
            continue
        kind = it.get("type") if it.get("kind") == "activity" else None
        if kind == LOBBY:
            scope = Scope(it["id"])
            out[it["id"]] = scope
        elif kind == QUESTION and scope is not None:
            try:
                q = question_from_item({**it, "options": options_with_defaults(QUESTION, it.get("options") or {})})
            except QuizError as exc:
                logger.warning("⚠️ quiz: %s — it is shown but cannot be played", exc)
                scope.invalid[it["id"]] = str(exc)
            else:
                scope.order.append(it["id"])
                scope.questions[it["id"]] = q
            out[it["id"]] = scope
        elif kind == PODIUM and scope is not None:
            scope.podium_id = it["id"]
            out[it["id"]] = scope
            scope = None
    return out


def replay(records: list[dict[str, Any]]) -> dict[str, Game]:
    """Every game of ``quiz.jsonl``'s ``records``, rebuilt through ``Game.apply`` in the order they opened.

    The one replay: the live service after a restart and the session results
    both call it, so neither can score a game differently.
    """
    games: dict[str, Game] = {}
    for rec in records:
        gid = rec.get("game")
        if rec.get("op") == "game" and gid:
            if gid in games:
                continue  # written twice after a failed write: the game is already open
            games[gid] = Game(gid, str(rec.get("lobby_id")), int(rec.get("run") or 1))
        elif gid in games:
            try:
                games[gid].apply(rec)
            except (KeyError, TypeError, ValueError) as exc:
                logger.warning("⚠️ quiz: a damaged %s record skipped (%s)", QUIZ_FILE, exc)
    return games


class QuizService:
    def __init__(self, live: LiveHub, clock: Callable[[], int] = now_ms, room: Optional[RoomService] = None) -> None:
        self.live, self.clock = live, clock
        self.room = room if room is not None else RoomService(live, clock)
        self.room.id_taken = lambda pid: self._game_of(pid) is not None  # the chat players' ids
        self.games: dict[str, Game] = {}
        self.latest: dict[str, str] = {}  # lobby id → its newest game id
        self.change_listeners: list[Callable[[], None]] = []
        self.public_url: Callable[[], str] = lambda: ""  # quiz.public_url (set by the server)
        self.listener_up: Callable[[], bool] = lambda: False  # the player listener serves (set by the server)
        self.reach: Callable[[], Optional[dict[str, Any]]] = lambda: None  # the public link check (``reach.py``)
        # The output-device check (``MusicService.output_device``, set by the server).
        self.output_device: Callable[[], tuple[str, str]] = lambda: ("unknown", "Not checked")
        self._session: Optional[str] = None
        self._scopes: tuple[Any, dict[str, Scope]] = (None, {})
        self._sounds: tuple[Any, dict[str, Any]] = (None, {})  # the Sounds chip, cached per plan revision
        self._log = JsonlAppender(QUIZ_FILE, live.write_failed, live.write_ok)
        self._reveal: Optional[Any] = None  # the pending reveal handle of the open question (time-up or early close)
        self._reveal_at: Optional[int] = None  # when that handle is due to fire (clock ms)
        self._push = PushLatch()
        live.extra_state.append(self.state_fields)
        live.item_listeners.append(self._on_item)
        live.session_listeners.append(self._on_session)
        live.reset_listeners.append(self._forget)
        live.next_handlers.append(self._on_next)
        live.prev_handlers.append(self._on_prev)
        live.space_handlers.append(self._on_space)
        register(Action("quiz_lock", "Quiz: lock answers", lambda h, a: self.lock()))
        register(Action("quiz_kick", "Quiz: remove a player", lambda h, a: self.kick(str(a)), arg="id", stream_deck=False))
        register(Action("quiz_new_game", "Quiz: play again (a new game)", lambda h, a: self.new_game(), stream_deck=False))

    # ------------------------------------------------------------- scopes

    def scopes(self) -> dict[str, Scope]:
        """Item id → its game's scope, for every lobby, question and podium in a game (per plan revision)."""
        key = (self.live.session_id, self.live.plan_rev)
        if self._scopes[0] != key:
            self._scopes = (key, scopes_of(self.live.items))
        return self._scopes[1]

    def sound_cues(self) -> dict[str, Any]:
        """The Sounds chip: the quiz cue files in ``audio/`` plus the output device.

        Cached per plan revision — computed when the session goes live or the
        plan is saved (``plan_rev`` bumps then), never on every snapshot."""
        key = (self.live.session_id, self.live.plan_rev)
        if self._sounds[0] != key:
            from src.quiz.cues import cue_inventory

            device, detail = self.output_device()
            self._sounds = (key, {**cue_inventory(self.live.folder), "device": device, "device_detail": detail})
        return self._sounds[1]

    def _current(self) -> tuple[Optional[dict[str, Any]], Optional[Scope], Optional[Game]]:
        """The item on stage, its game's scope and that game (each ``None`` when there is none)."""
        self._load()
        cur = self.live.current()
        scope = self.scopes().get(cur["id"]) if cur else None
        game = self.games.get(self.latest.get(scope.lobby_id, "")) if scope else None
        return cur, scope, game

    # ------------------------------------------------------------ queries

    def state_fields(self) -> dict[str, Any]:
        cur, scope, game = self._current()
        if cur is None or scope is None:
            return {"quiz": None}
        if cur["id"] in scope.invalid:
            return {"quiz": {"game_id": game.game_id if game else None, "phase": None, "item_id": cur["id"],
                             "error": scope.invalid[cur["id"]], "sounds": self.sound_cues()}}
        if game is None:
            return {"quiz": None}
        pin = self.room.pin()
        return {"quiz": {**game.snapshot(scope.order, scope.questions), "pin": pin, "join_url": self.join_url(pin),
                         "podium_follows": scope.podium_follows,
                         "listener": self.listener_up(), "accept_chat": self.accepts_chat(scope),
                         "reach": self.reach(), "sounds": self.sound_cues()}}

    def accepts_chat(self, scope: Scope) -> bool:
        """The lobby's "answers typed in the chat count too" switch (default on)."""
        lobby = self.live.item_by_id(scope.lobby_id) or {}
        return bool(options_with_defaults(LOBBY, lobby.get("options") or {}).get("accept_chat", True))

    def closes_early(self, scope: Scope) -> bool:
        """The lobby's "end questions when everyone has answered" switch (default on)."""
        lobby = self.live.item_by_id(scope.lobby_id) or {}
        return bool(options_with_defaults(LOBBY, lobby.get("options") or {}).get("close_when_all_answered", True))

    def open_question(self) -> Optional[tuple[Game, Scope, QuizQuestion]]:
        """The question on stage while it takes answers (its ``question`` phase, still open), else ``None``."""
        cur, scope, game = self._current()
        if cur is None or scope is None or game is None or cur["id"] not in scope.questions:
            return None
        run = game.runs.get(cur["id"])
        if game.phase != "question" or game.item_id != cur["id"] or run is None or not run.open:
            return None
        return game, scope, scope.questions[cur["id"]]

    def podium_on_stage(self) -> Optional[Game]:
        """The game whose podium is on stage now (``None`` anywhere else)."""
        cur, scope, game = self._current()
        if cur is None or scope is None or game is None or cur["id"] != scope.podium_id:
            return None
        return game if (game.phase, game.item_id) == ("podium", cur["id"]) else None

    def game_on_stage(self) -> Optional[Game]:
        """The game of the quiz item on stage (``None`` off a quiz)."""
        return self._current()[2]

    def join_url(self, pin: str) -> Optional[str]:
        """``quiz.public_url`` + ``/play?pin=…``; ``None`` while the public URL is not configured."""
        base = (self.public_url() or "").strip().rstrip("/")
        return f"{base}/play?pin={pin}" if base and pin else None

    def pin_matches(self, pin: Any) -> bool:
        """The PIN typed is the open session room's, which joins every game of the run."""
        return self.room.pin_matches(pin)

    def player_view(self, player_id: str, secret: str) -> Optional[dict[str, Any]]:
        """What one phone shows now; ``None`` for an unknown player or a wrong secret."""
        game = self._game_of(player_id)
        if game is None or game.check_player(player_id, secret) == UNKNOWN_PLAYER:
            return None
        scope = next((s for s in self.scopes().values() if s.lobby_id == game.lobby_id), None)
        view = game.player_view(player_id, scope.order if scope else [], scope.questions if scope else {},
                                podium_follows=bool(scope and scope.podium_follows))
        return {**view, "lang": self.language()}

    def language(self) -> str:
        """The live session's language, which the stage and the phones speak (``en`` with none live)."""
        return str(self.live.run.get("language") or "en")

    def _game_of(self, player_id: str) -> Optional[Game]:
        """The game this player is in: the one on stage, else the newest (a room member can be in several)."""
        self._load()
        on_stage = self._current()[2]
        if on_stage is not None and player_id in on_stage.players:
            return on_stage
        return next((g for g in reversed(self.games.values()) if player_id in g.players), None)

    # ---------------------------------------------------------- players

    def join(self, nickname: Any, game_id: Optional[str] = None, key: Optional[str] = None, *,
             source: str = PHONE, member: Optional[RoomJoin] = None) -> JoinResult:
        """A new player in the game on stage (see the module docstring). ``source`` is ``phone``
        (the player page) or ``chat`` (the Zoom-chat fallback) — the results' leaderboard shows it.
        ``member`` is the room member joining (``join_pin``): the player takes its id and secret."""
        _, scope, game = self._current()
        if game is None or scope is None or (game_id and game_id != game.game_id):
            return JoinResult(NO_GAME, game_id)
        known = game.players.get(str(member.player_id)) if member is not None else game.by_key(key)
        if known is not None and not known.kicked:
            return JoinResult(JOINED, game.game_id, known.id, known.secret, known.name)
        if game.phase == "podium":
            return JoinResult(CLOSED, game.game_id)
        name = game.unique_name(nickname)
        if member is not None and known is None:
            player_id, secret = str(member.player_id), str(member.secret)
        else:  # a chat player, or a member the host removed from this game: a fresh player
            player_id, secret = self._new_player_id(), secrets.token_urlsafe(16)
        self._record(game, {"op": "join", "player_id": player_id, "name": name, "secret": secret, "key": key,
                            "source": source})
        # security-exempt: the player's public id and the player count, not the join secret
        logger.info("ℹ️ quiz %s: %s joined (%d players)", game.game_id, player_id, len(game.active()))
        self._changed(soon=True)
        return JoinResult(JOINED, game.game_id, player_id, secret, name)

    def join_pin(self, pin: Any, nickname: Any, key: Optional[str] = None) -> JoinResult:
        """Join the room with that PIN, then the game on stage (see the module docstring)."""
        if not self.room.pin_matches(pin):
            return JoinResult(WRONG_PIN)
        game = self.game_on_stage()
        if game is None:
            return JoinResult(NO_GAME)
        clean_name(nickname)  # the quiz needs a nickname: refused before the room gains a member
        member = self.room.join(nickname, key)
        if member.state != ROOM_JOINED:
            return JoinResult(WRONG_PIN)
        return self.join(nickname, game.game_id, key, member=member)

    def resume(self, player_id: str, secret: str) -> JoinResult:
        """The same player again (a reopened tab, a locked phone, a network switch)."""
        game = self._game_of(player_id)
        if game is None:
            return JoinResult(UNKNOWN_PLAYER)
        refused = game.check_player(player_id, secret)
        if refused:
            return JoinResult(refused, game.game_id, player_id)
        if self.room.member(player_id) is not None:
            self.room.resume(player_id, secret)
        self._record(game, {"op": "resume", "player_id": player_id})
        p = game.players[player_id]
        return JoinResult(RESUMED, game.game_id, p.id, p.secret, p.name)

    def kick(self, player_id: str) -> None:
        game = self._game_of(player_id)
        if game is None or game.players[player_id].kicked:
            raise QuizError(404, "unknown_player", f"No player {player_id!r} in a quiz")
        self._record(game, {"op": "kick", "player_id": player_id})
        logger.info("ℹ️ quiz %s: %s removed by the host", game.game_id, player_id)
        if game.item_id:  # removing the last hold-out can leave everyone else answered
            self._maybe_close_early(game, game.item_id)
        self._changed()

    def _new_player_id(self) -> str:
        while True:
            pid = "p" + secrets.token_hex(4)
            if self._game_of(pid) is None and self.room.member(pid) is None:
                return pid

    # ---------------------------------------------------------- answers

    def answer(self, player_id: str, secret: str, item_id: str, choice: Any,
               elapsed_ms: Optional[int] = None) -> AnswerResult:
        """A phone's answer (see the module docstring for the result states)."""
        return self._answer(player_id, secret, item_id, choice, elapsed_ms, trusted=False)

    def answer_trusted(self, player_id: str, item_id: str, choice: Any,
                       elapsed_ms: Optional[int] = None) -> AnswerResult:
        """An answer from an in-process caller that owns the identity (the chat fallback): no secret."""
        return self._answer(player_id, None, item_id, choice, elapsed_ms, trusted=True)

    def _answer(self, player_id: str, secret: Optional[str], item_id: str, choice: Any,
                elapsed_ms: Optional[int], *, trusted: bool) -> AnswerResult:
        game = self._game_of(player_id)
        if game is None:
            return AnswerResult(UNKNOWN_PLAYER, item_id)
        scope = self.scopes().get(item_id)
        question = scope.questions.get(item_id) if scope is not None and scope.lobby_id == game.lobby_id else None
        if question is None:
            refused = game.check_player(player_id, secret, trusted=trusted)
            return AnswerResult(refused or NOT_OPEN, item_id)
        result, rec = game.decide_answer(player_id, secret, item_id, choice, question, self.clock(), elapsed_ms,
                                         trusted=trusted)
        if rec is not None:
            self._record(game, rec)
            self._maybe_close_early(game, item_id)
            self._changed(soon=True)
        return result

    # ------------------------------------------------------------ phases

    def lock(self) -> None:
        """Lock the answers of the question on stage: its reveal."""
        cur, scope, game = self._current()
        run = game.runs.get(cur["id"]) if game and cur else None
        if run is None or not run.open or game.item_id != cur["id"]:
            raise LiveError(409, "no_open_question", "There is no open quiz question on stage")
        self._phase(game, "reveal", cur["id"])
        self._changed()

    def new_game(self) -> None:
        """Play the quiz on stage again: a new game (``<lobby>-<run + 1>``) with no players yet."""
        cur, scope, game = self._current()
        if cur is None or scope is None or cur["id"] != scope.lobby_id:
            raise LiveError(409, "not_a_lobby", "A new game starts from the quiz lobby")
        self._phase(self._open_game(scope.lobby_id, (game.run if game else 0) + 1), "lobby", scope.lobby_id)
        self._changed()

    def _on_next(self) -> bool:
        """The hub's ``next``: on a question with phases left, or a podium with places to reveal,
        step it and take the ``next``."""
        podium = self.podium_on_stage()
        if podium is not None:
            return self._podium_step(podium, +1)
        cur, scope, game = self._current()
        if cur is None or scope is None or game is None or cur["id"] not in scope.questions or game.item_id != cur["id"]:
            return False
        if game.phase == "question":
            self._phase(game, "reveal", cur["id"])
        elif game.phase == "reveal" and not scope.goes_to_podium(cur["id"]):
            self._phase(game, "leaderboard", cur["id"])
        else:
            return False  # leaderboard, or the last reveal before a podium: on to the next item
        self._changed()
        return True

    def _on_prev(self) -> bool:
        """The hub's ``prev``: on a podium with a place shown, hide it and take the ``prev``."""
        podium = self.podium_on_stage()
        return podium is not None and self._podium_step(podium, -1)

    def _podium_step(self, game: Game, delta: int) -> bool:
        """Show one podium place more (``+1``) or fewer (``-1``); ``False`` when there is none to step."""
        step = game.podium_shown() + delta
        if not 0 <= step <= game.podium_places():
            return False
        self._record(game, {"op": "podium", "item_id": game.item_id, "step": step})
        logger.info("ℹ️ quiz %s: podium shows %d of %d places", game.game_id, step, game.podium_places())
        self._changed()
        return True

    def _on_space(self) -> bool:
        """The hub's Space: on a question that is still open, lock it and take the key."""
        if self.open_question() is None:
            return False
        self.lock()
        return True

    def _on_item(self, prev: Optional[dict[str, Any]], cur: dict[str, Any]) -> None:
        self._load()
        if prev is not None and prev["id"] != cur["id"]:
            scope = self.scopes().get(prev["id"])
            game = self.games.get(self.latest.get(scope.lobby_id, "")) if scope else None
            run = game.runs.get(prev["id"]) if game else None
            if game is not None and run is not None and run.open:
                logger.info("ℹ️ quiz %s: %s left while open — its answers are locked", game.game_id, prev["id"])
                self._record(game, {"op": "lock", "item_id": prev["id"]})
        self._enter(cur)

    def _enter(self, cur: Optional[dict[str, Any]]) -> None:
        """Bring the game in line with the item on stage (a move, or a session going live)."""
        self._cancel_reveal()
        scope = self.scopes().get(cur["id"]) if cur else None
        if cur is None or scope is None or cur["id"] in scope.invalid:
            return
        game = self.games.get(self.latest.get(scope.lobby_id, "")) or self._open_game(scope.lobby_id, 1)
        if cur["id"] == scope.lobby_id:
            self._phase(game, "lobby", cur["id"])
        elif cur["id"] == scope.podium_id:
            self._phase(game, "podium", cur["id"])
        else:
            run = game.runs.get(cur["id"])
            if run is None:
                deadline = self.clock() + scope.questions[cur["id"]].time_limit * 1000
                self._phase(game, "question", cur["id"], deadline_ms=deadline)
            elif run.open and self.clock() > run.deadline_ms + GRACE_MS:
                self._phase(game, "reveal", cur["id"])  # time ran out while the server was down
            else:
                self._phase(game, "question" if run.open else ("reveal" if run.shown == "question" else run.shown),
                            cur["id"])
        run = game.runs.get(cur["id"])
        if run is not None and run.open and game.item_id == cur["id"]:
            self._schedule_reveal(game, cur["id"], run.deadline_ms)

    def _phase(self, game: Game, phase: str, item_id: str, **extra: Any) -> None:
        if (game.phase, game.item_id) == (phase, item_id):
            return  # already there (a session going live again)
        self._record(game, {"op": "phase", "phase": phase, "item_id": item_id, **extra})
        self.live.event("quiz_phase", game=game.game_id, phase=phase, item_id=item_id)
        logger.info("ℹ️ quiz %s: %s on %s", game.game_id, phase, item_id)
        if phase != "question":
            self._cancel_reveal()

    def _open_game(self, lobby_id: str, run: int) -> Game:
        game_id = f"{lobby_id}-{run}"
        game = Game(game_id, lobby_id, run)
        self.games[game_id] = game
        self.latest[lobby_id] = game_id
        self._record(game, {"op": "game", "lobby_id": lobby_id, "run": run})
        self.live.event("quiz_game", game=game_id, lobby_id=lobby_id)
        logger.info("✅ quiz: game %s open", game_id)
        return game

    # ------------------------------------------------------------- time up

    def _schedule_reveal(self, game: Game, item_id: str, deadline_ms: int) -> None:
        self._set_reveal(game, item_id, deadline_ms + GRACE_MS)

    def _maybe_close_early(self, game: Game, item_id: str) -> None:
        """Once every active player has answered ``item_id`` and the lobby's "end questions when
        everyone has answered" option is on (default), reveal it ``EARLY_CLOSE_MS`` from now —
        reusing the same reveal path as time-up and ``quiz_lock``. Never brings the reveal
        *later* than whatever is already scheduled (the deadline, or an earlier early close)."""
        if self.live.loop is None or game.item_id != item_id:
            return
        run = game.runs.get(item_id)
        if run is None or not run.open:
            return
        scope = self.scopes().get(item_id)
        if scope is None or not self.closes_early(scope) or not game.all_answered(item_id):
            return
        fire_at = self.clock() + EARLY_CLOSE_MS
        if self._reveal_at is not None and self._reveal_at <= fire_at:
            return  # already due at least this soon
        self._set_reveal(game, item_id, fire_at)

    def _set_reveal(self, game: Game, item_id: str, fire_at: int) -> None:
        self._cancel_reveal()
        if self.live.loop is None:
            return
        self._reveal_at = fire_at
        delay = max(0.0, (fire_at - self.clock()) / 1000)
        self._reveal = self.live.loop.call_later(delay, self.time_up, game.game_id, item_id)

    def _cancel_reveal(self) -> None:
        if self._reveal is not None:
            self._reveal.cancel()
            self._reveal = None
        self._reveal_at = None

    def time_up(self, game_id: str, item_id: str) -> None:
        """The scheduled reveal is due: the question's time (plus the grace) ran out, or every
        active player answered early and the reveal was brought forward. Reveal it if it is
        still open on stage."""
        self._reveal, self._reveal_at = None, None
        game = self.games.get(game_id)
        run = game.runs.get(item_id) if game else None
        if game is None or run is None or not run.open or game.item_id != item_id:
            return
        if self.clock() < run.deadline_ms:
            logger.info("ℹ️ quiz %s: %s closed early — every player answered", game_id, item_id)
        else:
            logger.info("ℹ️ quiz %s: time up on %s", game_id, item_id)
        self._phase(game, "reveal", item_id)
        self._changed()

    # ------------------------------------------------------------- hooks

    def _on_session(self, sid: Optional[str]) -> None:
        self._load()
        if sid is not None:
            self._enter(self.live.current())
        else:
            self._cancel_reveal()
        self._notify()

    def _forget(self) -> None:
        """After a reset: no games (the old run, ``quiz.jsonl`` included, is set aside)."""
        self._cancel_reveal()
        self._session = None
        self._load()
        self._notify()

    def _notify(self) -> None:
        """Run the change listeners (the player sockets); one failing never stops the game."""
        for fn in self.change_listeners:
            try:
                fn()
            except Exception:  # noqa: BLE001 — a listener's bug must not break a join or an answer
                logger.exception("❌ quiz: a change listener failed")

    def _changed(self, *, soon: bool = False) -> None:
        """Tell the views: at once (a phase), or coalesced within ``PUSH_EVERY_S`` (a burst of joins or answers)."""
        if not soon or self.live.loop is None:
            self.live.push_state()
            return
        self._push.push_soon(self.live.loop, self.live.push_state)

    # -------------------------------------------------------- durability

    def _path(self) -> Optional[Path]:
        return self.live.folder / "live" / QUIZ_FILE if self.live.folder is not None else None

    def _load(self) -> None:
        """Rebuild every game of the live session by replaying ``quiz.jsonl`` (once per session)."""
        if self.live.session_id == self._session:
            return
        self._session = self.live.session_id
        self.games, self.latest = {}, {}
        self._log.forget()
        path = self._path()
        if path is None:
            return
        records = read_jsonl(path)
        self.games = replay(records)
        self.latest = {g.lobby_id: gid for gid, g in self.games.items()}
        if records:
            logger.info("✅ quiz: %d records replayed — %d game(s) rebuilt", len(records), len(self.games))

    def _record(self, game: Game, rec: dict[str, Any]) -> None:
        """Apply one record to its game and append it to ``quiz.jsonl`` (kept in memory if the write fails)."""
        rec = {"game": game.game_id, "at": self.clock(), **rec}
        game.apply(rec)
        self._notify()
        path = self._path()
        if path is not None:
            self._log.append(path, [rec])
