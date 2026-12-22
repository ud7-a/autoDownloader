"""The app's way out: ends the process once everything of ours is finished.

sys.exit() goes on to PyQt's own clean-up, which walks every object the app ever
made and now and then steps on one already freed: an access violation in
sip.cp313-win_amd64.pyd (0x10496) with the window long closed. Windows records a
crash each time; opened and closed on its own, the app did it 4 times in 16
(2026-12-23). Nothing of ours is left to do by then, so leave() does the part of
Python's shutdown the app counts on and ends the process before that clean-up.
"""
import logging
import os
import sys
import threading

BROWSER_CLOSER = "search-browser-close"     # the thread closeEvent quits the search browser on
BROWSER_WAIT = 3.0                          # seconds; a stuck browser never keeps the app open


def leave(code=0):
    """End the process with `code`. Doesn't return."""
    for step in (_wait_for_threads, _wait_for_browser, _keep_clipboard, _flush):
        try:
            step()
        except Exception:
            pass                            # one step's trouble never keeps the app open
    os._exit(code if isinstance(code, int) else 0)


def _wait_for_threads():
    """What sys.exit() does first: a website download still running (its threads
    aren't daemons) is finished, and so are the thread pools."""
    threading._shutdown()


def _wait_for_browser():
    for t in threading.enumerate():
        if t.name == BROWSER_CLOSER and t is not threading.current_thread():
            t.join(BROWSER_WAIT)


def _keep_clipboard():
    """Text copied from the app can still be pasted once it's gone: Windows asks
    the app for it until it is handed over."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.ole32.OleFlushClipboard()


def _flush():
    logging.shutdown()
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:              # None in the installed app: no console
            stream.flush()
