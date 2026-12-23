"""Updates from the GitHub releases.

At startup (and from the sidebar's "Check for updates") the latest release is
read. One strictly newer than APP_VERSION, and not skipped by the user, is
downloaded in the background -- its Setup .exe, into a fresh temp folder, with a
timeout, checked against the size and SHA-256 GitHub lists for the asset -- and
only then offered (AppWindow._offer_update, ui/update_dialog.py): now, when the
downloads have finished, when the app is closed, or not this version. A download
the user puts off is found again at the next start (ready_setup).

The setup runs with --silent (installer.py): it tries the new version, swaps it in
and puts the old one back if that doesn't open. install_on_exit runs it when the
app has closed, and it stays closed then.

Only a packaged app updates itself: a run from source, or one pointed at another
data folder (AED_APP_DIR), never offers to install over the real one. A portable
copy updates its own folder (setup_args).

Everything goes to updater.log in the app folder: the installed app has no
console, so print() was lost and a broken update left no trace.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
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
            signals.update_check_result.emit("error", f"Couldn't check for updates: {e}")
        return None
    if tidy:                           # not after a failed check: one may still be wanted
        remove_old_downloads(keep=info["sha256"] if info else "")
    if info is not None and not manual and info["version"] == app_settings.get("skipped_update"):
        log(f"Version {info['version']} was skipped by the user.")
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
            pass
        shutil.rmtree(os.path.dirname(path), ignore_errors=True)       # cut off halfway
    return None


def check_for_updates_silently():
    """The startup check (main.py, background thread)."""
    try:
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


def download(info, path, progress=None, cancelled=lambda: False, opener=urllib.request.urlopen):
    """Download info["url"] to `path` and check it against info's size and
    SHA-256. Raises on a stall (READ_TIMEOUT), a cancel, a mismatch, or when there
    is no SHA-256 to check -- a partly written file is never left behind."""
    if not info.get("sha256"):
        raise IOError("the release lists no checksum to check the download with")
    expected = int(info.get("size") or 0)
    req = urllib.request.Request(info["url"], headers={"User-Agent": _user_agent()})
    h = hashlib.sha256()
    done = 0
    try:
        with opener(req, timeout=READ_TIMEOUT) as response, open(path, "wb") as f:
            total = int(response.headers.get("Content-Length") or 0) or expected
            last = -1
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
        if expected and done != expected:
            raise IOError(f"the download is incomplete ({done:,} of {expected:,} bytes)")
        if h.hexdigest() != info["sha256"]:
            raise IOError("the downloaded file doesn't match the release (SHA-256 differs)")
    except BaseException:
        try:
            os.remove(path)
        except OSError:
            pass
        raise
    return h.hexdigest()


class UpdateDownloaderThread(QThread):
    """Downloads and verifies the setup, or finds the one an earlier session did."""
    progress = pyqtSignal(int)
    ready = pyqtSignal(str)           # the setup's path
    error = pyqtSignal(str)           # the whole message, ready to show
    cancelled = pyqtSignal()

    def __init__(self, info):
        super().__init__()
        self.info = info

    def run(self):
        path = ready_setup(self.info)
        if path:
            log(f"Already downloaded: {path}")
            self.ready.emit(path)
            return
        folder = ""
        try:
            # A fresh folder each time: a fixed %TEMP% name could still be open (a
            # previous setup, an antivirus scan) or swapped by something else.
            folder = tempfile.mkdtemp(prefix=_folder_prefix(self.info["sha256"]))
            path = os.path.join(folder, SETUP_NAME)
            log(f"Downloading {self.info['url']} -> {path}")
            digest = download(self.info, path, progress=self.progress.emit,
                              cancelled=self.isInterruptionRequested)
        except DownloadCancelled:
            log("Download cancelled.")
            shutil.rmtree(folder, ignore_errors=True)
            self.cancelled.emit()
            return
        except Exception as e:
            log(f"Download failed: {type(e).__name__}: {e}")
            if folder:
                shutil.rmtree(folder, ignore_errors=True)
            self.error.emit(f"Couldn't download the update: {e}")
            return
        log(f"Downloaded and verified (sha256 {digest}).")
        self.ready.emit(path)


class SetupThread(QThread):
    """Starts the setup off the UI thread: the hash pass and the launch wait on the
    antivirus scanning a 139 MB exe, which froze the window for ~9 s in the sandbox
    test."""
    started_setup = pyqtSignal()      # the app should close now
    error = pyqtSignal(str)

    def __init__(self, path, sha256):
        super().__init__()
        self.path, self.sha256 = path, sha256

    def run(self):
        ok, why = launch_setup(self.path, self.sha256)
        if ok:
            self.started_setup.emit()
        else:
            self.error.emit(f"Couldn't start the installer: {why}")


def launch_setup(path, sha256, open_after=True):
    """Start the downloaded setup. Its SHA-256 is checked again first, right
    before it runs. Returns (True, "") or (False, why); the caller closes the
    app only on success."""
    try:
        if not sha256 or sha256_of(path) != sha256:
            raise IOError("the setup file changed after it was downloaded")
        # Its own folder as the working directory: inherited from the app it was
        # the app folder, which the setup's helper then couldn't replace ("in use").
        subprocess.Popen([path, *setup_args(open_after)], close_fds=True, cwd=os.path.dirname(path))
    except Exception as e:
        log(f"Could not start the installer: {type(e).__name__}: {e}")
        return False, str(e)
    log(f"Installer started: {path} {' '.join(setup_args(open_after))}")
    return True, ""


_on_exit = None           # (path, sha256) of the update to install once the app has closed


def install_when_closed(path, sha256):
    """Install this setup then; no path: nothing after all."""
    global _on_exit
    _on_exit = (path, sha256) if path else None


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
    return launch_setup(*_on_exit, open_after=False)[0]
