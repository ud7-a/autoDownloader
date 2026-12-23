import os
import sqlite3
import threading
from datetime import datetime
from utils.config import APP_DIR, DB_FILE
from utils.app_log import get as _get_log

_log = _get_log(__name__)          # app.log (utils/app_log.py)

db_lock = threading.RLock()
HISTORY_ROWS_KEPT = 1000

def init_db():
    os.makedirs(APP_DIR, exist_ok=True)
    with db_lock:
        conn = sqlite3.connect(DB_FILE, check_same_thread=False)
        c = conn.cursor()
        c.execute('''CREATE TABLE IF NOT EXISTS downloads_v2
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      date TEXT,
                      profile TEXT,
                      episodes TEXT,
                      status TEXT,
                      notes TEXT)''')
        conn.commit()
        conn.close()

def recent_torrents(limit=20):
    """[(profile, episodes as logged, finished at)] of the last downloads that
    came from torrents, newest first."""
    with db_lock:
        conn = sqlite3.connect(DB_FILE, check_same_thread=False)
        try:
            rows = conn.execute("SELECT date, profile, episodes FROM downloads_v2 WHERE status = 'Success'"
                                " AND notes LIKE '%(torrent%' ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        finally:
            conn.close()
    out = []
    for date, profile, episodes in rows:
        try:
            out.append((profile, episodes, datetime.strptime(date, "%b %d, %Y • %I:%M %p")))
        except (TypeError, ValueError):
            continue
    return out


def note_started(profile):
    """A download run started: its anime goes to the Library now, not when it ends."""
    from core.signals import signals
    try:
        from utils.watch_later import start_download
        start_download(profile)
    except Exception as e:
        _log.warning("Couldn't add the anime being downloaded to the Library: %s", e)
    signals.history_updated.emit()


def log_history(profile, episodes_str, status, notes):
    try:
        # We import signals here to avoid Circular Import errors when starting the app!
        from core.signals import signals 
        
        date_str = datetime.now().strftime("%b %d, %Y • %I:%M %p")
        with db_lock:
            conn = sqlite3.connect(DB_FILE, check_same_thread=False)
            c = conn.cursor()
            c.execute("INSERT INTO downloads_v2 (date, profile, episodes, status, notes) VALUES (?, ?, ?, ?, ?)",
                      (date_str, profile, str(episodes_str), status, str(notes)))
            # Nothing shows this table since the Library replaced the History tab
            # (each anime keeps its own history), so it only keeps the latest rows.
            c.execute("DELETE FROM downloads_v2 WHERE id <= (SELECT MAX(id) FROM downloads_v2) - ?",
                      (HISTORY_ROWS_KEPT,))
            conn.commit()
            conn.close()
        # The per-anime history in the Library (an anime not there yet is added).
        try:
            from utils.watch_later import record_download
            record_download(profile, episodes_str, status, notes)
        except Exception as e:
            _log.warning("Couldn't add the download to the Library's history: %s", e)
        signals.history_updated.emit()
    except Exception as e:
        _log.warning("Couldn't save the download history: %s", e)