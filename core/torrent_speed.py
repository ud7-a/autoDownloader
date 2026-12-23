"""How fast torrents come on this internet connection, and which releases are slow.

What is known is kept per connection (network()): the phone's hotspot has a normal
speed of its own. usual() is the middle one of its last finished torrents. A release
is slow here when it comes at under SLICE of that (is_slow); expect() says so before
a download, from how releases about as well shared did here, or this very one.
"""

import datetime
import hashlib
import os
import sys
import threading
import time

from utils.app_log import get as _get_log
from utils.config import app_settings, config_lock

_log = _get_log(__name__)

SLICE = 1 / 4                # of the usual speed: under it, a release is slow
NEEDED = 3                   # finished torrents before there is a usual speed to compare with
KEPT = 8                     # speeds kept per connection
SEEN = 40                    # releases kept per connection
SEEN_DAYS = 60               # and for how long; who shares a release changes
NETWORKS = 6                 # connections kept
SWITCHING = 60               # seconds another release needs to be found and to get going
FAST, MEDIUM, SLOW = "fast", "medium speed", "slow"
STORE = "torrent_networks"

_known = [None, 0.0]         # the connection, and when it was looked at
_LOOK_EVERY = 60


def _gateway():
    """The router's address on the wire (its MAC), or the adapter's name when there
    is none to ask (a VPN). '' when Windows can't tell. Nothing leaves this network."""
    import ctypes
    import socket
    from ctypes import wintypes
    api = ctypes.windll.iphlpapi
    route = (wintypes.DWORD * 14)()              # MIB_IPFORWARDROW
    out = int.from_bytes(socket.inet_aton("8.8.8.8"), "little")
    if api.GetBestRoute(wintypes.DWORD(out), wintypes.DWORD(0), ctypes.byref(route)) != 0:
        return ""
    hop, index = route[3], route[4]
    mac, size = (ctypes.c_ubyte * 8)(), wintypes.ULONG(8)
    if api.SendARP(wintypes.DWORD(hop), wintypes.DWORD(0), ctypes.byref(mac), ctypes.byref(size)) == 0 and size.value:
        return bytes(mac[:size.value]).hex()
    try:
        return "adapter " + socket.if_indextoname(index)
    except OSError:
        return ""


def network(look=False):
    """This internet connection's name in the settings (a hash: the router's address
    isn't kept), or ''. look: check again when the last look is a minute old. It can
    take seconds with a router that doesn't answer, so never from the window."""
    fixed = os.environ.get("AED_NETWORK")        # tests
    if fixed is not None:
        return fixed
    if _known[0] is None or (look and time.monotonic() - _known[1] > _LOOK_EVERY):
        found = ""
        if sys.platform == "win32":
            try:
                found = _gateway()
            except Exception:
                _log.exception("Couldn't tell which network this is")
        _known[:] = [hashlib.sha256(found.encode()).hexdigest()[:12] if found else "", time.monotonic()]
    return _known[0]


def _book(create=False):
    """What is known about this connection: {"speeds": [bytes/s], "seen": [[seeders,
    slow, hash, day]]}. config_lock is held. The speeds from before connections were
    told apart are the first one's."""
    every = app_settings.get(STORE)
    if not isinstance(every, dict):
        every = {}
    name = network()
    book = every.get(name)
    if not isinstance(book, dict):
        book = {"speeds": [] if every else list(app_settings.get("torrent_speeds") or []), "seen": []}
    if create:
        every = {k: v for k, v in every.items() if k != name}
        every[name] = book                       # the last used one last
        app_settings[STORE] = dict(list(every.items())[-NETWORKS:])
    return book


def usual():
    """The usual speed here in bytes per second (a torrent's with the whole connection
    to itself), or 0."""
    from core.release_names import usual_speed
    with config_lock:
        return usual_speed(_book().get("speeds"))


def normal():
    """usual(), once enough torrents have finished here to judge others by it."""
    with config_lock:
        enough = len(_book().get("speeds") or ()) >= NEEDED
    return usual() if enough and network() else 0


def note(speed):
    """A torrent finished: the connection brought `speed` meanwhile."""
    from utils.config import save_config
    with config_lock:
        book = _book(create=True)
        book["speeds"] = [*(book.get("speeds") or []), round(speed)][-KEPT:]
        save_config()


def _today():
    return datetime.date.today().toordinal()


def remember(release, slow):
    """How a release did here, for expect()."""
    from utils.config import save_config
    key = (release.get("hash") or release.get("title") or "")[:12].lower()
    with config_lock:
        book = _book(create=True)
        seen = [s for s in book.get("seen") or [] if s[2] != key]      # a pack's episodes count once
        book["seen"] = [*seen, [int(release.get("seeders") or 0), bool(slow), key, _today()]][-SEEN:]
        save_config()


def expect(release):
    """FAST, MEDIUM or SLOW: how a release will come here. As it did before; else as
    those shared by about as many people did (half to twice); else by how many."""
    n = int(release.get("seeders") or 0)
    key = (release.get("hash") or release.get("title") or "")[:12].lower()
    with config_lock:
        seen = [s for s in _book().get("seen") or [] if _today() - s[3] <= SEEN_DAYS]
    own = next((s for s in reversed(seen) if key and s[2] == key), None)
    if own:
        return SLOW if own[1] else FAST
    alike = [s[1] for s in seen if n <= 2 * s[0] and s[0] <= 2 * n][-7:]
    if len(alike) >= 3:
        return SLOW if 2 * sum(alike) > len(alike) else FAST if not any(alike) else MEDIUM
    return FAST if n >= 50 else MEDIUM if n >= 10 else SLOW


def is_slow(speed, normal_speed, going, share, part=1):
    """Is a release coming at `speed` slow here? `share` episodes are downloading (`part`
    of them from this one), all of them together at `going`. While they fill the
    connection each one's part of it is what counts; with room to spare, a slow one has
    only itself to blame."""
    full = going >= normal_speed / 2
    return speed < normal_speed * SLICE * (part / share if full else 1)


def sooner_elsewhere(speed, left, whole, normal_speed, share, part=1):
    """Would another release, all `whole` bytes of it, be here before the `left` bytes of
    this one at `speed`?"""
    return speed <= 0 or left / speed > SWITCHING + whole * share / (part * normal_speed)


_lock = threading.Lock()
_rates = {}                  # {a torrent downloading: its speed now}


def going(who, rate):
    """Note the speed of `who` (None: it ended). All of them together."""
    with _lock:
        if rate is None:
            _rates.pop(who, None)
        else:
            _rates[who] = rate
        return sum(_rates.values())
