"""Torrent episodes waiting for Arabic subtitles.

A torrent episode with no Arabic subtitles anywhere yet (no track, nothing on
SubDL or in another release, no translation) is set aside here when its show
has a download site: the site's episode, Arabic burned into the picture, is
downloaded in its place (core/torrent_engine.py). Once Arabic subtitles turn up
for the torrent file (swap_all: the Library's "Find Arabic subtitles", and after
each Watchlist check), it takes the site episode's place -- the site episode
goes to the Recycle Bin. After GIVE_UP_DAYS without any, the torrent file goes
to the Recycle Bin and the site episode stays.

The files wait in "<download folder>/.aed-awaiting-subs/<show folder>/", beside
the torrent engine's own ".aed-torrents": out of the show's folder, so the
Library and the player never count an episode twice. "awaiting.json" there
lists them: {"<show folder>/<file>": {"profile", "ep", "group", "since",
"donors"}}; donors (optional): [[info hash, title]] of the releases seen with
Arabic beside it, asked for first on each check.

Standard library only at import (the Continue shortcut has no Qt).
"""
import json
import os
import threading
import time
from utils.app_log import get as _get_log

_log = _get_log(__name__)          # app.log (utils/app_log.py)

FOLDER = ".aed-awaiting-subs"
MANIFEST = "awaiting.json"
GIVE_UP_DAYS = 14

_lock = threading.Lock()


def root(download_dir):
    return os.path.join(download_dir, FOLDER)


def _manifest(download_dir):
    return os.path.join(root(download_dir), MANIFEST)


def load(download_dir):
    """{key: record} of the episodes waiting; {} when there are none."""
    try:
        with open(_manifest(download_dir), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(download_dir, data):
    path = _manifest(download_dir)
    if not data:
        try:
            os.remove(path)
        except OSError:
            pass
        _prune(root(download_dir))
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _prune(folder):
    """Remove `folder`'s empty folders, then `folder` itself if it's empty."""
    if not os.path.isdir(folder):
        return
    for here, _dirs, _files in os.walk(folder, topdown=False):
        try:
            os.rmdir(here)                         # only succeeds when empty
        except OSError:
            pass


def _show_folder(download_dir, profile):
    from utils.naming import safe_folder_name
    return os.path.join(download_dir, safe_folder_name(profile))


def park(download_dir, profile, ep, video, group="", now=None, donors=()):
    """Set torrent episode `video` aside until it has Arabic subtitles. Returns
    where it went. Raises OSError when it can't be moved (it stays put).
    donors: [(info hash, title)] of the episode's releases likeliest to carry
    Arabic (core/torrent.arabic_donors), asked for first on each later check:
    a new episode's often isn't on AnimeTosho yet when it downloads."""
    from utils.naming import safe_folder_name
    sub = safe_folder_name(profile)
    name = os.path.basename(video)
    target = os.path.join(root(download_dir), sub, name)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    os.replace(video, target)
    with _lock:
        data = load(download_dir)
        record = {"profile": profile, "ep": int(ep), "group": group or "",
                  "since": int(now if now is not None else time.time())}
        if donors:
            record["donors"] = [[h, title] for h, title in donors]
        data[f"{sub}/{name}"] = record
        _save(download_dir, data)
    return target


def donors_of(record):
    """The record's donors as [(info hash, title)]; [] for one saved before them
    or written oddly."""
    out = []
    for d in record.get("donors") or []:
        if isinstance(d, (list, tuple)) and len(d) == 2 and isinstance(d[0], str) and d[0]:
            out.append((d[0], str(d[1] or "")))
    return out


def _path(download_dir, key):
    return os.path.join(root(download_dir), *key.split("/"))


def _subtitles_of(video):
    """The Arabic subtitle files saved for `video` (utils/arabic_subs.py)."""
    from utils import arabic_subs
    out = []
    for place in (arabic_subs.sidecar, arabic_subs._beside):
        for ext in (".ass", ".srt"):
            p = place(video, ext)
            if os.path.exists(p):
                out.append(p)
    return out


def _site_episodes(folder, ep):
    """The show folder's videos of episode `ep` (the site's, Arabic burned in)."""
    from utils.naming import VIDEO_EXTENSIONS
    from utils.watch_later import episode_number
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return [os.path.join(folder, n) for n in names
            if n.lower().endswith(VIDEO_EXTENSIONS) and episode_number(n) == ep]


def _move_in(download_dir, key, record):
    """The waiting file (and its subtitles) into the show's folder."""
    from utils import arabic_subs
    video = _path(download_dir, key)
    folder = _show_folder(download_dir, record["profile"])
    target = os.path.join(folder, os.path.basename(video))
    os.makedirs(folder, exist_ok=True)
    subs = _subtitles_of(video)
    os.replace(video, target)
    for sub in subs:
        ext = ".ass" if sub.lower().endswith(".ass") else ".srt"
        dest = arabic_subs.sidecar(target, ext)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        os.replace(sub, dest)
    return target


def restore_missing(download_dir, profile, eps):
    """After the site run: an episode the site couldn't give either gets its
    torrent file back (no Arabic beats no episode). Returns the eps restored."""
    restored = []
    with _lock:
        data = load(download_dir)
        folder = _show_folder(download_dir, profile)
        for key, record in list(data.items()):
            if record.get("profile") != profile or record.get("ep") not in eps:
                continue
            if _site_episodes(folder, record["ep"]):
                continue                           # the site's episode came
            try:
                _move_in(download_dir, key, record)
            except OSError:
                _log.exception("Couldn't move a waiting episode into its folder")
                continue
            data.pop(key)
            restored.append(record["ep"])
        _save(download_dir, data)
    return sorted(restored)


def _default_find(video, record):
    """ensure_arabic on the waiting file, with the user's keys. True when it has
    Arabic subtitles now."""
    from core import torrent, animetosho
    from utils import arabic_subs
    from utils.config import app_settings, config_lock
    with config_lock:
        subdl_key = app_settings.get("subdl_api_key", "")
        deepl_key = app_settings.get("deepl_api_key", "")
        gemini_key, machine = arabic_subs.translation_choice(app_settings)
    names, season = torrent.show_names(record["profile"])
    ep = record["ep"]
    donors = donors_of(record)
    got = arabic_subs.ensure_arabic(video, names, season, ep, subdl_key, deepl_key, record.get("group", ""),
                                    gemini_key=gemini_key, machine=machine,
                                    borrow=lambda: animetosho.arabic_subtitles(names, season, ep, torrent._get,
                                                                               donors=donors))
    return bool(got)


def swap_all(download_dir, find=None, recycle=None, now=None, stop=lambda: False):
    """Check every waiting episode for Arabic subtitles. Found: the torrent file
    takes the site episode's place (that one to the Recycle Bin). Waiting more
    than GIVE_UP_DAYS: the torrent file goes to the Recycle Bin. Returns
    {"swapped": [(profile, ep)], "given_up": [(profile, ep)]}."""
    out = {"swapped": [], "given_up": []}
    if not download_dir or not os.path.exists(_manifest(download_dir)):
        return out
    if recycle is None:
        from utils.storage import _recycle as recycle
    find = find or _default_find
    now = now if now is not None else time.time()
    with _lock:
        data = load(download_dir)
    finished = set()                               # keys done with: swapped, given up, gone
    for key, record in data.items():
        if stop():
            break                                  # the app is closing
        video = _path(download_dir, key)
        if not os.path.exists(video):
            finished.add(key)                      # removed by hand
            continue
        site = _site_episodes(_show_folder(download_dir, record["profile"]), record["ep"])
        if not site:
            # The site episode is gone (watched and freed up, or deleted by hand):
            # nothing to replace, and it mustn't come back as a new file.
            if all(recycle(p) for p in [video] + _subtitles_of(video)):
                finished.add(key)
                out["given_up"].append((record["profile"], record["ep"]))
            continue
        try:
            found = find(video, record)
        except Exception:
            _log.exception("Looking for a waiting episode's Arabic subtitles failed")
            found = False
        if found:
            if not all(recycle(p) for p in site):
                continue                           # one is playing: next time
            try:
                _move_in(download_dir, key, record)
            except OSError:
                _log.exception("Couldn't move a waiting episode into its folder")
                continue
            finished.add(key)
            out["swapped"].append((record["profile"], record["ep"]))
        elif now - record.get("since", now) > GIVE_UP_DAYS * 86400:
            if all(recycle(p) for p in [video] + _subtitles_of(video)):
                finished.add(key)
                out["given_up"].append((record["profile"], record["ep"]))
    if finished:
        with _lock:
            latest = load(download_dir)            # a download may have parked one meanwhile
            for key in finished:
                latest.pop(key, None)
            _save(download_dir, latest)
    return out
