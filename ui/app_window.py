from PyQt6.QtCore import Qt, QTimer, QEvent, QRect, pyqtSignal
from PyQt6.QtWidgets import QApplication
from qfluentwidgets import (FluentWindow, MessageBoxBase,
                            SubtitleLabel, BodyLabel, PushButton)

from ui import icons
from ui.downloader_tab import DownloaderWidget
from ui.progress_tab import ProgressTab
from ui.notifier import Notifier, finished_message, new_episodes_message
from ui.name_select import selectable
# The other tabs (and selenium, which they pull in) are imported in
# AppWindow._build_tabs, after the window is on screen.
from core.signals import signals
from utils.config import APP_VERSION, app_settings, get_watchlist
from utils.naming import VIDEO_EXTENSIONS


# Small enough for a 1080p laptop at 150% scaling (1280x720 usable) or 1280x720
# at 125%; every tab is laid out to fit this (see ui/responsive.py).
MIN_WIDTH, MIN_HEIGHT = 860, 520
# An unexpected error is said at most this often (seconds): one that repeats
# (a timer failing every second) must not bury the window in notices.
ERROR_NOTICE_GAP = 600


def open_app_folder():
    """The app folder in Explorer: app.log, last_errors.txt and the rest."""
    import os
    from utils.config import APP_DIR
    try:
        os.startfile(APP_DIR)
    except OSError:
        pass


def show_in_explorer(path):
    """Explorer with this file selected (its folder when the file is gone)."""
    import os
    import subprocess
    path = os.path.normpath(path)
    try:
        if os.path.exists(path):
            subprocess.Popen(f'explorer /select,"{path}"')
        else:
            os.startfile(os.path.dirname(path))
    except OSError:
        pass


def error_notice_due(last_shown, now, gap=ERROR_NOTICE_GAP):
    """Whether to tell the user about an error recorded `now`, when the last
    notice went up at `last_shown` (None: none yet this session)."""
    return last_shown is None or now - last_shown >= gap


def place_window(settings, screens, primary):
    """Where the window opens: its saved geometry when that lies wholly on one
    display, else centred on the display it was mostly on (the main one when it
    is on none, a display unplugged since), shrunk to fit if it is bigger.
    `screens` and `primary` are the displays' available areas (taskbar left out).

    Only the top-left corner on the main display used to be checked: a window
    saved 1170 px tall at y 366, on a display 1104 px tall (2560 x 1440 at 125%),
    opened with its bottom 432 px off the screen and What's new's Next button
    with it; and one saved on a display left of the main one (negative x) was
    always moved off it."""
    def number(key, default):
        try:
            return int(settings.get(key, default))
        except (TypeError, ValueError):
            return default
    w, h = number("window_width", 1100), number("window_height", 800)
    x, y = number("window_x", -1), number("window_y", -1)
    if w < MIN_WIDTH or h < MIN_HEIGHT:
        # Smaller than the window can be: what the shrinking save left (see
        # AppWindow.restore_rect), not a size anyone chose -- the default, centred.
        w, h, x, y = 1100, 800, -1, -1
    saved = QRect(x, y, w, h)
    unplaced = x == -1 and y == -1                     # never saved: the default
    screens = [s for s in screens if not s.isEmpty()] or [primary]

    def overlap(s):
        r = s.intersected(saved)
        return r.width() * r.height() if not r.isEmpty() else 0
    best = max(screens, key=overlap)
    if unplaced or overlap(best) == 0:
        best = primary
    if not unplaced and best.contains(saved):
        return saved
    w, h = min(w, best.width()), min(h, best.height())
    return QRect(best.x() + (best.width() - w) // 2, best.y() + (best.height() - h) // 2, w, h)


class MissingEpisodesDialog(MessageBoxBase):
    """Asks what to do when "Start Watching" is pressed but part of the download is
    missing. `choice` is one of "start", "retry" or "cancel"."""

    def __init__(self, missing, total, parent=None):
        super().__init__(parent)
        self.choice = "cancel"

        from ui.downloader_tab import compact_episode_spec
        n = len(missing)
        heading = SubtitleLabel(f"{n} episode{'s' if n != 1 else ''} didn't download")
        detail = BodyLabel(
            f"Missing: {compact_episode_spec(missing)}\n"
            f"{total - n} of {total} episodes are ready to watch."
        )
        detail.setWordWrap(True)
        self.viewLayout.addWidget(heading)
        self.viewLayout.addWidget(detail)

        self.yesButton.setText("Start anyway")
        self.cancelButton.setText("Cancel")
        self.retryButton = PushButton("Retry missing episodes")
        self.retryButton.setCursor(Qt.CursorShape.PointingHandCursor)
        # Sits between "Start anyway" and "Cancel".
        self.buttonLayout.insertWidget(1, self.retryButton)

        self.yesButton.clicked.connect(lambda: setattr(self, "choice", "start"))
        self.retryButton.clicked.connect(self._on_retry)
        self.cancelButton.clicked.connect(lambda: setattr(self, "choice", "cancel"))

    def _on_retry(self):
        self.choice = "retry"
        self.accept()


class HdChoiceDialog(MessageBoxBase):
    """A Watchlist / Discord download's episode is only out in HD so far: take it
    now, or wait for FHD (core/hd_choice.py). `choice` is "hd" or "wait" once
    answered; Escape or the window's own close count as waiting, the quality the
    user had asked for. Nobody answering for hd_choice.ANSWER_SECONDS closes it
    with `choice` None (the run then looks once more and takes FHD if it's out)."""

    def __init__(self, profile, episode, parent=None, timeout_ms=None):
        super().__init__(parent)
        from qfluentwidgets import CheckBox
        from core import hd_choice
        self.choice = None
        wait_min = hd_choice.WAIT_SECONDS // 60
        heading = SubtitleLabel(f"Ep {episode} isn't out in FHD yet")
        detail = BodyLabel(f"{profile} Ep {episode} is only on the site in HD (720p) so far. "
                           f"FHD (1080p) usually follows a few minutes later.")
        selectable(detail, profile)
        detail.setWordWrap(True)
        how = BodyLabel(f"Waiting looks at the page every {hd_choice.RECHECK_SECONDS // 60} minutes "
                        f"for up to {wait_min}, then downloads HD if FHD still isn't there. "
                        "The other episodes keep downloading meanwhile.")
        how.setWordWrap(True)
        how.setStyleSheet("color: #999999;")
        self.check_always = CheckBox("Do this every time (you can change it in the Downloader tab)")
        self.check_always.setCursor(Qt.CursorShape.PointingHandCursor)
        self.viewLayout.addWidget(heading)
        self.viewLayout.addWidget(detail)
        self.viewLayout.addWidget(how)
        self.viewLayout.addSpacing(4)
        self.viewLayout.addWidget(self.check_always)
        self.widget.setMinimumWidth(480)

        self.yesButton.setText(f"Wait for FHD (up to {wait_min} min)")
        self.cancelButton.setText("Download HD now")
        # Each button records its answer before closing. MessageBoxBase's own Cancel
        # handler ran first and closed with no answer, which reject() read as "wait".
        self.yesButton.clicked.disconnect()
        self.cancelButton.clicked.disconnect()
        self.yesButton.clicked.connect(lambda: self._answer(hd_choice.WAIT))
        self.cancelButton.clicked.connect(lambda: self._answer(hd_choice.HD))
        self._timer = None
        if timeout_ms:
            self._timer = QTimer(self)
            self._timer.setSingleShot(True)
            self._timer.timeout.connect(self._give_up)
            self._timer.start(timeout_ms)

    @property
    def remember(self):
        return self.choice is not None and self.check_always.isChecked()

    def _answer(self, choice):
        self.choice = choice
        self.accept()

    def reject(self):
        # Escape: wait for the quality that was asked for.
        from core import hd_choice
        if self.choice is None and not getattr(self, "_gave_up", False):
            self.choice = hd_choice.WAIT
        super().reject()

    def _give_up(self):
        self._gave_up = True
        self.choice = None
        super().reject()


def _episode_files(folder, episodes):
    """Map each episode number to its downloaded file, or None if it is missing.

    Downloads are saved as "<profile> Ep<n>.<ext>"; the digit boundary stops "Ep5"
    from matching "Ep50", and a duplicate lands as "Ep5 (2).mp4".
    """
    import os
    import re
    found = {}
    try:
        videos = [os.path.join(folder, f) for f in os.listdir(folder)
                  if f.lower().endswith(VIDEO_EXTENSIONS)]
    except Exception:
        videos = []
    for ep in sorted(set(episodes or [])):
        pattern = re.compile(rf"Ep{ep}(?!\d)", re.IGNORECASE)
        matches = sorted(v for v in videos if pattern.search(os.path.basename(v)))
        found[ep] = matches[0] if matches else None
    return found


def _play_first_video(folder, parent=None, episodes=None):
    """Open the first episode of the session that just finished.

    `episodes` is that session's episode numbers. Downloads are saved as
    "<profile> Ep<n>.<ext>", so we look for those specific numbers in order and play
    the earliest one present -- otherwise a folder already holding episodes 1-4 would
    start at 1 when the user just downloaded 5-10. Falls back to the naturally first
    video (then the folder itself) when nothing matches.
    """
    import os
    import re
    from qfluentwidgets import InfoBar, InfoBarPosition

    def warn(title, content):
        InfoBar.warning(title=title, content=content, orient=Qt.Orientation.Horizontal,
                        isClosable=True, position=InfoBarPosition.TOP,
                        duration=4000, parent=parent)

    if not folder or not os.path.isdir(folder):
        warn("Folder Not Found", "The download folder no longer exists.")
        return
    try:
        videos = [os.path.join(folder, f) for f in os.listdir(folder)
                  if f.lower().endswith(VIDEO_EXTENSIONS)]
    except Exception:
        videos = []

    # The session's episodes in order: the first is played, the rest are queued
    # (mpv.net takes them as a playlist; another player just gets the first).
    playlist = [p for p in _episode_files(folder, episodes).values() if p]

    if not playlist:
        def natural_key(path):
            name = os.path.basename(path)
            return [int(t) if t.isdigit() else t.lower() for t in re.split(r'(\d+)', name)]
        playlist = sorted(videos, key=natural_key)[:1]

    try:
        if playlist:
            from utils.mpvnet import open_videos
            open_videos(playlist)
        else:
            os.startfile(folder)
    except Exception as e:
        warn("Playback Error", f"Could not open it: {e}")


class AppWindow(FluentWindow):
    # A keyboard shortcut needs the user (from main.py's startup check thread).
    shortcut_warning = pyqtSignal(str)
    # An unexpected error was written to last_errors.txt (utils/error_report.py),
    # from any thread: its one-line summary.
    error_recorded = pyqtSignal(str)

    def __init__(self, autostart_commands: list | None = None, open_library: bool = False,
                 download_next: bool = False):
        super().__init__()
        self.shortcut_warning.connect(self._show_shortcut_warning)
        self._error_notice_at = None
        self.error_recorded.connect(self._show_error_notice)
        from utils import error_report
        error_report.on_error(self.error_recorded.emit)
        # The keyboard shortcuts' messages from a second launch (utils/instance.py).
        from utils.instance import open_library_message_id, message_id, DOWNLOAD_NEXT_MESSAGE
        self._open_library_msg = open_library_message_id()
        self._download_next_msg = message_id(DOWNLOAD_NEXT_MESSAGE)

        self.setWindowTitle(f"Auto Episodes Downloader | Version {APP_VERSION}")
        from ui import app_icon
        app_icon.dress(self)

        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)
        # Moves over the window's own edge pixels: the button there lights up
        # (see edge_target).
        self.setMouseTracking(True)

        # The saved position and size, kept wholly on a display.
        self.setGeometry(place_window(
            app_settings, [s.availableGeometry() for s in QApplication.screens()],
            QApplication.primaryScreen().availableGeometry()))

        # Saved maximized: show_first opens it maximized straight away. It used to
        # open at the saved size and maximize 50 ms later -- a timer that only ran
        # after the first paint and the tabs' build, so the small window stayed up
        # for most of a second, then jumped (2026-12-07).
        self.opens_maximized = bool(app_settings.get("window_maximized", False))
        # The saved size while a window opened maximized hasn't been restored yet
        # (Windows would restore it to the full display it was laid out at), and
        # the last size it had when neither maximized nor minimized.
        self._restore_rect = None
        self._normal_rect = None
        self._normal_timer = QTimer(self)
        self._normal_timer.setSingleShot(True)
        self._normal_timer.setInterval(200)
        self._normal_timer.timeout.connect(self._note_normal)

        # Only the Downloader (the tab the window opens on) and Active Tasks are
        # built now. The other tabs were most of the window's build time, so they
        # are built right after the window has painted (see _build_tabs); their
        # navigation items are there from the start, and clicking one early builds
        # them on the spot.
        self.downloader_interface = DownloaderWidget()
        self.progress_interface = ProgressTab()
        self.search_interface = None
        self.manager_interface = None
        self.watch_later_interface = None
        self.watchlist_interface = None
        self.player_interface = None
        self.news_interface = None
        self.settings_interface = None
        self._tabs_built = False
        self.notifier = Notifier(self)   # Windows notifications (finished runs, new episodes)

        self.downloader_interface.setObjectName("downloader_interface")
        self.progress_interface.setObjectName("progress_interface")

        # Wide windows: every tab in one centred column of the same width
        # (theme.PAGE_MAX_W), so all of them start at the same x at any size.
        # Each tab used to have its own cap (1200 to 2000), centred: the left
        # edge jumped from tab to tab. Settings and Video player cap their forms
        # inside it, left-aligned (the consistency spec).
        from ui.responsive import cap_width
        from ui.theme import PAGE_MAX_W
        self._width_caps = [cap_width(page, PAGE_MAX_W)
                            for page in (self.downloader_interface, self.progress_interface)]

        # Track if the progress tab has been added yet
        self.progress_added = False

        self.init_navigation()
        # Ctrl+F, Ctrl+1..7 and F5 (ui/keys.py).
        from ui import keys
        keys.install(self)
        # Started by the Library shortcut (--library): the Library is built now and
        # shown first; every other tab still waits for the first paint.
        self._first_page = self._ensure_library() if open_library else self.downloader_interface
        if open_library:
            self.switchTo(self._first_page)

        # Transparency (Mica/Acrylic) is forced OFF, regardless of system settings.
        self.setMicaEffectEnabled(False)
        self.navigationInterface.setAcrylicEnabled(False)

        # The window around the tabs takes the chosen background colour (Settings >
        # Appearance), so the sidebar and the design A pages are one surface. Only
        # after Mica is off: with it on, the colour animates to transparent instead.
        from ui import theme as design

        def paint_ground():
            from PyQt6.QtGui import QColor
            ground = QColor(design.GROUND)
            self.setCustomBackgroundColor(ground, ground)
            # At once, not qfluentwidgets' 120 ms fade: the tabs' content fills
            # read this colour right after (smooth_scroll.FastPages), and Settings
            # cross-fades the whole change itself (theme.crossfade).
            self.backgroundColorAni.stop()
            self.setBackgroundColor(ground)
        paint_ground()
        design.on_change(paint_ground)

        # Tabs scroll by copying the pixels on screen instead of repainting
        # (ui/smooth_scroll.py): ~2 ms a step instead of ~10.
        from ui import smooth_scroll
        self.fast_pages = smooth_scroll.FastPages(self)

        # Disable the interface switching animation
        if hasattr(self, 'stackedWidget'):
            self.stackedWidget.setAnimationEnabled(False)
        
        # --- THE FIX: Wiring up our signals ---
        self._await_finish_dismiss = False   # finished tab is waiting to be dismissed
        self._finish_seen = False            # ...once it has been looked at

        # Whether a download is running right now. progress_added can't say: the
        # Active Tasks tab deliberately stays open after a download finishes.
        self._download_running = False
        signals.task_started.connect(lambda: setattr(self, "_download_running", True))
        signals.task_finished.connect(lambda *_: setattr(self, "_download_running", False))
        signals.task_cancelled.connect(lambda *_: setattr(self, "_download_running", False))

        signals.task_started.connect(self.show_active_tasks)

        # When downloads finish the tab stays put; it closes on "Start Watching" or
        # as soon as the user navigates elsewhere.
        signals.task_finished.connect(self.on_task_finished)
        signals.run_report.connect(self._on_run_report)
        signals.episode_doubted.connect(self._on_episode_doubted)
        self.progress_interface.watch_requested.connect(self.on_start_watching)
        self.progress_interface.retry_requested.connect(self.on_retry_failed)
        self.stackedWidget.currentChanged.connect(self._dismiss_finished_tab_on_navigate)
        self.stackedWidget.currentChanged.connect(self._sync_manager_to_downloader)
        
        self.downloader_interface.goto_profiles_signal.connect(
            lambda: self.open_tab("manager_interface"))

        # Downloads run back-to-back: the engine handles one at a time.
        from ui.download_queue import DownloadQueue
        self.queue = DownloadQueue(self.downloader_interface, self)
        self.queue.item_started.connect(self._on_queued_started)
        self.queue.ran_dry.connect(self._on_queue_ran_dry)
        # After the queue's own listener: it asks whether anything still runs.
        signals.task_cancelled.connect(self._on_task_cancelled)
        self.stackedWidget.currentChanged.connect(self._close_task_toasts)
        # Everything has ended: sleep or shut down, if that was chosen.
        self._countdown = None
        for ended in (signals.task_finished, signals.task_cancelled, self.queue.ran_dry):
            ended.connect(self._on_all_done)
        signals.task_started.connect(self._stop_countdown)
        self.progress_interface.set_queue(self.queue, self._covers_of)
        self.queue.restore_failures()
        self._later(1500, self._show_last_failures)
        self._later(800, self._say_restored)
        # The day's backup when the app stays open past midnight (utils/backup.py).
        from utils import backup
        self._backup_timer = QTimer(self)
        self._backup_timer.timeout.connect(backup.daily)
        self._backup_timer.start(3600 * 1000)
        self.downloader_interface.queue = self.queue
        # Awake while anything downloads or waits its turn; not while paused.
        for changed in (self.queue.changed, signals.task_finished, signals.task_cancelled,
                        self.queue.ran_dry, self.progress_interface.paused_changed):
            changed.connect(self._sync_awake)
        self.downloader_interface.queue_requested.connect(self._on_queue_requested)
        self.downloader_interface.queue_restored.connect(self._on_queue_restored)

        # Updates (core/updater.py): the startup check, and the sidebar button's.
        self._update_busy = False           # its setup prepares the new version
        self._update_info = None            # the release being downloaded, or ready
        self._update_path = ""              # its setup, once downloaded
        self._update_percent = 0
        self._update_when = ""              # what was chosen: "now", "idle" or "close" (ui/update_panel.py)
        self._update_cut = False            # its download waits for the connection
        # The last answer, while the panel shows it: "check", "ok", "source", "error" or
        # "fail" (_update_state), and say()'s facts for it.
        self._update_said, self._update_facts = "", {}
        self._update_panel = None
        self.update_thread = None
        signals.update_available.connect(self._on_update_found)
        for ended in (signals.task_finished, signals.task_cancelled, self.queue.ran_dry):
            ended.connect(self._a_download_ended)       # a method: Qt drops it with the window
        signals.update_check_result.connect(self._show_update_check_result)
        signals.update_not_installed.connect(self._on_update_not_installed)
        signals.remote_commands_received.connect(self._execute_remote_commands)
        signals.hd_choice_needed.connect(self._ask_hd_choice)

        # The rest of the tabs: once the window is on screen (first paint), with a
        # fallback in case no paint arrives (minimised, off-screen).
        self._first_paint_seen = False
        self._first_page.installEventFilter(self)             # the page shown first
        QTimer.singleShot(1500, self._build_tabs)

        # Silent background sync of watchlist & seen episodes with Cloud Service on launch
        if app_settings.get("cloud_notify_enabled"):
            from utils.config import _trigger_bg_cloud_sync
            QTimer.singleShot(2000, _trigger_bg_cloud_sync)
            # Commands every 30 s, the same as the background watcher (see
            # core/watcher.py for why). Each poll also counts as the heartbeat.
            from core.watcher import POLL_SECONDS
            self._cloud_poll_timer = QTimer(self)
            self._cloud_poll_timer.timeout.connect(self._poll_cloud_commands)
            self._cloud_poll_timer.start(POLL_SECONDS * 1000)
            # The first poll right after the window is up (in the background):
            # main.py no longer fetches commands before showing it.
            QTimer.singleShot(0, self._poll_cloud_commands)

        # Started by a remote download command: no "What's new" over it this launch.
        self._remote_start = bool(autostart_commands)
        if autostart_commands:
            QTimer.singleShot(600, lambda: self._execute_remote_commands(autostart_commands))
        # Started by Play next for an episode that isn't downloaded: once the
        # window is up, so the message shows on it.
        if download_next:
            QTimer.singleShot(300, self.download_next)

    def raise_to_front(self):
        """Bring the window forward, e.g. when a remote download command arrives.

        Kept after the system tray was removed: this is window elevation, not a tray
        restore. Staying resident in the tray is now the featherweight watcher's job
        (core/watcher.py), which launches this app on demand instead of keeping a
        whole Qt process in memory waiting.
        """
        # Un-minimized into the state it had: a maximized window stays maximized
        # (showNormal and SW_RESTORE both shrank it to its normal size).
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized | Qt.WindowState.WindowActive)
        self.show()
        self.activateWindow()
        self.raise_()
        import sys
        if sys.platform == "win32":
            try:
                import ctypes
                hwnd = int(self.winId())
                if ctypes.windll.user32.IsIconic(hwnd):
                    ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE: back to maximized if it was
                ctypes.windll.user32.BringWindowToTop(hwnd)
                ctypes.windll.user32.SetForegroundWindow(hwnd)
                ctypes.windll.user32.SwitchToThisWindow(hwnd, True)
            except Exception:
                pass

    def _poll_cloud_commands(self):
        """Background poller for remote download commands; the service also takes each
        poll as this PC's heartbeat."""
        import threading
        # One poll at a time: a slow or cold-starting service must not let ticks pile
        # up threads behind it.
        if getattr(self, "_cloud_poll_busy", False):
            return
        self._cloud_poll_busy = True

        def _bg():
            try:
                from utils.config import cloud_fetch_commands
                cmds = cloud_fetch_commands()
                if cmds:
                    signals.remote_commands_received.emit(cmds)
            finally:
                self._cloud_poll_busy = False
        threading.Thread(target=_bg, daemon=True).start()

    def _execute_remote_commands(self, commands: list[dict]):
        if not commands:
            return
        from utils.config import cloud_ack_command, get_watchlist
        from qfluentwidgets import InfoBar, InfoBarPosition

        if not hasattr(self, "_processed_cmd_ids"):
            self._processed_cmd_ids = set()

        # Immediately ACK commands to Render so future polls never see them
        new_commands = []
        for cmd in commands:
            cmd_id = cmd.get("id")
            if cmd_id:
                cloud_ack_command(cmd_id)
            if cmd_id and cmd_id in self._processed_cmd_ids:
                continue
            if cmd_id:
                self._processed_cmd_ids.add(cmd_id)
            new_commands.append(cmd)

        if not new_commands:
            return

        self.raise_to_front()
        self.switchTo(self.downloader_interface)

        # Deduplicate incoming commands to prevent multiple identical downloads
        seen_keys = set()
        items_to_download = []
        for cmd in new_commands:
            url = cmd.get("anime_url", "")
            title = cmd.get("anime_title", "")
            ep_spec = str(cmd.get("episodes", "") or "").strip()
            
            if not url:
                continue

            # Witanime moved (witanime.life/.net -> witanime.site). Commands queued before
            # that still carry the old URL; rewrite it so the local entry still matches.
            from utils.config import migrate_witanime_url
            url = migrate_witanime_url(url)

            def _norm(u):
                import re
                return re.sub(r"^https?://(www\.)?", "", u).rstrip("/")

            # Find matching watchlist entry for template & domain
            entry = next((w for w in get_watchlist() if _norm(w.get("url", "")) == _norm(url)), None)

            if not entry:
                InfoBar.error(
                    "Cloud Download Failed",
                    f"Watchlist entry missing for {title or url}. Update it in the app and trigger again.",
                    parent=self,
                    position=InfoBarPosition.TOP,
                    duration=5000
                )
                continue

            if not any(ch.isdigit() for ch in ep_spec):
                latest = entry.get("latest_max") or entry.get("seen_max") or 0
                if not latest:
                    InfoBar.error(
                        "Cloud Download Failed",
                        f"Cannot resolve latest episode for {title or url}.",
                        parent=self,
                        position=InfoBarPosition.TOP,
                        duration=5000
                    )
                    continue
                ep_spec = str(latest)

            key = (url, ep_spec)
            if key not in seen_keys:
                seen_keys.add(key)
                self._acknowledge_remote(entry, ep_spec)
                template = entry.get("latest_template") if entry else ""
                domain = entry.get("domain") if entry else ("witanime" if "witanime" in url else "animerco")
                if not template:
                    template = url
                items_to_download.append((title or url, template, domain, 0, ep_spec))

        if items_to_download:
            self._queue_remote_downloads(items_to_download)

    def _acknowledge_remote(self, entry, ep_spec):
        """Episodes asked for from Discord count as taken, the way "Download new"
        in the Watchlist counts them. Before this they stayed "new": the card kept
        offering them, and every 30-minute check flagged them again.

        seen_max only moves across an unbroken run from the last seen episode, as
        in the Watchlist's own picker, so a skipped episode stays flagged."""
        from ui.downloader_tab import spec_to_ranges
        from utils.config import update_watch
        wanted = {e for a, b in spec_to_ranges(ep_spec) for e in range(a, b + 1)}
        seen = new_seen = int(entry.get("seen_max") or 0)
        while new_seen + 1 in wanted:
            new_seen += 1
        if new_seen == seen:
            return
        latest = int(entry.get("latest_max") or 0)
        update_watch(entry["url"], seen_max=new_seen, new_count=max(0, latest - new_seen),
                     notified_max=max(new_seen, int(entry.get("notified_max") or 0)))
        if self.watchlist_interface is not None:
            self.watchlist_interface.refresh_cards()

    # ------------------------------------------------ the queue (ui/download_queue.py)

    def _covers_of(self, titles):
        """A cover file ("" for none) for each title downloading or waiting: its
        profile's, else the followed or saved anime's of that name."""
        import os
        from utils import watch_later as wl
        from utils.naming import safe_folder_name
        try:
            covers = self.downloader_interface._profile_covers(titles)
            if not all(covers):
                named = {}
                for e in get_watchlist() + wl.entries():
                    if e.get("cover") and os.path.exists(e["cover"]):
                        named.setdefault(safe_folder_name(e.get("title") or ""), e["cover"])
                covers = [c or named.get(safe_folder_name(n), "") for c, n in zip(covers, titles)]
            return covers
        except Exception:
            from utils.app_log import get as _get_log
            _get_log(__name__).exception("Finding the queue's covers failed")    # placeholders, then
            return [""] * len(titles)

    def _sync_awake(self, *_args):
        from core.selenium_engine import pause_event
        from utils import keep_awake
        # The countdown too: Windows' own idle sleep would come before a shutdown.
        keep_awake.hold(self._countdown is not None
                        or (self.queue.running or bool(self.queue.items)) and not pause_event.is_set())

    def _on_all_done(self, *_args):
        """The last download ended: the countdown to what was chosen on Active Tasks."""
        from utils import power
        when_done = self.progress_interface.when_done
        choice = when_done.choice()
        if choice == power.NOTHING or self._countdown is not None \
                or self.queue.running or self.queue.items:
            return
        if self.queue.result is None:            # cancelled: someone is at the PC
            when_done.reset()
            return
        from ui.when_done import Countdown
        failed = sum(len(run.failed) for run in self.queue.failures())
        detail = "Everything has downloaded." if not failed else (
            f"The downloads have ended. {failed} episode{'s' if failed != 1 else ''} failed: Active Tasks "
            f"keeps {'them' if failed != 1 else 'it'} to try again, also after a restart.")

        def over():
            self._countdown = None
            when_done.reset()
            self._sync_awake()

        def go():
            over()
            if not power.go(choice):
                self._toast("Windows refused", "The PC couldn't be "
                            + ("put to sleep." if choice == power.SLEEP else "shut down."), warn=True)
        self.raise_to_front()
        self._countdown = Countdown(choice, detail, go, over, self)
        self._countdown.begin()
        self._sync_awake()

    def _stop_countdown(self):
        """A download started meanwhile: the choice waits for that one's end."""
        if self._countdown is not None:
            countdown, self._countdown = self._countdown, None
            countdown.stop()
            self._sync_awake()

    def _show_last_failures(self):
        """At launch: what failed before the app closed, with its Try again."""
        failures = self.queue.failures()
        if not failures or self.progress_added:   # added: a download already runs, they're under it
            return
        self._add_active_tasks()
        self.progress_interface.show_result(failures[-1])
        self.on_task_finished()
        from ui.progress_tab import episodes_words
        more = len(failures) - 1
        self._toast("Episodes failed last time", f"{failures[-1].title}: {episodes_words(failures[-1].failed).lower()}"
                    + (f", and {more} more download{'s' if more != 1 else ''}." if more else "."),
                    show_button=True, warn=True)

    def _toast(self, title, content, ok=False, show_button=False, warn=False):
        from qfluentwidgets import InfoBar, InfoBarPosition, PushButton
        bar = (InfoBar.warning if warn else InfoBar.success if ok else InfoBar.info)(
            title, content, parent=self, position=InfoBarPosition.TOP, duration=10000 if warn else 5000)
        if show_button:
            bar.setProperty("shows_active_tasks", True)
            btn = PushButton("Show")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda: (bar.close(), self.progress_added
                                         and self.switchTo(self.progress_interface)))
            bar.addWidget(btn)

    def _restore_backup(self):
        """Settings > Help > Backups: pick a day, then close and open again on it
        (this app has the settings in memory and would save over them)."""
        from ui.backup_dialog import RestoreDialog
        from utils import backup
        if self.queue.running or self.queue.items or self.downloader_interface.engine_busy():
            self._toast("A download is running", "Restore the backup once it has finished, or cancel it first.",
                        warn=True)
            return
        copies = backup.copies()
        if not copies:
            return
        dialog = RestoreDialog(copies, self)
        if not dialog.exec():
            return
        try:
            backup.ask_restore(dialog.chosen())
        except OSError as e:
            self._toast("The backup wasn't restored", f"The app folder can't be written to: {e.strerror or e}.",
                        warn=True)
            return
        backup.relaunch_on_exit()
        self.close()

    def _say_restored(self):
        from ui.backup_dialog import copy_words
        from utils import backup
        done = backup.restored
        if not done:
            return
        backup.restored = None
        if not done["ok"]:
            self._toast("The backup wasn't restored", "Everything is as it was. What happened is in app.log "
                        "(Settings > Help).", warn=True)
            return
        copy = next((c for c in backup.copies() if c["name"] == done["name"]), None)
        self._toast("Backup restored", copy_words(copy) if copy else "", ok=True)

    def _close_task_toasts(self, _index=None):
        """On Active Tasks, the notices that point to it only cover it."""
        from qfluentwidgets import InfoBar
        if self.stackedWidget.currentWidget() is self.progress_interface:
            for bar in self.findChildren(InfoBar):
                if bar.property("shows_active_tasks"):
                    bar.close()

    def _queue_remote_downloads(self, items, remote=True):
        """Downloads asked for by Discord, or (`remote` False) the Watchlist: started,
        or behind the running one.

        They once started at once, on top of a download in progress. Pressing the
        Discord button again while one ran cancelled it and started over, and two
        tasks then fed progress for the same episode into one screen: the installed
        app aborted on that (0xC0000409), three times in a minute on 2026-09-30.
        What is already running or waiting is ignored."""
        from ui import download_queue as dq
        waits = self.queue.running
        fresh = self.queue.add(items)
        if not fresh:
            self._toast("Already downloading", "That episode is already downloading or waiting its turn.")
            return
        if waits:
            self._toast("Queued from Discord" if remote else "Queued",
                        f"{dq.waiting_words(fresh)}: next after what is downloading now.")
        elif remote:
            self._toast("Download started from Discord", dq.waiting_words(fresh), ok=True)
        self._warn_if_too_big()
        self.queue.start_next()

    def on_watch_download_all(self, items):
        """The Watchlist's Download all new: one after the other."""
        self._queue_remote_downloads(items, remote=False)

    def _on_queue_requested(self, params, mode):
        """Start on the Downloader with a download running, and the answer."""
        from ui import download_queue as dq
        item = dq.manual_item(params)
        if mode == dq.REPLACE:
            self.queue.put_first(item)
            if self.queue.running:               # it may have ended during the question
                self.switchTo(self.progress_interface)
                self.progress_interface.cancel_now()
        elif not self.queue.add([item]):
            self._toast("Already downloading", f"{dq.label(item)} is already downloading or waiting its turn.")
            return
        elif self.queue.running:
            n = len(self.queue.items)
            self._toast("Added to the queue", dq.label(item)
                        + (". It's next." if n == 1 else f". Number {n} in the queue."), ok=True)
        self.queue.start_next()

    def _warn_if_too_big(self):
        too_big = self.downloader_interface.queue_too_big()
        if too_big:
            self._toast("The downloads may not fit", too_big, warn=True)

    def _on_queue_restored(self, items):
        """The launch prompt: Resume (what was waiting) or Discard ([])."""
        if not self.queue.add(items):
            self.queue.save()                    # the old list goes from the settings
        else:
            self._warn_if_too_big()
        self.queue.start_next()

    def _on_queued_started(self, item):
        """A queued download's turn came. The window stays where the user is."""
        from ui import download_queue as dq
        if self.stackedWidget.currentWidget() is not self.progress_interface:
            self._toast("Downloading", dq.label(item), show_button=True)

    def _on_task_cancelled(self):
        """The Active Tasks page goes, unless a queued download takes it over, or
        something failed: a run that got nothing ends here too, as if cancelled."""
        if self.queue.items or self.queue.running:
            return
        failures = self.queue.failures()
        if not failures:
            self.hide_active_tasks()
            return
        self._add_active_tasks()                 # gone, when nothing could even start
        self.progress_interface.show_result(self.queue.result or failures[-1])
        self.on_task_finished()

    def _on_queue_ran_dry(self):
        """None of the waiting downloads could start (each said why)."""
        if not self._await_finish_dismiss:       # a finished run's result stays
            self._on_task_cancelled()

    def profile_in_use(self, name):
        """Profile `name` is downloading, or a queued download needs it."""
        return self.queue.uses_profile(name)

    def check_for_updates_now(self):
        """The sidebar's update button: its panel opens or closes, and with nothing to
        say about an update yet, one is looked for."""
        panel = self._update_panel
        if panel is not None and panel.isVisible():
            panel.dismiss()
            return
        if not self._update_state():
            self._check_for_updates()
        self._refresh_update(show=True)

    def _check_for_updates(self):
        import threading
        from core.updater import check_for_updates
        self._update_said, self._update_facts = "check", {}
        threading.Thread(target=check_for_updates, kwargs={"manual": True}, daemon=True).start()

    def _update_state(self):
        """What the update button and its panel show (update_panel.say); "": nothing."""
        if self._update_busy:
            return "prep"
        if self._update_path:
            busy = self._downloads_going()
            if self._update_when == "close":
                return "wait_busy" if busy else "wait"
            if busy:
                return "after" if self._update_when else "busy"
            return "ready"
        if self.update_thread is not None and self._update_info:
            return "cut" if self._update_cut else "down"
        return self._update_said

    def _refresh_update(self, show=False):
        """Bring the button, and the panel if it is open (`show`: open it), up to date."""
        state, info = self._update_state(), self._update_info or {}
        version = info.get("version") or self._update_facts.get("version") or ""
        self.update_button.show_state(state, version, self._update_percent)
        panel = self._update_panel
        if not show and (panel is None or not panel.isVisible()):
            return
        if not state:
            if panel is not None:
                panel.dismiss()
            return
        from ui import update_panel as up
        if panel is None:
            panel = self._update_panel = up.UpdatePanel(self, self.update_button)
            panel.picked.connect(self._update_choice)
            panel.closed.connect(self._update_panel_closed)
        facts = {"version": version, "have": APP_VERSION, "percent": self._update_percent,
                 "size": info.get("size") or 0, "notes": info.get("notes") or "", "page": info.get("page") or ""}
        panel.show_state(up.say(state, **{**facts, **self._update_facts}))

    def _update_panel_closed(self):
        """An answer was read; what an update is doing stays on the button."""
        if self._update_said != "check":
            self._update_said, self._update_facts = "", {}
        self._refresh_update()

    def _show_update_check_result(self, level, message):
        self._update_said = {"success": "ok", "info": "source"}.get(level, "error")
        self._update_facts = {"message": message}
        panel = self._update_panel
        if panel is None or not panel.isVisible():       # closed before the answer came
            self._update_panel_closed()
            return
        self._refresh_update()

    def _downloads_going(self):
        return bool(self._download_running or self.queue.running or self.queue.items
                    or self.downloader_interface.engine_busy())

    def _on_update_found(self, info):
        """A newer release (core/updater.py): downloaded quietly."""
        if self.update_thread is not None or self._update_path:
            return
        from core.updater import UpdateDownloaderThread
        self._update_info, self._update_percent, self._update_cut = info, 0, False
        self._update_said, self._update_facts = "", {}
        thread = self.update_thread = UpdateDownloaderThread(info)
        thread.progress.connect(self._update_progress)
        thread.cut.connect(self._on_update_cut)
        thread.ready.connect(self._on_update_ready)
        thread.error.connect(self._download_failed)
        thread.finished.connect(lambda: self._update_thread_ended(thread))
        thread.start()
        self._refresh_update()

    def _update_progress(self, percent):
        self._update_percent = percent
        self._refresh_update()

    def _on_update_cut(self, cut):
        self._update_cut = cut
        self._refresh_update()

    def _update_thread_ended(self, thread):
        if self.update_thread is thread:         # the setup's may have followed the download's
            self.update_thread = None

    def _on_update_ready(self, path):
        """The button says so; it is installed when the user chooses to."""
        self._update_path = path
        self._refresh_update()

    def _update_choice(self, choice):
        """A click in the panel."""
        from core import updater
        from ui import update_panel as up
        info = self._update_info or {}
        if choice in (up.NOW, up.IDLE, up.CLOSE):
            if not self._update_path or self._update_busy:
                return
            updater.log(f"Version {info['version']}: the user chose '{choice}'.")
            self._update_when = choice
            if choice == up.CLOSE:
                updater.install_when_closed(self._update_path, info["sha256"], info["version"])
            else:
                updater.install_when_closed(None, None)
                self._update_after_downloads()
            self._refresh_update()
        elif choice == up.SKIP:
            updater.log(f"Version {info['version']}: the user chose '{choice}'.")
            updater.install_when_closed(None, None)
            self._update_path, self._update_info, self._update_when = "", None, ""
            from utils.config import config_lock, save_config
            with config_lock:
                app_settings["skipped_update"] = info["version"]
            save_config()
            self._refresh_update()
            self._toast("Version skipped", f"{up.short(info['version'])} isn't offered again, "
                        "unless you check for updates.")
        elif choice == up.CHECK:
            self._check_for_updates()
            self._refresh_update()
        elif choice == up.RESUME:
            if self.update_thread is not None:
                self.update_thread.go_on()
        elif choice == up.NEWS:
            self._update_panel.dismiss()
            self.show_whats_new()
        elif choice == up.NOTES:
            from PyQt6.QtCore import QUrl
            from PyQt6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl(info["page"]))
        elif choice == up.WHY:
            self._update_facts = {**self._update_facts, "why": True}
            self._refresh_update()
        elif choice == up.LOG:
            import os
            from utils.config import APP_DIR
            logs = [os.path.join(APP_DIR, n) for n in ("install_log.txt", "updater.log")]
            for path in filter(os.path.exists, logs):
                os.startfile(path)
                break

    def _dialog_open(self):
        from qfluentwidgets import MessageBoxBase
        return any(d.isVisible() for d in self.findChildren(MessageBoxBase))

    def _a_download_ended(self, *_):
        if self._update_path:
            self._later(1500, self._update_after_downloads)      # the next one may start first

    def _update_after_downloads(self):
        """Install it, if that was chosen and nothing downloads any more."""
        if not self._update_path or self._update_busy:
            return
        if self._downloads_going() or self._update_when not in ("now", "idle"):
            self._refresh_update()
            return
        if self._countdown is not None:          # the PC sleeps or shuts down first
            self._later(5000, self._update_after_downloads)
            return
        from core.updater import SetupThread
        self._update_busy = True
        info = self._update_info
        thread = self.update_thread = SetupThread(self._update_path, info["sha256"], info["version"])
        thread.started_setup.connect(self._close_for_update)
        thread.error.connect(self._setup_failed)
        thread.finished.connect(lambda: self._update_thread_ended(thread))
        thread.start()
        self._refresh_update(show=True)          # the app is about to close

    def _close_for_update(self):
        """The new version is prepared. A normal close -- settings saved, the search
        browser shut down -- instead of killing the process; the setup's helper
        waits for it before it touches the app folder. A download started
        meanwhile goes first."""
        if self._downloads_going():
            from core.updater import call_off
            call_off()
            self._update_busy, self._update_when = False, "idle"
            self._refresh_update()
            return
        self.close()
        QApplication.instance().quit()

    def _setup_failed(self, message):
        """The setup stopped before anything was changed."""
        from core.updater import settle_attempt
        failure = settle_attempt()               # said here, not again at the next start
        self._update_didnt_work(failure or {"version": self._update_info["version"], "reason": message,
                                            "bad": False})

    def _on_update_not_installed(self, failure):
        """The last update didn't work (core/updater.last_attempt): said once."""
        if (QApplication.activeModalWidget() is not None or not self.isVisible() or self.isMinimized()
                or self._dialog_open()):
            self._later(3000, lambda: self._on_update_not_installed(failure))
            return
        if not self._update_state():             # nothing newer has turned up meanwhile
            self._update_didnt_work(failure)

    def _update_didnt_work(self, failure):
        self._forget_update()
        self._update_said = "fail"
        self._update_facts = {"version": failure["version"], "message": failure["reason"], "bad": failure["bad"]}
        self._refresh_update(show=True)

    def _download_failed(self, message):
        """The next start tries again. Said only to someone who asked for the update,
        and is still looking (updater.log has it)."""
        version, asked = self._update_info["version"], bool(self._update_info.get("manual"))
        self._forget_update()
        panel = self._update_panel
        if asked or (panel is not None and panel.isVisible()):
            self._update_said, self._update_facts = "error", {"version": version, "message": message}
        self._refresh_update(show=asked)

    def _forget_update(self):
        self._update_busy = self._update_cut = False
        self._update_info, self._update_path, self._update_when = None, "", ""

    def on_search_profile_created(self, _name):
        # Search created a profile (and set it as last_profile); refresh both the
        # Downloader dropdown and the Profile Manager list, then jump to the Downloader.
        self.downloader_interface.refresh_dropdown()
        if self.manager_interface is not None:
            self.manager_interface.refresh_combo()
        self.switchTo(self.downloader_interface)

    def on_search_download(self, name, asks):
        """Download on a Search result opened profile `name`. A later season, made
        just now (`asks`): start from the first one? (ui/follow_start.py)"""
        from core.anilist_search import LINK
        from utils.config import config_lock, sites_data
        with config_lock:
            aid = (sites_data.get(name) or {}).get("anilist_id")
        link = LINK.format(aid) if aid else ""
        if not self.follow_start.took_over("download", link) and asks:
            self.follow_start.look({"title": name, "url": link, "anilist_id": aid}, "download")

    def _link_anilist(self, then_check=False):
        """Tie shows kept by their site alone to AniList (ui/watchlist_tab.
        AniListLinkThread), then -- `then_check` -- check today's Watchlist.
        Once a show is tied, or was asked about this week, it costs nothing."""
        from ui.watchlist_tab import AniListLinkThread
        if self._link_thread is not None and self._link_thread.isRunning():
            return
        th = AniListLinkThread()
        self._link_thread = th

        def done(watch, library):
            if watch:
                self.watchlist_interface.refresh_cards()
            if library and self.watch_later_interface is not None:
                self.watch_later_interface.refresh()
            if then_check:
                self.watchlist_interface.check_today()
        th.done.connect(done)
        th.start()

    def on_new_episodes_found(self, _count):
        """A Watchlist check turned up new episodes -> take the user straight there.

        Skipped while a download is running, so an auto-check can't yank the user off
        the Active Tasks screen mid-download.
        """
        self.notifier.notify(*new_episodes_message(int(_count or 0)))
        if self.progress_added:
            return
        self.switchTo(self.watchlist_interface)

    def _on_mpvnet_update(self, latest, installed):
        """A newer mpv.net is out: one Windows notification; clicking it opens the
        Video Player tab, where the Update button now shows."""
        self.notifier.notify(
            "mpv.net update", f"mpv.net {latest} is out (you have {installed}). Newer versions fix "
            "playback and security bugs. Update it in the Video Player tab.",
            lambda: self.open_tab("player_interface"))

    def _on_news_changes(self, changes):
        """Anime news found a season announced, dated or starting: one Windows
        notification per show, or one summary when there are many."""
        if not app_settings.get("news_notify", True) or not changes:
            return
        if len(changes) > 3:
            self.notifier.notify("Anime news", f"News about {len(changes)} shows you follow. "
                                               "Open Anime news to see it.", self._show_news)
            return
        for _title, message in changes:
            self.notifier.notify("Anime news", message, self._show_news)

    def _ask_hd_choice(self, request):
        """A Watchlist / Discord download's episode is only out in HD so far: ask
        whether to take it or wait for FHD. The download thread waits for
        request.reply(); "Do this every time" saves the answer as the setting."""
        from core import hd_choice
        from utils.config import config_lock, save_config
        if request.answered:
            return
        # Often nobody is looking (a Discord download): the notification says why
        # the download stopped. A click brings the window and the question back.
        self.notifier.notify("Choose a quality",
                             f"{request.profile} Ep {request.episode} is only out in HD so far. "
                             "Download it now, or wait for FHD?")
        dlg = HdChoiceDialog(request.profile, request.episode, self,
                             timeout_ms=hd_choice.ANSWER_SECONDS * 1000)
        # A download cancelled meanwhile needs no answer.
        signals.task_cancelled.connect(dlg._give_up)
        try:
            dlg.exec()
        finally:
            try:
                signals.task_cancelled.disconnect(dlg._give_up)
            except TypeError:
                pass
        if dlg.remember:
            with config_lock:
                app_settings[hd_choice.SETTING] = dlg.choice
            save_config()
            self.downloader_interface.sync_hd_choice()
        request.reply(dlg.choice, dlg.remember)
        dlg.deleteLater()

    def _show_news(self):
        """A news notification clicked: Anime news, on the shows it was about."""
        self.open_tab("news_interface")
        self.news_interface.show_filter("new")

    def _later(self, msec, slot):
        """Run `slot` once after `msec`, on a timer owned by this window: it goes
        with the window, so it can never fire into one already destroyed (a bare
        QTimer.singleShot can, and crashes the process)."""
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(slot)
        timer.timeout.connect(timer.deleteLater)
        timer.start(msec)
        return timer

    def _maybe_show_whats_new(self):
        """The first launch after an update shows what changed. Not over a
        download (remote ones start right at launch) or an update prompt, nor for
        a window that isn't on screen: then it waits for the next launch, unseen."""
        from ui import whats_new
        if self._download_running or self._update_busy or self._remote_start or not self.isVisible():
            return
        versions = whats_new.pending()
        if versions:
            whats_new.show(self, versions, self.open_tab)
        elif (app_settings.get("whats_new_seen") or "") != APP_VERSION:
            whats_new.mark_seen()             # nothing to tell (no notes, a downgrade)

    def show_whats_new(self):
        """This version's "What's new" on demand (the update panel's button)."""
        from ui import whats_new
        from utils import changelog
        versions = changelog.whats_new(changelog.read_bundled(), "", APP_VERSION)
        if not versions:
            # A build whose changelog says nothing about it: the button still answers.
            from qfluentwidgets import InfoBar, InfoBarPosition
            InfoBar.info("What's new", f"There are no notes for version {APP_VERSION}.",
                         position=InfoBarPosition.TOP, duration=4000, parent=self)
            return
        whats_new.show(self, versions, self.open_tab)

    def _on_news_search(self, query, domain):
        """Anime news' Find in Search: the Search tab, already searching."""
        self.open_tab("search_interface")
        self.search_interface.search_for(query, domain)

    def on_watch_later_add(self, title, url, domain, cover, replaces=""):
        # A Search result was saved for later -> add it (no profile) and show it.
        # `replaces`: the AniList page it was kept under when no site had it.
        self.switchTo(self.watch_later_interface)
        added = self.watch_later_interface.add(title, url, domain, cover, replaces)
        # A later season: start from the first one? (ui/follow_start.py)
        if not self.follow_start.took_over("later", url, replaces) and added:
            self.follow_start.look(added, "later")

    def on_follow_anime(self, title, url, domain, cover, replaces=""):
        # A Search result was followed -> add to the Watchlist and jump there. A
        # later season: start from the first one? (ui/follow_start.py)
        out = self.follow_start.episodes_waiting(url, replaces)
        added = self.watchlist_interface.follow(title, url, domain, cover, replaces, from_start=out)
        self.switchTo(self.watchlist_interface)
        if out is not None:
            self.follow_start.took_over("follow", url, replaces)
        elif added:
            self.follow_start.look(added)

    def _follow_in_news(self, media, image=None):
        """Search's megaphone: the show goes to Anime news. A later season asks
        about the first one, as on the Watchlist."""
        entry = self.news_interface.follow(media, image)
        if entry:
            self.follow_start.look(dict(entry, anilist_id=media["id"]))
        return entry

    def on_watch_download_new(self, title, template, domain, max_ep, episodes_str, prefer=None):
        # Download the new episodes directly -- no saved/duplicate profile is
        # created -- or after the download running now. `prefer`: the release
        # picked on the row (WatchlistWidget._choose_release).
        item = (title, template, domain, max_ep, episodes_str)
        self._queue_remote_downloads([item + (prefer,) if prefer is not None else item], remote=False)

    _NOT_NORMAL = Qt.WindowState.WindowMaximized | Qt.WindowState.WindowMinimized | Qt.WindowState.WindowFullScreen

    def restore_rect(self):
        """The size and place the window has when not maximized: what close saves.

        Not normalGeometry(): for this frameless window, once it has been
        maximized that reports the restore size less the frame's margins -- 16 px
        a side at 100% -- so each maximized close saved a smaller window, launch
        after launch, until it fell below the minimum (846 x 506 saved, 2026-12-07)."""
        if self._is_normal():
            return QRect(self.geometry())
        for rect in (self._restore_rect, self._normal_rect):
            if rect is not None:
                return QRect(rect)
        return self.normalGeometry()

    def _is_normal(self):
        return (self._restore_rect is None and self.isVisible()
                and not self.windowState() & self._NOT_NORMAL)

    def _note_normal(self):
        if self._is_normal():
            self._normal_rect = QRect(self.geometry())

    def _geometry_changed(self):
        # Kept only if the window is still normal a moment later: on maximize,
        # Windows sends the full-size resize before the state change.
        if getattr(self, "_normal_timer", None) is None:
            return
        self._normal_timer.start()

    def moveEvent(self, event):
        super().moveEvent(event)
        self._geometry_changed()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._geometry_changed()

    def changeEvent(self, event):
        super().changeEvent(event)
        if (event.type() == QEvent.Type.WindowStateChange
                and getattr(self, "_restore_rect", None) is not None
                and not self.windowState() & self._NOT_NORMAL):
            # First restore of a window opened maximized: its saved size.
            rect, self._restore_rect = self._restore_rect, None
            QTimer.singleShot(0, lambda: self.setGeometry(rect))

    # The screen's outermost pixels. At a fractional scale (125%) the last pixel
    # column of a maximized window is at x 2047.2 in a 2048 px window: past the
    # children's whole-pixel rects, so Qt gave those clicks to the window itself.
    # Pushed into the screen's top-right corner, the mouse was on the close
    # button but clicking did nothing (2026-12-07). Mouse events landing on the
    # window's own outer pixel go to the widget just inside it.
    EDGE = 1

    def edge_target(self, pos):
        """The widget an edge position belongs to, and the position in it; or
        (None, None) away from the edges or where nothing is."""
        from PyQt6.QtCore import QPoint
        x, y, w, h = pos.x(), pos.y(), self.width(), self.height()
        if self.EDGE <= x < w - self.EDGE and self.EDGE <= y < h - self.EDGE:
            return None, None
        inside = QPoint(min(max(int(x), 0), w - 1), min(max(int(y), 0), h - 1))
        child = self.childAt(inside)
        if child is None:
            return None, None
        return child, child.mapFrom(self, inside)

    def _forward_edge(self, event):
        """Hand an edge click to the widget just inside. One the widget doesn't
        take (a page, a label) comes back up to the window: then it's the
        window's own. Forwarded again, it came back again, until Python ran out
        of stack (RecursionError, 2026-12-12)."""
        from PyQt6.QtCore import QPointF
        from PyQt6.QtGui import QMouseEvent
        if getattr(self, "_forwarding_edge", False):
            return False
        child, local = self.edge_target(event.position())
        if child is None:
            return False
        sent = QMouseEvent(event.type(), QPointF(local), event.globalPosition(),
                           event.button(), event.buttons(), event.modifiers())
        self._forwarding_edge = True
        try:
            QApplication.sendEvent(child, sent)
        finally:
            self._forwarding_edge = False
        return True

    def _edge_hover(self, child):
        """Light up the title bar button under an edge pixel, as the pixel next
        to it does (qframelesswindow's buttons keep their own hover state)."""
        old = getattr(self, "_edge_hovered", None)
        new = child if hasattr(child, "setState") and hasattr(child, "isPressed") else None
        if old is new:
            return
        # The buttons' state enum, from the button (qframelesswindow comes with
        # qfluentwidgets; it isn't a requirement of its own to import from).
        if old is not None and not old.underMouse():
            old.setState(type(old._state).NORMAL)
        if new is not None:
            new.setState(type(new._state).HOVER)
        self._edge_hovered = new

    def mousePressEvent(self, event):
        if not self._forward_edge(event):
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if not self._forward_edge(event):
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if not self._forward_edge(event):
            super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        child, _local = self.edge_target(event.position())
        self._edge_hover(child)
        if not (event.buttons() and self._forward_edge(event)):
            super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._edge_hover(None)
        super().leaveEvent(event)

    def show_first(self):
        """Put the window on screen at start-up in the state it was closed in:
        maximized (its saved size stays the one it restores to), or at its saved
        size. Brought to the front without SW_RESTORE, which would shrink a
        maximized window back to normal."""
        if self.opens_maximized:
            # Laid out at the display's full size before it shows. Windows
            # maximizes the window at once, but Qt only takes the new size on a
            # later event pass -- after the first paint, which starts the tabs'
            # build and holds the event loop -- so the first frame was drawn at
            # the saved size inside the maximized window and stayed for most of
            # a second before the layout jumped to full size.
            # move() + resize(), not setGeometry(): setGeometry places this
            # frameless window's client area, and Qt then kept that rect after
            # Windows maximized it (14 px too high, 16 too tall), so the right
            # edge stopped 8 px short of the screen and the desktop showed
            # through (2026-12-12). Moved first, so the window maximizes on the
            # screen it was on, not one a saved spot overlaps.
            self._restore_rect = QRect(self.geometry())
            screen = QApplication.screenAt(self._restore_rect.center()) or self.screen()
            area = screen.availableGeometry()
            self.move(area.topLeft())
            self.resize(area.size())
            self.showMaximized()
        else:
            self.showNormal()
            self._normal_rect = QRect(self.geometry())
        self.raise_()
        self.activateWindow()
        import sys
        if sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.user32.SetForegroundWindow(int(self.winId()))
            except Exception:
                pass

    # The tabs built after the window first paints: (attribute = route key, icon,
    # label), in navigation order.
    # The sidebar's icons are the app's own (ui/icons.py): Phosphor Bold, filled
    # in the accent while their page is open.
    DEFERRED_TABS = (
        ("search_interface", icons.nav(icons.SEARCH), "Search Anime"),
        ("watchlist_interface", icons.nav(icons.HEART), "Watchlist"),
        ("watch_later_interface", icons.nav(icons.LIBRARY), "Library"),
        ("news_interface", icons.nav(icons.NEWS), "Anime news"),
        ("player_interface", icons.nav(icons.PLAYER), "Video Player"),
    )
    # Built with them, at the bottom of the sidebar: every preference lives here,
    # so the Downloader only asks what to download.
    SETTINGS_TAB = ("settings_interface", icons.nav(icons.SETTINGS), "Settings")
    # Built with them but not in the sidebar: XPaths and automation steps are not
    # for everyday use. Opened from Settings, or the Downloader's Create Profile.
    HIDDEN_PAGES = ("manager_interface",)
    # One column for every tab (theme.PAGE_MAX_W): the same left edge on all of
    # them. Settings, Video player and the profiles cap their forms inside it.
    DEFERRED_WIDTHS = {key: 2000 for key in (
        "search_interface", "watchlist_interface", "watch_later_interface", "news_interface",
        "manager_interface", "player_interface", "settings_interface")}
    NEWS_CHECK_DELAY_MS = 20 * 1000          # first background check, after start-up
    NEWS_CHECK_EVERY_MS = 6 * 3600 * 1000    # then; each show is asked once a day
    MPVNET_CHECK_DELAY_MS = 60 * 1000        # the weekly mpv.net update check, after start-up
    WHATS_NEW_DELAY_MS = 1200                # after the tabs are built and painted
    SEARCH_WARM_DELAY_MS = 4 * 1000          # this season's anime and posters, fetched ahead

    def init_navigation(self):
        # Active Tasks is the one tab added later (when a download starts). The
        # deferred tabs get their navigation items now -- the same items
        # addSubInterface would make -- so the sidebar is complete on first paint.
        from qfluentwidgets import NavigationItemPosition
        self.addSubInterface(self.downloader_interface, icons.nav(icons.DOWNLOAD), "Downloader")
        self.navigationInterface.panel.menuButton.setIcon(icons.MENU)
        for key, icon, text in self.DEFERRED_TABS:
            self.navigationInterface.addItem(
                routeKey=key, icon=icon, text=text, tooltip=text,
                onClick=lambda _checked=False, k=key: self.open_tab(k),
                position=NavigationItemPosition.TOP)
        key, icon, text = self.SETTINGS_TAB
        self.navigationInterface.addItem(
            routeKey=key, icon=icon, text=text, tooltip=text,
            onClick=lambda _checked=False, k=key: self.open_tab(k),
            position=NavigationItemPosition.BOTTOM)
        # Not a page: runs the update check on demand (the startup one runs once).
        from ui.update_panel import UpdateButton
        self.update_button = UpdateButton(self)
        self.navigationInterface.addWidget(
            routeKey="check_for_updates", widget=self.update_button,
            onClick=lambda _checked=False: self.check_for_updates_now(),
            position=NavigationItemPosition.BOTTOM, tooltip=f"Updates (this is version {APP_VERSION})")

    def eventFilter(self, obj, event):
        # getattr: FluentWindow routes its own filters through here during
        # super().__init__(), before this attribute exists -- and an exception in
        # a Qt callback aborts the app.
        if (not getattr(self, "_first_paint_seen", True) and event.type() == QEvent.Type.Paint
                and obj is self._first_page):
            self._first_paint_seen = True
            self._first_page.removeEventFilter(self)
            QTimer.singleShot(0, self._build_tabs)
            self.fast_pages.current_changed()          # the first tab: no switch to it
        return super().eventFilter(obj, event)

    def nativeEvent(self, eventType, message):
        """A second launch by a keyboard shortcut posts this window a registered
        message (utils/instance.py): come to the front on the Library, or on the
        Downloader set up for the next episode."""
        handlers = {getattr(self, "_open_library_msg", 0): self.show_library,
                    getattr(self, "_download_next_msg", 0): self.download_next}
        handlers.pop(0, None)
        if handlers:
            try:
                if bytes(eventType) == b"windows_generic_MSG":
                    import ctypes.wintypes
                    msg = ctypes.wintypes.MSG.from_address(int(message))
                    handler = handlers.get(msg.message)
                    if handler:
                        QTimer.singleShot(0, handler)
                        return True, 0
            except Exception:
                pass          # an exception here would abort the app
        return super().nativeEvent(eventType, message)

    def _show_shortcut_warning(self, message):
        from qfluentwidgets import InfoBar, InfoBarPosition
        InfoBar.warning("Keyboard shortcut", message, position=InfoBarPosition.TOP,
                        duration=12000, parent=self)

    def _show_error_notice(self, summary):
        """An unexpected error was caught and written down: the app carries on,
        but what the user just did may not have finished. Say so, with the way to
        the report -- at most every ERROR_NOTICE_GAP seconds."""
        import time
        now = time.monotonic()
        if not error_notice_due(self._error_notice_at, now):
            return
        self._error_notice_at = now
        from qfluentwidgets import InfoBar, InfoBarPosition, PushButton
        bar = InfoBar.warning(
            "Something went wrong",
            f"The app kept going, but what you just did may not have finished ({summary}). "
            "The details are in last_errors.txt in the app folder.",
            position=InfoBarPosition.TOP, duration=15000, parent=self)
        btn = PushButton("Open folder")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(open_app_folder)
        bar.addWidget(btn)

    def show_library(self):
        """The Library shortcut, with the app already open."""
        self.raise_to_front()
        self.switchTo(self._ensure_library())

    def download_next(self):
        """The Play next shortcut's episode isn't downloaded: open the Downloader
        on that anime's profile with its episodes from the missing one to the
        last selected, and say so. Which anime is worked out again here, from the
        Library the shortcut's launch just brought up to date (utils/quick_play)."""
        from qfluentwidgets import InfoBar, InfoBarPosition
        from utils import watch_later as wl
        from utils.quick_play import decide
        self.raise_to_front()
        download_dir = app_settings.get("download_dir", "")
        found = decide(wl.entries(), download_dir)
        if not found or found[0] != "download":
            # Downloaded since, or finished: the Library shows what's next.
            self.show_library()
            return
        _kind, entry, part_index, ep = found
        title = entry.get("title") or "Anime"
        episodes = wl.missing_from(entry, part_index, ep, download_dir)
        # The Library's own "isn't downloaded" path: picks or creates the
        # profile, sets the episode range and switches to the Downloader.
        if not self._ensure_library().download(entry, part_index, episodes=episodes):
            return            # it couldn't (it said why)
        from ui.downloader_tab import compact_episode_spec
        InfoBar.warning("Episode not downloaded",
                        f"{title} episode {ep} isn't downloaded yet. Episodes "
                        f"{compact_episode_spec(sorted(episodes))} are selected. "
                        "Press Start Download to get them.",
                        position=InfoBarPosition.TOP, duration=12000, parent=self)

    def _ensure_library(self):
        """The Library tab, built (and wired) the first time it is needed: at
        startup with --library, otherwise with the other deferred tabs."""
        if self.watch_later_interface is not None:
            return self.watch_later_interface
        from ui.responsive import cap_width
        from ui.watch_later_tab import WatchLaterWidget
        key = "watch_later_interface"
        page = WatchLaterWidget()
        page.setObjectName(key)
        page.setProperty("isStackedTransparent", False)   # as addSubInterface sets it
        self.stackedWidget.addWidget(page)
        self._width_caps.append(cap_width(page, self.DEFERRED_WIDTHS[key]))
        page.profile_ready.connect(self.on_search_profile_created)
        page.search_requested.connect(lambda: self.open_tab("search_interface"))
        page.player_requested.connect(lambda: self.open_tab("player_interface"))
        self.watch_later_interface = page
        return page

    def open_tab(self, key):
        """Switch to a tab by its route key, building the deferred tabs first if
        they aren't yet (a click within the first moment after launch)."""
        self._build_tabs()
        self.switchTo(getattr(self, key))

    def _build_tabs(self):
        """Build Search, Watchlist, Library, Anime news, Profile Manager and Video
        Player, and wire them up. Runs once, right after the window's first paint."""
        if self._tabs_built:
            return
        self._tabs_built = True
        from ui.responsive import cap_width
        from ui.search_tab import AnimeSearchWidget
        from ui.manager_tab import SiteManagerWidget
        from ui.watchlist_tab import WatchlistWidget
        from ui.player_tab import PlayerWidget
        from ui.news_tab import NewsWidget
        self.search_interface = AnimeSearchWidget(self)
        self.watchlist_interface = WatchlistWidget()
        self.manager_interface = SiteManagerWidget()
        self.player_interface = PlayerWidget()
        self.news_interface = NewsWidget()
        self.news_interface.changes_found.connect(self._on_news_changes)
        self.watchlist_interface.search_requested.connect(lambda: self.open_tab("search_interface"))
        # mpv.net: a quiet check for a newer version a minute after start-up, at
        # most weekly (ui/player_tab.check_quietly).
        self.player_interface.update_found.connect(self._on_mpvnet_update)
        self._later(self.MPVNET_CHECK_DELAY_MS, self.player_interface.check_quietly)
        self.news_interface.search_requested.connect(self._on_news_search)
        # Anime news: a background check soon after start-up, then every few hours.
        # Each show is asked at most once a day (utils/anime_news.MAX_AGE).
        self._later(self.NEWS_CHECK_DELAY_MS, self.news_interface.check)
        self._news_timer = QTimer(self)
        self._news_timer.timeout.connect(self.news_interface.check)
        self._news_timer.start(self.NEWS_CHECK_EVERY_MS)
        self._ensure_library()            # already built when started with --library
        from ui.settings_tab import SettingsWidget
        self.settings_interface = SettingsWidget(self.downloader_interface, self.watchlist_interface)
        self.settings_interface.profiles_requested.connect(lambda: self.open_tab("manager_interface"))
        self.settings_interface.restore_requested.connect(self._restore_backup)
        page_keys = [k for k, _i, _t in self.DEFERRED_TABS] + [self.SETTINGS_TAB[0], *self.HIDDEN_PAGES]
        for key in page_keys:
            if key == "watch_later_interface":
                continue
            page = getattr(self, key)
            page.setObjectName(key)
            page.setProperty("isStackedTransparent", False)   # as addSubInterface sets it
            self.stackedWidget.addWidget(page)
            self._width_caps.append(cap_width(page, self.DEFERRED_WIDTHS[key]))

        # Wire up the profile manager modifications to automatically update the downloader tab's dropdown list!
        self.manager_interface.profile_saved_signal.connect(self.downloader_interface.refresh_dropdown)
        self.search_interface.profile_created_signal.connect(self.on_search_profile_created)
        self.search_interface.watch_later_signal.connect(self.on_watch_later_add)

        # Watchlist wiring: follow from Search, and download-new -> Downloader.
        from ui.follow_start import FollowStart
        self.follow_start = FollowStart(self)
        self.search_interface.follow_signal.connect(self.on_follow_anime)
        self.search_interface.download_signal.connect(self.on_search_download)
        # A coming season's show, followed from Search's browse: Anime news keeps it.
        self.search_interface.news_follow = self._follow_in_news
        self.search_interface.news_tracked = self.news_interface.tracked_ids
        # Search opens on this season's anime: fetched ahead, so it opens from disk.
        self._later(self.SEARCH_WARM_DELAY_MS, self.search_interface.warm_browse)
        self.watchlist_interface.download_new_signal.connect(self.on_watch_download_new)
        self.watchlist_interface.download_all_signal.connect(self.on_watch_download_all)
        self.watchlist_interface.new_episodes_found.connect(self.on_new_episodes_found)

        # Discord webhook sync between Downloader tab and Watchlist Cloud Notifications
        self.downloader_interface.webhook_changed.connect(self.watchlist_interface.on_webhook_updated)
        self.watchlist_interface.webhook_changed.connect(self.downloader_interface.on_webhook_updated)

        # Auto-check the Watchlist shortly after launch and periodically while open.
        # First every show still kept by its site alone is tied to its AniList
        # entry (core/anilist_link.py), so the check goes to AniList and the
        # torrents first; then today's anime are checked. A full sweep is slow,
        # hammers both sites and mostly re-reads anime that cannot have a new
        # episode today; "Check all now" in the Watchlist tab is there for that.
        self._link_thread = None
        self._later(3000, lambda: self._link_anilist(then_check=bool(get_watchlist())))
        # Every 30 minutes, even when nothing was followed at launch: the first
        # show followed later was otherwise never checked again until a restart.
        # (check_today with nothing to check does nothing.)
        self._watchlist_timer = QTimer(self)
        self._watchlist_timer.timeout.connect(lambda: self._link_anilist(then_check=True))
        self._watchlist_timer.start(30 * 60 * 1000)

        # Downloaded episodes still to be checked (core/episode_check.py).
        self._later(90 * 1000, self._check_episodes)
        self._episode_timer = QTimer(self)
        self._episode_timer.timeout.connect(self._check_episodes)
        self._episode_timer.start(30 * 60 * 1000)

        # What's new: once, on the first launch after an update.
        self._later(self.WHATS_NEW_DELAY_MS, self._maybe_show_whats_new)

        # A Library anime just finished: its next season offered, or the anime
        # pinned on Anime news until there is one (ui/next_season.py).
        from ui.next_season import NextSeason
        self.next_season = NextSeason(self)
        self.next_season.start()

        hook = getattr(self, "tabs_built_hook", None)     # main.py's startup log
        if hook:
            hook()

    def hide_active_tasks(self, switch_away=True):
        """Hides the Active Tasks tab completely"""
        self._await_finish_dismiss = False
        self.queue.clear_finished()
        if self.progress_added:
            # Only pull the user back to the Downloader if they are still standing on
            # the tab being removed -- otherwise leave them where they navigated to.
            if switch_away and self.stackedWidget.currentWidget() is self.progress_interface:
                self.switchTo(self.downloader_interface)
            self.navigationInterface.removeWidget(self.progress_interface.objectName())
            self.progress_added = False

    def show_active_tasks(self):
        """A download started: its page in the sidebar, opened when the user
        started it. The rest of the app stays usable; a queued, Watchlist or
        Discord download leaves the window on the page it is on."""
        self._await_finish_dismiss = False       # the last run's result is replaced
        if hasattr(self, 'hide_timer') and self.hide_timer:
            self.hide_timer.stop()
            
        self._add_active_tasks()
        if not self.queue.starting:
            self.switchTo(self.progress_interface)

    def _add_active_tasks(self):
        if not self.progress_added:
            self.addSubInterface(self.progress_interface, icons.nav(icons.REFRESH), "Active Tasks")
            self.progress_added = True

    def on_task_finished(self, _results=None):
        """Downloads finished: KEEP the Active Tasks tab open.

        It used to vanish on a 2s timer, which threw the result away before it could
        be acted on. Now it stays until the user either presses "Start Watching" or
        has seen it and navigates to another tab.
        """
        self._await_finish_dismiss = True
        self._finish_seen = self.stackedWidget.currentWidget() is self.progress_interface

    def _check_episodes(self):
        from core import episode_check
        episode_check.start()                  # in the background; nothing when none is due

    def _on_episode_doubted(self, found):
        """A downloaded episode is another one: set aside during its download, or
        found out later, with the file still in the Library."""
        from qfluentwidgets import InfoBar, InfoBarPosition, PushButton
        why = found.get("why") or ""
        if found.get("aside"):
            title, text = "A wrong file was set aside", f"{why}. The app is trying another release."
        else:
            title, text = "This may be the wrong episode", (
                f"{why}. It's still in your Library. Download it again to get another release.")
        # Stacked: two long names and a button don't fit beside the title.
        bar = InfoBar.warning(title, f"{found.get('profile')} Ep {found.get('ep')}: {text}",
                              orient=Qt.Orientation.Vertical, position=InfoBarPosition.TOP, duration=30000, parent=self)
        path = found.get("path") or ""
        if path:
            btn = PushButton("Show the file")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda: show_in_explorer(path))
            bar.addWidget(btn)

    def _on_run_report(self, report):
        """Every run that ended on its own -- including one where everything failed."""
        self._later(5000, self._check_episodes)
        cancelled = set(report.get("cancelled") or []) - set(report.get("failed") or [])
        episodes = [e for e in report.get("episodes", []) if e not in cancelled]
        if episodes or not cancelled:            # nothing to say of a run cancelled whole
            from ui.progress_tab import _is_film
            self.notifier.notify(*finished_message(report.get("profile", ""), episodes,
                                                   report.get("failed", []), _is_film(report.get("profile"))))
        failed = report.get("failed") or []
        if failed and self.stackedWidget.currentWidget() is not self.progress_interface:
            from ui.progress_tab import episodes_words
            self._toast(f"{report.get('profile') or 'Download'}: {episodes_words(failed).lower()} failed",
                        "Try again from Active Tasks.", show_button=True, warn=True)
        # What was just downloaded is no longer new in the Watchlist, wherever
        # the download was started from.
        if self.watchlist_interface is not None:
            try:
                self.watchlist_interface.refresh_cards()
            except Exception:
                pass

    def _dismiss_finished_tab_on_navigate(self, _index=None):
        """Drop the finished Active Tasks tab once the user has seen it and moves
        somewhere else. A download can finish while another page is open."""
        if not getattr(self, "_await_finish_dismiss", False):
            return
        if self.stackedWidget.currentWidget() is self.progress_interface:
            self._finish_seen = True
            return   # still looking at the result
        if not self._finish_seen:
            return
        self._await_finish_dismiss = False
        self.hide_active_tasks(switch_away=False)

    def _sync_manager_to_downloader(self, _index=None):
        """Opening the profile manager shows the profile the downloader is set to.

        Without this the manager loads whichever profile is first in the config, so a
        user who picked a profile on the Downloader tab and came here to edit it was
        looking at a different one -- easy to edit the wrong profile by mistake.
        """
        if self.manager_interface is None or \
                self.stackedWidget.currentWidget() is not self.manager_interface:
            return
        try:
            self.manager_interface.show_profile(
                self.downloader_interface.combo_site.currentText())
        except Exception:
            pass   # never let a dropdown sync block tab navigation

    def on_retry_failed(self):
        """"Try ... again" on the finished screen: download the failed episodes of
        that run once more (the Active Tasks tab carries on with them)."""
        run = self.progress_interface.earlier_list.shown
        if run is not None:
            self._await_finish_dismiss = False
            self.queue.retry(run)

    def on_start_watching(self):
        """Play the episodes that were just downloaded, then close the finished tab.

        If part of the download never landed, ask first -- watching from a gap-ridden
        folder is rarely what the user wants, and retrying is usually one click.
        """
        run = self.progress_interface.earlier_list.shown
        if run is not None:              # may be one before the last download
            folder, episodes = run.folder, run.episodes
        else:
            folder = getattr(self.downloader_interface, "last_download_folder", "")
            episodes = getattr(self.downloader_interface, "last_download_episodes", [])
        missing = [ep for ep, path in _episode_files(folder, episodes).items() if not path]
        # The finished screen already named these failures and offers to try
        # them again beside "Watch": pressing Watch means watch.
        named = set(getattr(self.progress_interface, "shown_failed", []) or [])

        if missing and not set(missing) <= named:
            dlg = MissingEpisodesDialog(missing, len(episodes), self)
            dlg.exec()
            if dlg.choice == "retry" and run is not None:
                self._await_finish_dismiss = False
                self.queue.retry(run, missing)
                return
            if dlg.choice != "start":
                # Cancel: leave the finished tab and go back to the Downloader.
                self._await_finish_dismiss = False
                self.hide_active_tasks(switch_away=False)
                self.switchTo(self.downloader_interface)
                return

        # Failures of the runs before it stay on Active Tasks, to try again.
        if not any(r is not run for r in self.queue.failures()):
            self._await_finish_dismiss = False
            self.hide_active_tasks(switch_away=False)
            self.switchTo(self.downloader_interface)
        _play_first_video(folder, self, episodes)

    def closeEvent(self, event):
        # Closing means closing. This used to hide to the system tray whenever cloud
        # notifications were on, so the app kept a whole Qt process resident just to
        # listen for remote downloads. The featherweight watcher does that in ~16 MB
        # and launches this app when a command actually arrives.
        app_settings["window_maximized"] = self.isMaximized()
        
        # Only save normal geometry if it's not minimized. Opened maximized and
        # never restored: the size it was saved with, not the full display.
        rect = self.restore_rect()
        app_settings["window_width"] = rect.width()
        app_settings["window_height"] = rect.height()
        app_settings["window_x"] = rect.x()
        app_settings["window_y"] = rect.y()
            
        from utils.config import save_config
        try:
            save_config()
        except Exception:
            pass

        self.notifier.close()           # else its icon stays in the tray until pointed at

        # Cancel any in-flight background detection threads so they return before
        # their C++ objects are destroyed (avoids "QThread destroyed while running").
        # Cancellation is cooperative (poll flags at loop boundaries), so a bounded
        # wait keeps close prompt even if one is mid request.
        threads = []
        try:
            threads += [t for t in getattr(self.search_interface, "_threads", []) if t and t.isRunning()]
        except Exception:
            pass
        try:
            threads += self.watch_later_interface.stop_threads()   # episode look-ups
        except Exception:
            pass
        try:
            threads += self.news_interface.stop_threads()          # AniList checks
        except Exception:
            pass
        try:
            self.next_season.timer.stop()
            threads += self.next_season.stop_threads()             # next-season look-up
        except Exception:
            pass
        import sys
        if "ui.watch_order" in sys.modules:                        # posters still on their way
            threads += sys.modules["ui.watch_order"].running_threads()
        for obj, attr in ((self.watchlist_interface, "_check_thread"),
                          (self, "_link_thread"),                       # AniList matching
                          (self, "update_thread"),                      # an update on its way
                          (self.downloader_interface, "_conn_thread"),
                          (self.downloader_interface, "_cover_thread")):   # profile covers
            try:
                t = getattr(obj, attr, None)
                if t and t.isRunning():
                    threads.append(t)
            except Exception:
                pass
        try:
            from ui.watchlist_tab import _awaiting_thread       # Arabic subtitles for set-aside episodes
            if _awaiting_thread[0] is not None and _awaiting_thread[0].isRunning():
                threads.append(_awaiting_thread[0])
        except Exception:
            pass
        for t in threads:
            try:
                t.requestInterruption()   # cooperative: threads bail at loop boundaries
            except Exception:
                pass
        try:
            from core.episode_check import stop as stop_episode_check
            stop_episode_check()
        except Exception:
            pass
        # Opening/ending detection: finish the episode being decoded (~1 s), no more.
        try:
            from utils.skip_times import stop as stop_skip_times
            stop_skip_times(wait=1.5)
        except Exception:
            pass

        # Tear the shared search browser down OFF the UI thread. This also unblocks
        # any in-flight search/detail get() (it raises once the driver quits), so
        # those threads return promptly. As a daemon it can't block exit.
        try:
            import threading
            from ui.search_tab import shutdown_shared_driver
            from utils.leave import BROWSER_CLOSER
            threading.Thread(target=shutdown_shared_driver, name=BROWSER_CLOSER, daemon=True).start()
        except Exception:
            pass

        # Bounded wait so cancellation lands (threads return) before their C++
        # objects are destroyed -- but never freeze close for long.
        import time as _t
        deadline = _t.time() + 3.0   # total budget across all threads
        for t in threads:
            try:
                t.wait(max(1, int((deadline - _t.time()) * 1000)))
            except Exception:
                pass

        super().closeEvent(event)