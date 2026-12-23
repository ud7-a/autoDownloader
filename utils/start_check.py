"""Did this copy of the app open? The setup asks (installer.py): it starts a new
version, and puts the old one back when that doesn't open.

It names a file in AED_OPENED_FILE. opened() writes the version there once the window
is up. `AutoDownloader.exe --self-test` (self_test) does it without showing a window,
before the setup replaces anything: it loads the app's modules and builds its window
on a throwaway data folder, then ends.
"""
import os
import shutil
import sys
import tempfile
import traceback

ENV = "AED_OPENED_FILE"

# What the app loads only when it is needed, so a window alone wouldn't miss it.
MODULES = ("core.selenium_engine", "core.torrent_engine", "core.torrent", "core.unpack", "core.updater",
           "core.watcher", "py7zr", "rarfile", "PIL.Image", "psutil", "websocket", "utils.arabic_subs",
           "utils.secret_store", "ui.settings_tab", "ui.manager_tab", "ui.update_panel")


def opened():
    """The app is up. Said once, and not passed on to the programs it starts."""
    path = os.environ.pop(ENV, "")
    if not path:
        return
    try:
        from utils.config import APP_VERSION
        # In one step: the setup of 6.0.1 and before took a file that was still empty
        # for a version that couldn't be started.
        with open(path + ".new", "w", encoding="utf-8") as f:
            f.write(APP_VERSION)
        os.replace(path + ".new", path)
    except Exception:
        pass


def self_test():
    """Doesn't return. The real settings are neither read nor written."""
    path = os.environ.get(ENV, "")
    folder = tempfile.mkdtemp(prefix="aed_self_test_")
    os.environ["AED_APP_DIR"] = os.path.join(folder, "app")
    os.environ["AED_SHORTCUT_DIR"] = os.path.join(folder, "shortcuts")
    # A PC that is offline can update too, and nothing is asked of anyone for a test.
    import socket

    def offline(*_args, **_kwargs):
        raise OSError("the self-test is offline")
    socket.getaddrinfo = socket.create_connection = offline
    code = 0
    try:
        os.makedirs(os.environ["AED_APP_DIR"])
        _build_window()
        opened()
    except BaseException:                 # said here: a packaged app would show a message box
        code = 1
        try:
            with open((path or os.path.join(tempfile.gettempdir(), "aed_self_test")) + ".error",
                      "w", encoding="utf-8") as f:
                f.write(traceback.format_exc())
        except OSError:
            pass
    shutil.rmtree(folder, ignore_errors=True)
    os._exit(code)


def _build_window():
    import importlib
    for name in MODULES:
        importlib.import_module(name)
    from PyQt6.QtCore import QEventLoop, QTimer
    from PyQt6.QtWidgets import QApplication
    from ui.theme import load_fonts, qt_args
    app = QApplication(qt_args(sys.argv[:1]))
    from utils import config
    if not config.IS_ISOLATED:
        raise RuntimeError("the self-test would use the real settings")
    from utils.database import init_db
    init_db()
    config.load_config()
    load_fonts()
    from ui.app_window import AppWindow
    window = AppWindow()
    window._build_tabs()                  # built after the first paint otherwise
    loop = QEventLoop()
    QTimer.singleShot(1000, loop.quit)
    loop.exec()
    if window.settings_interface is None or app is None:
        raise RuntimeError("the window's pages weren't built")
