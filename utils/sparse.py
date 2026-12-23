"""Downloads that don't write the drive full of zeros first.

A download's parts arrive in any order. When the first one written lies 5 GB into a
file, Windows fills the 5 GB before it with zeros, as fast as the drive goes: the
drive is at 100% and the PC lags. A torrent does it twice, since a piece shared with
the next episode of a season pack also makes that episode's whole file. In a file
marked as sparse the gap is only noted, and nothing is written.

aria2 has no option for it, but makes its files a moment before their first part
arrives: Marker marks them as they appear.
"""

import os
import sys
import threading

from utils.app_log import get as _get_log

_log = _get_log(__name__)

FAST, SLOW = 0.03, 1.0       # seconds between looks: while files may appear, and later
SETTLED = 500                # looks in a row without a new file until the slow pace (15 s)

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateFileW.restype = wintypes.HANDLE
    _k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                 wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                     wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]


def mark(path):
    """Mark `path` as sparse; False when it can't be (a drive that isn't NTFS)."""
    if sys.platform != "win32":
        return False
    # Only the right to change attributes: aria2 has the file open for itself.
    handle = _k32.CreateFileW(path, 0x100, 7, None, 3, 0x02000000, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        return False
    try:
        got = wintypes.DWORD()
        return bool(_k32.DeviceIoControl(handle, 0x900C4, None, 0, None, 0, ctypes.byref(got), None))
    finally:
        _k32.CloseHandle(handle)


class Marker:
    """Marks every file that appears under `folder` between start() and stop(); `name`
    for that file only (a folder shared with other downloads)."""

    def __init__(self, folder, name=None):
        self.folder, self.name = folder, name
        self._seen = {}                       # {path: tries left}, 0 once marked
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="sparse-files", daemon=True)

    def _files(self):
        if self.name:
            path = os.path.join(self.folder, self.name)
            return [path] if os.path.isfile(path) else []
        return [os.path.join(root, f) for root, _dirs, files in os.walk(self.folder) for f in files
                if not f.endswith((".aria2", ".aria2__temp", ".torrent"))]

    def look(self):
        """Mark what is new; True when something was."""
        new = False
        for path in self._files():
            left = self._seen.get(path, 20)
            if left:
                new = True
                self._seen[path] = 0 if mark(path) else left - 1
        return new

    def _run(self):
        quiet = 0
        try:
            while not self._stop.wait(FAST if quiet < SETTLED or not self._seen else SLOW):
                quiet = 0 if self.look() else quiet + 1
        except Exception:                     # a download never fails over this
            _log.exception("Marking the download's files as sparse failed")

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        self._thread.join(2)
