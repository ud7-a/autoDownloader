"""Settings: every preference in one place, at the bottom of the sidebar.

The Downloader asks only what to download (anime, episodes). Its preferences --
folder, concurrent downloads, the hidden browser, where episodes come from, the
FHD/HD choice; the subtitle keys and machine translation; sounds and
notifications -- are built by the Downloader itself (same widgets, same code,
ui/downloader_tab.py) and shown here. How subtitles look and which audio plays
live on the Video Player tab.

Design A (ui/theme.py) with the sections as tabs (design C of
.taste-skill/settings_compare, ui/theme.SectionTabs): one section at a time, its
rows -- the name (an info icon carries the explanation) and the control beside
it; what a section is for is its tab's tip. An amber dot on Subtitles says a
key is missing. Appearance holds the background and the accent colour. The Watchlist's
cloud notifications switch comes into Notifications the same way. The Profile
Manager (XPaths, automation steps) has no sidebar item: it opens from here.
"""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QGraphicsOpacityEffect, QLabel, QPushButton, QVBoxLayout, QWidget
from qfluentwidgets import ColorPickerButton, PushButton, SmoothScrollArea

from ui import icons
from ui import theme as t
from ui.section_panel import HintIcon


class ColourPicker(t.SettingRow):
    """A colour of Settings > Appearance: suggested colours one click each, any
    colour from the picker, Reset, the colour's code under the hint and a warning
    when it would make text hard to read. Subclasses say which colour."""

    NAME = HINT = SETTING = DEFAULT = WARNING = ""
    SUGGESTED = ()

    def __init__(self, parent=None):
        super().__init__(self.NAME, self.HINT, parent=parent)
        self.picker = ColorPickerButton(QColor(self.current()), self.NAME, self)
        self.picker.setFixedSize(56, 32)
        self.picker.setToolTip("Pick any colour")
        self.picker.colorChanged.connect(lambda c: self.apply(c.name()))
        self.swatches = []
        for color, name in self.SUGGESTED:
            sw = QPushButton()
            sw.setFixedSize(28, 28)
            sw.setCursor(Qt.CursorShape.PointingHandCursor)
            sw.setToolTip(name)
            sw.setAccessibleName(f"{self.NAME}: {name}")
            sw.clicked.connect(lambda _c=False, col=color: self.apply(col))
            sw.color = color
            self.swatches.append(sw)
            self.add(sw)
        self.add(self.picker)
        self.btn_reset = t.fluent_button(PushButton("Reset"))
        self.btn_reset.setToolTip(f"Back to the default {self.NAME.lower()}")
        self.btn_reset.clicked.connect(lambda: self.apply(self.DEFAULT))
        self.add(self.btn_reset)
        # The colour's code, under the hint: "#141414".
        self.lbl_hex = t.label("", 13, 600, t.MUTED)
        self.add_below(self.lbl_hex)
        # Amber: a choice worth a second look, not a failure (coral is for those).
        self.lbl_warn = t.label(self.WARNING, 13, 400, t.AMBER, wrap=True)
        self.add_below(self.lbl_warn)
        self._show(self.current())

    def current(self):
        raise NotImplementedError

    def use(self, color):
        """Use `color` everywhere now; returns the colour used."""
        raise NotImplementedError

    def hard_to_read(self, color):
        return False

    def apply(self, color):
        """Use `color` everywhere now, and keep it for the next start."""
        from utils.config import app_settings, config_lock, save_config

        def change():
            chosen = self.use(color)
            self._show(chosen)
            return chosen
        # One fade from the old colours to the new, the whole window at once.
        chosen = t.crossfade(self.window(), change)
        with config_lock:
            app_settings[self.SETTING] = "" if chosen == self.DEFAULT else chosen
        save_config()

    def _show(self, color):
        self.lbl_hex.setText(color.upper())
        if self.picker.color.name() != color:
            self.picker.setColor(QColor(color))
        for sw in self.swatches:
            picked = sw.color == color.lower()
            ring = t.TEXT if picked else "rgba(255,255,255,0.16)"
            sw.setStyleSheet(f"QPushButton {{ background: {sw.color}; border: 2px solid {ring};"
                             f" border-radius: 14px; }}"
                             f"QPushButton:hover {{ border-color: rgba(255,255,255,0.6); }}")
        self.btn_reset.setEnabled(color.lower() != self.DEFAULT)
        t.set_shown(self.lbl_warn, self.hard_to_read(color))


class BackgroundPicker(ColourPicker):
    """The background colour of the redesigned screens (ui/theme.py) and of the
    window around the tabs. Panels and controls follow it, so any colour keeps
    the same steps between page, panel and button."""

    NAME, SETTING, DEFAULT = "Background colour", "background_color", t.DEFAULT_GROUND
    HINT = "Behind every screen. Panels and buttons are shaded from it."
    WARNING = ("This colour is light, and the text is light too: it will be hard to read. "
               "A dark colour keeps everything readable.")
    # Dark backgrounds that suit the design's light text, one click each.
    SUGGESTED = (("#141414", "Charcoal (the default)"), ("#1b1d22", "Slate"),
                 ("#161b26", "Navy"), ("#1d1824", "Plum"), ("#151d1a", "Forest"),
                 ("#211d18", "Walnut"))

    def current(self):
        return t.GROUND

    def use(self, color):
        return t.set_background(color)

    def hard_to_read(self, color):
        return t.is_light(color)


class AccentPicker(ColourPicker):
    """The accent: buttons, switches and boxes that are on, the chosen tab, the
    focus ring. Text on it is dark, so a light accent reads best."""

    NAME, SETTING, DEFAULT = "Accent colour", "accent_color", t.DEFAULT_ACCENT
    HINT = "Buttons, switches and the chosen tab."
    WARNING = ("This colour is dark, and the text on accent buttons is dark too: it will be hard "
               "to read. A light colour keeps it readable.")
    # Light colours, apart from the ones that mean something (mint ready,
    # amber waiting, coral failed).
    SUGGESTED = (("#f7a1c4", "Pink (the default)"), ("#c6a8ff", "Lilac"), ("#9fb2ff", "Periwinkle"),
                 ("#7fc8f8", "Sky"), ("#7fdbe0", "Aqua"), ("#ffbf91", "Peach"))

    def current(self):
        return t.ACCENT

    def use(self, color):
        return t.set_accent(color)

    def hard_to_read(self, color):
        return t.is_dim_accent(color)


def hint_icon(container, text):
    """The info icon of the setting named `text` in one of the Downloader's
    panels (ui/section_panel.setting_label), to sit beside the same name here."""
    for icon in container.findChildren(HintIcon):
        row = icon.parent()
        names = [lbl.text() for lbl in row.findChildren(QLabel) if lbl is not icon]
        if text in names:
            return icon
    return None


def _button(btn, kind="normal"):
    """One of the Downloader's buttons, dressed as design A's."""
    t.fluent_button(btn, kind)
    return btn


class SettingsWidget(QWidget):
    profiles_requested = pyqtSignal()     # open the Profile Manager
    restore_requested = pyqtSignal()      # Backups > Restore: the window asks which day
    CLOUD_HINT = "Sent to the Discord webhook above. Off: new episodes are only checked while your PC is on."

    def __init__(self, downloader, watchlist=None, parent=None):
        super().__init__(parent)
        t.page_ground(self)
        d = self.downloader = downloader
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = SmoothScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        content = QWidget()
        content.setStyleSheet("QWidget { background: transparent; }")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(28, 4, 28, 48)
        lay.setSpacing(0)
        lay.addWidget(t.page_heading("Settings"))

        self.sections = t.SectionTabs()
        self.sections.add("downloads", "Downloads", "Where episodes are saved and where they come from.",
                          self._downloads(d))
        self.sections.add("subtitles", "Subtitles", "Arabic subtitles: made by people first, translated "
                                                    "by Gemini when none exist yet.", self._subtitles(d))
        self.sections.add("notifications", "Notifications", "How the app tells you an episode is ready.",
                          self._notifications(d, watchlist))

        self.btn_profiles = _button(PushButton("Manage website downloads"))
        self.btn_profiles.setToolTip("Each show's address on its website, and the servers its episodes are "
                                     "downloaded from. Only needed when a site changes.")
        self.btn_profiles.clicked.connect(self.profiles_requested.emit)
        _button(d.btn_profile)
        d.btn_profile.show()
        self.sections.add("websites", "Websites", "Sign-ins the app uses when a torrent isn't available.",
                          t.SettingsGroup(
                              t.SettingRow("Website downloads", "How the app finds the episodes "
                                           "on each website. Search makes them for you.", self.btn_profiles),
                              t.SettingRow("The app's browser", "For site logins and browser "
                                           "extensions: website downloads use its profile.", d.btn_profile)))

        self.background = BackgroundPicker()
        self.accent = AccentPicker()
        self.sections.add("appearance", "Appearance", "The colours of every screen.",
                          t.SettingsGroup(self.background, self.accent))
        self.sections.add("help", "Help", "Keys that save a click, and what helps when "
                                          "something goes wrong.", self._help())
        lay.addWidget(self.sections)
        lay.addStretch(1)

        # A dot on Subtitles while a key is missing, and on Notifications while
        # the webhook is (the rows say which).
        for field in (d.txt_subdl_key, d.txt_gemini_key, d.txt_webhook):
            field.textChanged.connect(self._mark_missing_keys)
        self._mark_missing_keys()
        if not d.txt_webhook.text().strip() and watchlist is not None:
            watchlist.webhook_edited("")        # emptied last time: no registration left behind

        self.scroll.setWidget(content)
        outer.addWidget(self.scroll)

    def _mark_missing_keys(self, _text=""):
        d = self.downloader
        missing = not (d.txt_subdl_key.text().strip() and d.txt_gemini_key.text().strip())
        self.sections.set_attention("subtitles", missing)
        has_webhook = bool(d.txt_webhook.text().strip())
        self.sections.set_attention("notifications", not has_webhook)
        d._show_key_status(self.lbl_webhook_status, d.txt_webhook)
        # Nothing to send to: the cloud switch waits for a webhook. Fluent's
        # disabled switch looks nearly like an enabled one, so it's faded too.
        row = getattr(self, "cloud_row", None)
        if row is not None:
            switch = self._watchlist.switch_cloud
            switch.setEnabled(has_webhook)
            if switch.graphicsEffect() is None:
                switch.setGraphicsEffect(QGraphicsOpacityEffect(switch))
            switch.graphicsEffect().setOpacity(1.0 if has_webhook else 0.35)
            switch.setCursor(Qt.CursorShape.PointingHandCursor if has_webhook
                             else Qt.CursorShape.ArrowCursor)
            row.hint.setText(self.CLOUD_HINT if has_webhook else
                             "Paste a Discord webhook above to turn this on.")

    # ------------------------------------------------------------ sections

    def _downloads(self, d):
        t.fluent_field(d.txt_dir)
        d.txt_dir.setMinimumWidth(280)
        browse = next((b for b in d.download_settings.findChildren(PushButton) if b.text() == "Browse"), None)
        folder = t.SettingRow("Download folder", "", d.txt_dir, grow=True)
        if browse is not None:
            folder.add(_button(browse))

        d.chk_auto_concurrency.setText("Use my connection speed")
        t.fluent_spin(d.spin_concurrency, 96)
        at_once = t.SettingRow("Downloads at once", "", d.chk_auto_concurrency,
                               d.spin_concurrency, info=d.lbl_concurrency_hint)

        headless_tip = d.chk_headless.toolTip()
        d.chk_headless.setText("")                # the switch alone, at the row's right edge
        d.chk_headless.setAccessibleName("Hide the browser while downloading")
        headless = t.SettingRow("Hide the browser while downloading", "", d.chk_headless,
                                info=HintIcon(headless_tip))

        t.fluent_combo(d.combo_episode_source)
        d.combo_episode_source.setMinimumWidth(320)
        source = t.SettingRow("Download source", "", d.combo_episode_source,
                              info=hint_icon(d.torrent_settings_box, "Download source"))

        t.fluent_combo(d.combo_hd)
        d.combo_hd.setMinimumWidth(320)
        name = "When 1080p isn't available yet"
        hd = t.SettingRow(name, "", d.combo_hd, info=hint_icon(d.download_settings, name))
        return t.SettingsGroup(folder, at_once, headless, source, hd, self._picture_check())

    def _picture_check(self):
        from core import episode_check
        from utils.config import app_settings, config_lock, save_config
        name = "Check each new episode's picture"
        switch = self.switch_picture = t.SwitchRow("")
        switch.setAccessibleName(name)
        switch.setChecked(episode_check.enabled())

        def save(on):
            with config_lock:
                app_settings[episode_check.SETTING] = bool(on)
            save_config()
        switch.toggled.connect(save)
        return t.SettingRow(name, "", switch, info=HintIcon(
            "Two or three small pictures from each new episode are sent to trace.moe, which says what anime and "
            "episode they're from. Nothing else is sent. A wrong file is set aside and another release is tried. "
            "It allows 100 searches a day: episodes past that are checked later. For anime matched to AniList."))

    def _subtitles(self, d):
        rows = []
        for name, field, status in (
                ("Human Arabic subtitles: SubDL key", d.txt_subdl_key, d.lbl_subdl_status),
                ("Natural machine translation: Gemini key", d.txt_gemini_key, d.lbl_gemini_status)):
            t.fluent_field(field)
            field.setMinimumWidth(280)
            status.setMinimumWidth(56)
            status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            rows.append(t.SettingRow(name, "", field, status, info=hint_icon(d.subtitle_settings, name)))
        t.fluent_combo(d.combo_translate)
        d.combo_translate.setMinimumWidth(280)
        name = "When SubDL has no Arabic subtitles yet"
        rows.append(t.SettingRow(name, "", d.combo_translate, info=hint_icon(d.subtitle_settings, name)))
        return t.SettingsGroup(*rows)

    def _help(self):
        from ui import keys
        shortcuts = t.SettingRow(
            "Keyboard shortcuts",
            f"{keys.SEARCH_KEY}: Search. Ctrl+1 to Ctrl+{len(keys.PAGES)}: the pages, in the "
            f"sidebar's order. {keys.REFRESH_KEY}: check the page again. Esc: clear the search.")
        self.btn_logs = _button(PushButton(icons.Regular.FOLDER, "Open folder"))
        self.btn_logs.setToolTip("Opens the app folder in Explorer")

        def open_folder():
            from ui.app_window import open_app_folder
            open_app_folder()
        self.btn_logs.clicked.connect(open_folder)
        logs = t.SettingRow(
            "Logs and error reports",
            "app.log says what the app did this session and what failed along the way. The last "
            "10 sessions are in the logs folder. last_errors.txt keeps unexpected errors from "
            "every session.", self.btn_logs)
        from ui.backup_dialog import last_words
        from utils import backup
        copies = backup.copies()
        self.btn_restore = _button(PushButton("Restore"))
        self.btn_restore.setToolTip("Go back to how things were on an earlier day")
        self.btn_restore.setEnabled(bool(copies))
        self.btn_restore.clicked.connect(self.restore_requested.emit)
        backups = t.SettingRow("Backups", last_words(copies), self.btn_restore)
        return t.SettingsGroup(shortcuts, backups, self._defender(), logs)

    DEFENDER_HINT = ("Older versions asked Windows Defender to skip the app's folder. Have it scanned "
                     "again, like the rest of your PC. Windows asks for permission.")

    def _defender(self):
        """Only while the old installer's exception may still be there (utils/defender.py)."""
        from utils import defender
        from utils.config import app_settings
        self.btn_defender = _button(PushButton("Scan the folder again"))
        self.btn_defender.clicked.connect(self._scan_folder)
        row = self.defender_row = t.SettingRow("Virus scanning", self.DEFENDER_HINT, self.btn_defender)
        t.set_shown(row, not app_settings.get(defender.SETTING))
        self._defender_thread = None
        return row

    def _scan_folder(self):
        from ui.player_tab import ElevatedThread
        from utils import defender
        if self._defender_thread is not None:
            return
        self.btn_defender.setEnabled(False)
        self._defender_thread = ElevatedThread(defender.scan_folder, parent=self)
        self._defender_thread.done.connect(self._folder_scanned)
        self._defender_thread.start()

    def _folder_scanned(self, code):
        from utils import defender
        from utils.config import app_settings, config_lock, save_config
        from utils.mpvnet import ERROR_CANCELLED
        thread, self._defender_thread = self._defender_thread, None
        if thread is not None:
            thread.deleteLater()
        self.btn_defender.setEnabled(True)
        if code == 0:
            with config_lock:
                app_settings[defender.SETTING] = True
            save_config()
            self.btn_defender.hide()
            self.defender_row.hint.setText("Windows Defender scans the app's folder again.")
        elif code == ERROR_CANCELLED:
            self.defender_row.hint.setText("Nothing changed: Windows' permission prompt was declined.")
        else:
            self.defender_row.hint.setText(
                "Windows didn't allow it. Take the folder off the list yourself: Windows Security > "
                "Virus & threat protection > Manage settings > Exclusions.")

    def _notifications(self, d, watchlist):
        t.fluent_combo(d.combo_sound)
        d.combo_sound.setMinimumWidth(200)
        _button(d.btn_play_sound)
        _button(d.btn_add_sound)
        t.fluent_tool(d.btn_delete_sound, level=1)
        d.btn_delete_sound.setIcon(icons.DELETE.colored_as(t.CORAL))
        d.btn_delete_sound.setToolTip("Remove this sound")
        sound = t.SettingRow("Sound when downloads finish", "", d.combo_sound, d.btn_play_sound,
                             d.btn_add_sound, d.btn_delete_sound)

        t.fluent_tool(d.btn_mute, level=1)
        t.fluent_field(d.txt_vol)
        d.txt_vol.setFixedWidth(56)
        d.slider_vol.setMinimumWidth(220)
        d.volume_container.setStyleSheet("background: transparent;")
        volume = t.SettingRow("Volume", "", d.volume_container)
        # No sound chosen: the Downloader hides the volume, and the row goes with it.
        d.combo_sound.currentTextChanged.connect(
            lambda _text: t.set_shown(volume, not d.volume_container.isHidden()))
        t.set_shown(volume, not d.volume_container.isHidden())

        win_tip = d.chk_win_notify.toolTip()
        d.chk_win_notify.setText("")
        d.chk_win_notify.setFixedWidth(24)
        windows = t.SettingRow("Show Windows notifications", "", d.chk_win_notify,
                               info=HintIcon(win_tip))

        t.fluent_field(d.txt_webhook)
        d.txt_webhook.setMinimumWidth(280)
        # "Set" / "Missing", as the SubDL and Gemini keys have.
        self.lbl_webhook_status = QLabel()
        self.lbl_webhook_status.setMinimumWidth(56)
        self.lbl_webhook_status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        webhook = t.SettingRow("Discord webhook", "", d.txt_webhook, self.lbl_webhook_status,
                               info=hint_icon(d.notify_settings, "Discord webhook"))
        rows = [sound, volume, windows, webhook]
        self._watchlist = watchlist

        # The Watchlist's cloud switch, as a row here. It sends to the webhook in
        # the row above: no dialog with a second copy of that field (its gear
        # button stays in the hidden card).
        cloud = getattr(watchlist, "cloud_card", None) if watchlist is not None else None
        if cloud is not None:
            if getattr(watchlist, "lbl_cloud_status", None) is not None:
                watchlist.lbl_cloud_status.hide()
            t.bare_switch(watchlist.switch_cloud)
            row = t.SettingRow("Discord notifications while your PC is off", self.CLOUD_HINT,
                               watchlist.switch_cloud)
            cloud.setParent(row)            # its card, empty now, kept with the row
            cloud.hide()
            rows.append(row)
            self.cloud_row = row
            watchlist.ask_webhook = lambda: (self.sections.show_section("notifications"),
                                             d.txt_webhook.setFocus())
            d.txt_webhook.editingFinished.connect(lambda: watchlist.webhook_edited(d.txt_webhook.text()))
        return t.SettingsGroup(*rows)


def flatten_cloud_card(card):
    """Kept for callers of the old Settings page: the cloud card now gives its
    switch to a Notifications row (SettingsWidget._notifications)."""
    from ui.section_panel import flatten_card
    flatten_card(card, (0, 4, 0, 0))
    for label in card.findChildren(QLabel):
        if label.text().strip() == "☁️":
            label.hide()
