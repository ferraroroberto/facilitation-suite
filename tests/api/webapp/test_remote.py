"""The phone remote's gate (step 14): this PC always, other devices with the token."""

from __future__ import annotations

import socket
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.webapp.bind import BIND_STATE_ENV
from app.webapp.errors import is_local
from src import remote_bind
from tests.conftest import write_test_config

PHONE = ("100.64.0.9", 5000)


@pytest.fixture
def app(isolated_env: Path, monkeypatch: pytest.MonkeyPatch):
    from app.webapp.routers import settings as settings_router
    from app.webapp.server import create_app

    monkeypatch.setattr(settings_router, "cert_hostname", lambda: "pc.example.ts.net")
    monkeypatch.setenv(BIND_STATE_ENV, "tailnet")  # the server was started on the tailnet certificate
    return create_app()


def _link(app) -> str:
    with TestClient(app, client=("127.0.0.1", 50000), base_url="https://127.0.0.1:8449") as pc:
        body = pc.post("/api/settings/remote/token").json()["remote"]
    assert body["enabled"] and body["https"] and body["link"].startswith("https://pc.example.ts.net:")
    return body["link"]


def _token(app) -> str:
    _link(app)
    return app.state.config.remote.token


def test_this_pc_is_loopback_or_its_own_address() -> None:
    assert is_local({"client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8449)})
    assert is_local({"client": ("100.107.0.1", 1), "server": ("100.107.0.1", 8449)})  # the PC via its tailnet name
    assert not is_local({"client": ("100.64.0.9", 1), "server": ("100.107.0.1", 8449)})
    assert not is_local({"client": None, "server": None})


FORWARDING_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip", "x-forwarded-host", "cf-connecting-ip",
                      "true-client-ip", "tailscale-funnel-request", "tailscale-user-login")


def test_a_forwarded_request_is_never_this_pc() -> None:
    """A proxy or tunnel on this PC connects from loopback, so its relayed callers carry a forwarding header."""
    for name in FORWARDING_HEADERS:
        headers = [(b"host", b"127.0.0.1:8449"), (name.encode(), b"203.0.113.9")]
        assert not is_local({"client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8449), "headers": headers}), name
        assert not is_local({"client": ("100.107.0.1", 1), "server": ("100.107.0.1", 8449), "headers": headers}), name
    direct = [(b"host", b"127.0.0.1:8449"), (b"user-agent", b"browser")]
    assert is_local({"client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8449), "headers": direct})


def test_a_loopback_request_through_a_proxy_goes_through_the_token_gate(app) -> None:
    token = _token(app)
    with TestClient(app, client=("127.0.0.1", 50000), base_url="https://127.0.0.1:8449") as pc:
        assert pc.get("/api/settings").status_code == 200
        relayed = pc.get("/api/settings", headers={"x-forwarded-for": "203.0.113.9"})
        assert relayed.status_code == 401 and relayed.json()["error"]["code"] == "remote_token_required"
        paired = pc.get("/api/settings", headers={"x-forwarded-for": "203.0.113.9", "authorization": f"Bearer {token}"})
        assert paired.status_code == 200


def test_with_the_remote_off_other_devices_only_reach_the_open_pages(app) -> None:
    with TestClient(app, client=PHONE) as phone:
        r = phone.get("/api/live")
        assert r.status_code == 401 and r.json()["error"]["code"] == "remote_off"
        assert phone.get("/remote").status_code == 200  # tells the phone how to pair
        assert phone.get("/healthz").status_code == 200
        assert phone.get("/static/js/remote.js").status_code == 200
        assert phone.get("/").status_code == 401
        assert phone.post("/api/actions/next").status_code == 401
        with pytest.raises(WebSocketDisconnect) as closed, phone.websocket_connect("/ws?role=remote"):
            pass
        assert closed.value.code == 4401


def test_the_live_socket_refuses_a_stack_without_the_gate() -> None:
    """The route checks the caller itself, so mounting it without ``RemoteAuth`` never opens a socket."""
    from fastapi import FastAPI

    from app.webapp.routers import live

    bare = FastAPI()
    bare.include_router(live.router)
    with TestClient(bare) as client:
        with pytest.raises(WebSocketDisconnect) as closed, client.websocket_connect("/ws"):
            pass
    assert closed.value.code == 4401


def test_every_answer_carries_the_hardening_headers(app) -> None:
    """A page, a static file, a 404 and a refusal for an unpaired phone all say: never framed, never sniffed."""
    with TestClient(app, client=("127.0.0.1", 50000), base_url="https://127.0.0.1:8449") as pc, TestClient(app, client=PHONE) as phone:
        answers = [pc.get("/"), pc.get("/static/js/remote.js"), pc.get("/api/nowhere"), phone.get("/api/live")]
    assert [a.status_code for a in answers][-1] == 401
    for answer in answers:
        assert answer.headers["x-content-type-options"] == "nosniff", answer.url
        assert answer.headers["x-frame-options"] == "DENY", answer.url
        assert answer.headers["content-security-policy"] == "frame-ancestors 'none'", answer.url
        assert answer.headers["referrer-policy"] == "no-referrer", answer.url


def test_the_pairing_link_pairs_the_phone_by_cookie(app) -> None:
    link = _link(app)
    token = app.state.config.remote.token
    assert token not in link and "token=" not in link  # the link never carries the standing credential
    ticket = link.split("pair=")[1]
    with TestClient(app, client=PHONE, base_url="https://pc.example.ts.net:8449") as phone:
        assert phone.get("/api/live?token=nope").json()["error"]["code"] == "remote_token_required"
        r = phone.get(f"/remote?pair={ticket}")
        cookie = r.headers["set-cookie"]
        assert "fs_remote=" in cookie and "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Secure" in cookie
        # from now on the cookie alone is enough — pages, API and the WebSocket
        assert phone.get("/api/live").status_code == 200
        assert phone.get("/").status_code == 200
        with phone.websocket_connect("/ws?role=remote", headers={"cookie": f"fs_remote={token}"}) as ws:  # as a browser sends it
            assert ws.receive_json()["type"] in ("plan", "state")
    with TestClient(app, client=PHONE) as other:
        assert other.get("/api/live", headers={"Authorization": f"Bearer {token}"}).status_code == 200
        assert other.get("/api/live", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_the_pairing_ticket_pairs_once_and_the_token_in_a_url_pairs_nothing(app) -> None:
    link = _link(app)
    token = app.state.config.remote.token
    ticket = link.split("pair=")[1]
    with TestClient(app, client=PHONE, base_url="https://pc.example.ts.net:8449") as phone:
        for url in (f"/remote?token={token}", f"/api/live?token={token}", f"/api/live?pair={ticket}"):
            r = phone.get(url)
            assert "set-cookie" not in r.headers, url
        assert phone.get("/api/live").status_code == 401
        assert "fs_remote=" in phone.get(f"/remote?pair={ticket}").headers["set-cookie"]
    with TestClient(app, client=PHONE, base_url="https://pc.example.ts.net:8449") as again:
        assert "set-cookie" not in again.get(f"/remote?pair={ticket}").headers  # spent
        assert again.get("/api/live").status_code == 401


def test_a_new_token_voids_the_ticket_on_the_card(app) -> None:
    old = _link(app).split("pair=")[1]
    new = _link(app).split("pair=")[1]
    assert old != new
    with TestClient(app, client=PHONE, base_url="https://pc.example.ts.net:8449") as phone:
        assert "set-cookie" not in phone.get(f"/remote?pair={old}").headers
        assert "fs_remote=" in phone.get(f"/remote?pair={new}").headers["set-cookie"]


def test_the_phone_cannot_manage_the_remote_or_the_pc(app) -> None:
    token = _token(app)
    auth = {"Authorization": f"Bearer {token}"}
    with TestClient(app, client=PHONE, base_url="https://pc.example.ts.net:8449") as phone:
        body = phone.get("/api/settings", headers=auth).json()["remote"]
        assert body["enabled"] and body["link"] is None  # the link is shown on the PC only
        assert phone.post("/api/settings/remote/token", headers=auth).json()["error"]["code"] == "local_only"
        assert phone.post("/api/pick", json={"kind": "pptx"}, headers=auth).json()["error"]["code"] == "local_only"
        quiz = phone.post("/api/sessions/any/quiz-import", json={"path": "C:/quiz.xlsx"}, headers=auth)
        assert quiz.json()["error"]["code"] == "local_only"
        assert phone.post("/api/chat/messages", json={"messages": []}, headers=auth).json()["error"]["code"] == "local_only"


def test_the_phone_cannot_name_a_file_or_folder_on_the_pc(app, tmp_path) -> None:
    token = _token(app)
    auth = {"Authorization": f"Bearer {token}"}
    with TestClient(app, client=("127.0.0.1", 50000)) as pc:
        sid = pc.post("/api/sessions", json={"title": "Probe", "workshop": "w"}).json()["id"]
    elsewhere = str(tmp_path / "elsewhere")
    refused = {
        "add": ("/api/sessions/add", {"path": elsewhere}),
        "create elsewhere": ("/api/sessions", {"title": "P2", "workshop": "w", "root": elsewhere}),
        "music": (f"/api/sessions/{sid}/audio", {"path": elsewhere}),
        "roster": (f"/api/sessions/{sid}/roster", {"path": elsewhere}),
        "reconcile": (f"/api/sessions/{sid}/reconcile", {"path": elsewhere}),
        "open": (f"/api/sessions/{sid}/open", {"what": "folder"}),
    }
    with TestClient(app, client=PHONE, base_url="https://pc.example.ts.net:8449") as phone:
        for name, (path, body) in refused.items():
            assert phone.post(path, json=body, headers=auth).json()["error"]["code"] == "local_only", name
        # a session under the session root is still the phone's to create
        assert phone.post("/api/sessions", json={"title": "P3", "workshop": "w"}, headers=auth).status_code == 201
    assert not (tmp_path / "elsewhere").exists()


def test_a_page_of_another_site_cannot_act_on_this_pc(app) -> None:
    own = {"origin": "https://127.0.0.1:8449"}
    other = {"origin": "https://elsewhere.example"}
    with TestClient(app, client=("127.0.0.1", 50000), base_url="https://127.0.0.1:8449") as pc:
        refused = pc.post("/api/actions/blackout", headers=other)
        assert refused.status_code == 403 and refused.json()["error"]["code"] == "foreign_origin"
        assert pc.post("/api/actions/blackout", headers={"origin": "null"}).status_code == 403
        # the app's own pages, and callers that are not a browser page (Stream Deck, scripts), still act
        assert pc.post("/api/actions/blackout", headers=own).json()["error"]["code"] == "not_live"
        assert pc.post("/api/actions/blackout").json()["error"]["code"] == "not_live"
        assert pc.get("/api/live", headers=other).status_code == 200  # a read the browser never hands to that page
        with pytest.raises(WebSocketDisconnect) as closed, pc.websocket_connect("/ws?role=app", headers=other):
            pass
        assert closed.value.code == 4403
        # the test client always says "testserver" for a socket; a browser sends the address it opened
        with pc.websocket_connect("/ws?role=app", headers={**own, "host": "127.0.0.1:8449"}) as ws:
            assert ws.receive_json()["type"] in ("plan", "state")


def test_this_pc_is_reached_only_under_its_own_names(app) -> None:
    def asked_for(host: str) -> dict[str, object]:
        return {"client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8456), "headers": [(b"host", host.encode())]}

    for host in ("127.0.0.1:8456", "[::1]:8449", "LOCALHOST:8456", f"{socket.gethostname()}:8449", "100.107.0.1:8449"):
        assert is_local(asked_for(host)), host
    assert not is_local(asked_for("elsewhere.example:8456"))
    assert not is_local(asked_for(""))

    other = "http://elsewhere.example:8456"
    with TestClient(app, client=("127.0.0.1", 50000), base_url=other) as caller:
        refused = caller.get("/api/sessions")
        assert refused.status_code == 401 and refused.json()["error"]["code"] == "remote_off"
        assert caller.post("/api/actions/blackout", headers={"origin": other}).status_code == 401
        assert caller.get("/healthz").status_code == 200  # the open pages stay open
        with pytest.raises(WebSocketDisconnect) as closed, caller.websocket_connect(
                "/ws?role=app", headers={"origin": other, "host": "elsewhere.example:8456"}):
            pass
        assert closed.value.code == 4401
        token = _token(app)
        assert caller.get("/api/sessions", headers={"authorization": f"Bearer {token}"}).status_code == 200
    with TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8456") as pc:
        assert pc.get("/api/sessions").status_code == 200


def test_a_new_link_unpairs_and_off_locks_out(app) -> None:
    old = _token(app)
    new = _token(app)
    assert old != new
    with TestClient(app, client=PHONE) as phone:
        assert phone.get("/api/live", headers={"Authorization": f"Bearer {old}"}).status_code == 401
        assert phone.get("/api/live", headers={"Authorization": f"Bearer {new}"}).status_code == 200
    with TestClient(app, client=("127.0.0.1", 50000)) as pc:
        assert pc.delete("/api/settings/remote/token").json()["remote"] == {**pc.get("/api/settings").json()["remote"], "enabled": False}
    with TestClient(app, client=PHONE) as phone:
        r = phone.get("/api/live", headers={"Authorization": f"Bearer {new}"})
        assert r.status_code == 401 and r.json()["error"]["code"] == "remote_off"


def test_a_server_that_listens_on_this_pc_only_offers_no_link_and_asks_for_a_restart(
        isolated_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Started with no phone link, the server is on loopback: making the link cannot reach a
    phone until the tray restarts, so the payload says so instead of handing out a dead link."""
    from app.webapp.routers import settings as settings_router
    from app.webapp.server import create_app

    monkeypatch.setattr(settings_router, "cert_hostname", lambda: "pc.example.ts.net")  # a cert on disk…
    monkeypatch.setenv(BIND_STATE_ENV, "no-password")  # …but this server was started without a link
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as pc:
        before = pc.get("/api/settings").json()["remote"]
        assert before["enabled"] is False and before["restart_needed"] is False
        assert before["hint"] == remote_bind.hint("no-password")
        body = pc.post("/api/settings/remote/token").json()["remote"]
        assert body["enabled"] and body["https"] is False and body["link"] is None
        assert body["restart_needed"] is True and body["bind_state"] == "no-password"
        assert body["base_url"].startswith("http://127.0.0.1:")


def test_a_server_not_started_through_the_bind_rule_says_unknown(isolated_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.webapp.server import create_app

    monkeypatch.delenv(BIND_STATE_ENV, raising=False)
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as pc:
        body = pc.post("/api/settings/remote/token").json()["remote"]
        assert body["bind_state"] == "unknown" and body["hint"] == "" and body["restart_needed"] is False
        assert body["https"] is False and body["link"] is None


def test_a_self_signed_server_gives_the_link_on_this_pcs_address(isolated_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.webapp.routers import settings as settings_router
    from app.webapp.server import create_app

    monkeypatch.setattr(settings_router, "cert_hostname", lambda: None)  # the leaf names no tailnet host
    monkeypatch.setattr(settings_router, "lan_address", lambda: "192.168.1.20")
    monkeypatch.setenv(BIND_STATE_ENV, "self-signed")
    with TestClient(create_app(), client=("127.0.0.1", 50000), base_url="https://127.0.0.1:8449") as pc:
        body = pc.post("/api/settings/remote/token").json()["remote"]
        assert body["https"] is True and body["restart_needed"] is False
        assert body["link"].startswith("https://192.168.1.20:8449/remote?pair=")
        assert body["hint"] == remote_bind.hint("self-signed")
        assert pc.delete("/api/settings/remote/token").json()["remote"]["restart_needed"] is True  # the link is gone, the server still listens


def test_remote_access_off_keeps_the_card_on_this_pc(isolated_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``remote_access: false`` is this PC only whatever else is set: the remote block reports why."""
    from app.webapp.server import create_app

    write_test_config(isolated_env / "config.json", session_root=str(isolated_env / "sessions"), remote_access=False)
    monkeypatch.setenv(BIND_STATE_ENV, "off")
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as pc:
        body = pc.get("/api/settings").json()
        assert body["remote"]["bind_state"] == "off" and body["remote"]["link"] is None
        remote = next(f for f in body["features"] if f["key"] == "remote")
        assert remote["available"] is False and "remote_access" in remote["reason"]


def test_this_pc_is_the_loopback_family_and_everyone_else_signs_in() -> None:
    for host in ("127.0.0.1", "127.0.0.2", "::1", "::ffff:127.0.0.1"):
        assert is_local({"client": (host, 1), "server": ("192.168.1.20", 8449)}), host
    for host in ("192.168.1.30", "100.64.0.9", "fe80::1", "", "localhost", "not-an-address"):
        assert not is_local({"client": (host, 1), "server": ("192.168.1.20", 8449)}), host


def test_the_request_log_never_shows_the_token() -> None:
    import logging

    from app.webapp.auth import RedactTokens

    rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                            ("100.64.0.9:5000", "GET", "/remote?token=s3cret-Value_1&x=1", "1.1", 200), None)
    RedactTokens().filter(rec)
    assert "s3cret" not in rec.getMessage() and "/remote?token=<redacted>&x=1" in rec.getMessage()
    assert isinstance(rec.args, tuple) and len(rec.args) == 5  # uvicorn's access formatter unpacks all five
    assert rec.args[2] == "/remote?token=<redacted>&x=1"


def test_the_local_page_still_offers_the_tailnet_pairing_link(isolated_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A page on the local listener (plain HTTP on this PC) builds the link for the phone: the
    tailnet HTTPS URL on the main port, never the page's own ``http://127.0.0.1:<local_port>``."""
    from app.webapp.routers import settings as settings_router
    from app.webapp.server import create_app

    with socket.socket() as probe:  # a free port: the listener really binds it, never the live :8456
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    monkeypatch.setattr(settings_router, "cert_hostname", lambda: "pc.example.ts.net")
    monkeypatch.setenv(BIND_STATE_ENV, "tailnet")
    write_test_config(isolated_env / "config.json", session_root=str(isolated_env / "sessions"), local_port=port)
    with TestClient(create_app(), client=("127.0.0.1", 50000), base_url=f"http://127.0.0.1:{port}") as pc:
        body = pc.post("/api/settings/remote/token").json()["remote"]
        assert body["https"] is True
        assert body["base_url"] == "https://pc.example.ts.net:8449"
        assert body["link"].startswith("https://pc.example.ts.net:8449/remote?pair=")
