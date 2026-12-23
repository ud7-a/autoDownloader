"""Test package bootstrap.

Redirects the app's data directory to a throwaway temp folder BEFORE any app module
is imported, so tests can never read or overwrite the real config, history database
or browser profile under C:\\Auto Episodes Downloader.

This runs first because `unittest discover` imports the package before its modules.
"""

import os
import tempfile

_ISOLATED_DIR = os.path.join(tempfile.gettempdir(), "AutoEpisodesDownloader-tests")
os.makedirs(_ISOLATED_DIR, exist_ok=True)
os.environ["AED_APP_DIR"] = _ISOLATED_DIR
# The keyboard shortcuts live in the user's Start menu: tests get their own
# folder, so they never read -- let alone write -- the real ones (utils/shortcut.py).
_SHORTCUT_DIR = os.path.join(_ISOLATED_DIR, "shortcuts")
os.makedirs(_SHORTCUT_DIR, exist_ok=True)
os.environ["AED_SHORTCUT_DIR"] = _SHORTCUT_DIR
# mpv's resume files: libmpv keeps them in %LOCALAPPDATA%\mpv\watch_later
# (utils/library_scan.py); tests get an empty folder instead of the user's.
_MPV_STATE_DIR = os.path.join(_ISOLATED_DIR, "mpv-state")
os.makedirs(_MPV_STATE_DIR, exist_ok=True)
os.environ["AED_MPV_STATE_DIR"] = _MPV_STATE_DIR
# The next-season check finds mpv.net on its own timer (ui/next_season.py), which
# would read the user's progress log and put the app's scripts in their mpv.net
# folder: a window a test leaves running never looks.
os.environ["AED_NO_MPVNET_LOOKUP"] = "1"
# Search loads this season's anime from AniList the first time it shows
# (ui/search_tab.show_browse): tests ask for it themselves, with a fake answer.
os.environ["AED_NO_AUTO_BROWSE"] = "1"
# Tests' videos are made up: mpv.net isn't asked for the sound of one unless a
# test says so (utils/sub_timing.listen).
os.environ["AED_NO_LISTENING"] = "1"
# One internet connection for every test, whatever this PC is on (core/torrent_speed.py).
os.environ["AED_NETWORK"] = "tests"


# No test reaches the internet. A connection or name lookup for anything but this
# machine fails at once, and is recorded: app code often catches network errors
# (a check that fails just keeps the old state), so the run's last test module
# (test_zz_no_network.py) fails the run if anything tried. A leaked window timer
# once had test runs quietly asking the real AniList.
import faulthandler as _faulthandler
import socket as _socket
import sys as _sys
import traceback as _traceback

import unittest as _unittest

NETWORK_ATTEMPTS = []                  # (host, test running then, stack)
_LOCAL = {"127.0.0.1", "::1", "localhost", "0.0.0.0", ""}
_current = [""]
_real_run = _unittest.TestCase.run


# A test that stands still (a window waiting for a click, a lock) says where: every
# thread's stack is printed and the run ends, instead of hanging until someone looks.
TEST_LIMIT = 180         # seconds; the whole suite takes about that long


def _run(self, *args, **kwargs):
    # Which test is running, for the report: the calls come from background
    # threads, whose stacks don't say who started them.
    _current[0] = self.id()
    config = _sys.modules.get("utils.config")
    if config is not None:
        config.app_settings["torrent_networks"] = {}     # what one test's torrents did isn't the next one's
    if _sys.__stderr__ is None:
        return _real_run(self, *args, **kwargs)
    _faulthandler.dump_traceback_later(TEST_LIMIT, exit=True, file=_sys.__stderr__)
    try:
        return _real_run(self, *args, **kwargs)
    finally:
        _faulthandler.cancel_dump_traceback_later()


_unittest.TestCase.run = _run


def _blocked(host):
    host = str(host or "").strip("[]").lower()
    if host in _LOCAL or host.startswith("127."):
        return False
    where = "".join(_traceback.format_stack(limit=8)[:-2])
    NETWORK_ATTEMPTS.append((host, _current[0], where))
    _sys.stderr.write(f"\n[tests] blocked a network call to {host} (during {_current[0]}):\n{where}\n")
    return True


class NetworkBlocked(OSError):
    """A test tried to reach the internet (tests/__init__.py)."""


_real_connect = _socket.socket.connect
_real_connect_ex = _socket.socket.connect_ex
_real_getaddrinfo = _socket.getaddrinfo


def _guard_connect(self, address):
    if isinstance(address, tuple) and _blocked(address[0]):
        raise NetworkBlocked(f"tests must not reach the network ({address[0]})")
    return _real_connect(self, address)


def _guard_connect_ex(self, address):
    if isinstance(address, tuple) and _blocked(address[0]):
        raise NetworkBlocked(f"tests must not reach the network ({address[0]})")
    return _real_connect_ex(self, address)


def _guard_getaddrinfo(host, *args, **kwargs):
    if _blocked(host):
        raise NetworkBlocked(f"tests must not reach the network ({host})")
    return _real_getaddrinfo(host, *args, **kwargs)


_socket.socket.connect = _guard_connect
_socket.socket.connect_ex = _guard_connect_ex
_socket.getaddrinfo = _guard_getaddrinfo


def dispose_window(w):
    """Put away an AppWindow a test made. deleteLater() alone did nothing: it
    runs when an event loop starts, and a unittest run never starts one, so the
    window lived on with its timers. Twenty seconds after a test built its tabs,
    the Anime news check fired inside whichever test was running then -- reading
    and rewriting that test's news file (a flaky order in test_news_polish) and
    asking the real AniList. Every timer the window owns is stopped first."""
    from PyQt6.QtCore import QTimer
    w._tabs_built = True              # the 1.5 s fallback must not build them later
    for timer in w.findChildren(QTimer):
        timer.stop()
    # qfluentwidgets keeps one page history for the whole process: closing a page
    # in the next test's window looked it up in this one, deleted by then.
    # Again once it is deleted: until then it hears the app's signals, and a
    # download starting in the next test opened its page here too.
    from qfluentwidgets.common.router import qrouter
    stack = w.stackedWidget

    def forget(*_args):
        qrouter.stackHistories.pop(stack, None)
        qrouter.history = [i for i in qrouter.history if i.stacked is not stack]
    forget()
    stack.destroyed.connect(forget)
    w.hide()
    w.deleteLater()
