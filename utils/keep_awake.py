"""Keep Windows from going to sleep by itself while downloads run.

Only the idle timer is held off: the screen still turns off, and closing the
lid, the power button or Start > Sleep work as always. Windows drops the request
when the app closes, however it closes.
"""
import sys

from utils.app_log import get as _get_log

_log = _get_log(__name__)

_CONTINUOUS, _SYSTEM_REQUIRED = 0x80000000, 0x00000001
_held = False


def _request(flags):
    if sys.platform != "win32":
        return True
    import ctypes
    call = ctypes.windll.kernel32.SetThreadExecutionState
    call.argtypes, call.restype = (ctypes.c_uint32,), ctypes.c_uint32
    return bool(call(flags))


def hold(on):
    """Ask Windows to stay awake, or stop asking. Always from the same thread (the
    window's): the request belongs to the thread that made it."""
    global _held
    on = bool(on)
    if on == _held:
        return
    try:
        if _request(_CONTINUOUS | (_SYSTEM_REQUIRED if on else 0)):
            _held = on
        else:
            _log.warning("Windows refused to %s", "stay awake" if on else "allow sleep again")
    except Exception:
        _log.exception("Asking Windows to stay awake failed")


def held():
    return _held
