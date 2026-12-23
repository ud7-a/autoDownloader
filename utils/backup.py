"""A daily copy of what the user made, and putting one back.

Copied: the settings (with the profiles and the Watchlist), the Library and
Anime news. Not the episodes, posters or the browser's profile: they can be
fetched again, and they are large.

    backups/2026-12-23/             once a day, the last KEEP_DAYS days
    backups/before 2026-12-23 14-05-10/   what a restore replaced, the last KEEP_BEFORE

at_start() runs before anything reads the files (main.py), so the copy is what
the last session left. A restore is only noted while the app runs -- it has the
settings in memory and would write them over the restored ones -- and done by
at_start() in the next process, which relaunch() starts.
"""

import datetime
import json
import os
import re
import shutil
import subprocess
import sys

from utils import secret_store
from utils.app_log import get as _get_log
from utils.config import APP_DIR

_log = _get_log(__name__)          # app.log (utils/app_log.py)

CONFIG, LIBRARY, NEWS = FILES = ("sites_config.json", "watch_later.json", "anime_news.json")
FOLDER = "backups"
KEEP_DAYS = 7
KEEP_BEFORE = 3
PENDING = "restore.json"           # in backups/: the copy to put back at the next start
WAIT_ENV = "AED_WAIT_FOR_PID"      # a relaunched app waits for the old one to be gone

# What the app was in the middle of stays as it is now: a week-old queue would
# offer to download its episodes again.
NOT_RESTORED = ("unfinished_session", "download_queue", "failed_downloads", "whats_new_seen")

_DAY = re.compile(r"\d{4}-\d\d-\d\d$")
_BEFORE = re.compile(r"before (\d{4}-\d\d-\d\d \d\d-\d\d-\d\d)$")

restored = None                    # the copy at_start() put back this session, or None
_relaunch = False


def _root(app_dir):
    return os.path.join(app_dir or APP_DIR, FOLDER)


def _read(path, name):
    """The file's bytes and what they hold, or (None, None) when it's missing or
    damaged: a damaged file must never replace a good copy."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError):
        return None, None
    if not isinstance(data, dict):
        return None, None
    if name == CONFIG and not isinstance(data.get("settings"), dict):
        return None, None
    if name == LIBRARY and not isinstance(data.get("entries"), list):
        return None, None
    return raw, data


def _copy_to(folder, app_dir):
    """Copy the files that can be read to `folder`, whole or not at all.
    False when there was nothing to copy."""
    found = {name: _read(os.path.join(app_dir, name), name)[0] for name in FILES}
    found = {name: raw for name, raw in found.items() if raw is not None}
    if not found:
        return False
    making = folder + ".new"
    shutil.rmtree(making, ignore_errors=True)
    os.makedirs(making)
    for name, raw in found.items():
        with open(os.path.join(making, name), "wb") as f:
            f.write(raw)
    os.rename(making, folder)
    return True


def _prune(root, pattern, keep):
    names = sorted(n for n in os.listdir(root) if pattern.match(n))
    for name in names[:max(0, len(names) - keep)]:
        shutil.rmtree(os.path.join(root, name), ignore_errors=True)


def daily(app_dir=None, today=None):
    """Make today's copy unless there is one. True when it was made."""
    app_dir = app_dir or APP_DIR
    root = _root(app_dir)
    folder = os.path.join(root, (today or datetime.date.today()).isoformat())
    if os.path.isdir(folder):
        return False
    try:
        if not _copy_to(folder, app_dir):
            return False
        _prune(root, _DAY, KEEP_DAYS)
        return True
    except OSError as e:
        _log.warning("Today's backup wasn't made: %s", e)
        return False


def seal_copies(app_dir=None):
    """Encrypt the keys in the copies made before the app encrypted them
    (utils/secret_store.py): one that is still disguised gives the key away."""
    from utils.config import write_whole
    root = _root(app_dir)
    try:
        names = [n for n in os.listdir(root) if _DAY.match(n) or _BEFORE.match(n)]
    except OSError:
        return
    for name in names:
        path = os.path.join(root, name, CONFIG)
        data = _read(path, CONFIG)[1]
        if data is not None and secret_store.seal_settings(data["settings"]):
            write_whole(path, json.dumps(data, indent=4, ensure_ascii=False))


def copies(app_dir=None):
    """The copies there are, newest first: [{"name", "at" (a date, or the date
    and time of a restore), "before" (what a restore replaced), "files",
    "library", "watchlist", "shows"}]."""
    root = _root(app_dir)
    out = []
    try:
        names = os.listdir(root)
    except OSError:
        return out
    for name in names:
        before = _BEFORE.match(name)
        if not before and not _DAY.match(name):
            continue
        try:
            at = (datetime.datetime.strptime(before.group(1), "%Y-%m-%d %H-%M-%S") if before
                  else datetime.datetime.strptime(name, "%Y-%m-%d"))
        except ValueError:
            continue
        held = {f: _read(os.path.join(root, name, f), f)[1] for f in FILES}
        held = {f: data for f, data in held.items() if data is not None}
        if held:
            config = held.get(CONFIG) or {}
            out.append({"name": name, "at": at, "before": bool(before), "files": sorted(held),
                        "library": len((held.get(LIBRARY) or {}).get("entries") or []),
                        "watchlist": len(config["settings"].get("watchlist") or []) if config else 0,
                        "shows": len(config.get("sites") or {})})
    # The day's copy was made when the day's first session began.
    return sorted(out, key=lambda c: (c["at"], c["before"]), reverse=True)


# ------------------------------------------------------------------ restoring

def ask_restore(name, app_dir=None):
    """Note that copy `name` is to be put back at the next start."""
    from utils.config import write_whole
    write_whole(os.path.join(_root(app_dir), PENDING), json.dumps({"from": name}))


def _pending(app_dir):
    path = os.path.join(_root(app_dir), PENDING)
    try:
        with open(path, encoding="utf-8") as f:
            name = json.load(f)["from"]
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        name = None
    try:
        os.remove(path)                       # tried once: never a loop of failing starts
    except OSError:
        return None
    # A name of ours only: it is joined to a path.
    return name if isinstance(name, str) and (_DAY.match(name) or _BEFORE.match(name)) else None


def restore(name, app_dir=None, now=None):
    """Put copy `name` back in place of the files as they are, which are kept as
    a "before" copy first. Only while no app runs. True when it's done; on a
    failure half-way the files are as they were."""
    from utils.config import write_whole
    app_dir = app_dir or APP_DIR
    root = _root(app_dir)
    new = {f: _read(os.path.join(root, name, f), f)[1] for f in FILES}
    new = {f: data for f, data in new.items() if data is not None}
    if not new:
        _log.warning("The backup of %s can't be read: nothing was restored", name)
        return False
    if CONFIG in new:
        now_settings = (_read(os.path.join(app_dir, CONFIG), CONFIG)[1] or {}).get("settings", {})
        for key in NOT_RESTORED:
            new[CONFIG]["settings"].pop(key, None)
            if key in now_settings:
                new[CONFIG]["settings"][key] = now_settings[key]
    old = {}
    try:
        for f in new:                         # damaged ones too: put back as found if this fails
            path = os.path.join(app_dir, f)
            if os.path.exists(path):
                with open(path, encoding="utf-8", errors="surrogateescape", newline="") as fh:
                    old[f] = fh.read()
        stamp = (now or datetime.datetime.now()).strftime("%Y-%m-%d %H-%M-%S")
        _copy_to(os.path.join(root, f"before {stamp}"), app_dir)
    except OSError as e:
        _log.warning("Nothing was restored: what's there now couldn't be kept first: %s", e)
        return False
    done = []
    try:
        for f, data in new.items():
            write_whole(os.path.join(app_dir, f), json.dumps(data, indent=4, ensure_ascii=False))
            done.append(f)
    except (OSError, ValueError) as e:
        _log.warning("The restore stopped, everything is put back as it was: %s", e)
        for f in done:
            try:
                with open(os.path.join(app_dir, f), "w", encoding="utf-8", errors="surrogateescape",
                          newline="") as fh:
                    fh.write(old.get(f, ""))
            except OSError:
                _log.exception("Couldn't put %s back", f)
        return False
    _prune(root, _BEFORE, KEEP_BEFORE)
    return True


def at_start(app_dir=None):
    """Before anything reads the files: put back the copy asked for, else make
    today's. Never raises -- a backup must not stop the app."""
    global restored
    try:
        name = _pending(app_dir)
        if name:
            restored = {"name": name, "ok": restore(name, app_dir)}
        else:
            daily(app_dir)
        seal_copies(app_dir)
    except Exception:
        _log.exception("The backup at the start failed")


# ---------------------------------------------------------------- the relaunch

def relaunch_on_exit():
    global _relaunch
    _relaunch = True


def relaunch():
    """At the very end of main.py: start the app again, if that was asked for."""
    if not _relaunch:
        return False
    cmd = ([sys.executable] if getattr(sys, "frozen", False)
           else [sys.executable, os.path.abspath(sys.argv[0])])
    # RESET: a packaged app starting itself is a new app, not a part of this one.
    env = dict(os.environ, **{WAIT_ENV: str(os.getpid()), "PYINSTALLER_RESET_ENVIRONMENT": "1"})
    try:
        subprocess.Popen(cmd, env=env, cwd=os.path.dirname(cmd[-1]), close_fds=True)
        return True
    except OSError as e:
        _log.warning("The app couldn't start itself again: %s", e)
        return False


def wait_for_old_app(timeout=30):
    """In a relaunched app, before anything else: wait until the one that started
    it is gone, so its last save can't land on the restored files."""
    pid = os.environ.pop(WAIT_ENV, "")
    if not pid.isdigit() or sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k.OpenProcess(0x00100000, False, int(pid))          # SYNCHRONIZE
    if handle:
        k.WaitForSingleObject(handle, int(timeout * 1000))
        k.CloseHandle(handle)
