"""Updates from the GitHub releases.

At startup (and from the sidebar's "Check for updates") the latest release is
read. One strictly newer than APP_VERSION, and not skipped by the user, is
downloaded in the background -- its Setup .exe, into a fresh temp folder, with a
timeout, checked against the size and SHA-256 GitHub lists for the asset -- and
only then offered (AppWindow._update_choice, ui/update_panel.py): now, when the
downloads have finished, when the app is closed, or not this version. A download
the user puts off is found again at the next start (ready_setup).

A download that was cut off goes on where it stopped (download).

The setup runs with --silent (installer.py): it tries the new version, swaps it in
and puts the old one back if that doesn't open. The app stays open while it
prepares (SetupThread) and closes for the swap only. install_on_exit runs it when
the app has closed, and it stays closed then. How it ended is read back at the next
start (last_attempt): a version that doesn't work on this PC is said once and not
offered again by itself.

Only a packaged app updates itself: a run from source, or one pointed at another
data folder (AED_APP_DIR), never offers to install over the real one. A portable
copy updates its own folder (setup_args).

Everything goes to updater.log in the app folder: the installed app has no
console, so print() was lost and a broken update left no trace.
"""
import errno
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from PyQt6.QtCore import QThread, pyqtSignal

from core.signals import signals
from utils.config import APP_DIR, APP_VERSION, DEFAULT_APP_DIR, IS_ISOLATED, app_settings

API_URL = "https://api.github.com/repos/ud7-a/autoDownloader/releases/latest"
# The end-to-end update test (Windows Sandbox, a release served from localhost)
# builds with an extra module, aed_update_test, that names its own release URL.
# It isn't in the repository and tools/build_release.py never bundles it, so a
# shipped build has no way to point updates anywhere but GitHub -- no
# environment variable, file or setting.
try:
    from aed_update_test import API_URL  # noqa: F811
except ImportError:
    pass
SETUP_NAME = "AutoDownloader_Setup.exe"
CHECK_TIMEOUT = 10        # seconds, the release lookup
READ_TIMEOUT = 30         # seconds without a byte before the download gives up
CHUNK = 256 * 1024
LOG_LIMIT = 256_000
NOTES_LIMIT = 60_000      # characters of a release's notes that are read
FOLDER = "aed_update_"    # a download's temp folder: this, then its SHA-256's start
PART = ".part"            # a setup still being downloaded
RETRIES = (5, 15, 30, 60)  # seconds before going on with a download that broke off
TRIED = "update_tried.json"       # in APP_DIR: the version last handed to its setup
RESULT = "install_result.json"    # beside it: how that ended (installer.py)
SETUP_SECONDS = 300       # for the setup to prepare the new version, the app still open
UNFINISHED = 15 * 60      # seconds after which a setup without a result has stopped


def log(message):
    """Best effort: a logging problem never breaks an update."""
    try:
        path = os.path.join(APP_DIR, "updater.log")
        try:
            if os.path.getsize(path) > LOG_LIMIT:
                os.replace(path, path + ".1")
        except OSError:
            pass
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}\n")
    except Exception:
        pass


def _user_agent():
    return f"AutoEpisodesDownloader/{APP_VERSION}"


def parse_version(text):
    """"v5.0.1" -> (5, 0, 1). Trailing zeros are dropped, so 4.9 and 4.9.0 are
    the same version. () when there is no number in it."""
    m = re.search(r"\d+(?:\.\d+)*", text or "")
    if not m:
        return ()
    parts = [int(p) for p in m.group().split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def is_newer(remote, local=None):
    """Strictly newer only: a different but older release is never an "update"."""
    r = parse_version(remote)
    return bool(r) and r > parse_version(APP_VERSION if local is None else local)


def pick_asset(assets):
    """The release's Setup .exe (what the Release workflow publishes), or None."""
    for asset in assets or []:
        name = str(asset.get("name") or "")
        if "Setup" in name and name.lower().endswith(".exe") and asset.get("browser_download_url"):
            return asset
    return None


def update_info(release, current=None):
    """What to offer from a release's JSON, or None (with the reason logged)."""
    current = APP_VERSION if current is None else current
    tag = str(release.get("tag_name") or "")
    if not is_newer(tag, current):
        log(f"No update: latest release is {tag or '(none)'}, this is {current}.")
        return None
    asset = pick_asset(release.get("assets"))
    if not asset:
        log(f"Release {tag} has no Setup .exe asset; nothing to install.")
        return None
    digest = str(asset.get("digest") or "")
    page = str(release.get("html_url") or "")
    try:
        size = int(asset.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    return {
        "version": re.sub(r"^[vV]", "", tag),
        "url": asset["browser_download_url"],
        "size": size,
        "sha256": digest[7:].lower() if digest.lower().startswith("sha256:") else "",
        "notes": str(release.get("body") or "")[:NOTES_LIMIT],
        "page": page if re.fullmatch(r"https://github\.com/[\w./-]+", page) else "",
    }


def updates_enabled():
    """Only a packaged app with the real data folder installs updates."""
    return bool(getattr(sys, "frozen", False)) and not IS_ISOLATED


def portable_folder():
    """The folder of a portable copy, or "" for the installed app. Its setup used to
    be run like the installed app's: that put a second copy in the default folder,
    and the portable one stayed old."""
    folder = os.path.dirname(os.path.abspath(sys.executable))
    installed = os.path.join(DEFAULT_APP_DIR, "App")
    return "" if os.path.normcase(folder) == os.path.normcase(installed) else folder


def setup_args(open_after=True):
    """How installer.py is run for this copy of the app."""
    folder = portable_folder()
    return (["--silent"] + ([] if open_after else ["--no-open"])
            + (["--dir", folder] if folder else []))


def fetch_latest(timeout=CHECK_TIMEOUT):
    req = urllib.request.Request(API_URL, headers={
        "User-Agent": _user_agent(), "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def check_for_updates(manual=False, tidy=False):
    """Look for a newer release. Emits update_available with what to install;
    a manual check also reports "up to date" or the error (update_check_result),
    and offers a version the user has skipped. `tidy` deletes the downloads that
    are no longer needed. Returns the info dict, or None."""
    if not updates_enabled():
        log("Update check skipped: not the installed app "
            f"(frozen={bool(getattr(sys, 'frozen', False))}, isolated={IS_ISOLATED}).")
        if manual:
            signals.update_check_result.emit(
                "info", "Updates install only into the installed app, not a copy run from source.")
        return None
    try:
        info = update_info(fetch_latest())
    except Exception as e:
        log(f"Update check failed: {type(e).__name__}: {e}")
        if manual:
            signals.update_check_result.emit("error", why_not(e))
        return None
    unwanted = ""
    if info is not None and not manual:
        unwanted = ("was skipped by the user" if info["version"] == app_settings.get("skipped_update")
                    else "didn't work on this PC" if info["version"] == app_settings.get("failed_update") else "")
    if tidy:                           # not after a failed check: one may still be wanted
        remove_old_downloads(keep=info["sha256"] if info and not unwanted else "")
    if unwanted:
        log(f"Version {info['version']} {unwanted}: not offered.")
        return None
    if info is not None and not info["sha256"]:
        # Nothing to check the setup against, so it is never run.
        log(f"Release {info['version']} lists no SHA-256: not offered.")
        if manual:
            signals.update_check_result.emit(
                "error", f"Version {info['version']} is out, but GitHub lists no checksum to check it with. "
                         "Try again later.")
        return None
    if info is None:
        if manual:
            signals.update_check_result.emit("success", f"You're up to date (version {APP_VERSION}).")
        return None
    info["manual"] = manual
    log(f"Update available: {info['version']} ({info['size']} bytes, sha256 {info['sha256']}).")
    signals.update_available.emit(info)
    return info


def _folder_prefix(sha256):
    return f"{FOLDER}{sha256[:16]}_"


def remove_old_downloads(temp_dir=None, keep=""):
    """Delete the setup folders earlier updates left in %TEMP% (~140 MB each;
    the setup runs from its folder, so it can't be removed at the time), but not
    the one of the release with the SHA-256 `keep`."""
    temp_dir = temp_dir or tempfile.gettempdir()
    try:
        names = os.listdir(temp_dir)
    except OSError:
        return 0
    removed = 0
    for name in names:
        path = os.path.join(temp_dir, name)
        if keep and name.startswith(_folder_prefix(keep)):
            continue
        if name.startswith(FOLDER) and os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
            removed += not os.path.exists(path)
    if removed:
        log(f"Removed {removed} old update download folder(s).")
    return removed


def ready_setup(info, temp_dir=None):
    """The setup an earlier session downloaded for this release and the user put
    off, checked again; or None."""
    temp_dir = temp_dir or tempfile.gettempdir()
    try:
        names = os.listdir(temp_dir)
    except OSError:
        return None
    for name in names:
        if not name.startswith(_folder_prefix(info["sha256"])):
            continue
        path = os.path.join(temp_dir, name, SETUP_NAME)
        try:
            if sha256_of(path) == info["sha256"]:
                return path
        except OSError:
            if os.path.isfile(path + PART):                            # half of it: download_folder
                continue
        shutil.rmtree(os.path.dirname(path), ignore_errors=True)
    return None


def download_folder(info, temp_dir=None):
    """Where to download it: the folder that has a part of it, or a fresh one (a
    fixed %TEMP% name could still be open, or swapped by something else)."""
    temp_dir = temp_dir or tempfile.gettempdir()
    prefix = _folder_prefix(info["sha256"])
    for name in os.listdir(temp_dir):
        if name.startswith(prefix) and os.path.isfile(os.path.join(temp_dir, name, SETUP_NAME + PART)):
            return os.path.join(temp_dir, name)
    return tempfile.mkdtemp(prefix=prefix, dir=temp_dir)


def check_for_updates_silently():
    """The startup check (main.py, background thread)."""
    try:
        if updates_enabled():
            failure = settle_attempt()
            if failure:
                signals.update_not_installed.emit(failure)
        check_for_updates(manual=False, tidy=True)
    except Exception as e:
        log(f"Update check crashed: {type(e).__name__}: {e}")


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


class DownloadCancelled(Exception):
    pass


class WrongFile(IOError):
    """What was downloaded isn't the release's file: nothing to go on with."""


class Incomplete(IOError):
    """The server closed the connection before the end."""


def connection_lost(error):
    """Trouble with the network or the server, which passes by itself."""
    if isinstance(error, urllib.error.HTTPError):
        return error.code >= 500 or error.code in (408, 429)
    return isinstance(error, (urllib.error.URLError, TimeoutError, ConnectionError, Incomplete,
                              http.client.HTTPException))


def why_not(error):
    """An error in words for the panel."""
    if connection_lost(error):
        return "GitHub can't be reached. Check your internet connection and try again."
    if getattr(error, "errno", None) == errno.ENOSPC:
        return "The disk with your temporary files is full."
    return str(error)[:200]


def download(info, path, progress=None, cancelled=lambda: False, opener=urllib.request.urlopen):
    """Download info["url"] to `path` and check it against info's size and
    SHA-256. Raises on a stall (READ_TIMEOUT), a cancel, a mismatch, or when there
    is no SHA-256 to check. Until it is checked it is `path`.part; after a stall or
    a cancel that stays, and the next call goes on from its end."""
    if not info.get("sha256"):
        raise WrongFile("the release lists no checksum to check the download with")
    expected = int(info.get("size") or 0)
    part = path + PART
    h = hashlib.sha256()
    done = 0
    if os.path.exists(part):
        if expected and os.path.getsize(part) <= expected:
            with open(part, "rb") as f:
                for chunk in iter(lambda: f.read(CHUNK), b""):
                    h.update(chunk)
                    done += len(chunk)
        else:
            os.remove(part)
    if not expected or done < expected:
        headers = {"User-Agent": _user_agent()}
        if done:
            headers["Range"] = f"bytes={done}-"
        with opener(urllib.request.Request(info["url"], headers=headers), timeout=READ_TIMEOUT) as response:
            goes_on = str(response.headers.get("Content-Range") or "").startswith(f"bytes {done}-")
            if done and not (getattr(response, "status", 200) == 206 and goes_on):
                h, done = hashlib.sha256(), 0                  # the server sends it all again
            total = expected or int(response.headers.get("Content-Length") or 0)
            last = -1
            with open(part, "ab" if done else "wb") as f:
                while True:
                    if cancelled():
                        raise DownloadCancelled()
                    chunk = response.read(CHUNK)
                    if not chunk:
                        break
                    f.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    if progress and total:
                        percent = min(100, done * 100 // total)
                        if percent != last:
                            last = percent
                            progress(percent)
    if expected and done < expected:
        raise Incomplete(f"the download is incomplete ({done:,} of {expected:,} bytes)")
    if h.hexdigest() != info["sha256"]:
        os.remove(part)
        raise WrongFile("the downloaded file doesn't match the release (SHA-256 differs)")
    os.replace(part, path)
    return h.hexdigest()


class UpdateDownloaderThread(QThread):
    """Downloads and verifies the setup, or finds the one an earlier session did."""
    progress = pyqtSignal(int)
    ready = pyqtSignal(str)           # the setup's path
    error = pyqtSignal(str)           # why, ready to show
    cut = pyqtSignal(bool)            # the connection is lost: it waits (or is back)
    cancelled = pyqtSignal()

    def __init__(self, info):
        super().__init__()
        self.info = info
        self._now = False

    def go_on(self):
        """Don't wait for the next try."""
        self._now = True

    def run(self):
        path = ready_setup(self.info)
        if path:
            log(f"Already downloaded: {path}")
            self.ready.emit(path)
            return
        folder, part = "", ""
        try:
            folder = download_folder(self.info)
            path = os.path.join(folder, SETUP_NAME)
            part = path + PART
            digest = self._download(path, part)
        except DownloadCancelled:
            log("Download cancelled.")
            self._leave(folder, part)
            self.cancelled.emit()
            return
        except Exception as e:
            log(f"Download failed: {type(e).__name__}: {e}")
            self._leave(folder, part)
            self.error.emit(why_not(e))
            return
        log(f"Downloaded and verified (sha256 {digest}).")
        self.ready.emit(path)

    def _download(self, path, part):
        """download(), going on after a lost connection, however long that takes."""
        tries = 0
        while True:
            had = self._size(part)
            if tries < len(RETRIES):
                log(f"Downloading {self.info['url']} -> {path}" + (f", from byte {had:,}" if had else ""))
            try:
                return download(self.info, path, progress=self._progress,
                                cancelled=self.isInterruptionRequested)
            except Exception as e:
                if not connection_lost(e):
                    raise
                tries = 0 if self._size(part) > had else tries
                wait = RETRIES[min(tries, len(RETRIES) - 1)]
                tries += 1
                if tries <= len(RETRIES):             # not every minute of a night offline
                    log(f"The download broke off ({type(e).__name__}: {e}); going on in {wait} s.")
                self._waiting = True
                self.cut.emit(True)
                self._now, until = False, time.monotonic() + wait
                while time.monotonic() < until and not self._now:
                    if self.isInterruptionRequested():
                        raise DownloadCancelled() from None
                    self.msleep(200)

    _waiting = False

    def _progress(self, percent):
        if self._waiting:
            self._waiting = False
            self.cut.emit(False)
        self.progress.emit(percent)

    @staticmethod
    def _size(part):
        try:
            return os.path.getsize(part)
        except OSError:
            return 0

    def _leave(self, folder, part):
        """Keep a part for the next time; an empty folder goes."""
        if folder and not self._size(part):
            shutil.rmtree(folder, ignore_errors=True)


class SetupThread(QThread):
    """Has the setup prepare the new version while the app is still open: unpacked,
    copied beside the old one and started once. The app only closes for the swap."""
    step = pyqtSignal(str)            # "copying", "testing"
    started_setup = pyqtSignal()      # prepared: the app should close now
    error = pyqtSignal(str)           # nothing was changed

    def __init__(self, path, sha256, version=""):
        super().__init__()
        self.path, self.sha256, self.version = path, sha256, version

    def run(self):
        status = os.path.join(os.path.dirname(self.path), "status.txt")
        ok, why = launch_setup(self.path, self.sha256, version=self.version, status=status)
        if not ok:
            self.error.emit(f"Couldn't start the installer: {why}")
            return
        until, last = time.monotonic() + SETUP_SECONDS, ""
        while time.monotonic() < until and not self.isInterruptionRequested():
            now = read_status(status)
            if now == "ready":
                self.started_setup.emit()
                return
            if now.startswith("failed: "):
                call_off(status)
                self.error.emit(now[8:])
                return
            if now != last and now in ("copying", "testing"):
                last = now
                self.step.emit(now)
            # It ends with 0 once its helper has taken over.
            if _setup is not None and _setup.poll():
                call_off(status)
                self.error.emit(f"the installer stopped (code {_setup.returncode})")
                return
            self.msleep(200)
        call_off(status)                      # the app was closed, or it takes too long
        if not self.isInterruptionRequested():
            self.error.emit("the installer didn't answer")


def read_status(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return f.read().strip()
    except OSError:
        return ""


def call_off(status=None):
    """The setup changes nothing any more (it looks for this file). Without a path:
    the one running."""
    path = status or _status
    for _ in range(20):                       # it may be writing to it
        try:
            if path:
                os.remove(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(0.05)


_setup = None             # the setup's process, and the file it says its progress in
_status = ""


def launch_setup(path, sha256, open_after=True, version="", status=""):
    """Start the downloaded setup. Its SHA-256 is checked again first, right
    before it runs. Returns (True, "") or (False, why). With `status` it says there
    how far it is and waits for the app to close; without, the app is closed."""
    global _setup, _status
    args = setup_args(open_after) + (["--status", status] if status else [])
    try:
        if not sha256 or sha256_of(path) != sha256:
            raise IOError("the setup file changed after it was downloaded")
        if status:
            with open(status, "w", encoding="utf-8") as f:
                f.write("starting")
        _note_attempt(version)
        # Its own folder as the working directory: inherited from the app it was
        # the app folder, which the setup's helper then couldn't replace ("in use").
        _setup = subprocess.Popen([path, *args], close_fds=True, cwd=os.path.dirname(path))
        _status = status
    except Exception as e:
        log(f"Could not start the installer: {type(e).__name__}: {e}")
        _forget_attempt()
        return False, str(e)
    log(f"Installer started: {path} {' '.join(args)}")
    return True, ""


def _note_attempt(version):
    if version:
        with open(os.path.join(APP_DIR, TRIED), "w", encoding="utf-8") as f:
            json.dump({"version": version}, f)


def _forget_attempt():
    try:
        os.remove(os.path.join(APP_DIR, TRIED))
    except OSError:
        pass


def _read_json(name):
    """(its dict, when it was written), or ({}, 0)."""
    path = os.path.join(APP_DIR, name)
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
        return (data if isinstance(data, dict) else {}), os.path.getmtime(path)
    except (OSError, ValueError):
        return {}, 0


def last_attempt():
    """The update handed to its setup last, when it wasn't installed: {"version",
    "reason", "bad"}, once. `bad`: that version doesn't work on this PC. None when
    all is well, or when the setup may still be working."""
    tried, when = _read_json(TRIED)
    version = str(tried.get("version") or "")
    if not version:
        return None
    if not is_newer(version):                 # this is it
        _forget_attempt()
        return None
    result, ended = _read_json(RESULT)
    if ended < when:                          # an earlier update's
        if time.time() - when < UNFINISHED:
            return None
        result = {"reason": "the installer was interrupted"}
    _forget_attempt()
    if result.get("ok") or result.get("cancelled"):
        return None
    return {"version": version, "reason": str(result.get("reason") or "the reason isn't known"),
            "bad": bool(result.get("bad"))}


def settle_attempt():
    """last_attempt(), and a version that doesn't work here is no longer offered by
    itself."""
    failure = last_attempt()
    if failure:
        log(f"Version {failure['version']} wasn't installed: {failure['reason']}.")
        if failure["bad"]:
            from utils.config import config_lock, save_config
            with config_lock:
                app_settings["failed_update"] = failure["version"]
            save_config()
    return failure


_on_exit = None           # (path, sha256, version) to install once the app has closed


def install_when_closed(path, sha256, version=""):
    """Install this setup then; no path: nothing after all."""
    global _on_exit
    _on_exit = (path, sha256, version) if path else None


def _windows_is_ending():
    """Windows is shutting down or signing out: no time for a setup."""
    if sys.platform != "win32":
        return False
    import ctypes
    return bool(ctypes.windll.user32.GetSystemMetrics(0x2000))          # SM_SHUTTINGDOWN


def install_on_exit():
    """The end of main.py, the window closed and everything saved: the update the
    user wanted then. If it can't start, it is offered again next time."""
    if _on_exit is None:
        return False
    if _windows_is_ending():
        log("Windows is shutting down: the update waits for the next start.")
        return False
    path, sha256, version = _on_exit
    return launch_setup(path, sha256, open_after=False, version=version)[0]
