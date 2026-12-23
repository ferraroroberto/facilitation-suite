"""Outbound calls to this PC's own services go through `safe_outbound`, and keep their error reporting.

A throwaway loopback server answers each probe with the status the case needs, so the real helper
(address check, pinned connection) runs end to end, not a fake of it.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from scripts import standalone_restart
from scripts.demos import room_polls_demo
from src.music.spotify import urllib_http
from src.quiz import reach
from src.web import tunnel


class _Server:
    """Answers every GET and POST with `status` and `body`, remembering the last request line."""

    def __init__(self) -> None:
        self.status = 200
        self.body: bytes = b"{}"
        self.last: str = ""
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self) -> None:
                outer.last = f"{self.command} {self.path}"
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                self.send_response(outer.status)
                self.send_header("Content-Length", str(len(outer.body)))
                self.end_headers()
                self.wfile.write(outer.body)

            do_GET = do_POST = _answer

            def log_message(self, *args: Any) -> None:  # keep pytest output quiet
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = int(self.httpd.server_address[1])
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def reply(self, status: int, body: Any) -> None:
        self.status = status
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"


@pytest.fixture()
def server() -> Iterator[_Server]:
    srv = _Server()
    yield srv
    srv.httpd.shutdown()
    srv.httpd.server_close()


def _free_port() -> int:
    srv = _Server()
    port = srv.port
    srv.httpd.shutdown()
    srv.httpd.server_close()
    return port


def test_tunnel_ready_tells_connected_from_no_edge_from_down(server: _Server, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tunnel, "METRICS_PORT", server.port)
    server.reply(200, {"readyConnections": 1})
    assert tunnel.ready() is None
    server.reply(200, {"readyConnections": 0})
    assert "no connection to Cloudflare" in (tunnel.ready() or "")
    server.reply(503, {})
    assert "HTTP 503" in (tunnel.ready() or "")
    monkeypatch.setattr(tunnel, "METRICS_PORT", _free_port())
    assert "is not running" in (tunnel.ready() or "")


def test_the_player_ping_tells_a_pong_from_another_answer_from_nothing(server: _Server) -> None:
    server.reply(200, {"ok": True})
    assert reach.ping_local(server.port) is None
    assert server.last == f"GET {reach.PING_PATH}"
    server.reply(200, {"ok": False})
    assert reach.ping_local(server.port) == "answered HTTP 200"
    server.reply(500, {})
    assert reach.ping_local(server.port) == "answered HTTP 500"
    assert reach.ping_local(_free_port())  # nothing listens: a reason, not an exception


def test_the_served_build_is_read_only_from_a_good_answer(server: _Server) -> None:
    server.reply(200, {"app": standalone_restart.APP_ID, "git_sha": "abc1234"})
    assert standalone_restart._served_sha(server.base + "/api/version") == "abc1234"
    server.reply(200, {"app": "another-app", "git_sha": "abc1234"})
    assert standalone_restart._served_sha(server.base + "/api/version") is None
    server.reply(500, {"app": standalone_restart.APP_ID, "git_sha": "abc1234"})
    assert standalone_restart._served_sha(server.base + "/api/version") is None
    assert standalone_restart._served_sha(f"http://127.0.0.1:{_free_port()}/api/version") is None


def test_the_demo_loader_gets_an_error_status_with_its_body(server: _Server) -> None:
    server.reply(409, {"detail": "exists"})
    assert room_polls_demo._call(server.base, "POST", "/api/sessions", {"title": "t"}) == (409, {"detail": "exists"})
    server.reply(201, {"id": "s1"})
    assert room_polls_demo._call(server.base, "GET", "/api/sessions") == (201, {"id": "s1"})


def test_spotify_http_never_reaches_this_pc(server: _Server) -> None:
    """The Spotify transport is for public hosts: a loopback address is refused, as an OSError the client reports."""
    with pytest.raises(OSError, match="loopback"):
        urllib_http("GET", server.base + "/v1/me", {}, None)
    assert server.last == ""
