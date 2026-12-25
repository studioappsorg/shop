"""Keep webhooks off the server's own network.

A webhook is an address someone types in, and Shop then calls it from the server.
Without a check, an account owner could point one at the server itself or the local network
(a database admin page, a cloud metadata address) and read the answers through "Test".
On its own install the server is the owner's, and Ledger or a report maker may well be on the same
one, so private addresses are allowed. Behind StudioHub, which other businesses may share, webhooks
only go to public internet addresses. SHOP_ALLOW_PRIVATE_WEBHOOKS=1 or 0 says otherwise.
Link-local addresses, where cloud servers keep their own secrets, are never allowed.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlsplit

from . import hubevents


class BlockedAddress(Exception):
    pass


def _allowed() -> bool:
    said = os.environ.get("SHOP_ALLOW_PRIVATE_WEBHOOKS", "")
    return said == "1" if said else not hubevents.enabled


def _private(ip: str) -> bool:
    """An address that mustn't be called."""
    addr = ipaddress.ip_address(ip.split("%")[0])
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    if addr.is_link_local or addr.is_multicast or addr.is_unspecified or str(addr) == "fd00:ec2::254":
        return True
    return not _allowed() and not addr.is_global


def check_literal(url: str) -> None:
    """When a webhook is added: refuse localhost and private IP addresses written out."""
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    if not _allowed() and (host in ("localhost",) or host.endswith((".localhost", ".local", ".internal"))):
        raise BlockedAddress(host)
    try:
        if _private(host):
            raise BlockedAddress(host)
    except ValueError:
        pass  # a name, not an address


def check_resolved(url: str) -> None:
    """Just before calling: every address the name points at must be public. A name that
    won't resolve is left to fail on its own."""
    check_literal(url)
    parts = urlsplit(url)
    try:
        infos = socket.getaddrinfo(parts.hostname or "", parts.port or 443, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        return
    for info in infos:
        if _private(str(info[4][0])):
            raise BlockedAddress(parts.hostname or "")
