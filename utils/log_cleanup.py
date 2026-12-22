"""Put the last session's logs away at every start, and keep the last few.

Several logs are appended to and never trimmed: watcher.log (the background watcher
writes a status line every cycle), cloud.log, and aria2c_error.log with its
rotated copy. Left alone they grow without limit; this machine's watcher.log had
reached 380 KB. They used to be deleted at every start, which also deleted what
had just gone wrong: restarting the app is the first thing anyone does (2026-12-23).

Now each session's logs move to logs/<when it ended>/, and the oldest sessions
past KEEP_SESSIONS go. chromedriver.log is the browser driver's own (1 MB in a
second, nothing of ours in it), so it is still deleted.

Only files named *.log or *.log.<n> directly in the app folder are touched, and
only folders this made under logs/. The app folder also holds the user's data --
sites_config.json, download_history.db, SeleniumProfile/, watchlist_covers/ --
none of which can match. install_log.txt is deliberately not a match: the installer
writes it immediately before launching the app, so clearing it here would erase
every update's log the moment it was written.
"""

import os
import re
import shutil
import time

LOGS_DIR = "logs"
KEEP_SESSIONS = 10

_LOG_NAME = re.compile(r".+\.log(\.\d+)?$", re.IGNORECASE)
_NOT_KEPT = re.compile(r"chromedriver\.log(\.\d+)?$", re.IGNORECASE)
_SESSION = re.compile(r"\d{4}-\d\d-\d\d \d\d-\d\d-\d\d$")


def put_away_logs(app_dir, keep=KEEP_SESSIONS):
    """Move this app's log files to their session's folder. Returns (names put
    away or deleted, names that were in use).

    A file another process still holds open (an orphaned chromedriver writing its
    log, say) cannot be moved on Windows; it is copied and emptied instead. If even
    that fails it is left for next time. Never raises -- a log must not stop the app.
    """
    cleared, busy = [], []
    try:
        names = [n for n in os.listdir(app_dir)
                 if _LOG_NAME.match(n) and os.path.isfile(os.path.join(app_dir, n))]
    except OSError:
        return cleared, busy
    kept = [n for n in names if not _NOT_KEPT.match(n) and _size(os.path.join(app_dir, n))]
    session = None
    if kept:
        ended = max(_written(os.path.join(app_dir, n)) for n in kept)
        session = os.path.join(app_dir, LOGS_DIR, time.strftime("%Y-%m-%d %H-%M-%S", time.localtime(ended)))
        try:
            os.makedirs(session, exist_ok=True)
        except OSError:
            session = None                    # nowhere to keep them: cleared, as before
    for name in names:
        path = os.path.join(app_dir, name)
        to = os.path.join(session, name) if session and name in kept else None
        (cleared if _put_away(path, to) else busy).append(name)
    _drop_old(os.path.join(app_dir, LOGS_DIR), keep)
    return cleared, busy


def _put_away(path, to):
    """Move the log at `path` to `to` (None: delete it). True when it's done."""
    try:
        if to:
            os.replace(path, to)
        else:
            os.remove(path)
        return True
    except OSError:
        pass
    try:                                      # held open: a copy, then emptied
        if to:
            shutil.copy2(path, to)
        with open(path, "w", encoding="utf-8"):
            pass
        return True
    except OSError:
        return False


def _drop_old(folder, keep):
    try:
        sessions = sorted(n for n in os.listdir(folder) if _SESSION.match(n))
    except OSError:
        return
    for name in sessions[:max(0, len(sessions) - keep)]:
        shutil.rmtree(os.path.join(folder, name), ignore_errors=True)


def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _written(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0
