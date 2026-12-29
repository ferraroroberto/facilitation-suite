"""Spotify: links, the token, the distinct states and the backend's calls — against a fake HTTP layer."""

from __future__ import annotations

import json
import time
import urllib.parse
from pathlib import Path
from typing import Any, Optional

import pytest
import yaml

from src.configuration.env_file import read_env, set_value
from src.music.backend import MusicError, Track
from src.music.library import spotify_check
from src.music.spotify import (
    MESSAGES,
    NO_DEVICE,
    NOT_CONFIGURED,
    NOT_PLAYING,
    NOT_PREMIUM,
    OK,
    REFRESH_KEY,
    RESTRICTED,
    TOKEN_EXPIRED,
    UNKNOWN,
    SpotifyBackend,
    SpotifyClient,
    SpotifyError,
    normalize,
    play_body,
)
from src.sessions.store import SESSION_FILE
from tests.fixtures.demo import build_demo_session

PC = {"id": "dev-pc", "name": "STUDIO-PC", "type": "Computer", "is_active": False, "is_restricted": False, "volume_percent": 65}
PHONE = {"id": "dev-phone", "name": "Phone", "type": "Smartphone", "is_active": True, "is_restricted": False}


class FakeSpotify:
    """Spotify's two hosts in memory: the token endpoint and the Web API."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Optional[dict[str, Any]]]] = []
        self.token_answer: tuple[int, dict[str, Any]] = (200, {"access_token": "tok-1", "expires_in": 3600})
        self.devices = [PHONE, PC]
        self.fail: dict[str, tuple[int, dict[str, Any]]] = {}  # "PUT /me/player/play" → answer
        self.unauthorized_once = False
        self.down = False
        self.bodies: dict[str, dict[str, Any]] = {}  # "GET /playlists/abc" → the JSON it answers
        self.player: dict[str, Any] = {}  # what GET /me/player answers; {} → 204, no active player
        self.sounds = True  # a play makes the device sound; False: Spotify accepts it and nothing plays (#248)

    def _player(self, method: str, path: str, query: dict[str, str], body: Optional[bytes]) -> tuple[int, dict[str, str], bytes]:
        """Spotify's player as #248 saw it: a bare resume while something plays is refused (403)."""
        if method == "GET":
            if not self.player:
                return 204, {}, b""
            if self.player["is_playing"]:
                self.player["progress_ms"] += 500
            return 200, {}, json.dumps(self.player).encode()
        if path == "/me/player/pause":
            if self.player:
                self.player["is_playing"] = False
            return 204, {}, b""
        start = json.loads(body) if body else None
        if start is None and self.player.get("is_playing"):
            return 403, {}, b'{"error": {"status": 403, "message": "Player command failed: Restriction violated", "reason": "UNKNOWN"}}'
        dev = next((d for d in self.devices if d["id"] == query.get("device_id")), {"id": query.get("device_id"), "name": "?"})
        if start is not None:
            uri = start.get("context_uri") or start["uris"][0]
            self.player = {"context": {"uri": uri} if "context_uri" in start else None,
                           "item": {"uri": start["uris"][0] if "uris" in start else "spotify:track:first"}, "progress_ms": 0}
        self.player.update(device={"id": dev["id"], "name": dev["name"]}, is_playing=self.sounds)
        self.player.setdefault("progress_ms", 0)
        return 204, {}, b""

    def __call__(self, method: str, url: str, headers: dict[str, str], body: Optional[bytes]) -> tuple[int, dict[str, str], bytes]:
        if self.down:
            raise OSError("network down")
        u = urllib.parse.urlparse(url)
        if u.netloc == "accounts.spotify.com":
            self.calls.append(("TOKEN", "", dict(urllib.parse.parse_qsl(body.decode()))))
            status, data = self.token_answer
            return status, {}, json.dumps(data).encode()
        path = u.path.removeprefix("/v1")
        query = dict(urllib.parse.parse_qsl(u.query))
        self.calls.append((method, path, json.loads(body) if body else query or None))
        if self.unauthorized_once:
            self.unauthorized_once = False
            return 401, {}, b'{"error": {"status": 401, "message": "The access token expired"}}'
        key = f"{method} {path}"
        if key in self.fail:
            status, data = self.fail[key]
            return status, {"Retry-After": "7"}, json.dumps(data).encode()
        if key == "GET /me/player/devices":
            return 200, {}, json.dumps({"devices": self.devices}).encode()
        if key in ("GET /me/player", "PUT /me/player/play", "PUT /me/player/pause"):
            return self._player(method, path, query, body)
        if key in self.bodies:
            return 200, {}, json.dumps(self.bodies[key]).encode()
        return 204, {}, b""

    def api(self) -> list[tuple[str, str, Any]]:
        return [c for c in self.calls if c[0] != "TOKEN"]


ENV = {"SPOTIFY_CLIENT_ID": "client-123", "SPOTIFY_REFRESH_TOKEN": "refresh-1", "SPOTIFY_DEVICE_NAME": "studio-pc"}


def client(fake: FakeSpotify, env: Optional[dict[str, str]] = None, saved: Optional[dict[str, str]] = None) -> SpotifyClient:
    env = dict(ENV if env is None else env)

    def save(key: str, value: str) -> None:
        env[key] = value
        if saved is not None:
            saved[key] = value
    return SpotifyClient(http=fake, env=lambda k: env.get(k, ""), save=save)


def state_of(fn: Any) -> str:
    with pytest.raises(SpotifyError) as err:
        fn()
    return err.value.state


def test_links_become_uris() -> None:
    assert normalize("spotify:playlist:37i9dQZF1DX4sWSpwq3LiO") == "spotify:playlist:37i9dQZF1DX4sWSpwq3LiO"
    assert normalize("https://open.spotify.com/playlist/37i9dQZF1DX4sWSpwq3LiO?si=abc123") == "spotify:playlist:37i9dQZF1DX4sWSpwq3LiO"
    assert normalize("https://open.spotify.com/intl-es/album/4aawyAB9vmqN3uQ7FjRGTy") == "spotify:album:4aawyAB9vmqN3uQ7FjRGTy"
    assert play_body("spotify:track:abc") == {"uris": ["spotify:track:abc"]}
    assert play_body("spotify:playlist:abc") == {"context_uri": "spotify:playlist:abc"}
    with pytest.raises(MusicError) as err:
        normalize("https://example.com/playlist/abc")
    assert err.value.code == "bad_spotify_link"


def test_the_token_refreshes_rotates_and_says_why_it_cannot() -> None:
    fake, saved = FakeSpotify(), {}
    fake.token_answer = (200, {"access_token": "tok-1", "expires_in": 3600, "refresh_token": "refresh-2"})
    c = client(fake, saved=saved)
    assert c.token() == "tok-1" and saved == {"SPOTIFY_REFRESH_TOKEN": "refresh-2"}  # rotated: kept
    assert fake.calls[0][2] == {"grant_type": "refresh_token", "refresh_token": "refresh-1", "client_id": "client-123"}
    c.token()
    assert len(fake.calls) == 1  # cached until it nears expiry

    assert state_of(client(FakeSpotify(), env={}).token) == NOT_CONFIGURED  # no network call at all
    bad = FakeSpotify()
    bad.token_answer = (400, {"error": "invalid_grant", "error_description": "Invalid refresh token"})  # observed live
    assert state_of(client(bad).token) == TOKEN_EXPIRED
    bad.token_answer = (400, {"error": "invalid_client"})
    assert state_of(client(bad).token) == NOT_CONFIGURED
    bad.token_answer = (503, {})
    assert state_of(client(bad).token) == UNKNOWN
    down = FakeSpotify()
    down.down = True
    with pytest.raises(SpotifyError) as err:
        client(down).token()
    assert err.value.state == UNKNOWN and "not reachable" in err.value.detail


def test_api_errors_are_distinct_states() -> None:
    fake = FakeSpotify()
    c = client(fake)
    fake.unauthorized_once = True  # an access token that expired early: one refresh, one retry
    assert c.call("PUT", "/me/player/pause") == {}
    assert [x[0] for x in fake.calls].count("TOKEN") == 2
    fake.fail["PUT /me/player/play"] = (403, {"error": {"status": 403, "message": "Player command failed: Premium required", "reason": "PREMIUM_REQUIRED"}})
    assert state_of(lambda: c.call("PUT", "/me/player/play")) == NOT_PREMIUM
    fake.fail["PUT /me/player/play"] = (404, {"error": {"status": 404, "message": "Player command failed: No active device found", "reason": "NO_ACTIVE_DEVICE"}})
    assert state_of(lambda: c.call("PUT", "/me/player/play")) == NO_DEVICE
    fake.fail["PUT /me/player/play"] = (429, {})
    with pytest.raises(SpotifyError) as err:
        c.call("PUT", "/me/player/play")
    assert err.value.state == UNKNOWN and "7 s" in err.value.detail
    fake.fail["GET /me"] = (401, {"error": {"status": 401, "message": "Missing/invalid/expired access token"}})
    assert state_of(lambda: c.call("GET", "/me")) == TOKEN_EXPIRED


def test_the_desktop_app_on_this_pc_is_the_device() -> None:
    fake = FakeSpotify()
    assert client(fake).device()["id"] == "dev-pc"  # by name (SPOTIFY_DEVICE_NAME), not the active phone
    fake.devices = [PHONE]
    with pytest.raises(SpotifyError) as err:
        client(fake).device()
    assert err.value.state == NO_DEVICE and "Phone" in err.value.detail


def web_player(ident: str, *, active: bool) -> dict[str, Any]:
    return {"id": ident, "name": "Web Player (Chrome)", "type": "Computer", "is_active": active, "is_restricted": False}


def test_the_desktop_app_wins_under_any_name_and_over_an_active_web_player(monkeypatch: pytest.MonkeyPatch) -> None:
    """#246: no ``SPOTIFY_DEVICE_NAME``, a hostname that is not the app's name, an active web player — the app still wins."""
    monkeypatch.setattr("src.music.spotify.socket.gethostname", lambda: "studio")
    no_name = {k: v for k, v in ENV.items() if k != "SPOTIFY_DEVICE_NAME"}
    desktop = dict(PC, id="dev-app", name="Studio (Windows 11)")
    fake = FakeSpotify()
    fake.devices = [web_player("web-live", active=True), desktop, PHONE]
    assert client(fake, no_name).device()["id"] == "dev-app"
    fake.devices = [web_player("web-live", active=True), dict(PC, id="dev-host", name="STUDIO"), desktop]
    assert client(fake, no_name).device()["id"] == "dev-host"  # named like this PC still first


def wait_for(cond: Any, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


# ---------------------------------------------------------------- #248: the seven live observations


NO_NAME = {k: v for k, v in ENV.items() if k != "SPOTIFY_DEVICE_NAME"}
SPOTIFY_PL = Track("spotify", "spotify:playlist:abc", "Spotify playlist abc")


def backend(fake: FakeSpotify, events: list, env: Optional[dict[str, str]] = None) -> SpotifyBackend:
    return SpotifyBackend(lambda *e: events.append(e), client=client(fake, env), sleep=lambda s: None)


def test_248_1_with_nothing_open_a_ghost_web_player_is_never_played_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Observation 1: no tab, no app — Spotify still lists a closed web player as active. No play is
    sent to it; the error says the desktop app is not open and names no device id."""
    monkeypatch.setattr("src.music.spotify.socket.gethostname", lambda: "studio")
    fake, events = FakeSpotify(), []
    fake.devices = [web_player("web-ghost", active=True), PHONE]
    b = backend(fake, events, NO_NAME)
    b.play(1, SPOTIFY_PL, 60, 0)
    wait_for(lambda: events)
    assert events == [("error", 1, events[0][2])]
    assert "desktop app is not open" in events[0][2] and "never plays on a web player" in events[0][2]
    assert "web-ghost" not in events[0][2]
    assert not [c for c in fake.api() if c[1] == "/me/player/play"]
    b.close()


def test_248_2_an_open_web_tab_alone_is_not_a_target(monkeypatch: pytest.MonkeyPatch) -> None:
    """Observation 2: a Chrome tab the owner opened, next to the ghost; both are "Web Player (Chrome)".
    Desktop app only: neither is picked, and the state says to open the app."""
    monkeypatch.setattr("src.music.spotify.socket.gethostname", lambda: "studio")
    fake = FakeSpotify()
    for devices in ([web_player("web-ghost", active=True), web_player("web-tab", active=False)],
                    [web_player("web-tab", active=False)]):
        fake.devices = devices
        with pytest.raises(SpotifyError) as err:
            client(fake, NO_NAME).device()
        assert err.value.state == NO_DEVICE and "web-" not in err.value.detail


def test_248_3_a_play_that_spotify_accepts_but_does_not_sound_is_never_playing() -> None:
    """Observation 3: Spotify answers 204 to a play on a device that stays silent. The backend reads
    GET /me/player, reports ``not_playing`` with the reason, and never emits "playing"."""
    fake, events = FakeSpotify(), []
    fake.sounds = False
    b = backend(fake, events)
    b.play(1, SPOTIFY_PL, 60, 2.0)
    wait_for(lambda: events)
    assert events[0][0] == "error" and len(events) == 1
    assert "nothing is playing on STUDIO-PC (Spotify reports it paused)" in events[0][2]
    assert b.status()[0] == NOT_PLAYING  # the readiness check sees it too, never ok
    assert [c[1] for c in fake.api()].count("/me/player") == 11  # read for CONFIRM_S, then gave up
    # never faded in; the app's own volume back once it gave up (#254)
    assert [int(c[2]["volume_percent"]) for c in fake.api() if c[1] == "/me/player/volume"] == [0, 65]
    # The account plays on another device: said so, by its name.
    fake.sounds, events[:] = True, []
    fake.player = {"device": {"id": "dev-phone", "name": "Phone"}, "is_playing": True, "progress_ms": 0}
    with pytest.raises(SpotifyError) as err:
        b._confirm()
    assert err.value.state == NOT_PLAYING and "Spotify reports it on Phone" in err.value.detail
    # A resume that does not sound says so the same way.
    fake.player, fake.sounds = {}, False
    b.resume(60, 0.5)
    wait_for(lambda: events)
    assert events == [("error", 1, events[0][2])] and "nothing is playing" in events[0][2]
    b.close()


def test_248_4_settings_never_calls_a_web_player_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    """Observation 4: the tab is closed, Spotify still lists it. Settings › Music says the desktop app
    is not open — never "the web player is ready"."""
    monkeypatch.setattr("src.music.spotify.socket.gethostname", lambda: "studio")
    fake = FakeSpotify()
    fake.devices = [web_player("web-ghost", active=True)]
    b = backend(fake, [], NO_NAME)
    state, detail = b.status(fresh=True)
    assert state == NO_DEVICE and "web player is ready" not in detail and b.status_device == ""


def test_248_5_the_desktop_app_plays_and_is_confirmed_before_it_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Observation 5, the path that worked: the app (named like this PC) wins over a web tab, and the
    play only counts once GET /me/player shows it playing there with its position moving."""
    monkeypatch.setattr("src.music.spotify.socket.gethostname", lambda: "studio")
    fake, events = FakeSpotify(), []
    fake.devices = [web_player("web-tab", active=True), dict(PC, id="dev-studio", name="STUDIO"), PHONE]
    b = backend(fake, events, NO_NAME)
    assert b.status(fresh=True) == (OK, "Logged in · the desktop app on STUDIO is ready")
    b.play(1, SPOTIFY_PL, 60, 0)
    wait_for(lambda: events)
    assert events == [("playing", 1, "Spotify playlist abc on STUDIO")]
    assert [(c[0], c[1]) for c in fake.api()][-4:] == [
        ("PUT", "/me/player/volume"), ("PUT", "/me/player/play"), ("GET", "/me/player"), ("GET", "/me/player")]
    assert fake.api()[-3][2] == {"context_uri": "spotify:playlist:abc"}
    assert all(c[2]["device_id"] == "dev-studio" for c in fake.api() if c[1] == "/me/player/volume")
    b.close()


def test_248_6_a_restart_while_the_account_plays_something_else_starts_the_session_music() -> None:
    """Observation 6: the owner plays something else, then restarts the session. A bare resume would
    be refused (403 "Restriction violated"); the carry-on starts the session's music instead."""
    fake, events = FakeSpotify(), []
    fake.player = {"device": {"id": "dev-pc", "name": "STUDIO-PC"}, "is_playing": True, "progress_ms": 0,
                   "context": {"uri": "spotify:playlist:other"}, "item": {"uri": "spotify:track:o1"}}
    b = backend(fake, events)
    b.play(1, SPOTIFY_PL, 60, 0, start_s=42.0)  # what MusicService._restore does after a restart
    wait_for(lambda: events)
    assert events == [("playing", 1, "Spotify playlist abc on STUDIO-PC")]
    play = next(c for c in fake.api() if c[1] == "/me/player/play")
    assert play[2] == {"context_uri": "spotify:playlist:abc"}
    # Any 403 "Restriction violated" left is a clear, distinct state — not a raw "Spotify answered 403".
    assert state_of(lambda: client(fake).call("PUT", "/me/player/play")) == RESTRICTED
    assert "Restriction violated" in MESSAGES[RESTRICTED] and "403" not in MESSAGES[RESTRICTED]
    b.close()


@pytest.mark.parametrize("other_is_playing", [False, True])
def test_251_resume_after_other_music_was_started_plays_the_sessions_music(other_is_playing: bool) -> None:
    """#251: the session's music is paused, the owner loads other music in Spotify (left paused, or
    playing), then Resume. A bare resume would carry on with the other music — or be refused with 403;
    the session's item is started with its context instead, and the play is confirmed."""
    fake, events = FakeSpotify(), []
    b = backend(fake, events)
    b.play(1, SPOTIFY_PL, 60, 0)
    wait_for(lambda: events)
    b.pause(0)
    wait_for(lambda: fake.player["is_playing"] is False)
    fake.player.update(context={"uri": "spotify:playlist:other"}, item={"uri": "spotify:track:o1"},
                       is_playing=other_is_playing, progress_ms=9000)
    fake.calls.clear()
    events.clear()
    b.resume(60, 0)
    wait_for(lambda: events)
    assert events == [("playing", 1, "Spotify playlist abc on STUDIO-PC")]
    play = next(c for c in fake.api() if c[1] == "/me/player/play")
    assert play[2] == {"context_uri": "spotify:playlist:abc"}  # not a bare resume
    assert fake.player["context"] == {"uri": "spotify:playlist:abc"} and fake.player["is_playing"]
    # Still the session's music loaded: the plain resume carries on in place, no context sent.
    b.pause(0)
    wait_for(lambda: fake.player["is_playing"] is False)
    fake.calls.clear()
    b.resume(60, 0)
    wait_for(lambda: any(c[1] == "/me/player/play" for c in fake.api()) and fake.player["is_playing"])
    assert next(c for c in fake.api() if c[1] == "/me/player/play")[2] == {"device_id": "dev-pc"}
    b.close()


def test_254_a_start_that_fails_after_muting_puts_the_apps_volume_back() -> None:
    """#254: a fade-in mutes the desktop app before the play. When Spotify never shows it playing — or
    refuses the play — the app's own volume (65) is put back before the error, on a play and on a resume
    alike: the facilitator who then presses play in the app hears it."""
    fake, events = FakeSpotify(), []
    fake.sounds = False
    b = backend(fake, events)
    volumes = lambda: [int(c[2]["volume_percent"]) for c in fake.api() if c[1] == "/me/player/volume"]  # noqa: E731
    b.play(1, SPOTIFY_PL, 60, 2.0)
    wait_for(lambda: events)
    assert events[0][0] == "error" and b.status()[0] == NOT_PLAYING
    assert volumes() == [0, 65]
    fake.calls.clear()
    events.clear()
    b.resume(60, 2.0)  # the session's music is still loaded: the plain resume path
    wait_for(lambda: events)
    assert events[0][0] == "error" and volumes() == [0, 65]
    # Spotify refuses the play itself (the app closed in between): the same.
    fake.calls.clear()
    events.clear()
    fake.fail["PUT /me/player/play"] = (404, {"error": {"status": 404, "message": "Device not found"}})
    b.play(2, SPOTIFY_PL, 60, 2.0)
    wait_for(lambda: events)
    assert events[0][0] == "error" and volumes() == [0, 65]
    b.close()


def test_248_7_every_text_says_desktop_app_only() -> None:
    """Observation 7: the Settings note, the not-open message and the module's own docstring agree on
    the owner's policy — the desktop app of this PC, never a web player."""
    import src.music.spotify as spotify

    note = (Path(__file__).parents[3] / "app/webapp/static/js/views/settings.js").read_text(encoding="utf-8")
    assert "desktop app of this PC only, never a web player" in note
    assert "several_players" not in note
    assert "web player" not in MESSAGES[NO_DEVICE].lower()
    assert "never a web player" in spotify.__doc__.splitlines()[0]


def test_backend_plays_fades_pauses_and_stops_by_volume_steps() -> None:
    fake, events = FakeSpotify(), []
    b = SpotifyBackend(lambda *e: events.append(e), client=client(fake), sleep=lambda s: None)
    b.play(3, Track("spotify", "spotify:playlist:abc", "Spotify playlist abc"), 60, 1.0)  # 2 steps of 0.5 s
    wait_for(lambda: len(fake.api()) == 7)
    b.pause(1.0)
    wait_for(lambda: len(fake.api()) == 10)
    b.resume(60, 0.5)
    wait_for(lambda: len(fake.api()) == 16)
    b.stop(0.5)
    wait_for(lambda: len(fake.api()) == 19)
    vol = lambda c: ("vol", int(c[2]["volume_percent"])) if c[1] == "/me/player/volume" else (c[0], c[1])  # noqa: E731
    confirm = [("GET", "/me/player")] * 2  # playing on the chosen device, its position moving (#248)
    assert [vol(c) for c in fake.api()] == [
        ("GET", "/me/player/devices"), ("vol", 0), ("PUT", "/me/player/play"), *confirm, ("vol", 30), ("vol", 60),  # play, fade in
        ("vol", 30), ("vol", 0), ("PUT", "/me/player/pause"),  # pause: fade out, then pause
        ("GET", "/me/player"), ("vol", 0), ("PUT", "/me/player/play"), *confirm, ("vol", 60),  # resume: still the session's music? (#251)
        ("vol", 0), ("PUT", "/me/player/pause"), ("vol", 65),  # stop: fade, pause, the app's own volume back
    ]
    play = next(c for c in fake.api() if c[1] == "/me/player/play")
    assert play[2] == {"context_uri": "spotify:playlist:abc"}
    assert all(c[2].get("device_id") == "dev-pc" for c in fake.api() if c[1] == "/me/player/volume")
    assert events == [("playing", 3, "Spotify playlist abc on STUDIO-PC")]
    # A newer command cuts a play short (the latest command wins): play, then stop at once.
    fake.calls.clear()
    b._transitions += 1  # as if a stop were already queued behind the play
    b._play(4, Track("spotify", "spotify:track:t", "t"), 60, 1.0)
    b._transitions -= 1
    assert [vol(c) for c in fake.api()] == [("GET", "/me/player/devices"), ("vol", 0), ("PUT", "/me/player/play")]
    # A resume after a server restart, the app still holding the session's music (paused): it carries on
    # from the desktop app's own position — no context sent.
    fake.calls.clear()
    fake.player.update(context={"uri": "spotify:playlist:abc"}, is_playing=False)
    b._play(5, Track("spotify", "spotify:playlist:abc", "Spotify playlist abc"), 60, 0, carry_on=True)
    play = next(c for c in fake.api() if c[1] == "/me/player/play")
    assert play[2] == {"device_id": "dev-pc"}
    b.close()


def test_set_volume_is_not_dropped_when_the_last_volume_sent_was_zero() -> None:
    """#298: the slider muted to 0 then back up must still reach Spotify — a truthiness guard on
    ``volume_now`` treated an explicit 0 the same as "no track loaded"."""
    fake = FakeSpotify()
    b = SpotifyBackend(lambda *e: None, client=client(fake), sleep=lambda s: None)
    b.play(1, Track("spotify", "spotify:playlist:abc", "Spotify playlist abc"), 60, 0)
    wait_for(lambda: b.volume_now == 60)
    fake.calls.clear()
    b.set_volume(0)
    wait_for(lambda: b.volume_now == 0)
    fake.calls.clear()
    b.set_volume(60)
    wait_for(lambda: b.volume_now == 60)
    assert ("PUT", "/me/player/volume", {"volume_percent": "60", "device_id": "dev-pc"}) in fake.api()
    b.close()


def test_backend_reports_each_failure_as_its_own_error() -> None:
    fake, events = FakeSpotify(), []
    b = SpotifyBackend(lambda *e: events.append(e), client=client(fake), sleep=lambda s: None)
    fake.devices = []
    b.play(1, Track("spotify", "spotify:track:x", "Spotify track x"), 50, 0)
    wait_for(lambda: events)
    assert events[-1][0] == "error" and "not open on this PC" in events[-1][2]
    assert b.status() == (NO_DEVICE, events[-1][2])  # the readiness check sees the same state
    fake.devices = [PC]
    fake.fail["PUT /me/player/play"] = (403, {"error": {"reason": "PREMIUM_REQUIRED", "message": "Premium required"}})
    b.play(2, Track("spotify", "spotify:track:x", "Spotify track x"), 50, 0)
    wait_for(lambda: len(events) == 2)
    assert events[-1] == ("error", 2, "Spotify Premium is needed to control playback from the app")
    b.close()


def test_status_is_cached_and_never_folds_unknown_into_ok() -> None:
    fake = FakeSpotify()
    b = SpotifyBackend(lambda *e: None, client=client(fake))
    assert b.status()[0] == OK
    n = len(fake.calls)
    assert b.status()[0] == OK and len(fake.calls) == n  # within 30 s: no new request
    fake.down = True
    assert b.status(fresh=True)[0] == UNKNOWN
    assert spotify_check(None)["state"] == "unknown"
    assert spotify_check((UNKNOWN, "x"))["state"] == "unknown"
    assert spotify_check((TOKEN_EXPIRED, "x"))["state"] == "warn"
    assert spotify_check((OK, "ready"))["state"] == "ok"


def test_env_file_keeps_other_lines(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("# secrets\nOTHER='kept'\nSPOTIFY_REFRESH_TOKEN=old\n", encoding="utf-8")
    set_value("SPOTIFY_REFRESH_TOKEN", "new", env)
    set_value("SPOTIFY_CLIENT_ID", "abc", env)
    assert env.read_text(encoding="utf-8") == "# secrets\nOTHER='kept'\nSPOTIFY_REFRESH_TOKEN=new\nSPOTIFY_CLIENT_ID=abc\n"
    assert read_env(env) == {"OTHER": "kept", "SPOTIFY_REFRESH_TOKEN": "new", "SPOTIFY_CLIENT_ID": "abc"}


def test_a_session_with_spotify_gets_the_spotify_check(client, isolated_env: Path) -> None:  # noqa: F811 — the app fixture
    sid, folder = build_demo_session(isolated_env / "sessions" / "demo" / "sp", isolated_env / "sessions.local.yaml")
    checks = {c["key"] for c in client.get(f"/api/sessions/{sid}").json()["readiness"]}
    assert "spotify" not in checks  # no Spotify in the plan: no check, no request
    raw = yaml.safe_load((folder / SESSION_FILE).read_text(encoding="utf-8"))
    raw["sections"][0]["items"][0]["music"] = {"source": "spotify", "uri": "https://open.spotify.com/playlist/abc123"}
    (folder / SESSION_FILE).write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    check = next(c for c in client.get(f"/api/sessions/{sid}").json()["readiness"] if c["key"] == "spotify")
    assert check["state"] == "warn" and "not set up" in check["detail"]  # empty .env: says so, no network


def test_a_pasted_spotify_link_plays_by_hand(isolated_env: Path) -> None:
    from src.configuration.config import load_config
    from src.live.actions import run_action
    from src.live.hub import LiveHub
    from src.music.service import MusicService
    from src.sessions.store import SessionStore
    from tests.unit.music.test_music import FakeBackend

    sid, _ = build_demo_session(isolated_env / "sessions" / "demo" / "paste", isolated_env / "sessions.local.yaml")
    hub = LiveHub(SessionStore(load_config()))
    made: dict[str, FakeBackend] = {}
    music = MusicService(hub, {k: (lambda sink, k=k: made.setdefault(k, FakeBackend(sink, k))) for k in ("file", "spotify")})
    hub.activate(sid)
    run_action(hub, "music_play", "https://open.spotify.com/playlist/37i9dQZF1DX4sWSpwq3LiO?si=x")
    assert made["spotify"].calls[-1] == ("play", "Spotify playlist 37i9dQ", 80, 2.0) and music.owner is None
    with pytest.raises(MusicError):
        run_action(hub, "music_play", "https://example.com/nope")


def test_the_login_asks_for_the_account_type_and_never_guesses_it() -> None:
    import importlib

    from src.music.spotify import SCOPES

    login = importlib.import_module("scripts.spotify_login")
    assert "user-read-private" in SCOPES.split()  # GET /me only returns ``product`` with this scope (#109)
    assert login.account_line("premium") == "✅ Account: premium"
    free = login.account_line("free")
    assert free.startswith("⚠️ Account: free") and "needs Premium" in free
    for missing in (None, ""):  # an old token without the scope: say so, claim nothing about Premium
        line = login.account_line(missing)
        assert "not checked" in line and "Premium" not in line and "premium" not in line


# ---------------------------------------------------------------- #146: status right after a login save


class FakeLogins:
    """Spotify's token endpoint for a series of logins: a refresh token starting ``good`` works, any
    other one was revoked. The Web API always sees this PC. Thread-safe (the pollers share it)."""

    def __call__(self, method: str, url: str, headers: dict[str, str], body: Optional[bytes]) -> tuple[int, dict[str, str], bytes]:
        if url.startswith("https://accounts.spotify.com"):
            refresh = dict(urllib.parse.parse_qsl((body or b"").decode())).get("refresh_token", "")
            if refresh.startswith("good"):
                return 200, {}, json.dumps({"access_token": f"acc-{refresh}", "expires_in": 3600}).encode()
            return 400, {}, b'{"error": "invalid_grant"}'
        return 200, {}, json.dumps({"devices": [PC]}).encode()


def test_a_status_poll_in_flight_across_a_login_save_never_caches_the_old_answer(isolated_env: Path) -> None:
    """#146, the exact interleaving: a poll finds the old ``.env`` (no login yet), the login is saved
    and the backend told to forget its answers, then the poll finishes — its pre-save answer must
    not become the cached status the next check serves for 30 s."""
    import threading

    env = isolated_env / ".env"
    env.write_text("SPOTIFY_CLIENT_ID=test-client\nSPOTIFY_DEVICE_NAME=studio-pc\n", encoding="utf-8")
    read_old, saved = threading.Event(), threading.Event()

    class SlowPoll(SpotifyClient):
        def device(self) -> dict[str, Any]:
            try:
                return super().device()  # the poll's answer, from the .env it read …
            finally:
                if threading.current_thread().name == "poller":
                    read_old.set()
                    assert saved.wait(5)  # … reaches the backend only after the save landed

    b = SpotifyBackend(lambda *e: None, client=SlowPoll(http=FakeLogins()))
    poller = threading.Thread(target=b.status, name="poller")
    poller.start()
    assert read_old.wait(5)
    set_value(REFRESH_KEY, "good-login")
    b.forget_login()  # what MusicService.spotify_login_saved does
    saved.set()
    poller.join(5)
    assert b.status()[0] == OK
    assert b.configured()


def test_status_right_after_each_save_is_the_new_state_under_concurrent_polling(isolated_env: Path) -> None:
    """#146: saves flip the login between working and revoked while pollers keep asking (some forcing
    a fresh check); a status asked the moment a save returns — before anyone calls ``forget_login`` —
    is that save's state every time, never an answer or access token from before it."""
    import threading

    env = isolated_env / ".env"
    env.write_text("SPOTIFY_CLIENT_ID=test-client\nSPOTIFY_DEVICE_NAME=studio-pc\n", encoding="utf-8")
    b = SpotifyBackend(lambda *e: None, client=SpotifyClient(http=FakeLogins()))
    assert b.status()[0] == NOT_CONFIGURED and not b.configured()
    stop, errors = threading.Event(), []

    def poll(n: int) -> None:
        # Hundreds of checks a second across the pollers, far past any real page's rate. Not a
        # zero-sleep spin: that starves a save's os.replace of any window to land in (#141's race,
        # not this one) and the save itself fails before the status is even asked.
        try:
            while not stop.wait(0.002):
                b.status(fresh=n % 2 == 0)
                b.configured()
        except Exception as exc:  # noqa: BLE001 — surfaced by the assert below
            errors.append(exc)

    pollers = [threading.Thread(target=poll, args=(n,), daemon=True) for n in range(6)]
    for t in pollers:
        t.start()
    wrong = []
    try:
        for i in range(40):
            good = i % 2 == 0
            set_value(REFRESH_KEY, f"{'good' if good else 'revoked'}-{i}")
            expected = OK if good else TOKEN_EXPIRED
            got = (b.status()[0], b.configured())
            if got != (expected, True):
                wrong.append((i, expected, got))
            time.sleep(0.01)  # the pollers cache this state again before the next save
    finally:
        stop.set()
        for t in pollers:
            t.join(5)
    assert not errors
    assert wrong == []


def test_a_read_in_flight_across_a_save_never_overwrites_the_saved_cache(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#146 in the ``.env`` helper: a read that took the old bytes off disk just before a save must
    not store them over the cache the save just primed — the next read would serve the old token."""
    import threading

    from src.configuration import env_file

    env = isolated_env / ".env"
    env.write_text("SPOTIFY_CLIENT_ID=test-client\n", encoding="utf-8")
    real_read_text = env_file._read_text
    read_old, saved = threading.Event(), threading.Event()

    def slow_read_text(path: Path) -> str:
        text = real_read_text(path)
        if threading.current_thread().name == "reader":
            read_old.set()
            assert saved.wait(5)
        return text

    monkeypatch.setattr(env_file, "_read_text", slow_read_text)
    reader = threading.Thread(target=read_env, name="reader")
    reader.start()
    assert read_old.wait(5)
    set_value(REFRESH_KEY, "good-login")
    saved.set()
    reader.join(5)
    assert read_env().get(REFRESH_KEY) == "good-login"


def test_backend_skips_with_a_dip_in_the_volume() -> None:
    fake = FakeSpotify()
    b = SpotifyBackend(lambda *e: None, client=client(fake), sleep=lambda s: None)
    b.play(1, Track("spotify", "spotify:playlist:abc", "Spotify playlist abc"), 60, 0)
    wait_for(lambda: len(fake.api()) == 5)
    fake.calls.clear()
    b.skip("next", 60)
    wait_for(lambda: len(fake.api()) == 4)
    b.skip("previous", 60)
    wait_for(lambda: len(fake.api()) == 8)
    vol = lambda c: ("vol", int(c[2]["volume_percent"])) if c[1] == "/me/player/volume" else (c[0], c[1])  # noqa: E731
    assert [vol(c) for c in fake.api()] == [
        ("vol", 0), ("POST", "/me/player/next"), ("vol", 30), ("vol", 60),  # dip out, skip, back in
        ("vol", 0), ("POST", "/me/player/previous"), ("vol", 30), ("vol", 60),
    ]
    assert fake.api()[1][2] == {"device_id": "dev-pc"}
    b.close()


def test_next_and_previous_need_spotify_music_that_is_playing(isolated_env: Path) -> None:
    from src.configuration.config import load_config
    from src.live.actions import run_action
    from src.live.hub import LiveHub
    from src.music.player_state import PlayerState
    from src.music.service import MusicService
    from src.sessions.store import SessionStore
    from tests.unit.music.test_music import FakeBackend

    sid, _ = build_demo_session(isolated_env / "sessions" / "demo" / "skip", isolated_env / "sessions.local.yaml")
    hub = LiveHub(SessionStore(load_config()))
    made: dict[str, FakeBackend] = {}
    music = MusicService(hub, {k: (lambda sink, k=k: made.setdefault(k, FakeBackend(sink, k))) for k in ("file", "spotify")})
    hub.activate(sid)
    with pytest.raises(MusicError) as err:
        run_action(hub, "music_next")
    assert err.value.code == "nothing_playing"
    run_action(hub, "music_play", "https://open.spotify.com/playlist/37i9dQZF1DX4sWSpwq3LiO")
    music.state = PlayerState.PLAYING  # the backend's "playing" event, played by hand
    run_action(hub, "music_next")
    run_action(hub, "music_prev")
    assert made["spotify"].calls[-2:] == [("skip", "next", 80), ("skip", "previous", 80)]
    music.track = Track("file", "x.wav", "x.wav")  # a file is one track
    with pytest.raises(MusicError) as err:
        run_action(hub, "music_next")
    assert err.value.code == "single_track"


def test_a_link_is_named_by_what_spotify_calls_it() -> None:
    fake = FakeSpotify()
    fake.bodies = {
        "GET /playlists/pl1": {"name": "Warm-up mix"},
        "GET /albums/al1": {"name": "Kind of Blue", "artists": [{"name": "Miles Davis"}]},
        "GET /artists/ar1": {"name": "Nina Simone"},
        "GET /tracks/tr1": {"name": "So What", "artists": [{"name": "Miles Davis"}, {"name": "John Coltrane"}, {"name": "x"}]},
    }
    c = client(fake)
    assert c.link_name("spotify:playlist:pl1") == "Warm-up mix"
    assert fake.api()[-1][2] == {"fields": "name"}  # a playlist is asked for its name only
    assert c.link_name("spotify:album:al1") == "Kind of Blue — Miles Davis"
    assert c.link_name("spotify:artist:ar1") == "Nina Simone"
    assert c.link_name("spotify:track:tr1") == "So What — Miles Davis, John Coltrane"
    fake.fail["GET /playlists/private"] = (404, {"error": {"status": 404, "message": "Not found."}})
    assert state_of(lambda: c.link_name("spotify:playlist:private")) == UNKNOWN


def test_names_are_fetched_once_cached_on_disk_and_never_block(tmp_path: Path) -> None:
    fake, arrived = FakeSpotify(), []
    fake.bodies = {"GET /playlists/pl1": {"name": "Warm-up mix"}}
    cache = tmp_path / "data" / "spotify-names.json"
    b = SpotifyBackend(lambda *e: None, client=client(fake), names_file=cache)
    b.on_names = lambda: arrived.append(1)
    assert b.name_of("spotify:playlist:pl1") == ""  # a miss answers at once: the caller shows the id label
    wait_for(lambda: arrived)
    assert b.name_of("spotify:playlist:pl1") == "Warm-up mix"
    assert [c[1] for c in fake.api()] == ["/playlists/pl1"]  # one lookup, however often it is asked
    assert json.loads(cache.read_text(encoding="utf-8")) == {"spotify:playlist:pl1": "Warm-up mix"}
    # a new backend (a restart) knows it without asking Spotify
    fake.calls.clear()
    again = SpotifyBackend(lambda *e: None, client=client(fake), names_file=cache)
    assert again.name_of("spotify:playlist:pl1") == "Warm-up mix" and fake.calls == []
    # a link Spotify will not name keeps the id label and is not asked again at once
    fake.fail["GET /playlists/private"] = (404, {"error": {"status": 404, "message": "Not found."}})
    assert b.name_of("spotify:playlist:private") == ""
    wait_for(lambda: not b._name_pending)
    n = len(fake.calls)
    assert b.name_of("spotify:playlist:private") == "" and len(fake.calls) == n
    # not connected: no lookup at all
    fake.calls.clear()
    off = SpotifyBackend(lambda *e: None, client=client(fake, env={}))
    assert off.name_of("spotify:playlist:pl1") == "" and fake.calls == []


def test_the_service_labels_by_name_once_known_and_keeps_the_track(isolated_env: Path) -> None:
    from src.configuration.config import load_config
    from src.live.hub import LiveHub
    from src.music.service import MusicService
    from src.sessions.store import SessionStore

    fake = FakeSpotify()
    hub = LiveHub(SessionStore(load_config()))
    music = MusicService(hub, {"spotify": lambda sink: SpotifyBackend(sink, client=client(fake))})
    uri = "spotify:playlist:4HufCBabcdef"
    assert music._spotify_label(uri) == "Spotify playlist 4HufCB"  # no name yet (not looked up in this fake)
    music.backends["spotify"]._names[uri] = "Warm-up mix"
    track = music._track("spotify", uri, False)
    assert track.label == "Warm-up mix"
    assert track == Track("spotify", uri, "Spotify playlist 4HufCB")  # the label is not part of what a track is
    music.track = Track("spotify", uri, "Spotify playlist 4HufCB")
    music._apply_names()
    assert music.track.label == "Warm-up mix"
