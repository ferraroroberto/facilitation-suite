"""Spotify through the official Web API, playing on the Spotify desktop app of this PC — never a web player.

Setup is one login (Settings → Music → Connect Spotify, or
``scripts/spotify_login.py``; PKCE — no client secret):
``.env`` then holds ``SPOTIFY_CLIENT_ID`` and ``SPOTIFY_REFRESH_TOKEN``
(never the repo, never ``config.json``). A refresh token Spotify rotates is
written back to ``.env``. Controlling playback needs a **Premium** account and
the desktop app open on this PC. The backend targets the ``Computer`` device
named like this PC (``SPOTIFY_DEVICE_NAME`` in ``.env`` overrides the name),
else any other desktop-app computer (the active one first), and starts
playback there by its device id. A web player ("Web Player (…)") is never a
target, whatever Spotify says about it: Spotify keeps listing a closed
tab, and reports it active, for a while, and every tab has the same name, so
the API cannot tell a ghost from the tab you are looking at.

A command Spotify accepts is not proof of sound. After every play or resume the
backend reads ``GET /me/player`` until it shows the chosen device playing with
its progress moving (``CONFIRM_S`` at most); only then is the music reported
playing — otherwise ``not_playing`` says so. A carry-on after a restart, and a
plain resume after a pause, continue in place only when the account still
has the session's music loaded; anything else loaded gets the session's music
started over it, never a bare resume that would carry on with the other music or
that Spotify would refuse ("Restriction violated").

Fades step the volume (``PUT /me/player/volume``) every ``STEP_S`` — at most
two requests a second, far under Spotify's rolling rate limit; a 429 says so
instead of retrying. Spotify has no "stop": a stop fades out, pauses, and puts
the app's volume back where it was before the music started.

Every failure is one of distinct, visible states (``status()`` and the error
the presenter shows): ``not_configured`` (no client id / refresh token, or a
wrong client id), ``token_expired`` (the refresh token was revoked or
expired — log in again), ``no_device`` (the desktop app is not open on this
PC), ``not_playing`` (Spotify accepted a play but the app is not playing it),
``restricted`` (Spotify refused the command: "Restriction violated"),
``not_premium``, ``ok`` — and ``unknown`` when it could not be
established (Spotify unreachable, rate-limited, a 5xx), never folded into ok.

A link is shown by its real name (playlist, album and artist, track) fetched once the
account is connected and kept in a machine-local cache file; until then, or when Spotify
will not say (a private playlist), by its kind and the first 6 characters of its id.

The cached status, "configured" answer and access token each remember the
``.env`` generation they were computed from (``src.configuration.env_file.generation``): a
save (a new login, a rotated token) makes them stale at once, even when a
check that started before the save finishes after it.
"""

from __future__ import annotations

import json
import logging
import queue
import re
import socket
import threading
import time
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

from src.configuration.env_file import generation as env_generation
from src.configuration.env_file import get_value, set_value
from src.files.write_target import outside_code
from src.music.backend import EventSink, MusicError, Track
from src.safe_outbound import OutboundRefused, fetch

logger = logging.getLogger(__name__)

API = "https://api.spotify.com/v1"
TOKEN_URL = "https://accounts.spotify.com/api/token"
CLIENT_ID_KEY = "SPOTIFY_CLIENT_ID"
REFRESH_KEY = "SPOTIFY_REFRESH_TOKEN"
DEVICE_KEY = "SPOTIFY_DEVICE_NAME"
# user-read-private: GET /me returns the account type (``product``) only with it
SCOPES = "user-read-playback-state user-modify-playback-state user-read-private"
STEP_S = 0.5  # one volume request per half second while fading
SKIP_DIP_S = 0.5  # next/previous: the volume dips out before the skip …
SKIP_RISE_S = 1.0  # … and comes back after it
TIMEOUT_S = 5.0
STATUS_TTL_S = 30.0  # the readiness check reuses a recent answer
CONFIGURED_TTL_S = 10.0
NAME_RETRY_S = 300.0  # a link Spotify would not name (private playlist, offline) is asked again after this
CONFIRM_S = 5.0  # a play or resume must show on GET /me/player within this …
CONFIRM_STEP_S = 0.5  # … read every half second

OK, NOT_CONFIGURED, TOKEN_EXPIRED, NO_DEVICE, NOT_PLAYING, RESTRICTED, NOT_PREMIUM, UNKNOWN = (
    "ok", "not_configured", "token_expired", "no_device", "not_playing", "restricted", "not_premium", "unknown")
MESSAGES = {
    NOT_CONFIGURED: "Spotify is not set up — put SPOTIFY_CLIENT_ID in .env, then Settings → Music → Connect Spotify",
    TOKEN_EXPIRED: "The Spotify login expired or was revoked — Settings → Music → Reconnect Spotify",
    NO_DEVICE: "The Spotify desktop app is not open on this PC — open it (same account) and try again",
    RESTRICTED: "Spotify refused the command (Restriction violated) — press Play again, or check the Spotify app on this PC",
    NOT_PREMIUM: "Spotify Premium is needed to control playback from the app",
}

WEB_PLAYER = re.compile(r"^web player\b", re.IGNORECASE)  # how Spotify names every open.spotify.com tab: "Web Player (Chrome)"

# (method, url, headers, body) → (status, headers, body); raises OSError when unreachable.
Http = Callable[[str, str, dict[str, str], Optional[bytes]], tuple[int, dict[str, str], bytes]]


class SpotifyError(Exception):
    def __init__(self, state: str, detail: str = "") -> None:
        super().__init__(detail or MESSAGES.get(state, state))
        self.state = state
        self.detail = str(self)


def urllib_http(method: str, url: str, headers: dict[str, str], body: Optional[bytes]) -> tuple[int, dict[str, str], bytes]:
    try:
        resp = fetch(url, method=method, headers=headers, body=body, timeout=TIMEOUT_S)
    except OutboundRefused as exc:  # the `Http` contract reports "unreachable" as an OSError
        raise OSError(str(exc)) from exc
    return resp.status, resp.headers, resp.body


# ------------------------------------------------------------------ links

_LINK = re.compile(r"^https?://open\.spotify\.com/(?:intl-[A-Za-z-]+/)?(playlist|album|artist|track|show|episode)/([A-Za-z0-9]+)")
_URI = re.compile(r"^spotify:(playlist|album|artist|track|show|episode):([A-Za-z0-9]+)$")


def normalize(ref: str) -> str:
    """A ``spotify:<kind>:<id>`` URI from a URI or an ``open.spotify.com`` link."""
    ref = (ref or "").strip()
    m = _URI.match(ref) or _LINK.match(ref)
    if not m:
        raise MusicError(422, "bad_spotify_link", "Not a Spotify playlist, album, artist or track link")
    return f"spotify:{m.group(1)}:{m.group(2)}"


def is_link(ref: str) -> bool:
    return bool(_URI.match((ref or "").strip()) or _LINK.match((ref or "").strip()))


def label(uri: str) -> str:
    _, kind, ident = uri.split(":", 2)
    return f"Spotify {kind} {ident[:6]}"


def play_body(uri: str) -> dict[str, Any]:
    kind = uri.split(":")[1]
    return {"uris": [uri]} if kind in ("track", "episode") else {"context_uri": uri}


# ------------------------------------------------------------------ client


def parse_json(raw: bytes) -> dict[str, Any]:
    try:
        data = json.loads(raw.decode("utf-8")) if raw else {}
    except (ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


class SpotifyClient:
    """The access token (refreshed from ``.env``) and the Web API calls. Thread-safe."""

    def __init__(self, http: Http = urllib_http, env: Callable[[str], str] = get_value,
                 save: Callable[[str, str], Any] = set_value,
                 generation: Callable[[], int] = env_generation) -> None:
        self.http, self.env, self.save, self.generation = http, env, save, generation
        self._lock = threading.Lock()
        self._token = ""
        self._expires = 0.0
        self._token_gen = -1  # the .env generation the access token was refreshed from

    def configured(self) -> bool:
        return bool(self.env(CLIENT_ID_KEY) and self.env(REFRESH_KEY))

    def forget(self) -> None:
        """Drop the access token: the next call refreshes from ``.env`` (a new login)."""
        with self._lock:
            self._token, self._expires = "", 0.0

    def _send(self, method: str, url: str, headers: dict[str, str], body: Optional[bytes]) -> tuple[int, dict[str, str], dict[str, Any]]:
        try:
            status, hdrs, raw = self.http(method, url, headers, body)
            hdrs = {k.lower(): v for k, v in hdrs.items()}  # header names are case-insensitive
        except OSError as exc:
            raise SpotifyError(UNKNOWN, f"Spotify is not reachable ({type(exc).__name__})") from exc
        return status, hdrs, parse_json(raw)

    def _refresh(self) -> None:
        gen = self.generation()  # before reading .env: a save from here on makes this token stale
        cid, refresh = self.env(CLIENT_ID_KEY), self.env(REFRESH_KEY)
        if not cid or not refresh:
            raise SpotifyError(NOT_CONFIGURED)
        body = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": refresh, "client_id": cid}).encode()
        status, _, data = self._send("POST", TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded"}, body)
        if status == 200 and data.get("access_token"):
            self._token = str(data["access_token"])
            self._expires = time.monotonic() + float(data.get("expires_in") or 3600)
            self._token_gen = gen
            new = str(data.get("refresh_token") or "")
            if new and new != refresh:
                self.save(REFRESH_KEY, new)  # PKCE refresh tokens rotate: keep the new one
                self._token_gen = self.generation()  # our own save: the token we hold stays good
                logger.info("ℹ️ spotify: refresh token rotated and saved to .env")
            return
        error = str(data.get("error") or "")
        if error == "invalid_grant":
            raise SpotifyError(TOKEN_EXPIRED)
        if error == "invalid_client":
            raise SpotifyError(NOT_CONFIGURED, "SPOTIFY_CLIENT_ID in .env is not a valid Spotify app — check it, then Settings → Music → Connect Spotify")
        raise SpotifyError(UNKNOWN, f"Spotify's login service answered {status} {error}".strip())

    def token(self) -> str:
        with self._lock:
            if not self._token or time.monotonic() > self._expires - 60 or self._token_gen != self.generation():
                self._refresh()
            return self._token

    def call(self, method: str, path: str, body: Optional[dict[str, Any]] = None,
             query: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        url = API + path + (f"?{urllib.parse.urlencode(query)}" if query else "")
        payload = json.dumps(body).encode() if body is not None else None
        for attempt in (0, 1):
            headers = {"Authorization": f"Bearer {self.token()}", "Content-Type": "application/json"}
            status, hdrs, data = self._send(method, url, headers, payload)
            if status == 401 and attempt == 0:
                with self._lock:
                    self._token = ""  # expired early: one fresh token, one retry
                continue
            break
        if status < 300:
            return data
        err = data.get("error") if isinstance(data.get("error"), dict) else {}
        reason, message = str(err.get("reason") or ""), str(err.get("message") or "")
        if status == 403 and (reason == "PREMIUM_REQUIRED" or "premium" in message.lower()):
            raise SpotifyError(NOT_PREMIUM)
        if status == 403 and "restriction" in message.lower():
            raise SpotifyError(RESTRICTED)
        if status == 404 and (reason == "NO_ACTIVE_DEVICE" or "device" in message.lower()):
            raise SpotifyError(NO_DEVICE)
        if status == 401:
            raise SpotifyError(TOKEN_EXPIRED)
        if status == 429:
            raise SpotifyError(UNKNOWN, f"Spotify is rate-limiting the app — try again in {hdrs.get('retry-after', 'a few')} s")
        raise SpotifyError(UNKNOWN, f"Spotify answered {status}{': ' + message if message else ''}")

    def link_name(self, uri: str) -> str:
        """The real name of a ``spotify:<kind>:<id>`` link: a playlist's or artist's name, an album's or
        track's as "name — artist". ``SpotifyError`` when Spotify will not say (a private playlist
        the login cannot read, Spotify unreachable)."""
        _, kind, ident = uri.split(":", 2)
        data = self.call("GET", f"/{kind}s/{ident}", query={"fields": "name"} if kind == "playlist" else None)
        name = str(data.get("name") or "").strip()
        artists = ", ".join(str(a.get("name")) for a in (data.get("artists") or [])[:2] if isinstance(a, dict) and a.get("name"))
        if not name:
            raise SpotifyError(UNKNOWN, f"Spotify gave no name for {uri}")
        return f"{name} — {artists}" if artists and kind in ("album", "track") else name

    def device(self) -> dict[str, Any]:
        """Where the music plays: the desktop app named like this PC, else another desktop app (the
        active one first). Never a web player, active or not."""
        devices = self.call("GET", "/me/player/devices").get("devices") or []
        desktops = [d for d in devices if str(d.get("type", "")).lower() == "computer"
                    and not d.get("is_restricted") and not is_web_player(d)]
        name = (self.env(DEVICE_KEY) or socket.gethostname()).lower()
        named = next((d for d in desktops if str(d.get("name", "")).lower() == name), None)
        pick = named or next((d for d in desktops if d.get("is_active")), None) or (desktops[0] if desktops else None)
        if pick is None:
            others = ", ".join(str(d.get("name")) for d in devices)
            web = " — the suite never plays on a web player" if any(is_web_player(d) for d in devices) else ""
            raise SpotifyError(NO_DEVICE, MESSAGES[NO_DEVICE] + (f" (Spotify sees only: {others}{web})" if others else ""))
        return pick


def is_web_player(device: dict[str, Any]) -> bool:
    return bool(WEB_PLAYER.match(str(device.get("name") or "").strip()))


# ------------------------------------------------------------------ backend


class SpotifyBackend:
    kind = "spotify"

    def __init__(self, on_event: EventSink, *, client: Optional[SpotifyClient] = None,
                 sleep: Callable[[float], None] = time.sleep, names_file: Optional[Path] = None) -> None:
        self.on_event = on_event
        self.client = client or SpotifyClient()
        self._sleep = sleep
        # Real names of the links the app has met, kept in a machine-local cache file.
        self.on_names: Optional[Callable[[], None]] = None  # called (from a worker thread) when a name arrived
        self._names_file = names_file
        self._names: dict[str, str] = self._load_names()
        self._names_lock = threading.Lock()
        self._name_pending: set[str] = set()
        self._name_failed: dict[str, float] = {}
        self._queue: queue.Queue = queue.Queue()
        self._transitions = 0  # queued play/pause/resume/stop commands: a fade in progress gives way
        self._count_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self.device: Optional[dict[str, Any]] = None
        self.volume_now: Optional[int] = None  # what Spotify's volume was last set to
        self.restore_volume: Optional[int] = None  # the app's own volume before the music started
        self.play_id = 0
        self._track: Optional[Track] = None  # the session's music last started: what a resume must find loaded
        self._status: tuple[str, str, float, int] = ("", "", 0.0, -1)  # state, detail, when, .env generation
        self.checked_at: Optional[float] = None  # wall clock of the last status check (Settings → Music)
        self.status_device = ""  # the device the last status check found
        self._configured: tuple[bool, float, int] = (False, -CONFIGURED_TTL_S, -1)

    # ---------------------------------------------------------------- interface

    def play(self, play_id: int, track: Track, volume: int, fade_in_s: float, start_s: float = 0.0) -> None:
        self._submit(lambda: self._play(play_id, track, volume, fade_in_s, start_s > 0), transition=True)

    def pause(self, fade_s: float) -> None:
        self._submit(lambda: self._pause(fade_s), transition=True)

    def resume(self, volume: int, fade_s: float) -> None:
        self._submit(lambda: self._resume(volume, fade_s), transition=True)

    def stop(self, fade_s: float) -> None:
        self._submit(lambda: self._stop(fade_s), transition=True)

    def skip(self, direction: str, volume: int) -> None:
        """The next or previous track of the playing playlist, album or artist (``direction``:
        ``next`` | ``previous``), the volume dipping out and back in around the skip."""
        self._submit(lambda: self._skip(direction, volume), transition=True)

    def set_volume(self, volume: int) -> None:
        self._submit(lambda: self._volume(volume) if self.volume_now is not None else None)

    def fade(self, to: int, seconds: float) -> None:
        self._submit(lambda: self._fade(self.volume_now or 0, to, seconds))

    def name_of(self, uri: str) -> str:
        """The real name of a link, from the cache; ``""`` until it is known. Never blocks: a miss
        starts one background lookup (when the account is connected), retried only after
        ``NAME_RETRY_S`` if Spotify would not say, so the caller shows the id label meanwhile."""
        with self._names_lock:
            name = self._names.get(uri, "")
            if name or uri in self._name_pending or not self.configured():
                return name
            failed = self._name_failed.get(uri)
            if failed is not None and time.monotonic() - failed < NAME_RETRY_S:
                return ""
            self._name_pending.add(uri)
        threading.Thread(target=self._fetch_name, args=(uri,), name="music-spotify-name", daemon=True).start()
        return ""

    def _fetch_name(self, uri: str) -> None:
        name = ""
        try:
            name = self.client.link_name(uri)
        except SpotifyError as exc:
            logger.info("ℹ️ spotify: no name for %s (%s) — keeping the id label", uri, exc.detail)
        except Exception:  # noqa: BLE001 — never a dead worker, never a lost pending mark
            logger.exception("❌ spotify: name lookup failed for %s", uri)
        with self._names_lock:
            self._name_pending.discard(uri)
            if name:
                self._names[uri] = name
                self._save_names()
            else:
                self._name_failed[uri] = time.monotonic()
        if name and self.on_names is not None:
            self.on_names()

    def _load_names(self) -> dict[str, str]:
        if self._names_file is None:
            return {}
        try:
            data = json.loads(self._names_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            logger.warning("⚠️ spotify: %s unreadable (%s) — names are fetched again", self._names_file, exc)
            return {}
        return {str(k): str(v) for k, v in data.items() if v} if isinstance(data, dict) else {}

    def _save_names(self) -> None:
        if self._names_file is None:
            return
        try:
            names_file = outside_code(self._names_file)
            names_file.parent.mkdir(parents=True, exist_ok=True)
            names_file.write_text(json.dumps(self._names, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError as exc:
            logger.warning("⚠️ spotify: names not cached (%s)", exc)

    def snapshot(self) -> dict[str, Any]:
        return {"device": (self.device or {}).get("name", ""), "status": self._status[0] or None}

    def close(self) -> None:
        if self._thread is not None:
            self._queue.put(("quit", None, False))
            self._thread.join(timeout=3)

    def configured(self) -> bool:
        """``.env`` holds a client id and a refresh token (re-read every few seconds, and after a save)."""
        gen = self.client.generation()
        ok, at, seen = self._configured
        if time.monotonic() - at >= CONFIGURED_TTL_S or seen != gen:
            ok = self.client.configured()
            self._configured = (ok, time.monotonic(), gen)
        return ok

    def status(self, *, fresh: bool = False) -> tuple[str, str]:
        """(state, detail) for the readiness list: token valid and the desktop app visible.

        A cached answer is reused for ``STATUS_TTL_S`` unless ``.env`` was saved since it was
        computed; an answer is stored with the generation its check started from, so a check
        that straddles a save is asked again next time."""
        gen = self.client.generation()
        state, detail, at, seen = self._status
        if not fresh and state and time.monotonic() - at < STATUS_TTL_S:
            if seen == gen:
                return state, detail
            logger.info("ℹ️ spotify: .env was saved since the last status check (%s): checking again", state)
        device = ""
        try:
            device = str(self.client.device().get("name") or "")
            state, detail = OK, f"Logged in · the desktop app on {device or 'this PC'} is ready"
        except SpotifyError as exc:
            state, detail = exc.state, exc.detail
        self._status = (state, detail, time.monotonic(), gen)
        self.checked_at, self.status_device = time.time(), device
        return state, detail

    def forget_login(self) -> None:
        """A new login was saved to ``.env``: drop the cached token and answers."""
        self.client.forget()
        self._status = ("", "", 0.0, -1)
        self._configured = (False, -CONFIGURED_TTL_S, -1)
        self.device = None

    # ------------------------------------------------------------------ worker

    def _submit(self, fn: Callable[[], Any], transition: bool = False) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="music-spotify", daemon=True)
            self._thread.start()
        if transition:
            with self._count_lock:
                self._transitions += 1
        self._queue.put(("do", fn, transition))

    def _run(self) -> None:
        while True:
            kind, fn, transition = self._queue.get()
            if kind == "quit":
                return
            if transition:
                with self._count_lock:
                    self._transitions -= 1
            gen = self.client.generation()
            try:
                fn()
            except SpotifyError as exc:
                self._status = (exc.state, exc.detail, time.monotonic(), gen)
                logger.warning("⚠️ spotify: %s (%s)", exc.state, exc.detail)
                self._emit("error", self.play_id, exc.detail)
            except Exception as exc:  # noqa: BLE001 — never a dead worker
                logger.exception("❌ spotify: command failed")
                self._emit("error", self.play_id, f"Spotify playback failed ({exc})")

    def _emit(self, event: str, play_id: int, detail: str = "") -> None:
        try:
            self.on_event(event, play_id, detail)
        except RuntimeError:  # the server's event loop is already closed
            pass

    def _interrupted(self) -> bool:
        with self._count_lock:
            return self._transitions > 0

    def _device_id(self) -> str:
        if self.device is None:
            self.device = self.client.device()
        return str(self.device["id"])

    def _volume(self, volume: int) -> None:
        volume = max(0, min(100, int(volume)))
        self.client.call("PUT", "/me/player/volume", query={"volume_percent": volume, "device_id": self._device_id()})
        self.volume_now = volume

    def _fade(self, start: int, to: int, seconds: float) -> bool:
        """Step the volume from ``start`` to ``to``; False when a newer command cut it short."""
        steps = max(1, round(seconds / STEP_S)) if seconds > 0 else 1
        for i in range(1, steps + 1):
            if self._interrupted():
                return False
            self._volume(round(start + (to - start) * i / steps))
            if i < steps:
                self._sleep(STEP_S)
        return True

    def _play(self, play_id: int, track: Track, volume: int, fade_in_s: float, carry_on: bool = False) -> None:
        """``carry_on`` (a resume after a restart): when the account still has this music loaded, the
        desktop app keeps its own position — play on from there instead of starting it over."""
        self.play_id, self._track = play_id, track
        gen = self.client.generation()
        self.device = self.client.device()  # the app may have been reopened since
        if self.restore_volume is None:
            self.restore_volume = self.device.get("volume_percent")
        if carry_on and not self._loaded(track.ref):
            # The account plays (or holds) something else: a bare resume would carry on with that, or
            # be refused with 403 "Restriction violated" — start the session's music instead.
            logger.info("ℹ️ spotify: the account no longer has %s loaded — starting it over", track.ref)
            carry_on = False
        self._volume(0 if fade_in_s > 0 else volume)
        try:
            self.client.call("PUT", "/me/player/play", body=None if carry_on else play_body(track.ref),
                             query={"device_id": self.device["id"]})
            if not self._confirm():
                return
        except SpotifyError:
            self._put_volume_back()
            raise
        self._status = (OK, "Playing", time.monotonic(), gen)
        logger.info("ℹ️ spotify: %s %s on %s (volume %d, fade in %.1f s)", "carry on with" if carry_on else "play",
                    track.ref, self.device.get("name"), volume, fade_in_s)
        self._emit("playing", play_id, f"{track.label} on {self.device.get('name', 'Spotify')}")
        if fade_in_s > 0:
            self._fade(0, volume, fade_in_s)

    def _loaded(self, uri: str) -> bool:
        """The account's player holds ``uri`` — as its context (a playlist, album, artist) or its track."""
        now = self.client.call("GET", "/me/player")
        return uri in (str((now.get("context") or {}).get("uri") or ""), str((now.get("item") or {}).get("uri") or ""))

    def _confirm(self) -> bool:
        """After a play or resume: True once ``GET /me/player`` shows the chosen device playing with its
        progress moving; False when a newer command took over first. A command Spotify accepted on a
        device that does not sound raises ``not_playing`` after ``CONFIRM_S`` — never "Playing"."""
        want, name = str(self.device["id"]), self.device.get("name") or "this PC"
        seen: Optional[int] = None
        now: dict[str, Any] = {}
        for i in range(round(CONFIRM_S / CONFIRM_STEP_S) + 1):
            if i:
                self._sleep(CONFIRM_STEP_S)
            if self._interrupted():
                return False
            now = self.client.call("GET", "/me/player")
            progress = now.get("progress_ms")
            if str((now.get("device") or {}).get("id")) == want and now.get("is_playing") and isinstance(progress, int):
                if seen is not None and progress > seen:
                    return True
                seen = progress
            else:
                seen = None
        dev = now.get("device") or {}
        said = ("Spotify reports no active player" if not now else
                f"Spotify reports it on {dev.get('name') or 'another device'}" if str(dev.get("id")) != want else
                "Spotify reports it paused" if not now.get("is_playing") else "its position is not moving")
        raise SpotifyError(NOT_PLAYING, f"Spotify accepted the command but nothing is playing on {name} ({said}) "
                                        "— check the Spotify desktop app on this PC")

    def _pause(self, fade_s: float) -> None:
        if not self._fade(self.volume_now or 0, 0, fade_s):
            return
        self.client.call("PUT", "/me/player/pause", query={"device_id": self._device_id()})
        logger.info("ℹ️ spotify: paused")

    def _skip(self, direction: str, volume: int) -> None:
        if not self._fade(self.volume_now if self.volume_now is not None else volume, 0, SKIP_DIP_S):
            return
        self.client.call("POST", f"/me/player/{direction}", query={"device_id": self._device_id()})
        logger.info("ℹ️ spotify: %s track", direction)
        self._fade(0, volume, SKIP_RISE_S)

    def _resume(self, volume: int, fade_s: float) -> None:
        """Carry on — but only with the session's music: when other music was loaded since (the owner
        started it while this was paused), start the session's item over it, with its context."""
        track = self._track
        if track is not None and not self._loaded(track.ref):
            logger.info("ℹ️ spotify: the account no longer has %s loaded — starting it over", track.ref)
            self._play(self.play_id, track, volume, fade_s)
            return
        self._volume(0)
        try:
            self.client.call("PUT", "/me/player/play", query={"device_id": self._device_id()})
            if not self._confirm():
                return
        except SpotifyError:
            self._put_volume_back()
            raise
        self._fade(0, volume, fade_s)

    def _put_volume_back(self) -> None:
        """A play or resume failed after the volume was set for it (0 for a fade-in): the desktop app gets
        its own volume back, so the error never leaves it silent — the service does not stop from the
        error state. A failure here is logged; the caller's error is the one reported."""
        if self.restore_volume is None:
            return
        try:
            self._volume(int(self.restore_volume))
        except SpotifyError as exc:
            logger.warning("⚠️ spotify: the app's volume (%s) could not be put back (%s)", self.restore_volume, exc.detail)
            return
        logger.info("ℹ️ spotify: the app's volume is back at %s after a failed start", self.restore_volume)

    def _stop(self, fade_s: float) -> None:
        if not self._fade(self.volume_now or 0, 0, fade_s):
            return
        self.client.call("PUT", "/me/player/pause", query={"device_id": self._device_id()})
        if self.restore_volume is not None:
            self._volume(int(self.restore_volume))  # the app keeps the volume it had before the music
        self.restore_volume = None
        self.volume_now = None
        self._track = None
        logger.info("ℹ️ spotify: stopped")
