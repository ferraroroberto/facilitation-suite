"""Remote-control security contract: this app's redirect, replay and ticket behaviour.

The checks are the vendored behavioural ones in `_security_contract.py`, wired to the code this app
ships. Contract: docs/ratchets/safety/security-ratchet.md ("Safe remote control").

security-contract-exempt: replay: the app receives no webhook or signed delivery, so there is nothing to replay; its routes are pages and API calls from its own pages behind the pairing gate
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fleet_ratchets.security_contract import (
    assert_redirect_to_metadata_refused,
    assert_ticket_single_use,
)

from app.webapp.bind import BIND_STATE_ENV

PHONE = ("100.64.0.9", 5000)
PC = ("127.0.0.1", 50000)


def test_a_redirect_to_the_metadata_address_is_refused() -> None:
    from src.safe_outbound import OutboundRefused, fetch

    # The one door every outbound call of this app goes through (tests/api/security/test_outbound_routing.py
    # holds the callers to it): loopback is allowed for the first hop only, the redirect hop is under test.
    assert_redirect_to_metadata_refused(lambda url: fetch(url, allow_loopback=True), refused=OutboundRefused)


@pytest.fixture
def app(isolated_env: Path, monkeypatch: pytest.MonkeyPatch):
    from app.webapp.routers import settings as settings_router
    from app.webapp.server import create_app

    monkeypatch.setattr(settings_router, "cert_hostname", lambda: "pc.example.ts.net")
    monkeypatch.setenv(BIND_STATE_ENV, "tailnet")  # the server was started on the tailnet certificate
    return create_app()


def test_a_pairing_ticket_admits_one_phone(app) -> None:
    def mint() -> str:
        """The ticket the Settings card puts in the phone link, minted over this PC's own request."""
        with TestClient(app, client=PC, base_url="https://127.0.0.1:8449") as pc:
            link = pc.post("/api/settings/remote/token").json()["remote"]["link"]
        return link.split("pair=")[1]

    def redeem(ticket: str) -> bool:
        """Open the link the way the phone does, from a browser with no cookie yet; True when it paired."""
        with TestClient(app, client=PHONE, base_url="https://pc.example.ts.net:8449") as phone:
            return "fs_remote=" in phone.get(f"/remote?pair={ticket}").headers.get("set-cookie", "")

    assert_ticket_single_use(mint, redeem)
