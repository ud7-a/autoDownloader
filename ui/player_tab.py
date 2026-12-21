import os
import subprocess
import threading

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
                             QFrame, QLabel)
from qfluentwidgets import (StrongBodyLabel, PrimaryPushButton, PushButton,
                            HyperlinkButton, IndeterminateProgressBar, InfoBar, InfoBarPosition,
                            SmoothScrollArea, SwitchButton, ComboBox)

from ui import icons
from ui import theme as t
from utils import mpvnet
from utils.config import app_settings, config_lock, save_config

QUIET_CHECK_EVERY = 7 * 24 * 3600    # s: the startup check for a newer mpv.net, at most weekly

# Shown per shader in the profile panels: (name, what it does). Unknown shaders
# fall back to their file name, so editing the bundled mpv.conf never breaks the tab.
SHADER_INFO = {
    "Anime4K_Clamp_Highlights": ("Clamp highlights", "stops halos around edges"),
    "Anime4K_Restore_CNN_Soft_UL": ("Restore Soft UL",
                                    "removes blur and compression, no over-sharpening"),
    "Anime_Chroma_Dehalo": ("Colour de-halo", "removes red and cyan edges beside lines"),
    "Anime4K_Upscale_CNN_x2_VL": ("Upscale 2× VL", "crisp lines, rebuilt from low-bitrate video"),
    "FSRCNNX_x2_8-0-4-1": ("FSRCNNX 2×", "detail-preserving upscale"),
    "adaptive-sharpen": ("Adaptive sharpen", "light, restores the original's detail"),
}
PROFILE_TITLES = {"anime": "Anime", "anime-large": "Anime above screen size",
                  "series": "Series & movies"}
SHORTCUTS = (("F1", "Anime profile"), ("F2", "Series profile"),
             ("Ctrl+1", "Shaders off / on"), ("P", "Show active shaders"),
             ("K", "Skip opening / ending (when offered)"))
SKIP_MODES = (("off", "Off"), ("ask", "Ask (press K)"), ("auto", "Skip automatically"))

MUTED = (QColor(96, 96, 96), QColor(160, 160, 160))   # (light, dark) theme text


def muted(label):
    label.setTextColor(*MUTED)
    # Secondary text wraps on narrow windows instead of forcing the page wider.
    label.setWordWrap(True)
    return label


def wrappable_path(path):
    """A path that word wrap can break after each folder: one long run of
    characters set the page's minimum width and pushed it past the tab."""
    return path.replace("\\", "\\​")


def section_label(text):
    """A small heading inside a card: sentence case, the body size, semibold
    (tiny letter-spaced capitals read as decoration, not structure)."""
    label = StrongBodyLabel(text)
    label.setWordWrap(True)
    return label


class StatusPill(QLabel):
    """A section's state in words, in its colour (design A's .state): "On",
    "Installed 7.1.2.0", "Not applied"."""

    COLORS = {"ok": "MINT", "off": "MUTED", "busy": "AMBER", "bad": "CORAL"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.set_state("off", "")

    def set_state(self, state, text):
        from ui import theme as t
        self.setText(text)
        t.set_state(self, getattr(t, self.COLORS[state]))


class _Worker(QObject):
    """run() in a daemon thread, its signals queued to the UI as a QThread's.
    A QThread still running when the app closes takes the process down on the
    way out (0xC0000409, "QThread: Destroyed while thread is still running"):
    a winget install takes minutes, the weekly update check up to 10 s, and
    Windows' permission prompt as long as it stays open. A daemon thread just
    ends with the app."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._main, name=type(self).__name__, daemon=True)
        self._thread.start()

    def _main(self):
        try:
            self.run()
        except RuntimeError:            # its widget is gone: nobody to tell
            pass

    def run(self):
        raise NotImplementedError

    def isRunning(self):
        return bool(self._thread and self._thread.is_alive())

    def wait(self, msecs=None):
        if self._thread is not None:
            self._thread.join(None if msecs is None else msecs / 1000)
        return not self.isRunning()


class WingetInstallThread(_Worker):
    """winget install (or, with upgrade=True, winget upgrade) of mpv.net."""
    line = pyqtSignal(str)
    done = pyqtSignal(int)

    def __init__(self, parent=None, upgrade=False):
        super().__init__(parent)
        self.upgrade = upgrade

    def run(self):
        try:
            run = mpvnet.run_winget_upgrade if self.upgrade else mpvnet.run_winget_install
            code = run(self.line.emit)
        except Exception as e:
            self.line.emit(f"winget could not start: {e}")
            code = -1
        self.done.emit(code)


class UpdateCheckThread(_Worker):
    """Asks GitHub for mpv.net's newest release (network: off the UI thread)."""
    done = pyqtSignal(object)        # mpvnet.check_update's dict, or {"error": text}

    def __init__(self, installed, parent=None):
        super().__init__(parent)
        self.installed = installed

    def run(self):
        try:
            result = mpvnet.check_update(self.installed)
        except Exception as e:
            result = {"error": str(e) or type(e).__name__}
        self.done.emit(result)


class ElevatedThread(_Worker):
    """Runs an elevated step (UAC prompt + wait) off the UI thread."""
    done = pyqtSignal(int)

    def __init__(self, fn, *args, parent=None):
        super().__init__(parent)
        self._fn, self._args = fn, args

    def run(self):
        try:
            code = self._fn(*self._args)
        except Exception:
            code = -1
        self.done.emit(code)


def describe_default(status):
    """("ok"|"partial"|"no", text) for the default-player line."""
    on = [ext for ext, yes in status.items() if yes]
    if on and len(on) == len(status):
        return "ok", f"Yes. {' and '.join(status)} files open in mpv.net."
    if on:
        off = [ext for ext in status if ext not in on]
        return "partial", (f"Only {', '.join(on)} files open in mpv.net; "
                           f"{', '.join(off)} still open in another player.")
    return "no", "No. Your downloads open in another player, without the shaders."


class PlayerWidget(QWidget):
    """Video Player tab: install mpv.net through winget and apply the bundled
    quality-shader config (Anime4K for anime, FSRCNNX for series)."""
    update_found = pyqtSignal(str, str)   # (newest, installed): the quiet weekly check found one

    def __init__(self, parent=None):
        super().__init__(parent)
        self._exe = None
        self._version = None
        self._install_thread = None
        self._upgrading = False
        self._check_thread = None
        self._quiet_thread = None
        self._update = None          # check_update's result while a newer mpv.net exists

        t.page_ground(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        # The other tabs' scroll area: one eased animation, drawn at the display's
        # rate by ui/smooth_scroll.py (Qt's own animations tick at 60 Hz).
        self.scroll = scroll = SmoothScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.enableTransparentBackground()
        # Text wraps instead; a sideways scrollbar only ever hid the right column.
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        page = QWidget()
        page.setStyleSheet("background:transparent;")
        scroll.setWidget(page)

        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 4, 28, 48)
        layout.setSpacing(0)
        layout.addWidget(t.page_heading("Video player"))
        # The sections as tabs (ui/theme.SectionTabs). What people change most
        # first; the shader details last.
        self.sections = t.SectionTabs()
        self.sections.add("mpv", "mpv.net", *self._build_player_card())
        self.sections.add("subtitles", "Subtitles", *self._build_sub_style_card())
        self.sections.add("skips", "Openings and endings", *self._build_skip_card())
        self.sections.add("quality", "Picture quality", *self._build_shader_card())
        layout.addWidget(self.sections)
        layout.addStretch(1)
        # Detection reads the registry, so it waits for the tab to be opened
        # instead of slowing down app start (see showEvent).

    # ------------------------------------------------------------ layout
    # Design A (ui/theme.py), the sections as tabs: each builder returns its
    # section's line on what it is for, its rows, and its state (or nothing).

    def _build_player_card(self):
        self.player_pill = StatusPill()
        self.lbl_player_path = t.label("", 14, 400, t.MUTED, wrap=True)
        self.install_bar = IndeterminateProgressBar()
        self.install_bar.hide()
        self.lbl_install_line = t.label("", 14, 400, t.MUTED, wrap=True)
        self.lbl_install_line.hide()

        self.btn_recheck = t.fluent_button(PushButton(icons.Regular.REFRESH, "Check again"))
        self.btn_open_player = t.fluent_button(PushButton(icons.Regular.PLAY, "Open mpv.net"))
        self.btn_install = t.fluent_button(PrimaryPushButton(icons.Regular.DOWNLOAD, "Install with winget"), "primary")
        self.btn_update = t.fluent_button(PrimaryPushButton(icons.Regular.UPDATE, "Update"), "primary")
        self.btn_update.hide()
        self.btn_install.clicked.connect(self.install_mpvnet)
        self.btn_update.clicked.connect(self.update_mpvnet)
        self.btn_open_player.clicked.connect(self.open_player)
        self.btn_recheck.clicked.connect(self.check_now)
        status = t.SettingRow("mpv.net", self.lbl_player_path, self.player_pill, self.btn_recheck,
                              self.btn_open_player, self.btn_update, self.btn_install)
        status.add_below(self.install_bar)
        status.add_below(self.lbl_install_line)

        # Shown and hidden with the two rows below (no mpv.net, no rows); no space
        # of its own any more.
        self.default_divider = QWidget(self)
        self.default_divider.setFixedSize(0, 0)
        self.default_divider.hide()

        # Play the app's own downloads in mpv.net -- needs nothing from Windows.
        self.switch_play = t.bare_switch(SwitchButton())
        self.switch_play.setChecked(mpvnet.play_in_mpvnet_enabled())
        self.switch_play.checkedChanged.connect(self._on_play_switch)
        self.play_row = t.SettingRow(
            "Play downloads in mpv.net",
            "Watch after a download and History open the full playlist in mpv.net, "
            "regardless of your Windows default.", self.switch_play)

        # Default player for Explorer: register with Windows, then the user
        # confirms in Settings (Windows allows no other way).
        self.lbl_default = t.label("", 14, 400, t.MUTED, wrap=True)
        self.btn_make_default = t.fluent_button(PushButton(icons.Regular.PIN, "Make it the default"))
        self.btn_make_default.setToolTip("One permission prompt; Windows switches .mp4 and .mkv "
                                         "to mpv.net at your next sign-in.")
        self.btn_make_default.clicked.connect(self.make_default_player)
        self.btn_default_now = t.fluent_button(PushButton(icons.Regular.SETTINGS, "Set it now"))
        self.btn_default_now.setToolTip("Opens Windows Settings, to skip waiting for the next sign-in: click .mp4 and "
                                        ".mkv on mpv.net's page and choose \"Set default\".")
        self.btn_default_now.clicked.connect(self._open_default_settings)
        self.btn_stop_default = t.fluent_button(PushButton(icons.Regular.STOP, "Stop managing"))
        self.btn_stop_default.setToolTip("Remove the setting that re-applies mpv.net at every "
                                         "sign-in.")
        self.btn_stop_default.clicked.connect(self.stop_managing_default)
        self.default_row = t.SettingRow("Default player in Windows", self.lbl_default,
                                        self.btn_default_now, self.btn_stop_default,
                                        self.btn_make_default)

        self._register_thread = None
        # Coming back from Settings: show the new state straight away.
        app = QApplication.instance()
        if app is not None:
            app.applicationStateChanged.connect(self._on_app_state)
        return ("",
                t.SettingsGroup(status, self.play_row, self.default_row))

    def _on_app_state(self, state):
        if (state == Qt.ApplicationState.ApplicationActive and self.isVisible()
                and self._exe and self._register_thread is None):
            self._refresh_default()

    def _on_play_switch(self, on):
        from utils.config import app_settings, config_lock, save_config
        with config_lock:
            app_settings[mpvnet.PLAY_SETTING] = bool(on)
        save_config()

    def _build_shader_card(self):
        self.shader_pill = StatusPill()
        self.btn_open_config = t.fluent_button(PushButton(icons.Regular.FOLDER, "Open config folder"))
        self.btn_apply = t.fluent_button(PrimaryPushButton(icons.Regular.BRUSH, "Apply shaders"), "primary")
        self.btn_open_config.clicked.connect(self.open_config_folder)
        self.btn_apply.clicked.connect(self.apply_shaders)
        shaders = t.SettingRow("Shaders", "The anime profile needs a strong graphics card. Your "
                               "current config is backed up first.", self.shader_pill,
                               self.btn_open_config, self.btn_apply)

        # Profiles: what runs, and on which files.
        panels = QHBoxLayout()
        panels.setSpacing(12)
        self._panels = panels          # side by side; stacked on narrow windows
        self._profile_when = {}
        for name, stems in mpvnet.bundled_profiles():
            panels.addWidget(self._profile_panel(name, stems), 1)
        profiles = t.SettingBlock(t.label("What runs on each file", 16, 600), panels)

        # Shortcuts inside the player.
        keys = QGridLayout()
        keys.setHorizontalSpacing(12)
        keys.setVerticalSpacing(10)
        for i, (key, action) in enumerate(SHORTCUTS):
            cap = t.label(key, 13, 700)
            cap.setStyleSheet(cap.styleSheet() + f"background: {t.RAISED2}; border-radius: 8px; padding: 3px 9px;")
            row, col = divmod(i, 2)
            keys.addWidget(cap, row, col * 2, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            keys.addWidget(t.label(action, 14, 400, t.MUTED, wrap=True), row, col * 2 + 1)
        keys.setColumnStretch(1, 1)
        keys.setColumnStretch(3, 1)
        shortcuts = t.SettingBlock(t.label("Shortcuts in mpv.net", 16, 600), keys)
        return ("Upscaling shaders for sharper anime and series, picked for each file.",
                t.SettingsGroup(shaders, profiles, shortcuts))

    def _build_skip_card(self):
        self.skip_pill = StatusPill()
        self.skip_boxes = {}
        rows = []
        for key, title, caption in (
                ("opening", "Openings", "Ask shows \"Skip opening\" for 10 seconds; "
                                        "K skips until the opening ends."),
                ("ending", "Endings", "Skips to the end of the song, so a scene after "
                                      "the credits still plays.")):
            box = ComboBox()
            for _mode, label in SKIP_MODES:
                box.addItem(label)
            t.fluent_combo(box)
            box.setMinimumWidth(210)
            box.currentIndexChanged.connect(self._on_skip_mode)
            self.skip_boxes[key] = box
            rows.append(t.SettingRow(title, caption, box))
        self.switch_up_next = t.bare_switch(SwitchButton())
        self.switch_up_next.checkedChanged.connect(self._on_skip_mode)
        rows.append(t.SettingRow("Next episode", "As the ending starts, \"Play next episode\" shows "
                                 "in place of \"Skip ending\"; K plays it.", self.switch_up_next))
        return ("Openings, endings and the next episode, found from the audio of your episodes "
                "(3 or more of an anime) after each download, and marked on the seek bar.",
                t.SettingsGroup(*rows), self.skip_pill)

    def _build_sub_style_card(self):
        from ui.sub_style_card import SubtitleStyleSection
        pill = StatusPill()
        self.sub_style = SubtitleStyleSection(pill)
        return "How the subtitles look in mpv.net.", t.SettingsGroup(self.sub_style), pill

    def _skip_modes(self):
        return {key: SKIP_MODES[box.currentIndex()][0] for key, box in self.skip_boxes.items()}

    def _refresh_skip(self, exe):
        from utils import skip_times
        cfg = mpvnet.config_dir(exe)
        current = skip_times.read_settings(cfg)
        modes = [m for m, _label in SKIP_MODES]
        for key, box in self.skip_boxes.items():
            box.blockSignals(True)
            box.setCurrentIndex(modes.index(current[key]))
            box.blockSignals(False)
            box.setEnabled(bool(exe))
            box.setToolTip("" if exe else "Install mpv.net first")
        self.switch_up_next.blockSignals(True)
        self.switch_up_next.setChecked(current["up_next"])
        self.switch_up_next.blockSignals(False)
        self.switch_up_next.setEnabled(bool(exe))
        self.switch_up_next.setToolTip("" if exe else "Install mpv.net first")
        script = os.path.join(cfg, "scripts", mpvnet.SKIP_SCRIPT)
        if exe and not os.path.isfile(script):
            mpvnet.ensure_progress_script()       # the app's own scripts, not the config
        if not exe:
            self.skip_pill.set_state("off", "Needs mpv.net")
        elif not os.path.isfile(script):
            self.skip_pill.set_state("bad", "Script missing")
        elif current["opening"] == "off" and current["ending"] == "off" and not current["up_next"]:
            self.skip_pill.set_state("off", "Off")
        else:
            self.skip_pill.set_state("ok", "On")

    def _on_skip_mode(self, _index):
        from utils import skip_times
        if not self._exe:
            return
        modes = self._skip_modes()
        cfg = mpvnet.config_dir(self._exe)
        if skip_times.write_settings(cfg, modes["opening"], modes["ending"],
                                     self.switch_up_next.isChecked()):
            mpvnet.ensure_progress_script()       # installs the skip script too
            self._refresh_skip(self._exe)
            InfoBar.success("Saved", "Takes effect the next time an episode opens in mpv.net.",
                            position=InfoBarPosition.TOP, duration=2500, parent=self.window())
            return
        # Not written (the file read-only or locked): the boxes showed the new
        # choice while mpv.net kept the old one. Back to what is saved.
        self._refresh_skip(self._exe)
        InfoBar.error("Couldn't save", f"mpv.net's settings file can't be written: "
                      f"{os.path.join(cfg, skip_times.SETTINGS_FILE)}",
                      position=InfoBarPosition.TOP, duration=6000, parent=self.window())

    def _profile_panel(self, name, stems):
        panel = QFrame()
        panel.setObjectName("ProfilePanel")
        t.rounded_panel(panel, "RAISED", 14)
        box = QVBoxLayout(panel)
        box.setContentsMargins(16, 14, 16, 16)
        box.setSpacing(10)

        head = QVBoxLayout()
        head.setSpacing(2)
        head.addWidget(t.label(PROFILE_TITLES.get(name, name.title()), 15, 700))
        when = t.label("", 13, 400, t.MUTED, wrap=True)
        self._profile_when[name] = when
        head.addWidget(when)
        box.addLayout(head)

        for i, stem in enumerate(stems, 1):
            title, purpose = SHADER_INFO.get(stem, (stem, ""))
            row = QHBoxLayout()
            row.setSpacing(10)
            num = t.label(str(i), 12, 700)
            num.setFixedSize(22, 22)
            num.setAlignment(Qt.AlignmentFlag.AlignCenter)
            num.setStyleSheet(num.styleSheet() + f"background: {t.RAISED3}; border-radius: 8px;")
            row.addWidget(num, 0, Qt.AlignmentFlag.AlignTop)
            # Name over purpose, the purpose wrapping: side by side and unwrapped,
            # three panels needed a page wider than the tab and cut its right
            # edge off (the page never scrolls sideways).
            text = QVBoxLayout()
            text.setSpacing(1)
            label = t.label(title, 14, 600)
            label.setToolTip(f"{stem}.glsl")
            text.addWidget(label)
            if purpose:
                text.addWidget(t.label(purpose, 13, 400, t.MUTED, wrap=True))
            row.addLayout(text, 1)
            box.addLayout(row)
        box.addStretch(1)
        return panel

    STACK_PANELS_BELOW = 820   # px of tab width: under this the profiles stack (rows are 800 at most)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        direction = (QHBoxLayout.Direction.TopToBottom if self.width() < self.STACK_PANELS_BELOW
                     else QHBoxLayout.Direction.LeftToRight)
        if self._panels.direction() != direction:
            self._panels.setDirection(direction)

    def showEvent(self, event):
        super().showEvent(event)
        if self._install_thread is None:
            self.refresh_status()

    # ------------------------------------------------------------ status

    def refresh_status(self):
        exe, version = mpvnet.find_mpvnet()
        self._exe = exe
        self._version = version or mpvnet.file_version(exe)
        version = self._version
        installing = self._install_thread is not None
        has_winget = bool(mpvnet.winget_path())

        if exe and self._upgrading:
            self.player_pill.set_state("busy", "Updating…")
            self.lbl_player_path.setText(wrappable_path(exe))
        elif exe and self._update:
            self.player_pill.set_state("busy", f"{self._update['latest']} available")
            self.lbl_player_path.setText(wrappable_path(exe))
        elif exe:
            self.player_pill.set_state("ok", f"Installed {version}" if version else "Installed")
            self.lbl_player_path.setText(wrappable_path(exe))
        elif installing:
            self.player_pill.set_state("busy", "Installing…")
            self.lbl_player_path.setText("Windows may ask for permission.")
        elif has_winget:
            self.player_pill.set_state("off", "Not installed")
            self.lbl_player_path.setText("Free, open-source player built on mpv.")
        else:
            self.player_pill.set_state("bad", "Not installed")
            self.lbl_player_path.setText(
                "winget isn't available on this PC. Install \"App Installer\" from the "
                "Microsoft Store, then check again.")
        self.btn_install.setVisible(not exe)
        self.btn_install.setEnabled(not installing and has_winget)
        self.btn_update.setVisible(bool(exe and self._update))
        self.btn_update.setEnabled(not installing)
        if self._update:
            self.btn_update.setText(f"Update to {self._update['latest']}")
        self.btn_recheck.setText("Check for updates" if exe else "Check again")
        self.btn_recheck.setToolTip("Looks at mpv.net here again, and on GitHub for a newer "
                                    "version" if exe else "Looks for mpv.net again")
        self.btn_open_player.setVisible(bool(exe))
        self._refresh_default()

        folder = mpvnet.anime_folder_name(app_settings.get("download_dir"))
        when = {"anime": f'Files inside a "{folder}" folder',
                "anime-large": "Those files when the video is bigger than the screen, like 4K",
                "series": "Everything else"}
        for name, label in self._profile_when.items():
            # A profile with no rule of its own (a hand-edited mpv.conf) is only
            # ever picked by hand.
            label.setText(when.get(name, "Only when picked by hand"))

        cfg = mpvnet.config_dir(exe)
        applied = mpvnet.shaders_applied(cfg)
        self.shader_pill.set_state("ok" if applied else "off",
                                   "Applied" if applied else "Not applied")
        self.btn_apply.setText("Re-apply shaders" if applied else "Apply shaders")
        self.btn_apply.setEnabled(bool(exe))
        self.btn_apply.setToolTip("" if exe else "Install mpv.net first")
        self.btn_open_config.setEnabled(os.path.isdir(cfg))
        self._refresh_skip(exe)
        self.sub_style.refresh(exe)

    # ---------------------------------------------------- default player

    def _refresh_default(self):
        """Returns True when mpv.net opens every file type the app downloads."""
        for w in (self.default_divider, self.play_row, self.default_row):
            w.setVisible(bool(self._exe))
        if not self._exe:
            return False
        state, text = describe_default(mpvnet.default_player_status())
        busy = self._register_thread is not None
        managed = mpvnet.policy_active()
        if busy:
            text = getattr(self, "_busy_text", "") or "Waiting for Windows…"
        elif managed and state == "ok":
            text += " Kept that way at every sign-in."
        elif managed:
            text = ("Policy active. Awaiting sign-in or restart to apply fully.")
        self.lbl_default.setText(text)
        self.btn_make_default.setVisible(state != "ok" and not managed)
        self.btn_make_default.setEnabled(not busy)
        self.btn_default_now.setVisible(state != "ok" and managed and not busy)
        self.btn_stop_default.setVisible(managed)
        self.btn_stop_default.setEnabled(not busy)
        return state == "ok"

    def _run_elevated(self, fn, *args, then, busy_text="Waiting for Windows to grant permission…"):
        self._busy_text = busy_text
        if self._register_thread is not None:
            return
        self._register_thread = ElevatedThread(fn, *args, parent=self)
        self._register_thread.done.connect(then)
        self._register_thread.start()
        self._refresh_default()

    def _finish_elevated(self, code):
        """Common end of an elevated step; False when it was declined."""
        thread, self._register_thread = self._register_thread, None
        if thread is not None:
            thread.deleteLater()
        self._refresh_default()
        if code == mpvnet.ERROR_CANCELLED:
            InfoBar.warning("Not changed", "Windows' permission prompt was declined.",
                            duration=4000, position=InfoBarPosition.TOP, parent=self)
            return False
        return True

    def make_default_player(self):
        """One admin prompt: repair mpv.net's registration if it is missing or from
        an older install, and set Windows' default-associations policy, which
        Windows applies itself at sign-in. (Windows 11 blocks every way for an app
        to switch the default immediately -- see utils/mpvnet.py.)"""
        if self._exe:
            self._run_elevated(mpvnet.enable_default_policy, self._exe,
                               then=self._on_policy_enabled)

    def _on_policy_enabled(self, code):
        if not self._finish_elevated(code):
            return
        if not (mpvnet.policy_active() and mpvnet.is_registered(self._exe)):
            InfoBar.error("Couldn't set mpv.net as the default",
                          f"The setup step exited with code {code}. \"Play downloads in "
                          "mpv.net\" works without this.",
                          duration=-1, position=InfoBarPosition.TOP, parent=self)
            return
        if all(mpvnet.default_player_status().values()):
            InfoBar.success("mpv.net is now your default player",
                            "All .mp4 and .mkv files will open in mpv.net automatically. "
                            "This setting is protected and applied instantly.",
                            duration=5000, position=InfoBarPosition.TOP, parent=self)
        else:
            InfoBar.warning("Partially applied",
                            "The Group Policy is active but the instant application failed. "
                            "It will take effect at your next sign-in.",
                            duration=8000, position=InfoBarPosition.TOP, parent=self)

    def _open_default_settings(self):
        """Immediate alternative: mpv.net's page in Settings, where the user clicks
        each type and "Set default"."""
        try:
            os.startfile(mpvnet.default_apps_uri())
        except OSError:
            os.startfile("ms-settings:defaultapps")
        InfoBar.info("In Settings", "Click .mp4, choose mpv.net, \"Set default\"; then the same "
                     "for .mkv. This tab updates when you come back.",
                     duration=10000, position=InfoBarPosition.TOP, parent=self)

    def stop_managing_default(self):
        self._run_elevated(mpvnet.disable_default_policy, then=self._on_policy_disabled)

    def _on_policy_disabled(self, code):
        if not self._finish_elevated(code):
            return
        if mpvnet.policy_active():
            InfoBar.error("Couldn't remove the setting", f"Exited with code {code}.",
                          duration=-1, position=InfoBarPosition.TOP, parent=self)
            return
        InfoBar.success("No longer managed",
                        "mpv.net stays the default until you pick another player.",
                        duration=5000, position=InfoBarPosition.TOP, parent=self)

    # ----------------------------------------------------------- install

    def install_mpvnet(self):
        if self._install_thread is not None or not mpvnet.winget_path():
            return
        self.btn_recheck.setEnabled(False)
        self.install_bar.show()
        self.install_bar.start()
        self.lbl_install_line.setText("Starting winget…")
        self.lbl_install_line.show()

        self._install_thread = WingetInstallThread(self)
        self._install_thread.line.connect(self.lbl_install_line.setText)
        self._install_thread.done.connect(self._on_install_done)
        self._install_thread.start()
        self.refresh_status()

    def _on_install_done(self, code):
        thread, self._install_thread = self._install_thread, None
        if thread is not None:
            thread.deleteLater()
        self.install_bar.stop()
        self.install_bar.hide()
        self.btn_recheck.setEnabled(True)
        self.refresh_status()

        if self._exe:
            self.lbl_install_line.hide()
            InfoBar.success("mpv.net installed", "Now apply the quality shaders below.",
                            duration=4000, position=InfoBarPosition.TOP, parent=self)
        else:
            last = self.lbl_install_line.text()
            hint = f"winget exited with 0x{code:08X}" if code > 0xFFFF else f"winget exited with {code}"
            InfoBar.error("Install failed", f"{hint}. {last}", duration=-1,
                          position=InfoBarPosition.TOP, parent=self)

    # ----------------------------------------------------------- updates

    def check_now(self):
        """The Check button: look at mpv.net here again and, when it's installed,
        ask GitHub whether there's a newer version."""
        self.refresh_status()
        if not self._exe or self._check_thread is not None or self._install_thread is not None:
            return
        self.btn_recheck.setEnabled(False)
        self.lbl_install_line.setText("Checking for a newer mpv.net…")
        self.lbl_install_line.show()
        self._check_thread = UpdateCheckThread(self._version, self)
        self._check_thread.done.connect(self._on_update_checked)
        self._check_thread.start()

    def check_quietly(self, now=None):
        """At start-up, at most once a week: ask GitHub whether a newer mpv.net is
        out. A newer player fixes playback and security bugs (a damaged video file
        can target an old one), so when there is one the Update button shows and
        update_found asks the window to say so. Nothing on screen otherwise.
        Returns True when a check was started."""
        import time
        now = time.time() if now is None else now
        with config_lock:
            try:
                last = float(app_settings.get("mpvnet_update_checked") or 0)
            except (TypeError, ValueError):
                last = 0
        # A check "in the future" (the clock was set ahead once) would hold every
        # check back until that date: it counts as long ago.
        if 0 <= now - last < QUIET_CHECK_EVERY:
            return False
        self.refresh_status()
        if not self._exe or any(t is not None for t in (self._check_thread, self._quiet_thread,
                                                        self._install_thread)):
            return False
        with config_lock:
            app_settings["mpvnet_update_checked"] = now
        save_config()
        self._quiet_thread = UpdateCheckThread(self._version, self)
        self._quiet_thread.done.connect(self._on_quiet_check)
        self._quiet_thread.start()
        return True

    def _on_quiet_check(self, result):
        thread, self._quiet_thread = self._quiet_thread, None
        if thread is not None:
            thread.deleteLater()
        if result.get("status") != "newer":
            return                      # up to date, unknown, or offline: say nothing
        self._update = result
        self.refresh_status()
        self.update_found.emit(str(result["latest"]), str(result["installed"]))

    def _on_update_checked(self, result):
        thread, self._check_thread = self._check_thread, None
        if thread is not None:
            thread.deleteLater()
        self.btn_recheck.setEnabled(True)
        self.lbl_install_line.hide()
        if "error" in result:
            InfoBar.warning("Couldn't check for mpv.net updates", result["error"],
                            duration=6000, position=InfoBarPosition.TOP, parent=self)
            return
        latest = result["latest"]
        if result["status"] == "current":
            self._update = None
            self.refresh_status()
            InfoBar.success("mpv.net is up to date",
                            f"{result['installed']} is the newest version.",
                            duration=4000, position=InfoBarPosition.TOP, parent=self)
            return
        self._update = result
        self.refresh_status()
        if result["status"] == "newer":
            self.lbl_install_line.setText(
                f"mpv.net {latest} is out — you have {result['installed']}.")
        else:
            self.lbl_install_line.setText(
                f"The newest mpv.net is {latest}. Yours doesn't say which version it is.")
        self.lbl_install_line.show()

    def update_mpvnet(self):
        if self._install_thread is not None or not self._update:
            return
        if not mpvnet.winget_path():
            self._update_elsewhere("winget isn't available on this PC, so the app can't "
                                   "update mpv.net.")
            return
        if mpvnet.is_running():
            InfoBar.warning("Close mpv.net first",
                            "Its installer can't replace mpv.net while it's open.",
                            duration=5000, position=InfoBarPosition.TOP, parent=self)
            return
        self._upgrading = True
        self.btn_recheck.setEnabled(False)
        self.install_bar.show()
        self.install_bar.start()
        self.lbl_install_line.setText("Starting winget…")
        self.lbl_install_line.show()
        self._install_thread = WingetInstallThread(self, upgrade=True)
        self._install_thread.line.connect(self.lbl_install_line.setText)
        self._install_thread.done.connect(self._on_update_done)
        self._install_thread.start()
        self.refresh_status()

    def _on_update_done(self, code):
        thread, self._install_thread = self._install_thread, None
        if thread is not None:
            thread.deleteLater()
        self._upgrading = False
        self.install_bar.stop()
        self.install_bar.hide()
        self.btn_recheck.setEnabled(True)
        target = (self._update or {}).get("latest", "")
        self.refresh_status()                       # reads the version again
        if mpvnet.version_tuple(self._version) >= mpvnet.version_tuple(target) > ():
            self._update = None
            self.refresh_status()
            self.lbl_install_line.hide()
            InfoBar.success("mpv.net updated", f"Now on {self._version}.",
                            duration=5000, position=InfoBarPosition.TOP, parent=self)
            return
        last = self.lbl_install_line.text()
        self.lbl_install_line.hide()
        if code == mpvnet.WINGET_NO_UPGRADE:
            self._update_elsewhere(f"winget doesn't offer {target} yet; it usually follows "
                                   "GitHub within a few days.")
        elif code == mpvnet.WINGET_NOT_FOUND:
            self._update_elsewhere("This mpv.net wasn't installed with winget, so winget "
                                   "can't update it.")
        else:
            hint = (f"winget exited with 0x{code:08X}" if code > 0xFFFF
                    else f"winget exited with {code}")
            InfoBar.error("Update failed", f"{hint}. {last}", duration=-1,
                          position=InfoBarPosition.TOP, parent=self)

    def _update_elsewhere(self, why):
        """The update can't go through winget: say why, and link the download."""
        url = (self._update or {}).get("url") or mpvnet.RELEASES_PAGE
        bar = InfoBar.warning("Update mpv.net from GitHub", why, duration=-1,
                              position=InfoBarPosition.TOP, parent=self)
        bar.addWidget(HyperlinkButton(url, "Download page"))

    def open_player(self):
        if self._exe and os.path.isfile(self._exe):
            try:
                subprocess.Popen([self._exe], close_fds=True)
            except OSError as e:            # blocked by antivirus, or no permission
                self._couldnt_open("Couldn't open mpv.net", e)

    def _couldnt_open(self, title, error):
        """The button did nothing before: the error went to the error log only."""
        InfoBar.error(title, str(error), duration=6000, position=InfoBarPosition.TOP, parent=self)

    # ----------------------------------------------------------- shaders

    def apply_shaders(self):
        cfg = mpvnet.config_dir(self._exe)
        try:
            backup = mpvnet.apply_config(cfg, app_settings.get("download_dir"))
        except Exception as e:
            InfoBar.error("Couldn't apply the shaders", str(e), duration=-1,
                          position=InfoBarPosition.TOP, parent=self)
            return
        self.refresh_status()
        folder = mpvnet.anime_folder_name(app_settings.get("download_dir"))
        detail = f'Anime profile is used for files inside a "{folder}" folder.'
        if backup:
            detail += f"\nYour old config was saved to {backup}"
        InfoBar.success("Quality shaders applied", detail, duration=7000,
                        position=InfoBarPosition.TOP, parent=self)

    def open_config_folder(self):
        cfg = mpvnet.config_dir(self._exe)
        if os.path.isdir(cfg):
            try:
                os.startfile(cfg)
            except OSError as e:
                self._couldnt_open("Couldn't open the config folder", e)
