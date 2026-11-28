"""The helper programs the app runs: aria2c (downloads and torrents), UnRAR
(RAR episode archives) and alass (re-times SubDL subtitles; GPL-3.0, see
tools/THIRD_PARTY.txt).

Each is pinned to a SHA-256 fingerprint. A copy is only ever used if it
matches: the one already installed, the one bundled with the app, or -- when
neither is there -- one downloaded from GitHub. A download lands in a ".part"
file and is moved into place only after its fingerprint checks out, so a
tampered or truncated file is never run (the download may fall back to
unverified TLS; the fingerprint is what makes that safe).

Updating a tool: replace the file in tools/ and its fingerprint below
(PowerShell: Get-FileHash tools\\aria2c.exe -Algorithm SHA256).
"""

import hashlib
import os
import shutil
import ssl
import sys
import urllib.request
import zipfile

from utils.config import ALASS_PATH, ARIA2C_PATH, UNRAR_PATH

# (bundled file name, download address, SHA-256)
TOOLS = {
    "aria2c": ("aria2c.exe", "https://github.com/ud7-a/files/raw/refs/heads/main/aria2c.exe",
               "be2099c214f63a3cb4954b09a0becd6e2e34660b886d4c898d260febfe9d70c2"),
    "unrar": ("unrar.exe", "https://github.com/ud7-a/unrar/raw/refs/heads/main/UnRAR.exe",
              "a9333c4ea58a836259de7d23cb56b645ee56b7d04655e9e0da6b486f14de92c3"),
    "alass": ("alass-cli.exe", "https://github.com/kaegi/alass/releases/download/v2.0.0/alass-windows64.zip",
              "9bc1f13a923590047603858149414d49d718a0629738cccf1bb35a2a6cee3f60"),
}
# alass is only published inside its release zip (26 MB, with an ffmpeg it
# doesn't need for subtitle-to-subtitle timing): the zip's own fingerprint, and
# where the program sits in it.
ALASS_ZIP = ("e81a72f97f592910e909a2352d6b8c0de0801c51ac1383bad4ebf3f2ecdd2fd8",
             "alass-windows64/bin/alass-cli.exe")
ALASS_ZIP_MAX = 64 * 1024 * 1024


def _bundle_dir():
    """Directory holding the bundled tools: the frozen app's extract dir, or the repo when run from source."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, "tools")
    # Running from source: <repo>/tools (this file is <repo>/utils/tools_manager.py)
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(repo_root, "tools")


def sha256(path):
    """The file's SHA-256 (lowercase hex), or "" when it can't be read."""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return ""
    return h.hexdigest()


def matches(path, expected):
    return bool(expected) and os.path.isfile(path) and sha256(path) == expected.lower()


def restore_from_bundle(filename, dest_path, expected):
    """Copy a tool shipped inside the installer to its runtime location, if the
    bundled copy matches its fingerprint. Returns True on success."""
    src = os.path.join(_bundle_dir(), filename)
    if not matches(src, expected):
        return False
    try:
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        shutil.copy2(src, dest_path)
        return matches(dest_path, expected)
    except OSError:
        return False


def download_file_safely(url, path, expected, headers=None, timeout=15):
    """Download `url` to `path` only if the file's SHA-256 is `expected`.
    Returns True when `path` now holds exactly that file."""
    headers = headers or {"User-Agent": "Mozilla/5.0"}
    part = path + ".part"
    req = urllib.request.Request(url, headers=headers)

    def fetch(context=None):
        with urllib.request.urlopen(req, timeout=timeout, context=context) as response, open(part, "wb") as out:
            shutil.copyfileobj(response, out)

    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        try:
            fetch()
        except Exception as first:
            text = str(first).lower()
            if not any(w in text for w in ("ssl", "cert", "handshake", "verification", "untrusted")):
                raise
            # A broken certificate store on some PCs. Safe only because the
            # fingerprint below decides whether the file is kept.
            fetch(ssl._create_unverified_context())
        if not matches(part, expected):
            return False
        os.replace(part, path)
        return True
    except Exception:
        return False
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass


def _ensure(key, dest_path):
    """Make sure `dest_path` holds the pinned copy of tool `key`. A copy that
    doesn't match (outdated, damaged, replaced) is replaced. True when ready."""
    filename, url, expected = TOOLS[key]
    if matches(dest_path, expected):
        return True
    if restore_from_bundle(filename, dest_path, expected):
        return True
    return download_file_safely(url, dest_path, expected)


def ensure_unrar():
    return _ensure("unrar", UNRAR_PATH)


def ensure_aria2c():
    return _ensure("aria2c", ARIA2C_PATH)


def ensure_alass(dest_path=None):
    """alass-cli.exe in place: the installed copy, the bundled one, or -- when
    neither is there -- taken out of the official release zip. Both the zip and
    the program must match their fingerprints. True when ready."""
    dest_path = dest_path or ALASS_PATH
    filename, url, expected = TOOLS["alass"]
    if matches(dest_path, expected) or restore_from_bundle(filename, dest_path, expected):
        return True
    zip_sha, member = ALASS_ZIP
    archive = dest_path + ".zip"
    try:
        if not download_file_safely(url, archive, zip_sha, timeout=60):
            return False
        with zipfile.ZipFile(archive) as z:
            info = z.getinfo(member)
            if info.file_size > ALASS_ZIP_MAX:
                return False
            part = dest_path + ".part"
            with z.open(info) as src, open(part, "wb") as out:
                shutil.copyfileobj(src, out)
        if not matches(part, expected):
            os.remove(part)
            return False
        os.replace(part, dest_path)
        return True
    except (OSError, KeyError, zipfile.BadZipFile):
        return False
    finally:
        for leftover in (archive, dest_path + ".part"):
            if os.path.exists(leftover):
                try:
                    os.remove(leftover)
                except OSError:
                    pass
