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
import tempfile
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


# Folders the app works in under %TEMP%, and all that is ever in them: an episode's
# sound (utils/intro_detect.py), frames of one (core/episode_check.py).
_WORK = re.compile(r"aed_(skip|check)_[a-z0-9_]{8}$")
_WORK_FILES = re.compile(r".+\.(wav|png|jpe?g)$", re.IGNORECASE)
WORK_AGE = 3600                               # s: a younger one may be in use


def remove_work_folders(temp_dir=None, now=None):
    """Delete the work folders of sessions that ended in the middle of one: each
    is removed when its work is done, but closing the app doesn't wait for that
    (443 of them, 190 MB, by 2026-12-23). Returns how many went. Never raises."""
    temp_dir = temp_dir or tempfile.gettempdir()
    now = time.time() if now is None else now
    try:
        names = [n for n in os.listdir(temp_dir) if _WORK.match(n)]
    except OSError:
        return 0
    removed = 0
    for name in names:
        path = os.path.join(temp_dir, name)
        try:
            if os.path.islink(path) or not os.path.isdir(path) or now - os.path.getmtime(path) < WORK_AGE:
                continue
            if all(_WORK_FILES.match(f) for _dir, _dirs, files in os.walk(path) for f in files):
                shutil.rmtree(path, ignore_errors=True)
                removed += not os.path.exists(path)
        except OSError:
            continue
    return removed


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
