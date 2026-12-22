"""One log for the whole app: app.log in the app folder.

The installed app has no console, so a failure that is caught and passed over
(a poster that didn't load, AniList not answering, a download step that went
wrong) used to leave no trace at all, and traceback.print_exc() wrote to a
stderr that doesn't exist. Code now writes one line here instead:

    from utils.app_log import get
    log = get(__name__)
    ...
    except OSError as e:
        log.warning("Couldn't save the cover of %s: %s", title, e)

Nothing is written until setup() runs (main.py, after the old logs are
put away), so tests and the background watcher never touch the file. Lines
logged before it (the config loads first) are held, the last few hundred, and
written once it runs. The file starts empty every session (the last few
sessions' are in logs/, utils/log_cleanup.py) and is capped at MAX_BYTES, with one older
copy (app.log.1), so a session that goes wrong in a loop can't fill the disk.

Unexpected errors -- the ones no code caught -- still go to last_errors.txt
(utils/error_report.py), which is kept across sessions.
"""

import collections
import logging
import logging.handlers
import os
import sys

LOG_NAME = "app.log"
MAX_BYTES = 1024 * 1024
BACKUPS = 1
ROOT = "aed"
FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"

HELD = 300                               # lines kept from before setup()


class _Held(logging.Handler):
    """Keeps the last HELD records until there is a file to write them to."""

    def __init__(self):
        super().__init__()
        self.records = collections.deque(maxlen=HELD)

    def emit(self, record):
        self.records.append(record)


_root = logging.getLogger(ROOT)
_root.propagate = False                 # never Python's last-resort stderr printer
_held = _Held()
_root.addHandler(_held)
_root.setLevel(logging.INFO)


def get(name):
    """A logger for module `name` (pass __name__): "aed.core.torrent"."""
    return logging.getLogger(f"{ROOT}.{name}")


def path(app_dir):
    return os.path.join(app_dir, LOG_NAME)


def setup(app_dir, console=None):
    """Start writing app.log in `app_dir`. Also to the console when running from
    source with one (`console` None: when sys.stderr exists). Safe to call again:
    the old handlers are replaced. Returns the log's path, or None if the
    folder can't be written."""
    waiting = list(_held.records)
    _held.records.clear()
    for handler in list(_root.handlers):
        _root.removeHandler(handler)
        handler.close()
    try:
        os.makedirs(app_dir, exist_ok=True)
        # delay: the file is only made once something is written to it.
        handler = logging.handlers.RotatingFileHandler(
            path(app_dir), maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8", delay=True)
    except OSError:
        _held.records.extend(waiting)
        _root.addHandler(_held)
        return None
    handler.setFormatter(logging.Formatter(FORMAT, "%H:%M:%S"))
    _root.addHandler(handler)
    if console is None:
        console = sys.stderr is not None and not getattr(sys, "frozen", False)
    if console and sys.stderr is not None:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(logging.Formatter("[%(name)s] %(message)s"))
        stream.setLevel(logging.WARNING)
        _root.addHandler(stream)
    for record in waiting:
        _root.handle(record)
    return path(app_dir)


def close():
    """Stop writing (tests; the file can be deleted afterwards). Lines are held
    again, as before setup()."""
    for handler in list(_root.handlers):
        _root.removeHandler(handler)
        handler.close()
    _root.addHandler(_held)
