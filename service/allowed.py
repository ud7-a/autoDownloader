"""Which addresses the service will open.

Anyone can register and send a watchlist, and the service opens the addresses in
it. So it opens the supported anime sites only, also after a redirect, and never
an address inside the host's own network.
"""
import functools
import ipaddress
import os
import socket
from urllib.parse import urlsplit

SITES = ("witanime.site", "witanime.life", "witanime.net", "animerco.org")


class Blocked(ValueError):
    pass


def sites():
    """The supported sites, and the ones the host adds when a site moves:
    AED_ALLOWED_SITES="witanime.example, other.example"."""
    more = os.environ.get("AED_ALLOWED_SITES", "").lower().split(",")
    return SITES + tuple(s.strip().strip(".") for s in more if s.strip().strip("."))


def allowed(url):
    """`url` is a page of a supported site."""
    try:
        parts = urlsplit((url or "").strip())
        host, port = (parts.hostname or "").rstrip("."), parts.port
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or parts.username or parts.password:
        return False
    if port not in (None, 80, 443):
        return False
    return any(host == site or host.endswith("." + site) for site in sites())


@functools.lru_cache(maxsize=256)
def public_host(host):
    """Every address `host` has is on the internet, not in a private network."""
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, None)}
        return bool(found) and all(ipaddress.ip_address(a.split("%")[0]).is_global for a in found)
    except (OSError, ValueError):
        return False


def check(url):
    """Raise Blocked unless the service may open `url` itself."""
    if not allowed(url):
        raise Blocked("not a page of a supported site")
    if not public_host(urlsplit(url).hostname):
        raise Blocked("the site's address is not on the internet")
