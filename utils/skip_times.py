"""Openings and endings to skip: where they're saved, the player settings, and
the background queue that finds them.

utils/intro_detect.py does the finding (numpy, libmpv); utils/aniskip.py fills
in from AniSkip while a folder has too few episodes for that. This module stays
light so the Library and the Video Player tab can read counts and settings
without loading any of that.

  <anime folder>/.aed-skip.json   hidden, written by the detector:
      {"version": 1, "episodes": {"<file name>": {"size", "mtime",
                                  "op": [start, end] | null, "ed": ...,
                                  "source": "audio" | "aniskip"}},
       "aniskip": {"mal_id", "episodes", "checked_at"}}
  <mpv.net config>/script-opts/aed-skip.conf   what the player does with them,
      read by scripts/aed-skip.lua: opening=ask, ending=off (off / ask / auto),
      up_next=yes (the next episode, shown as the ending starts).
"""

import json
import os
import threading
from utils.app_log import get as _get_log

_log = _get_log(__name__)          # app.log (utils/app_log.py)

SKIP_FILE = ".aed-skip.json"
SETTINGS_FILE = os.path.join("script-opts", "aed-skip.conf")
MODES = ("off", "ask", "auto")
DEFAULTS = {"opening": "ask", "ending": "off"}


# ----------------------------------------------------------------- skip file

def read_skip_file(folder):
    try:
        with open(os.path.join(folder, SKIP_FILE), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def stamp(path):
    st = os.stat(path)
    return {"size": st.st_size, "mtime": int(st.st_mtime)}


def is_current(entry, path):
    """Was this entry made for this exact file (same size and modification time)?"""
    try:
        now = stamp(path)
    except OSError:
        return False
    return (isinstance(entry, dict) and entry.get("size") == now["size"]
            and entry.get("mtime") == now["mtime"])


def skip_counts(folder):
    """(episodes whose opening is known, video episodes in the folder)."""
    from utils.watch_later import episode_files
    files = episode_files(folder) if folder else {}
    eps = read_skip_file(folder).get("episodes") or {}
    found = 0
    for path in files.values():
        entry = eps.get(os.path.basename(path))
        if entry and entry.get("op") and is_current(entry, path):
            found += 1
    return found, len(files)


MIN_EPISODES = 3          # two neighbours have to agree (utils/intro_detect.py)


def skip_status(folder):
    """One season's "Skip opening" status, in words, for the Library's details
    window; "" when the folder has no episodes. Says which episodes have it, which
    were looked at with no opening found (a first episode or a finale often has
    none), and which aren't looked at yet, and why."""
    from utils.storage import episode_spec
    from utils.watch_later import episode_files
    files = episode_files(folder) if folder else {}
    if not files:
        return ""
    saved = read_skip_file(folder).get("episodes") or {}
    if len(files) < MIN_EPISODES:
        # Times from AniSkip meanwhile (utils/aniskip.py).
        current = {ep: saved[os.path.basename(p)] for ep, p in files.items()
                   if is_current(saved.get(os.path.basename(p)), p)}
        online = [ep for ep, e in sorted(current.items()) if e.get("op")]
        audio = (f"found from the audio once there are {MIN_EPISODES} episodes "
                 f"({len(files)} so far)")
        if online:
            return (f"Skip opening: ready for Ep {episode_spec(online)}, with times from "
                    f"AniSkip; {audio}.")
        if current:
            return f"Skip opening: AniSkip has no times for these episodes yet; {audio}."
        return (f"Skip opening: needs {MIN_EPISODES} episodes in the folder to find the "
                f"opening ({len(files)} so far).")
    ready, none, todo = [], [], []
    for ep, path in sorted(files.items()):
        entry = saved.get(os.path.basename(path))
        if not is_current(entry, path):
            todo.append(ep)
        elif entry.get("op"):
            ready.append(ep)
        else:
            none.append(ep)
    if not todo and not none:
        return "Skip opening: ready for every episode."
    parts = []
    if ready:
        parts.append(f"ready for Ep {episode_spec(ready)}")
    if none:
        parts.append(f"no opening found in Ep {episode_spec(none)}")
    if todo:
        when = ("being looked at now" if is_queued(folder) else
                "Find openings to skip, in the card's ··· menu, looks now")
        parts.append(f"Ep {episode_spec(todo)} not looked at yet ({when})")
    return "Skip opening: " + "; ".join(parts) + "."


def is_queued(folder):
    """Is `folder` waiting in the queue, or being looked at now?"""
    key = os.path.normcase(os.path.abspath(folder or ""))
    with _queue_lock:
        busy = [f for f, _force in _queue] + ([_current] if _current else [])
    return any(os.path.normcase(os.path.abspath(f)) == key for f in busy)


# ------------------------------------------------------------ player settings

def read_settings(cfg_dir):
    """{"opening": mode, "ending": mode, "up_next": bool} from the player's
    script-opts file. up_next: the "Up next" card as the ending starts."""
    out = dict(DEFAULTS, up_next=True)
    try:
        with open(os.path.join(cfg_dir, SETTINGS_FILE), encoding="utf-8") as f:
            for line in f:
                key, _, value = line.strip().partition("=")
                value = value.strip()
                if key in DEFAULTS and value in MODES:
                    out[key] = value
                elif key == "up_next" and value in ("yes", "no"):
                    out[key] = value == "yes"
    except OSError:
        pass
    return out


def write_settings(cfg_dir, opening, ending, up_next=True):
    if opening not in MODES or ending not in MODES or not cfg_dir:
        return False
    path = os.path.join(cfg_dir, SETTINGS_FILE)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("# Written by Auto Episodes Downloader (Video Player tab).\n"
                    "# off / ask (show \"Skip\" with the K key) / auto\n"
                    f"opening={opening}\nending={ending}\n"
                    "# The next episode, shown as the ending starts (Enter plays it).\n"
                    f"up_next={'yes' if up_next else 'no'}\n")
    except OSError:
        return False
    return True


# ----------------------------------------------------------- background queue

_queue = []
_queue_lock = threading.Lock()
_worker = None
_current = None           # the folder being looked at now
_stop = threading.Event()


def queue_folder(folder, force=False):
    """Find openings/endings in `folder` in the background, one folder at a time
    (a download finishing, the Library opening, or its "Find skip times")."""
    global _worker
    if not folder or not os.path.isdir(folder) or _stop.is_set():
        return False
    with _queue_lock:
        for i, (queued, queued_force) in enumerate(_queue):
            if queued == folder:
                _queue[i] = (folder, queued_force or force)
                return True
        _queue.append((folder, force))
        if _worker is None:
            _worker = threading.Thread(target=_run, name="skip-times", daemon=True)
            _worker.start()
    return True


def queue_library(download_dir):
    """Every anime folder in the download folder. Only new or replaced episodes
    get decoded, so doing this on every visit is cheap."""
    try:
        names = sorted(os.listdir(download_dir)) if download_dir else []
    except OSError:
        return 0
    queued = 0
    for name in names:
        path = os.path.join(download_dir, name)
        if os.path.isdir(path) and queue_folder(path):
            queued += 1
    return queued


def stop(wait=0.0):
    """App closing: finish the episode being decoded, start no other."""
    _stop.set()
    with _queue_lock:
        _queue.clear()
        worker = _worker
    if worker is not None and wait > 0:
        worker.join(wait)


def _run():
    global _worker, _current
    from utils import intro_detect
    while True:
        with _queue_lock:
            _current = None
            # Cleared under the lock, so a folder queued right now starts a new
            # worker instead of landing behind one that is about to return.
            if _stop.is_set() or not _queue:
                _worker = None
                return
            folder, force = _queue.pop(0)
            _current = folder
        try:
            found = intro_detect.detect_folder(folder, force=force, should_stop=_stop.is_set)
            if found == -1 and not _stop.is_set():
                # Fewer than three episodes, or no mpv.net to decode with: what
                # AniSkip has, until the audio can be compared.
                from utils import aniskip
                aniskip.fill_folder(folder, force=force, should_stop=_stop.is_set)
        except Exception:
            _log.exception("Opening and ending times for %s failed", folder)
