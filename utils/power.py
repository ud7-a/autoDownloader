"""Put the PC to sleep or shut it down, when the user asked for it once the
downloads end (ui/when_done.py).

Never for real outside the installed data folder: in a test or the sandbox
(utils/config.IS_ISOLATED) the request is only written down.
"""
import os
import subprocess
import sys

from utils import config
from utils.app_log import get as _get_log

_log = _get_log(__name__)

NOTHING, SLEEP, SHUT_DOWN = "nothing", "sleep", "shutdown"


def can_sleep():
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.powrprof.IsPwrSuspendAllowed())
    except Exception:
        return False


def _sleep():
    import ctypes
    # (hibernate, force, disable wake events). Returns once the PC is awake again.
    return bool(ctypes.windll.powrprof.SetSuspendState(0, 0, 0))


def _shut_down():
    # /t 0: any longer wait makes Windows force programs closed (shutdown /?),
    # and unsaved work in another window would be lost.
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "shutdown.exe")
    done = subprocess.run([exe, "/s", "/t", "0"], timeout=30, capture_output=True,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return done.returncode == 0


def go(what):
    """SLEEP or SHUT_DOWN, now. False when Windows refused."""
    if what not in (SLEEP, SHUT_DOWN):
        return False
    if config.IS_ISOLATED:
        _log.info("Isolated data folder: %s asked for, not done", what)
        return True
    _log.info("The downloads ended: %s", what)
    try:
        ok = _sleep() if what == SLEEP else _shut_down()
    except Exception:
        _log.exception("%s failed", what)
        return False
    if not ok:
        _log.warning("Windows refused: %s", what)
    return ok
