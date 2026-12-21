"""The phone link's single-use tickets: random, short-lived, redeemed once, never the standing token."""

from __future__ import annotations

from fleet_ratchets.security_contract import assert_ticket_single_use

from app.webapp.pairing import MAX_LIVE, PairingTickets


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_a_ticket_opens_once() -> None:
    tickets = PairingTickets()
    assert_ticket_single_use(tickets.mint, tickets.redeem)
    assert tickets.redeem("") is False


def test_a_ticket_expires() -> None:
    clock = Clock()
    tickets = PairingTickets(ttl_s=60, clock=clock)
    ticket = tickets.mint()
    clock.now += 61
    assert tickets.redeem(ticket) is False


def test_the_card_shows_one_ticket_until_it_is_used_or_expires() -> None:
    clock = Clock()
    tickets = PairingTickets(ttl_s=60, clock=clock)
    shown = tickets.current()
    assert tickets.current() == shown
    assert tickets.redeem(shown) is True
    fresh = tickets.current()
    assert fresh != shown
    clock.now += 61
    assert tickets.current() != fresh


def test_clear_voids_every_ticket() -> None:
    tickets = PairingTickets()
    a, b = tickets.mint(), tickets.current()
    tickets.clear()
    assert tickets.redeem(a) is False and tickets.redeem(b) is False


def test_the_store_stays_capped() -> None:
    clock = Clock()
    tickets = PairingTickets(clock=clock)
    first = tickets.mint()
    for _ in range(MAX_LIVE + 3):
        clock.now += 1
        tickets.mint()
    assert tickets.redeem(first) is False  # the oldest made room
    assert len(tickets._live) <= MAX_LIVE  # noqa: SLF001 — the cap is the thing under test
