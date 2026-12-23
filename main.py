import sys
import os
import time
import threading

_T0 = time.time()   # first line of our own code; everything before is interpreter start

if os.environ.get("AED_WAIT_FOR_PID"):      # started again by a restore (utils/backup.py)
    from utils.backup import wait_for_old_app
    wait_for_old_app()


if "--self-test" in sys.argv:               # the setup, before it installs this version
    from utils.start_check import self_test
    self_test()


def _startup_mark(label):
    """Record how long startup has taken so far.

    Only active when AED_STARTUP_LOG names a file, so it costs nothing normally.
    Diagnosing a slow launch of the packaged .exe is otherwise guesswork: the
    frozen app cannot simply be profiled from a terminal.
    """
    path = os.environ.get("AED_STARTUP_LOG")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{(time.time() - _T0) * 1000:8.0f} ms  {label}\n")
    except Exception:
        pass


def _process_age_ms():
    """How long this process ran before main.py: the exe's bootloader, loading
    Python and its DLLs, and the virus scanner reading them. None if unknown."""
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        created, *_rest = [wintypes.FILETIME() for _ in range(4)]
        if not k32.GetProcessTimes(k32.GetCurrentProcess(), ctypes.byref(created),
                                   *[ctypes.byref(f) for f in _rest]):
            return None
        ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime   # 100 ns since 1601
        return (_T0 - (ticks / 1e7 - 11644473600)) * 1000
    except Exception:
        return None


if os.environ.get("AED_STARTUP_LOG"):
    _age = _process_age_ms()
    _startup_mark("process started" if _age is None
                  else f"python reached main.py ({_age:.0f} ms after the process started)")
else:
    _startup_mark("python reached main.py")

# The "Continue watching" shortcut (--play-next, its first name): start the
# episode in mpv.net and leave, no window.
# Its episode isn't downloaded -> the app on the Downloader, set up to get it
# (handed to the open window, or --download-next for a new one). Nothing left
# to watch -> the Library, which shows why.
if "--play-next" in sys.argv:
    try:
        from utils.quick_play import play_next
        _status, _ = play_next()[:2]
    except Exception:
        _status = "nothing"
    _startup_mark(f"play next: {_status}")
    if _status == "played":
        sys.exit(0)
    if _status == "download":
        try:
            from utils.instance import forward_download_next
            _handed_over = sys.platform == "win32" and forward_download_next()
        except Exception:
            _handed_over = False
        if _handed_over:
            sys.exit(0)
        sys.argv.append("--download-next")
    else:
        sys.argv.append("--library")

# The Library shortcut with the app already open: hand over to its window and
# leave, before Qt is even imported -- the open window shows the Library at once.
if "--library" in sys.argv and sys.platform == "win32":
    try:
        from utils.instance import forward_open_library
        _handed_over = forward_open_library()
    except Exception:
        _handed_over = False
    if _handed_over:
        sys.exit(0)

# Before anything else can fail: without this, an error inside any Qt callback made
# PyQt abort the installed app (0xC0000409 in Qt6Core.dll) with no record of why.
# See utils/error_report.py. Covers the background watcher as well.
try:
    from utils.config import APP_DIR as _REPORT_DIR
    from utils.error_report import install as _install_error_report
    _install_error_report(_REPORT_DIR)
except Exception:
    pass

if "--watcher" in sys.argv:
    from core.watcher import run_watcher
    run_watcher()
    sys.exit(0)

from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import qInstallMessageHandler, QtMsgType
from PyQt6.QtGui import QFont

_startup_mark("PyQt6 imported")

def _qt_write(stream, text):
    """Write a Qt message, if there is anywhere at all to write it.

    A --windowed build has no console, so sys.stdout and sys.stderr are None. The
    handler below is a callback from Qt's C++ side, and an unhandled Python
    exception there aborts the whole process (0xC0000409) -- so one Qt message that
    happened not to be in the ignore list killed the app outright.

    That is why it died "suddenly": the QSS noise qfluentwidgets produces is all
    ignored, but a background thread finishing (a watchlist check finding a new
    episode, a download starting) can emit a threading warning, which is not, and
    the very first one took the process down.
    """
    try:
        if stream is not None:
            stream.write(text)
    except Exception:
        pass


def suppress_qt_warnings(msg_type, _context, message):
    # Filter out common annoying style sheet warnings from QFluentWidgets / Qt
    ignored_phrases = [
        "does not have a property named",
        "Unknown property",
        "Unable to set geometry",
        "QApplication: QSS contains",
        "📢 Tips: QFluentWidgets Pro is now released. Click https://qfluentwidgets.com/pages/pro to learn more about it."
    ]
    if any(phrase in message for phrase in ignored_phrases):
        return

    # Write other messages to standard stderr/stdout
    if msg_type == QtMsgType.QtDebugMsg:
        _qt_write(sys.stdout, f"Debug: {message}\n")
    elif msg_type == QtMsgType.QtInfoMsg:
        _qt_write(sys.stdout, f"Info: {message}\n")
    elif msg_type == QtMsgType.QtWarningMsg:
        _qt_write(sys.stderr, f"Warning: {message}\n")
    elif msg_type == QtMsgType.QtCriticalMsg:
        _qt_write(sys.stderr, f"Critical: {message}\n")
        _record_qt("Qt critical", message)
    elif msg_type == QtMsgType.QtFatalMsg:
        # Qt tears the process down itself after this returns. Raising SystemExit
        # here would be one more unhandled exception inside a C++ callback.
        _qt_write(sys.stderr, f"Fatal: {message}\n")
        _record_qt("Qt fatal (the app is about to close)", message)


def _record_qt(kind, message):
    """The windowed app has no console: keep serious Qt messages in the report."""
    try:
        from utils.error_report import record
        record(kind, message)
    except Exception:
        pass

# Silently suppress visual parsing warnings to keep the console clean
qInstallMessageHandler(suppress_qt_warnings)

def launch_watcher():
    """Start the lightweight background watcher, if cloud notifications are enabled.

    A frozen build runs this same exe with --watcher. That matters: aed_watcher.pyw
    is not bundled (tools/build_release.py ships only assets/ and tools/), so the
    previous `if os.path.exists(watcher_pyw)` test was always False on an installed
    copy and the app never started a watcher at all. The Windows Run key at login was
    the only thing that ever did, which is why this PC kept being reported offline.

    Safe to call more than once: the watcher exits immediately if another one is
    already running. Also refreshes the Windows startup entry -- see
    utils.config.start_background_watcher for why that must happen on every start.
    """
    try:
        from utils.config import start_background_watcher
        start_background_watcher()
    except Exception:
        pass


def cleanup_old_exe():
    if getattr(sys, 'frozen', False):
        old_exe_path = sys.executable + ".old"
        for _ in range(30):
            try:
                os.chmod(old_exe_path, 0o777) # Strip Read-Only flag
                os.remove(old_exe_path)
                break
            except Exception:
                time.sleep(2)

if __name__ == "__main__":
    # Grey anti-aliased, unhinted text instead of ClearType's fringes (ui/theme.py).
    from ui.theme import qt_args, smooth_text
    from utils.leave import leave              # sys.exit() crashes in PyQt's clean-up
    app = QApplication(qt_args(sys.argv))
    smooth_text(app)
    _startup_mark("QApplication created")

    # "Fusion" instantly removes ugly grey borders from dropdowns
    app.setStyle("Fusion")

    # Scrolling animated at the monitor's refresh rate, not Qt's fixed 60 Hz.
    from ui import smooth_scroll
    smooth_scroll.install()

    # The app's own Windows identity, before any window opens: the taskbar then
    # shows the window's icon (in the user's colours, ui/app_icon.py) instead of
    # the .exe's built-in one.
    from ui import app_icon as _app_icon
    _app_icon.set_app_id()

    # App icon (title bar, taskbar, Alt-Tab) until the coloured one replaces it
    # below. Resolve from the PyInstaller bundle when frozen, else from the repo.
    from PyQt6.QtGui import QIcon
    _base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    _icon_path = os.path.join(_base, "assets", "app_icon.ico")
    if os.path.exists(_icon_path):
        app.setWindowIcon(QIcon(_icon_path))

    # Run exe cleanup in the background
    threading.Thread(target=cleanup_old_exe, daemon=True).start()
    
    # Load system configurations and database
    from utils.config import load_config, PROFILE_DIR
    from utils.database import init_db
    
    # Today's backup, or the restore asked for, before anything reads the files. Not
    # beside a running app (this launch only focuses its window): it has them open.
    from utils.instance import app_is_running
    if not app_is_running():
        from utils import backup
        backup.at_start()

    init_db()
    load_config()
    if not os.path.exists(PROFILE_DIR):
        os.makedirs(PROFILE_DIR)
    _startup_mark("config + database ready")

    # Start background bootstrap of downloader and extractor engines
    from utils.tools_manager import ensure_aria2c, ensure_unrar
    threading.Thread(target=ensure_aria2c, daemon=True).start()
    threading.Thread(target=ensure_unrar, daemon=True).start()

    def _clear_orphaned_browsers():
        """Drop headless browsers a previous run left behind.

        The shared search browser is only shut down on a clean exit, so a crash
        orphans a headless Chrome that nothing ever reaps. They accumulate across
        crashes -- close to a gigabyte of dead Chrome was found on one machine -- and
        a loaded machine is exactly when the UI starts stuttering. The cutoff is this
        process's own start time, so only leftovers die, never a browser this run
        opens a moment from now.
        """
        try:
            import psutil
            from core.selenium_engine import kill_stuck_chrome_processes
            kill_stuck_chrome_processes(started_before=psutil.Process().create_time())
        except Exception:
            pass

    threading.Thread(target=_clear_orphaned_browsers, daemon=True).start()
        
    # Force Native Fluent Dark Mode.
    # qfluentwidgets pulls in scipy.ndimage (~270ms) purely for an acrylic blur this
    # app never uses, so keep that off the launch path -- see utils.fast_start.
    from utils.fast_start import defer_scipy, undefer_scipy
    defer_scipy()
    from qfluentwidgets import setTheme, Theme, setThemeColor
    undefer_scipy()
    setTheme(Theme.DARK)
    # Design A (ui/theme.py): its main colour, and its font registered for the
    # screens rebuilt in it.
    from ui import theme as design
    setThemeColor(design.ACCENT)
    design.load_fonts()
    # Text as heavy as the browser draws it, in every widget (ui/theme.py).
    design.tune_text(app)
    from utils.config import app_settings as _settings
    design.set_background(_settings.get("background_color"), restyle_now=False)   # Settings > Appearance
    design.set_accent(_settings.get("accent_color"), restyle_now=False)
    # The icon (window, taskbar, tray) in those colours, redrawn when they change.
    from ui import app_icon
    app_icon.install(app)
    _startup_mark("qfluentwidgets imported + theme set")

    # Every hint in the app draws as a Fluent tooltip (see ui/tooltips.py).
    from ui.tooltips import install_fluent_tooltips
    install_fluent_tooltips(app)
    # A widget cut loose from its parent never opens as an empty "python"
    # window; each one is logged to APP_DIR/stray_windows.log (ui/stray_windows.py).
    from ui import stray_windows
    stray_windows.install(app)
    # Dropdowns fade in place instead of sliding, which stuttered (ui/menus.py).
    from ui.menus import install_smooth_menus
    install_smooth_menus()
    # Notifications, menus, dropdown lists and dialogs in design A (ui/popups.py).
    from ui import popups
    popups.install()

    # Load and apply the modern WinUI 3 custom stylesheet to standard controls
    from ui.styles import app_qss, generate_ui_icons
    check_icon, arrow_icon = generate_ui_icons()
    # Its text in the design's font, so it gets the screen weight like the rest;
    # its checkboxes, focus lines and progress bars in the accent, again when the
    # accent changes (Settings > Appearance).
    _qss_now = []

    def _apply_app_qss():
        qss = app_qss(design.ACCENT, check_icon, arrow_icon, design.css_family())
        if _qss_now != [qss]:
            _qss_now[:] = [qss]
            app.setStyleSheet(qss)
    _apply_app_qss()
    design.on_change(_apply_app_qss)

    # The default font for text no stylesheet sets: the design's, at the size the
    # old Segoe UI Variable Text default had (it got no screen weight).
    font = QFont(design.family(), 10)
    font.setFamilies([design.family(), design.FALLBACK_FAMILY, "Segoe UI"])
    app.setFont(design.ink_tuned(font))
    # Again: the new app font dropped smooth_text's unhinted glyphs, and every
    # stylesheet font is resolved from it (they came out hinted, unlike t.font()).
    smooth_text(app)
    _startup_mark("stylesheet + font applied")

    # Acquire Windows Named Mutex so only ONE GUI instance ever runs
    import ctypes
    from ctypes import wintypes
    _main_app_mutex = None
    if sys.platform == "win32":
        ERROR_ALREADY_EXISTS = 183
        # Every signature below is declared explicitly. The callback used to be
        # WINFUNCTYPE(c_bool, ...) while EnumWindowsProc returns BOOL -- a 4-byte int,
        # not a 1-byte bool. Returning the wrong width corrupted the stack, so opening
        # the app while it was already running killed the second instance with
        # STATUS_STACK_BUFFER_OVERRUN (0xC0000409) instead of focusing the first.
        # Handles are pointer-sized too: without a restype, ctypes truncates them to
        # 32 bits on a 64-bit build.
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32 = ctypes.WinDLL("user32", use_last_error=True)

        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE

        # One name for the lock, shared with utils/instance.py (tools/dev_run.py
        # gives its sandbox another, so it runs beside the installed app).
        from utils.instance import MUTEX_NAME
        _main_app_mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            # Another instance is already running -> bring it to front and exit
            try:
                ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
                user32.EnumWindows.argtypes = [ENUMPROC, wintypes.LPARAM]
                user32.EnumWindows.restype = wintypes.BOOL
                user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
                user32.GetWindowTextLengthW.restype = ctypes.c_int
                user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
                user32.GetWindowTextW.restype = ctypes.c_int
                for _fn in ("ShowWindow", "BringWindowToTop", "SetForegroundWindow", "SwitchToThisWindow"):
                    getattr(user32, _fn).restype = wintypes.BOOL
                user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
                user32.BringWindowToTop.argtypes = [wintypes.HWND]
                user32.SetForegroundWindow.argtypes = [wintypes.HWND]
                user32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
                user32.IsIconic.argtypes = [wintypes.HWND]
                user32.IsIconic.restype = wintypes.BOOL

                def _enum_win_cb(hwnd, _lparam):
                    length = user32.GetWindowTextLengthW(hwnd)
                    if length > 0:
                        buf = ctypes.create_unicode_buffer(length + 1)
                        user32.GetWindowTextW(hwnd, buf, length + 1)
                        # The title carries the version ("... | Version 4.4.0"), so match
                        # on the prefix rather than the whole string.
                        if buf.value.startswith("Auto Episodes Downloader"):
                            if user32.IsIconic(hwnd):           # a maximized window stays so
                                user32.ShowWindow(hwnd, 9)      # SW_RESTORE
                            user32.BringWindowToTop(hwnd)
                            user32.SetForegroundWindow(hwnd)
                            user32.SwitchToThisWindow(hwnd, True)
                            return False   # found it; stop enumerating
                    return True

                # Held in a local so the trampoline cannot be collected mid-enumeration.
                _cb = ENUMPROC(_enum_win_cb)
                user32.EnumWindows(_cb, 0)
            except Exception:
                pass
            from utils.start_check import opened
            opened()                      # started by the setup: it works, one is open already
            # The early hand-over found no window yet (it was still opening).
            if "--library" in sys.argv or "--download-next" in sys.argv:
                try:
                    from utils.instance import forward_open_library, forward_download_next
                    if "--download-next" in sys.argv:
                        forward_download_next()
                    else:
                        forward_open_library()
                except Exception:
                    pass
            leave(0)

    # Fresh logs every session, the last few sessions' kept in logs/. Placed after the instance
    # check -- a second launch that only focuses the running window must not wipe
    # that window's logs -- and before anything below opens one (the watchdog's
    # ui_stalls.log, the watcher's watcher.log).
    try:
        from utils.config import APP_DIR as _APP_DIR
        from utils.log_cleanup import put_away_logs
        _cleared, _busy = put_away_logs(_APP_DIR)
        _startup_mark(f"logs put away ({len(_cleared)})"
                      + (f", in use: {', '.join(_busy)}" if _busy else ""))
    except Exception as _log_err:
        print(f"[logs] could not put the old logs away: {type(_log_err).__name__}: {_log_err}")
    # The app's own log (utils/app_log.py): what failed quietly this session.
    # After the clearing above, so it starts empty like the rest.
    try:
        from utils.config import APP_DIR as _APP_DIR, APP_VERSION as _VERSION
        from utils import app_log
        app_log.setup(_APP_DIR)
        app_log.get("main").info("Version %s started on %s", _VERSION, time.strftime("%Y-%m-%d"))
    except Exception:
        pass
    try:                                       # off the start's path: there can be hundreds
        from utils.log_cleanup import remove_work_folders
        threading.Thread(target=remove_work_folders, name="work-folders", daemon=True).start()
    except Exception:
        pass

    # Launched at login with --autostart: stay only if a remote download command is
    # waiting, so this one launch has to ask the cloud before showing anything. A
    # normal launch never waits on the network: that call (up to 8 s) used to sit
    # in front of every window. AppWindow polls for commands as soon as it is up.
    from utils.config import cloud_fetch_commands, app_settings
    initial_commands = []
    if "--autostart" in sys.argv:
        if app_settings.get("cloud_notify_enabled"):
            initial_commands = cloud_fetch_commands()
        if not initial_commands:
            leave(0)
    _startup_mark("remote commands checked")

    # Now import and instantiate the main app window
    from ui.app_window import AppWindow
    _startup_mark("ui.app_window imported")
    window = AppWindow(autostart_commands=initial_commands, open_library="--library" in sys.argv,
                       download_next="--download-next" in sys.argv)
    _startup_mark("AppWindow built")
    if os.environ.get("AED_STARTUP_LOG"):
        window.tabs_built_hook = lambda: _startup_mark("remaining tabs built")
    # Finger drags scroll the pages and lists (Qt treats them as mouse drags otherwise).
    from ui.touch import install as _install_touch
    _install_touch(app)
    window.show_first()           # maximized at once when it was closed maximized
    _startup_mark("window shown")
    from PyQt6.QtCore import QTimer as _Opened
    from utils.start_check import opened
    _Opened.singleShot(0, opened)     # tells the setup this version works, once events run
    if os.environ.get("AED_STARTUP_LOG"):
        # Paint and the deferred tabs happen once the event loop runs.
        from PyQt6.QtCore import QTimer as _QTimer
        _QTimer.singleShot(0, lambda: _startup_mark("event loop running"))

    # Opt-in freeze recorder (AED_UI_WATCHDOG=1 or --watchdog). Does nothing otherwise.
    #
    # Asking for it and getting silence must never happen again: this whole block used
    # to swallow every exception, so when utils/ui_watchdog.py was deleted the import
    # failed, the watchdog quietly did nothing, and it looked armed while recording
    # nothing at all. If it was asked for and cannot start, say so.
    _wd_asked = ("--watchdog" in sys.argv) or bool(os.environ.get("AED_UI_WATCHDOG"))
    try:
        from utils.ui_watchdog import start as _start_ui_watchdog, log_path as _wd_log
        if _start_ui_watchdog():
            print(f"[watchdog] armed -> {_wd_log()}")
        elif _wd_asked:
            print("[watchdog] REQUESTED BUT NOT ARMED (PyQt timer unavailable)")
    except Exception as _wd_err:
        if _wd_asked:
            print(f"[watchdog] REQUESTED BUT FAILED TO START: "
                  f"{type(_wd_err).__name__}: {_wd_err}")

    # Check for updates in the background ONLY after the window is fully initialized and listening!
    from core.updater import check_for_updates_silently
    threading.Thread(target=check_for_updates_silently, daemon=True).start()

    # Keyboard shortcuts: check each still works -- still launches this copy (an
    # update or a move changes the path) and Windows still holds its keys -- and
    # repair it if not (utils.shortcut.health). Background: it may wait for
    # Explorer. Anything the user must act on comes up in the window.
    def _check_shortcuts():
        try:
            from utils.shortcut import ACTIONS, health
            from utils.config import config_lock, save_config
            keys = [k for info in ACTIONS.values() for k in (info["setting"], info["target_setting"])]
            with config_lock:
                settings = {k: app_settings.get(k) for k in keys if app_settings.get(k)}
            changed, warnings = health(settings)
            if changed:
                with config_lock:
                    for k in keys:
                        if settings.get(k):
                            app_settings[k] = settings[k]
                save_config()
            for message in warnings:
                window.shortcut_warning.emit(message)
        except Exception:
            from utils.app_log import get as _get_log
            _get_log("main").exception("Checking the keyboard shortcuts failed")
    threading.Thread(target=_check_shortcuts, daemon=True).start()

    # Start the watcher NOW rather than on the way out. It is what reports this PC as
    # online, and launching it only after app.exec() returned meant a crash -- or a
    # kill, or a power cut -- left nothing running at all, so the cloud marked the PC
    # offline and the Discord "download" button refused to queue anything. The watcher
    # pauses itself while this app is up (see core/watcher.py) and refuses to start a
    # second copy, so starting it early costs a sleeping process and nothing else.
    launch_watcher()

    exit_code = app.exec()

    # Release mutex on exit
    if _main_app_mutex:
        ctypes.windll.kernel32.CloseHandle(_main_app_mutex)

    # Again on the way out, in case the one above died during the session.
    launch_watcher()

    from utils.backup import relaunch
    if not relaunch():            # only after a restore was asked for
        from core.updater import install_on_exit
        install_on_exit()         # the update the user wanted once the app is closed

    leave(exit_code)