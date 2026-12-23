"""The one JSON error envelope: ``{"error": {"code", "message", "detail"?}}``."""

from __future__ import annotations

import functools
import ipaddress
import socket
from typing import Any, Optional
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from src.core.errors import DomainError
from src.local_caller import forwarded_by_proxy, is_local_caller
from src.web.certs import cert_hostname


class AppError(DomainError):
    """An error raised by the webapp itself (a route's own check); the domain
    modules raise their own ``DomainError`` subclasses. Both render the same."""


def error_response(status: int, code: str, message: str, detail: Optional[Any] = None) -> JSONResponse:
    body: dict[str, Any] = {"code": code, "message": message}
    if detail is not None:
        body["detail"] = detail
    return JSONResponse({"error": body}, status_code=status)


@functools.lru_cache(maxsize=1)
def this_pc_names() -> frozenset[str]:
    """The host names this PC answers to: ``localhost``, its own name and the
    tailnet name on its certificate. Read once: the certificate's name only
    changes with a new certificate, which needs a restart to be served anyway."""
    names = {"localhost", socket.gethostname(), cert_hostname() or ""}
    return frozenset(n.lower().rstrip(".") for n in names if n)


def names_this_pc(host: str) -> bool:
    """A ``Host`` header that names this PC: an IP address or one of :func:`this_pc_names`."""
    name = (urlsplit("//" + host).hostname or "").rstrip(".")
    if not name:
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return name in this_pc_names()


def host_header(scope: Any) -> Optional[str]:
    """The ``Host`` the caller asked for, ``None`` when it sent none."""
    for key, value in scope.get("headers") or []:
        if key.lower() == b"host":
            return value.decode("latin-1")
    return None


def is_local(scope: Any) -> bool:
    """The caller is this PC: a loopback peer, or a connection whose two ends are the
    same address (this PC opening its own tailnet name — the address it was
    reached on is the address it came from). A phone never shares the PC's IP.

    Either way a request a reverse proxy or tunnel forwarded is not this PC: such a
    proxy on this machine connects from loopback too, so the peer address alone would
    admit every caller it relays (``src.local_caller``). The same-address rule is the
    one local rule this app adds on top of the helper.

    The connection alone is not enough: the ``Host`` it asked for must name this
    PC too. A request that reached this PC under some other name was not made
    by this app's own pages, so it goes through the token gate like any device."""
    client = scope.get("client") or ("", 0)
    server = scope.get("server") or ("", 0)
    headers = Headers(raw=list(scope.get("headers") or []))
    own_address = bool(client[0]) and client[0] == server[0] and not forwarded_by_proxy(headers)
    if not (is_local_caller(client[0], headers) or own_address):
        return False
    host = host_header(scope)
    return host is None or names_this_pc(host)


def require_local(request: Any, message: str) -> None:
    """403 ``local_only`` unless the caller is on this PC."""
    if not is_local(request.scope):
        raise AppError(403, "local_only", message)
