"""Single-use pairing tickets for the phone link.

A link cannot carry a header, and the remote token is a standing credential, so the link
carries a ticket instead: random, short-lived and redeemed once. Opening it on the phone
trades the ticket for the pairing cookie (``auth.RemoteAuth``); the token itself never
appears in a URL. Tickets live in memory, so a restart voids the ones not yet used.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections.abc import Callable
from typing import Optional

TICKET_TTL_S = 15 * 60  # long enough to send the link to the phone, short enough to be of no use later
MAX_LIVE = 8  # a hard cap: minting never grows the store without bound


def _key(ticket: str) -> str:
    return hashlib.sha256(ticket.encode()).hexdigest()


class PairingTickets:
    def __init__(self, ttl_s: float = TICKET_TTL_S, clock: Callable[[], float] = time.monotonic) -> None:
        self._ttl = ttl_s
        self._clock = clock
        self._lock = threading.Lock()
        self._live: dict[str, float] = {}  # sha256 of the ticket -> its expiry
        self._shown: Optional[str] = None  # the ticket the Settings card shows

    def _sweep(self, now: float) -> None:
        for k in [k for k, exp in self._live.items() if exp <= now]:
            del self._live[k]

    def _mint_locked(self, now: float) -> str:
        self._sweep(now)
        while len(self._live) >= MAX_LIVE:
            del self._live[min(self._live, key=self._live.__getitem__)]
        ticket = secrets.token_urlsafe(24)
        self._live[_key(ticket)] = now + self._ttl
        return ticket

    def mint(self) -> str:
        """A fresh ticket; the oldest live one is dropped when the cap is reached."""
        with self._lock:
            return self._mint_locked(self._clock())

    def current(self) -> str:
        """The ticket the Settings card shows: the same one until it is used or expires, so reading
        the settings again does not mint a ticket each time."""
        with self._lock:
            now = self._clock()
            self._sweep(now)
            if self._shown is not None and _key(self._shown) in self._live:
                return self._shown
            self._shown = self._mint_locked(now)
            return self._shown

    def redeem(self, ticket: str) -> bool:
        """True once per ticket, and only inside its lifetime."""
        if not ticket:
            return False
        with self._lock:
            self._sweep(self._clock())
            return self._live.pop(_key(ticket), None) is not None

    def clear(self) -> None:
        """Void every ticket (a new token, or the remote switched off)."""
        with self._lock:
            self._live.clear()
            self._shown = None
