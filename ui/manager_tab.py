import os
import json
import re
import threading
from urllib.parse import unquote
from PyQt6.QtCore import Qt, QSize
from PyQt6.QtGui import QDoubleValidator, QCursor, QIcon
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, 
                             QFrame, QTabWidget, QFileDialog, QTabBar)

# THE UPGRADE: We removed FluentIcon and will use standard Emojis for the menu!
from qfluentwidgets import (PushButton, PrimaryPushButton, LineEdit, ComboBox,
                            SmoothScrollArea, MessageBoxBase, SubtitleLabel, MessageBox,
                            RoundMenu, MenuAnimationType, ToolButton, Action,
                            InfoBar, InfoBarPosition)

from ui import icons
from utils.config import sites_data, config_lock, save_config
from core.signals import signals
from core.smart_picker import launch_path_picker


# Per-anime facts stored on a profile; dropped when its URL is pointed elsewhere.
ANIME_SPECIFIC_FIELDS = ("episode_bounds", "skip_filler", "filler_episodes", "filler_source",
                         "filler_list_checked")


# --- NATIVE FLUENT DIALOGS ---

class FluentInputDialog(MessageBoxBase):
    def __init__(self, title, label_text, default_text="", parent=None):
        super().__init__(parent)
        self.titleLabel = SubtitleLabel(title, self)
        
        self.inputEdit = LineEdit(self)
        self.inputEdit.setText(default_text)
        self.inputEdit.setClearButtonEnabled(True)
        
        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addWidget(QLabel(label_text, styleSheet="margin-top: 5px; color: #aaaaaa; background: transparent;"))
        self.viewLayout.addWidget(self.inputEdit)
        
        self.widget.setMinimumWidth(350)
        self.yesButton.setText("Confirm")
        self.result_text = ""
        
    def validate(self):
        self.result_text = self.inputEdit.text().strip()
        return bool(self.result_text)

class DuplicateProfileDialog(MessageBoxBase):
    def __init__(self, parent, orig_name, orig_data):
        super().__init__(parent)
        self.titleLabel = SubtitleLabel("Duplicate Profile", self)
        
        self.orig_data = json.loads(json.dumps(orig_data)) 
        self.new_name = None
        self.new_data = None
        
        self.name_entry = LineEdit()
        self.name_entry.setText(orig_name + " (Copy)")
        
        self.url_entry = LineEdit()
        self.url_entry.setText(self.orig_data.get("url", ""))
        self.url_entry.textChanged.connect(self.auto_decode)
        # editingFinished covers manual typing; paste is auto-formatted inside
        # auto_decode (detected by the bulk text jump).
        self.url_entry.editingFinished.connect(self.format_url)
        self._url_len = len(self.url_entry.text())   # baseline so preset text isn't seen as a paste

        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addWidget(QLabel("New Profile Name:", styleSheet="margin-top: 10px; font-weight: bold; background: transparent;"))
        self.viewLayout.addWidget(self.name_entry)
        self.viewLayout.addWidget(QLabel("New Base URL:", styleSheet="margin-top: 10px; font-weight: bold; background: transparent;"))
        self.viewLayout.addWidget(self.url_entry)
        
        self.widget.setMinimumWidth(400)
        self.yesButton.setText("Save Duplicate")

    def auto_decode(self, text):
        prev = getattr(self, '_url_len', 0)
        self._url_len = len(text)
        if getattr(self, '_url_busy', False):
            return
        self._url_busy = True
        try:
            decoded = unquote(text)
            if text != decoded:
                pos = self.url_entry.cursorPosition()
                self.url_entry.setText(decoded)
                self.url_entry.setCursorPosition(max(0, pos - (len(text) - len(decoded))))
                text = decoded
            # A jump of >1 char at once = a paste -> format immediately.
            if len(text) - prev > 1:
                self.format_url()
        finally:
            self._url_busy = False

    def format_url(self):
        current = self.url_entry.text().strip()
        if current.endswith('/'): current = current[:-1]
        self.url_entry.setText(re.sub(r'\d+$', '{x}', current))

    def validate(self):
        n = self.name_entry.text().strip()
        if not n: return False
        self.new_name = n
        self.orig_data["url"] = self.url_entry.text().strip()
        self.new_data = self.orig_data
        return True


# --- MAIN WIDGET ---

class PathTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.step_widgets = [] 
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 5, 0, 0)
        
        from ui import theme as t
        self.btn_start_picker = t.fluent_button(PushButton(icons.Regular.WEBSITE, "Pick the steps in a browser"))
        self.btn_start_picker.setToolTip("Opens the site: click your way to the download and each "
                                         "click becomes a step")
        layout.addWidget(self.btn_start_picker, 0, Qt.AlignmentFlag.AlignLeft)

        self.scroll = SmoothScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        
        self.content = QWidget()
        self.content.setStyleSheet("QWidget { background: transparent; }")
        self.s_layout = QVBoxLayout(self.content)
        self.s_layout.setContentsMargins(0, 0, 10, 0)
        self.s_layout.addStretch()
        self.scroll.setWidget(self.content)
        layout.addWidget(self.scroll)


class SiteManagerWidget(QWidget):
    from PyQt6.QtCore import pyqtSignal
    profile_saved_signal = pyqtSignal()
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.original_profile_name = None
        self._loading = False   # suppress dirty-marking while a profile loads

        from ui import theme as t
        t.page_ground(self)
        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)

        self.scroll = SmoothScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        self.content = QWidget()
        self.content.setStyleSheet("QWidget { background: transparent; }")

        layout = QVBoxLayout(self.content)
        layout.setSpacing(0)
        layout.setContentsMargins(28, 4, 28, 48)
        # Design B of .taste-skill/settings_compare: each section is one panel
        # (t.NamedSheet) that starts with its name and what it is for, its rows
        # inside; Delete / Discard / Save under the last one.
        layout.addWidget(t.page_heading("Website profiles", "How the app finds the episodes on each website."))

        def section(sheet, gap=18):
            layout.addLayout(t.sheet_row(sheet))
            layout.addSpacing(gap)

        self.profile_combo = ComboBox()
        t.fluent_combo(self.profile_combo)
        self.profile_combo.setMinimumWidth(260)
        with config_lock:
            self.profile_combo.addItems(list(sites_data.keys()))
        self.profile_combo.currentTextChanged.connect(self.load_profile)

        btn_new_profile = t.fluent_button(PushButton(icons.Regular.ADD, "New profile"))
        btn_new_profile.clicked.connect(lambda: self.load_profile("New Profile"))
        self.btn_dup = t.fluent_button(PushButton(icons.Regular.COPY, "Duplicate"))
        self.btn_dup.clicked.connect(self.duplicate_profile)
        # Import and Export, used rarely, behind ⋯.
        self.btn_more = t.fluent_tool(ToolButton(icons.MORE), level=1)
        self.btn_more.setToolTip("Import or export a profile")
        self.more_menu = RoundMenu(parent=self)
        self.act_import = Action(icons.Regular.DOWNLOAD, "Import a profile…", self.more_menu)
        self.act_import.triggered.connect(self.import_profile)
        self.act_export = Action(icons.Regular.SHARE, "Export this profile…", self.more_menu)
        self.act_export.triggered.connect(self.export_profile)
        self.more_menu.addAction(self.act_import)
        self.more_menu.addAction(self.act_export)
        self.btn_more.clicked.connect(lambda: self.more_menu.exec(
            self.btn_more.mapToGlobal(self.btn_more.rect().bottomLeft()), aniType=MenuAnimationType.NONE))
        section(t.NamedSheet(
            "Profile", "Each show the app downloads has one: its site, and where on it the episodes are.",
            t.SettingsGroup(t.SettingRow("Profile to edit", "", self.profile_combo, btn_new_profile,
                                         self.btn_dup, self.btn_more))))

        self.name_entry = t.fluent_field(LineEdit())
        self.name_entry.textChanged.connect(self.mark_dirty)
        self.url_entry = t.fluent_field(LineEdit())
        self.url_entry.textChanged.connect(self.mark_dirty)
        self.url_entry.textChanged.connect(self.auto_decode_url)
        # editingFinished covers manual typing; paste is auto-formatted inside
        # auto_decode_url (detected by the bulk text jump).
        self.url_entry.editingFinished.connect(self.format_url)
        self.next_entry = t.fluent_field(LineEdit())
        self.next_entry.textChanged.connect(self.mark_dirty)
        for field in (self.name_entry, self.url_entry, self.next_entry):
            field.setMinimumWidth(400)
        section(t.NamedSheet(
            "Details", "Where the episodes are on the site.",
            t.SettingsGroup(
                t.SettingRow("Name", "", self.name_entry),
                t.SettingRow("Base URL", "An episode's address with {x} where the episode number goes, "
                                         "e.g. https://site/episode/show-{x}.", self.url_entry),
                t.SettingRow("Next episode button", "The text on the site's \"next episode\" button, "
                                                    "or its XPath.", self.next_entry))))

        btn_add_path = t.fluent_button(PushButton(icons.Regular.ADD, "New path"))
        btn_add_path.clicked.connect(lambda: self.add_new_path())
        btn_add_step = t.fluent_button(PushButton(icons.Regular.ADD, "Add step"))
        btn_add_step.setToolTip("A step at the end of the path shown")
        btn_add_step.clicked.connect(self.add_step_to_current)

        self.path_tabs = QTabWidget()
        self.path_tabs.setTabsClosable(True)
        self.path_tabs.setMovable(True)   # drag path tabs to reorder; order is saved on Save
        self.path_tabs.tabCloseRequested.connect(self.show_tab_menu)
        self.path_tabs.currentChanged.connect(self.update_tab_button_styles)
        self.path_tabs.tabBar().tabMoved.connect(self.mark_dirty)   # reorder = a change
        # No ‹ › scroll arrows: when the paths don't fit, the tabs shrink instead so
        # every path stays in view. Trimmed from the LEFT -- the names share an
        # "FHD - " prefix and differ by host, so "…Mediafire" is the useful part.
        # The full name is the tab's tooltip.
        self.path_tabs.setUsesScrollButtons(False)
        self.path_tabs.setElideMode(Qt.TextElideMode.ElideLeft)
        # The paths as the preview's segmented strip: the chosen one raised.
        t.styled(self.path_tabs, lambda: (
            f"QTabWidget::pane {{ border: none; background: transparent; }}"
            f"QTabBar::tab {{ background: {t.RAISED}; color: {t.MUTED}; padding: 8px 2px 8px 4px;"
            f" margin: 4px 4px 8px 0; border-radius: 12px; font-family: {t.css_family()};"
            f" font-size: 14px; font-weight: 600; }}"
            f"QTabBar::tab:selected {{ background: {t.RAISED3}; color: {t.TEXT}; }}"
            f"QTabBar::tab:hover:!selected {{ background: {t.RAISED2}; color: {t.TEXT}; }}"))
        # Room for several steps.
        self.path_tabs.setMinimumHeight(340)
        # The section's own buttons sit in its head, beside its name.
        tools = QHBoxLayout()
        tools.setSpacing(8)
        tools.addWidget(btn_add_path, 0, Qt.AlignmentFlag.AlignTop)
        tools.addWidget(btn_add_step, 0, Qt.AlignmentFlag.AlignTop)
        paths = t.SettingBlock(self.path_tabs, margins=(14, 10, 14, 14))
        section(t.NamedSheet(
            "Automation paths", "The clicks that reach the download link. The app tries each path in order.",
            t.SettingsGroup(paths), extra=tools), gap=14)

        self.btn_del = PushButton(icons.Regular.DELETE, "Delete profile")
        t.fluent_danger(self.btn_del)
        self.btn_del.clicked.connect(self.delete_profile)

        self.btn_discard = t.fluent_button(PushButton("Discard changes"))
        self.btn_discard.clicked.connect(self.discard_changes)
        self.btn_discard.setEnabled(False)   # only usable when there are changes

        self.btn_save = t.fluent_button(PrimaryPushButton("Save profile"), "primary")
        self.btn_save.clicked.connect(self.save_profile)
        self.btn_save.setEnabled(False)   # nothing changed yet

        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(8)
        btn_layout.addWidget(self.btn_del)
        btn_layout.addStretch()
        btn_layout.addWidget(self.btn_discard)
        btn_layout.addWidget(self.btn_save)
        foot = QWidget()
        foot.setStyleSheet("background: transparent;")
        foot.setMaximumWidth(t.GROUP_MAX_W + 2 * t.SHEET_INSET)     # as wide as the panels
        btn_layout.setContentsMargins(0, 0, 0, 10)
        foot.setLayout(btn_layout)
        layout.addLayout(t.sheet_row(foot))
        layout.addStretch(1)

        self.scroll.setWidget(self.content)
        outer_layout.addWidget(self.scroll)
        signals.add_picked_step.connect(lambda t, x: self.add_step_to_tab(t, x, "5.0"))

        self._initial_load_done = False

    def mark_dirty(self, *args):
        # Enable Save/Discard when anything in the profile changes (suppressed during load).
        if getattr(self, '_loading', False):
            return
        self.btn_save.setEnabled(True)
        self.btn_discard.setEnabled(True)

    def mark_clean(self):
        self.btn_save.setEnabled(False)
        self.btn_discard.setEnabled(False)

    def discard_changes(self):
        # Reload the currently selected profile from disk, dropping unsaved edits.
        self.load_profile(self.profile_combo.currentText())

    def show_profile(self, name):
        """Select `name` in the dropdown so this tab shows the profile the downloader
        is set to, instead of whichever profile happens to be first in the config.

        Skipped while edits are pending: switching profiles reloads every field from
        disk, which would throw away work the user hasn't saved yet. The Save button
        being enabled is what "pending" means here.
        """
        name = (name or "").strip()
        if not name or name in ("No Profiles", "New Profile", "No profile selected"):
            return
        with config_lock:
            if name not in sites_data:
                return
        if self.profile_combo.currentText() == name:
            return
        if self.btn_save.isEnabled():
            return

        # Counts as the initial load, so showEvent doesn't overwrite this with the
        # first profile in the config (either ordering of the two ends up correct).
        self._initial_load_done = True
        self.profile_combo.blockSignals(True)
        self.profile_combo.setCurrentText(name)
        self.profile_combo.blockSignals(False)
        self.load_profile(name)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._initial_load_done:
            self._initial_load_done = True
            from utils.config import sites_data, config_lock
            with config_lock:
                has_sites = len(sites_data) > 0
                first_site = list(sites_data.keys())[0] if has_sites else "New Profile"
                
            if has_sites: self.load_profile(first_site)
            else: self.load_profile("New Profile")

    def import_profile(self):
        file_path, _ = QFileDialog.getOpenFileName(self, "Import Profile", "", "JSON Files (*.json)")
        if file_path:
            try:
                with open(file_path, "r", encoding="utf-8") as f: data = json.load(f)
                if not isinstance(data, dict):
                    raise ValueError("this file is not a profile")
                default_name = os.path.splitext(os.path.basename(file_path))[0]
                dlg = FluentInputDialog("Import Profile", "Enter a name for this profile:", default_name, self)
                if dlg.exec():
                    new_name = dlg.result_text
                    with config_lock:
                        sites_data[new_name] = data
                    save_config()
                    self.refresh_combo(new_name)
                    self.profile_saved_signal.emit()
            except Exception as e:
                err = MessageBox("Error", f"Failed to import profile:\n{e}", self)
                err.exec()

    def export_profile(self):
        current_profile = self.profile_combo.currentText()
        with config_lock:
            if current_profile and current_profile in sites_data:
                file_path, _ = QFileDialog.getSaveFileName(self, "Export Profile", f"{current_profile}.json", "JSON Files (*.json)")
                if file_path:
                    try:
                        with open(file_path, "w", encoding="utf-8") as f:
                            json.dump(sites_data[current_profile], f, indent=4, ensure_ascii=False)
                        msg = MessageBox("Success", "Profile exported successfully!", self)
                        msg.cancelButton.hide()
                        msg.exec()
                    except Exception as e:
                        err = MessageBox("Error", f"Failed to export profile:\n{e}", self)
                        err.cancelButton.hide()
                        err.exec()

    def auto_decode_url(self, text):
        prev = getattr(self, '_url_len', 0)
        self._url_len = len(text)
        if getattr(self, '_url_busy', False):
            return
        self._url_busy = True
        try:
            decoded = unquote(text)
            if text != decoded:
                pos = self.url_entry.cursorPosition()
                self.url_entry.setText(decoded)
                self.url_entry.setCursorPosition(max(0, pos - (len(text) - len(decoded))))
                text = decoded
            # A jump of >1 char at once = a paste -> format immediately.
            if len(text) - prev > 1:
                self.format_url()
        finally:
            self._url_busy = False

    def format_url(self):
        current = self.url_entry.text().strip()
        if current.endswith('/'): current = current[:-1]
        self.url_entry.setText(re.sub(r'\d+$', '{x}', current))

    def add_new_path(self, name=None, steps=None, switch_to=True):
        path_name = name if name else f"Path {self.path_tabs.count() + 1}"
        tab = PathTab()
        self.path_tabs.addTab(tab, path_name)
        self.path_tabs.setTabToolTip(self.path_tabs.indexOf(tab), path_name)   # if trimmed

        url = self.url_entry.text().strip()
        tab.btn_start_picker.clicked.connect(lambda checked=False, t=tab, u=url: self._start_picker(t, u))
        if switch_to:
            self.path_tabs.setCurrentWidget(tab)
            
        # --- BRIGHTENED & ENLARGED 3-DOTS BUTTON ---
        from PyQt6.QtWidgets import QToolButton
        btn = QToolButton(self.path_tabs.tabBar())
        btn.setFixedSize(24, 24)
        btn.setIconSize(QSize(14, 14))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(lambda checked=False, t=tab: self.show_tab_menu(self.path_tabs.indexOf(t)))
        btn.show()
        
        self.path_tabs.tabBar().setTabButton(self.path_tabs.indexOf(tab), QTabBar.ButtonPosition.RightSide, btn)

        # 6-dots drag handle (visual cue that tabs can be dragged to reorder)
        grip = QLabel("⠿")
        grip.setToolTip("Drag this path to reorder")
        grip.setStyleSheet("color: #888888; font-size: 16px; padding: 0 2px; background: transparent; border: none;")
        grip.setCursor(Qt.CursorShape.SizeAllCursor)
        self.path_tabs.tabBar().setTabButton(self.path_tabs.indexOf(tab), QTabBar.ButtonPosition.LeftSide, grip)

        self.update_tab_button_styles()
            
        if steps:
            for step in steps:
                self.add_step_to_tab(tab, step.get("xpath", ""), str(step.get("delay", 5.0)),
                                     script=step.get("script"))
        elif not name:
            self.add_step_to_tab(tab, "", "5.0")

        self.mark_dirty()

    def add_step_to_current(self):
        tab = self.path_tabs.currentWidget()
        if tab: self.add_step_to_tab(tab, "", "5.0")

    def add_step_to_tab(self, tab, xp, dl, script=None):
        """One step row. A script step (page JavaScript instead of an xpath) gets a
        hidden row and is saved back unchanged: the editor has no way to edit
        scripts, and saving used to drop them because their xpath field was empty."""
        from ui import theme as t
        card = QFrame()
        card.setFixedHeight(48)
        card.setMinimumWidth(440)
        card.setStyleSheet("QFrame { background: transparent; border: none; }")
        c_layout = QHBoxLayout(card)
        c_layout.setContentsMargins(0, 4, 0, 4)
        c_layout.setSpacing(10)

        xp_in = t.fluent_field(LineEdit())
        if script:
            xp_in.setText("⚙ Script step (kept as is)")
            xp_in.setReadOnly(True)
            preview = script if len(script) <= 400 else script[:400] + "…"
            xp_in.setToolTip(preview)
        else:
            xp_in.setText(xp)
            xp_in.setPlaceholderText("Button text (or XPath)")

        dl_in = t.fluent_field(LineEdit())
        dl_in.setText(str(dl))
        dl_in.setValidator(QDoubleValidator())
        dl_in.setFixedWidth(64)
        dl_in.setToolTip("Seconds to wait after this click")

        btn_del = t.fluent_tool(ToolButton(icons.DELETE.colored_as(t.CORAL), self), level=0)
        btn_del.setToolTip("Delete this step")
        c_layout.addWidget(xp_in, 1)
        c_layout.addWidget(t.label("Wait (s)", 13, 400, t.MUTED))
        c_layout.addWidget(dl_in)
        c_layout.addWidget(btn_del)

        tab.s_layout.insertWidget(tab.s_layout.count() - 1, card)
        if script:
            # Hidden, not dropped: it keeps its place among the steps and is saved
            # back as it was.
            card.setVisible(False)
        obj = {"card": card, "xpath": xp_in, "delay": dl_in, "script": script or None}
        tab.step_widgets.append(obj)
        btn_del.clicked.connect(lambda: self.remove_step(tab, obj))
        xp_in.textChanged.connect(self.mark_dirty)
        dl_in.textChanged.connect(self.mark_dirty)
        self.mark_dirty()   # adding a step is a change (suppressed during load)

    def remove_step(self, tab, obj):
        obj["card"].deleteLater()
        tab.step_widgets.remove(obj)
        self.mark_dirty()

    def show_tab_menu(self, index):
        from PyQt6.QtGui import QAction
        menu = RoundMenu(parent=self)
        
        rename_action = QAction("✏️ Rename", menu)
        delete_action = QAction("🗑️ Delete", menu)
        
        # 1. Define exactly what happens when they are clicked
        def do_rename():
            dlg = FluentInputDialog("Rename Path", "Enter new path name:", self.path_tabs.tabText(index), self.window())
            if dlg.exec():
                new_name = dlg.result_text
                self.path_tabs.setTabText(index, new_name)
                self.path_tabs.setTabToolTip(index, new_name)
                self.mark_dirty()

        def do_delete():
            widget = self.path_tabs.widget(index)
            self.path_tabs.removeTab(index)
            widget.deleteLater()
            self.mark_dirty()
            
        # 2. Wire the actions directly to the functions (Bypassing the menu bug!)
        rename_action.triggered.connect(do_rename)
        delete_action.triggered.connect(do_delete)
        
        # 3. Add them to the menu and show it
        menu.addAction(rename_action)
        menu.addAction(delete_action)
        
        # Anchor the menu's top-left corner onto that tab's 3-dots button, so it
        # always opens from the same spot instead of wherever the cursor was.
        from PyQt6.QtCore import QPoint
        dots = self.path_tabs.tabBar().tabButton(index, QTabBar.ButtonPosition.RightSide)
        if dots is not None:
            pos = dots.mapToGlobal(QPoint(10, 5))
        else:
            pos = QCursor.pos()
        menu.exec(pos, aniType=MenuAnimationType.NONE)

    def update_tab_button_styles(self, *args):
        """Each path's ⋯ on its tab: light on every tab (design A raises the
        chosen tab a shade rather than filling it with the accent)."""
        import os
        base_dir = os.path.dirname(os.path.dirname(__file__))
        light_icon = os.path.join(base_dir, "assets", "more_light.svg")
        for i in range(self.path_tabs.count()):
            btn = self.path_tabs.tabBar().tabButton(i, QTabBar.ButtonPosition.RightSide)
            if btn:
                # Sync fixed size to 30x24 so background is 24x24 with 6px right margin
                btn.setFixedSize(30, 24)
                btn.setIcon(QIcon(light_icon))
                btn.setIconSize(QSize(14, 14))
                btn.setStyleSheet("""
                    QToolButton {
                        background: transparent;
                        border: 1px solid transparent !important;
                        border-radius: 12px !important;
                        padding: 0px;
                        margin: 0px;
                        margin-right: 6px;
                    }
                    QToolButton:hover {
                        background-color: rgba(255, 255, 255, 0.08) !important;
                    }
                    QToolButton:pressed {
                        background-color: rgba(255, 255, 255, 0.12) !important;
                    }
                """)

    def load_profile(self, choice):
        if not choice: return
        self._loading = True   # don't mark dirty while populating fields

        current_path_name = None
        if self.path_tabs.count() > 0:
            current_path_name = self.path_tabs.tabText(self.path_tabs.currentIndex())
            
        while self.path_tabs.count() > 0:
            widget = self.path_tabs.widget(0)
            self.path_tabs.removeTab(0)
            widget.deleteLater()
        
        if choice in ["New Profile", "No Profiles"]:
            self.btn_del.hide()
            self.btn_dup.hide()
            self.original_profile_name = None
            self.name_entry.clear()
            self.url_entry.clear()
            self.next_entry.clear()
            self.profile_combo.blockSignals(True)
            if choice == "New Profile":
                self.profile_combo.setCurrentIndex(-1)
            else:
                self.profile_combo.setCurrentText("No Profiles")
            self.profile_combo.blockSignals(False)
            self.add_new_path("Path 1", switch_to=True)
        else:
            self.btn_del.show()
            self.btn_dup.show()
            self.original_profile_name = choice
            with config_lock:
                data = sites_data.get(choice, {})
            self.name_entry.setText(choice)
            self.url_entry.setText(data.get("url", ""))
            self.next_entry.setText(data.get("next_btn_xpath", ""))
            
            step_paths = data.get("step_paths", {})
            for path_name, steps in step_paths.items():
                self.add_new_path(path_name, steps, switch_to=False)
                
            if not step_paths:
                self.add_new_path("Path 1", switch_to=False)
                
            target_idx = 0
            if current_path_name:
                for i in range(self.path_tabs.count()):
                    if self.path_tabs.tabText(i) == current_path_name:
                        target_idx = i
                        break
            
            self.path_tabs.setCurrentIndex(target_idx)

        # Freshly loaded profile == no unsaved changes.
        self._loading = False
        self.mark_clean()

    def duplicate_profile(self):
        if self.profile_combo.currentText() == "New Profile" and not self.name_entry.text().strip(): return
        self.save_profile() 
        saved_name = self.name_entry.text().strip()
        with config_lock:
            if not saved_name or saved_name not in sites_data: return
            orig_data = sites_data[saved_name]
            
        dlg = DuplicateProfileDialog(self.window(), saved_name, orig_data)
        if dlg.exec():
            with config_lock:
                sites_data[dlg.new_name] = dlg.new_data
            save_config()
            self.refresh_combo(dlg.new_name)
            self.profile_saved_signal.emit()

    def _start_picker(self, tab, url):
        """Not while a download runs: the picker closes the browser it uses."""
        if getattr(self.window(), "_download_running", False):
            InfoBar.warning("A download is running", "Elements can be picked once it has finished.",
                            position=InfoBarPosition.TOP, duration=4000, parent=self.window())
            return
        threading.Thread(target=launch_path_picker, args=(tab, url), daemon=True).start()

    def _blocked_by_download(self, name, what):
        """A profile a download needs can't be renamed or deleted under it."""
        in_use = getattr(self.window(), "profile_in_use", None)
        if in_use is None or not in_use(name):
            return False
        InfoBar.warning(f"Can't {what} this profile now",
                        f"'{name}' is downloading or waiting in the queue. Try again once that's done.",
                        position=InfoBarPosition.TOP, duration=5000, parent=self.window())
        return True

    def save_profile(self):
        name = self.name_entry.text().strip()
        if not name: return
        original = self.original_profile_name
        if original and original != name and self._blocked_by_download(original, "rename"):
            return

        if name in ["No Profiles", "No profile selected"]:
            InfoBar.warning(
                title="Profile Required",
                content="Please select a valid site profile from the dropdown before starting.",
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=4000,
                parent=self
            )
            self.name_entry.setText("")
            return
        
        def _episodes_of(cfg):
            # Preserve the saved episode spec; migrate legacy start/end profiles.
            spec = cfg.get("last_episodes")
            if spec:
                return spec
            s, e = cfg.get("last_start"), cfg.get("last_end")
            if s and e:
                return s if s == e else f"{s}-{e}"
            return "1"

        old_episodes = "1"
        with config_lock:
            # Fields this form doesn't edit (episode limits from Search, skip-filler,
            # the filler cache...) are carried over -- from the profile being edited
            # only, never from another one that happens to have the target name, and
            # never its in-memory flags ("_transient").
            previous = (sites_data.get(self.original_profile_name) or {}) \
                if self.original_profile_name else {}
            kept = {k: v for k, v in previous.items()
                    if not k.startswith("_")
                    and k not in ("url", "next_btn_xpath", "step_paths", "last_episodes")}
            if (previous.get("url") or "").strip() != self.url_entry.text().strip():
                # Pointed at another anime: what was known about the old one is wrong.
                for k in ANIME_SPECIFIC_FIELDS:
                    kept.pop(k, None)
            if self.original_profile_name in sites_data:
                old_episodes = _episodes_of(sites_data[self.original_profile_name])
            elif name in sites_data:
                old_episodes = _episodes_of(sites_data[name])

            if self.original_profile_name and self.original_profile_name != name and self.original_profile_name in sites_data:
                del sites_data[self.original_profile_name]
        
        s_paths = {}
        for i in range(self.path_tabs.count()):
            tab = self.path_tabs.widget(i)
            steps_list = []
            for obj in tab.step_widgets:
                try: val = float(obj["delay"].text().strip())
                except ValueError: val = 5.0
                if obj.get("script"):
                    steps_list.append({"script": obj["script"], "delay": val})
                    continue
                xp = obj["xpath"].text().strip()
                if xp:
                    steps_list.append({"xpath": xp, "delay": val})
            s_paths[self.path_tabs.tabText(i).strip()] = steps_list
            
        with config_lock:
            sites_data[name] = {
                **kept,
                "url": self.url_entry.text().strip(),
                "next_btn_xpath": self.next_entry.text().strip(),
                "step_paths": s_paths,
                "last_episodes": old_episodes
            }
        save_config()
        self.refresh_combo(name)
        self.profile_saved_signal.emit()
        self.mark_clean()   # saved -> no pending changes

    def delete_profile(self):
        name = self.name_entry.text().strip()
        if not name or self._blocked_by_download(name, "delete"):
            return
        w = MessageBox("Delete Profile", f"Delete the profile '{name}'?", self.window())
        w.yesButton.setText("Delete")
        w.cancelButton.setText("Cancel")
        if not w.exec():
            return
        with config_lock:
            removed = sites_data.pop(name, None)
        save_config()
        self.refresh_combo()
        self.profile_saved_signal.emit()
        if removed is not None:
            # Profiles went missing several times before this existed; a few
            # seconds to change your mind costs nothing.
            from ui.styles import show_undo
            show_undo(self.window(), f"Deleted profile '{name}'.",
                      lambda: self._undo_delete(name, removed))

    def _undo_delete(self, name, data):
        with config_lock:
            if name in sites_data:          # a new profile took the name meanwhile
                return
            sites_data[name] = data
        save_config()
        self.refresh_combo(name)
        self.profile_saved_signal.emit()
            
    def refresh_combo(self, target_name=None):
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        
        with config_lock:
            data_keys = list(sites_data.keys())
            has_data = len(sites_data) > 0
            
        if not has_data:
            self.profile_combo.addItem("No Profiles")
            self.load_profile("New Profile")
        else:
            self.profile_combo.addItems(data_keys)
            if target_name and target_name in data_keys:
                self.profile_combo.setCurrentText(target_name)
                self.load_profile(target_name)
            elif self.original_profile_name in data_keys:
                self.profile_combo.setCurrentText(self.original_profile_name)
            else:
                self.profile_combo.setCurrentIndex(0)
                self.load_profile(self.profile_combo.currentText())
        self.profile_combo.blockSignals(False)
