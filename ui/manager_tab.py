"""Website downloads: how the app downloads each show from its website.

Design A of .taste-skill/profiles_compare: the shows on the left, grouped by
website; the chosen one on the right with its name, its address and the download
servers of its website, in the order they are tried. The servers belong to the
website: a change to them is saved for every show that shares them
(core/site_servers.py). A profile in sites_config.json still holds its own copy,
because the engine reads one profile.
"""
import copy
import json
import os
import re
import threading
from urllib.parse import unquote

from PyQt6.QtCore import QPoint, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (Action, InfoBar, InfoBarPosition, LineEdit, MenuAnimationType, MessageBox,
                            MessageBoxBase, PrimaryPushButton, PushButton, RoundMenu, SmoothScrollArea,
                            SubtitleLabel, ToolButton)

from core import site_servers
from core.signals import signals
from core.site_health import host_of, site_key
from core.smart_picker import launch_path_picker
from ui import icons
from ui import theme as t
from ui.name_select import selectable, selectable_in
from ui.smooth_scroll import BAR_STRIP
from utils.config import app_settings, config_lock, save_config, sites_data

# Per-anime facts stored on a profile; dropped when its URL is pointed elsewhere.
ANIME_SPECIFIC_FIELDS = ("episode_bounds", "skip_filler", "filler_episodes", "filler_source",
                         "filler_list_checked")
NOT_NAMES = ("No Profiles", "No profile selected", "New Profile")
LIST_W = 330


# --- dialogs --------------------------------------------------------------------

class FluentInputDialog(MessageBoxBase):
    def __init__(self, title, label_text, default_text="", parent=None):
        super().__init__(parent)
        self.titleLabel = SubtitleLabel(title, self)

        self.inputEdit = LineEdit(self)
        self.inputEdit.setText(default_text)
        self.inputEdit.setClearButtonEnabled(True)

        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addWidget(t.label(label_text, 14, 400, t.MUTED, wrap=True))
        self.viewLayout.addWidget(self.inputEdit)

        self.widget.setMinimumWidth(380)
        self.yesButton.setText("OK")
        self.result_text = ""

    def validate(self):
        self.result_text = self.inputEdit.text().strip()
        return bool(self.result_text)


def _message(parent, title, text):
    box = MessageBox(title, text, parent)
    box.cancelButton.hide()
    box.exec()


def tidy_address(text):
    """An episode's address with its number as {x}."""
    text = unquote(text).strip()
    if text.endswith("/"):
        text = text[:-1]
    return re.sub(r"\d+$", "{x}", text)


def _site_of(url):
    """The website's key, "" until the address names one ("https://wit")."""
    return site_key(url) if "." in host_of(url) else ""


def _free_name(name, taken):
    """`name`, or "name 2", "name 3"... when it's taken."""
    new, n = name, 2
    while new in taken:
        new, n = f"{name} {n}", n + 1
    return new


# --- parts ----------------------------------------------------------------------

class Server:
    """One server being edited. An object of its own (not a name or a place in
    the list): the step picker answers minutes later, by when it may have moved."""

    def __init__(self, name, steps=()):
        self.name = name
        self.steps = [dict(s) for s in steps]


class Poster(QWidget):
    def __init__(self, w, h, radius, parent=None):
        super().__init__(parent)
        self.setFixedSize(w, h)
        self.radius, self.path = radius, ""

    def set_path(self, path):
        self.path = path or ""
        self.update()

    def paintEvent(self, _event):
        from ui.sharp_cover import cover_or_placeholder, draw_crisp
        p = QPainter(self)
        draw_crisp(p, 0, 0, cover_or_placeholder(self.path, self.width(), self.height(), self.radius,
                                                 self.devicePixelRatioF()))
        p.end()


class PressRow(t.HoverRow):
    """A row pressed with the mouse, or with Enter and Space from the keyboard."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
        else:
            super().keyPressEvent(event)

    def fill(self):
        return t.RAISED if self.underMouse() else None

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fill = self.fill()
        if fill:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(fill))
            p.drawRoundedRect(self.rect(), self.RADIUS, self.RADIUS)
        if self.hasFocus():
            p.setPen(QPen(QColor(t.ACCENT), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), self.RADIUS - 1, self.RADIUS - 1)
        p.end()
        QFrame.paintEvent(self, event)


class ShowRow(PressRow):
    def __init__(self, name, cover, own, parent=None):
        super().__init__(parent)
        self.name, self.current = name, False
        self.setAccessibleName(name)
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 8, 10, 8)
        row.setSpacing(14)
        self.poster = Poster(44, 62, 7)
        self.poster.set_path(cover)
        row.addWidget(self.poster, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addStretch(1)
        words.addWidget(selectable(t.label(name, 15, 600, wrap=True)))
        self.note = t.label("Has its own servers", 14, 400, t.AMBER)
        t.set_shown(self.note, own)
        words.addWidget(self.note)
        words.addStretch(1)
        row.addLayout(words, 1)

    def set_current(self, on):
        self.current = on
        self.update()

    def fill(self):
        return t.RAISED2 if self.current else super().fill()


class ServerHead(PressRow):
    def fill(self):
        return None                 # the server's own tile is behind it already


def _tool(icon, tip, on_click, size=36):
    btn = t.fluent_tool(ToolButton(icon), level=2, size=size)
    t.fluent(btn, lambda: (f"ToolButton {{ background: transparent; border: none; border-radius: 10px; }}"
                           f"ToolButton:hover {{ background: {t.RAISED3}; border: none; }}"
                           f"ToolButton:pressed {{ background: {t.RAISED2}; border: none; }}"
                           f"ToolButton:disabled {{ background: transparent; border: none; }}"))
    btn.setToolTip(tip)
    btn.setAccessibleName(tip)
    btn.clicked.connect(lambda _checked=False: on_click())
    return btn


def _more(tip, on_click, size=40):
    """A "..." button that looks like one: filled at rest, its dots large."""
    btn = t.fluent_tool(ToolButton(icons.MORE), level=2, size=size)
    btn.setIconSize(QSize(26, 26))
    btn.setToolTip(tip)
    btn.setAccessibleName(tip)
    btn.clicked.connect(lambda _checked=False: on_click())
    return btn


def _button(text, on_click, icon=None, level=2, primary=False):
    cls = PrimaryPushButton if primary else PushButton
    btn = cls(icon, text) if icon is not None else cls(text)
    t.fluent_button(btn, "primary" if primary else "normal", level)
    btn.clicked.connect(lambda _checked=False: on_click())
    return btn


def _on_raised(btn):
    """A button on a RAISED2 panel, a step lighter than it."""
    return t.fluent(btn, lambda: t.fluent_button_qss("normal", 2) + f"PushButton {{ background: {t.RAISED3}; }}")


class StepEditor(QFrame):
    """One step's button and wait, in place of its line."""

    def __init__(self, step, done, cancel, remove, parent=None):
        super().__init__(parent)
        t.rounded_panel(self, "RAISED2", 12)
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 12, 10, 14)
        row.setSpacing(10)
        self.text = t.fluent_field(LineEdit())
        self.text.setText(step.get("xpath") or "")
        self.text.setPlaceholderText("For example: Download")
        self.text.setCursorPosition(0)
        self.wait = t.fluent_field(LineEdit())
        self.wait.setText(f"{_seconds(step.get('delay'), 5.0):g}")
        self.wait.setFixedWidth(110)
        self._cancel = cancel
        for name, field, stretch in (("Text on the button, or its XPath", self.text, 1),
                                     ("Then wait, seconds", self.wait, 0)):
            col = QVBoxLayout()
            col.setSpacing(5)
            col.addWidget(t.label(name, 13, 400, t.MUTED))
            col.addWidget(field)
            field.setAccessibleName(name)
            field.returnPressed.connect(done)
            row.addLayout(col, stretch)
        row.addWidget(_on_raised(_button("Done", done)), 0, Qt.AlignmentFlag.AlignBottom)
        row.addWidget(_tool(icons.Regular.DELETE.colored_as(t.CORAL), "Remove this step", remove, 40),
                      0, Qt.AlignmentFlag.AlignBottom)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._cancel()
        else:
            super().keyPressEvent(event)


def _seconds(value, otherwise):
    try:
        return max(0.0, float(str(value).strip().replace(",", ".")))
    except (TypeError, ValueError):
        return otherwise


class Blank(QWidget):
    """What the servers' place says when there are none, and what to do next."""

    def __init__(self, parent=None):
        super().__init__(parent)
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 8, 0, 0)
        col.setSpacing(6)
        self.title = t.label("", 20, 700)
        self.text = t.label("", 14, 400, t.MUTED, wrap=True)
        self.text.setMaximumWidth(560)
        col.addWidget(self.title)
        col.addLayout(t.sheet_row(self.text))
        self.actions = QHBoxLayout()
        self.actions.setContentsMargins(0, 12, 0, 0)
        self.actions.setSpacing(8)
        self.actions.addStretch(1)
        col.addLayout(self.actions)
        col.addStretch(1)
        self._sets = {}

    def add_actions(self, key, *buttons):
        self._sets[key] = buttons
        for b in buttons:
            self.actions.insertWidget(self.actions.count() - 1, b)
            b.hide()

    def show_as(self, key, title, text):
        self.key = key
        self.title.setText(title)
        self.text.setText(text)
        for name, buttons in self._sets.items():
            for b in buttons:
                t.set_shown(b, name == key)


# --- the page -------------------------------------------------------------------

class SiteManagerWidget(QWidget):
    profile_saved_signal = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.original_profile_name = None      # the show open, None for a new one
        self._loading = False
        self._mode = "empty"                   # "empty", "new" or "show"
        self._servers, self._base, self._own = [], {}, False
        self._start = ("", "", {}, False)      # name, address, servers, own: as opened
        self._key, self._by_site = "", {}
        self._open = None                      # the Server whose steps are shown
        self._editing = None                   # (Server, step number) being edited
        self._editor = None
        self._rows = {}

        t.page_ground(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(t.PAGE_MARGIN, 4, t.PAGE_MARGIN, 22)
        outer.setSpacing(0)
        top = QHBoxLayout()
        top.addWidget(t.page_heading("Website downloads", "How the app downloads episodes from websites."), 1)
        self.btn_more = _more("Import a show, or reset the servers", self._page_menu)
        at = QVBoxLayout()
        at.setContentsMargins(0, 18, 0, 0)             # level with the title
        at.addWidget(self.btn_more)
        at.addStretch(1)
        top.addLayout(at)
        top.setContentsMargins(0, 0, 0, 0)
        outer.addLayout(top)

        body = QHBoxLayout()
        body.setSpacing(18)
        outer.addLayout(body, 1)
        body.addWidget(self._build_list())
        body.addWidget(self._build_show(), 1)
        self._build_save_bar()
        signals.add_picked_step.connect(self._picked)
        self._initial_load_done = False

    def _build_list(self):
        self.list_panel = t.rounded_panel(QFrame(), "SHEET", 20)
        self.list_panel.setFixedWidth(LIST_W)
        col = QVBoxLayout(self.list_panel)
        col.setContentsMargins(12, 16, 4, 16)
        col.setSpacing(12)
        self.list_scroll, self.list_box = self._scroll()
        self.list_box.setSpacing(4)
        col.addWidget(self.list_scroll, 1)
        self.btn_new = _button("Add a show", self.add_show, icons.Regular.ADD, level=1)
        col.addWidget(self.btn_new)
        return self.list_panel

    @staticmethod
    def _scroll():
        area = SmoothScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        inside = QWidget()
        inside.setObjectName("ScrollInside")
        inside.setStyleSheet("#ScrollInside { background: transparent; }")
        box = QVBoxLayout(inside)
        box.setContentsMargins(0, 0, t.SCROLL_GUTTER - 6, 0)
        area.setWidget(inside)
        return area, box

    def _build_show(self):
        panel = t.rounded_panel(QFrame(), "SHEET", 20)
        col = QVBoxLayout(panel)
        col.setContentsMargins(20, 20, 20 - BAR_STRIP, 20)
        col.setSpacing(0)

        self.who = QWidget()
        who = QHBoxLayout(self.who)
        who.setContentsMargins(0, 0, BAR_STRIP, 22)
        who.setSpacing(20)
        self.poster = Poster(92, 130, 12)
        who.addWidget(self.poster, 0, Qt.AlignmentFlag.AlignTop)
        form = QVBoxLayout()
        form.setSpacing(10)
        form.addStretch(1)
        self.name_entry = t.fluent_field(LineEdit(), weight=600)
        self.name_entry.setPlaceholderText("The show's name")
        self.name_entry.textChanged.connect(self._changed)
        self.url_entry = t.fluent_field(LineEdit())
        self.url_entry.setPlaceholderText("https://site/episode/show-{x}")
        self.url_entry.textChanged.connect(self.auto_decode_url)
        self.url_entry.textChanged.connect(self._changed)
        # editingFinished covers manual typing; a paste is tidied inside
        # auto_decode_url (seen by the bulk text jump).
        self.url_entry.editingFinished.connect(self.format_url)
        for word, field in (("Name", self.name_entry), ("Address", self.url_entry)):
            line = QHBoxLayout()
            line.setSpacing(0)
            lbl = t.label(word, 15, 400, t.MUTED)
            lbl.setFixedWidth(74)
            field.setAccessibleName(word)
            line.addWidget(lbl)
            line.addWidget(field, 1)
            form.addLayout(line)
        hint = t.label("Any episode's address works: {x} stands for the episode number.", 14, 400,
                       t.MUTED, wrap=True)
        hint.setContentsMargins(74, 0, 0, 0)
        form.addWidget(hint)
        form.addStretch(1)
        who.addLayout(form, 1)
        col.addWidget(self.who)

        self.servers_head = QWidget()
        head = QHBoxLayout(self.servers_head)
        head.setContentsMargins(0, 0, BAR_STRIP, 12)
        head.setSpacing(12)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.servers_title = t.label("", 20, 700, wrap=True)
        self.servers_line = t.label("", 14, 400, t.MUTED, wrap=True)
        words.addWidget(self.servers_title)
        words.addWidget(self.servers_line)
        head.addLayout(words, 1)
        self.btn_use_site = _button("Use the website's", self.use_website_servers, icons.Regular.RESET)
        self.btn_add_server = _button("Add a server", self.add_server, icons.Regular.ADD)
        head.addWidget(self.btn_use_site)
        head.addWidget(self.btn_add_server)
        col.addWidget(self.servers_head)

        # `scroll`: gets the wheel from the page's margins, too (ui/responsive.py).
        self.scroll, self.servers_box = self._scroll()
        self.servers_box.setSpacing(6)
        self.servers_box.setContentsMargins(0, 0, 0, 0)
        col.addWidget(self.scroll, 1)

        self.blank = Blank()
        self.blank.add_actions("unknown",
                               _button("Record the steps in a browser", self._record_first,
                                       icons.Regular.WEBSITE, primary=True),
                               _button("Type them instead", self._type_first))
        self.blank.add_actions("empty", _button("Find an anime", self._find_anime, icons.Regular.SEARCH,
                                                primary=True))
        col.addWidget(self.blank, 1)

        # What can be done with the show itself, always at the bottom of it.
        self.show_actions = QWidget()
        row = QHBoxLayout(self.show_actions)
        row.setContentsMargins(0, 16, BAR_STRIP, 0)
        row.setSpacing(8)
        self.btn_duplicate = _button("Duplicate", self.duplicate_profile, icons.Regular.COPY, level=1)
        self.btn_export = _button("Export", self.export_profile, icons.Regular.SHARE, level=1)
        self.btn_delete = _button("Delete", self.delete_profile, icons.Regular.DELETE.colored_as(t.CORAL), level=1)
        row.addWidget(self.btn_duplicate)
        row.addWidget(self.btn_export)
        row.addStretch(1)
        row.addWidget(self.btn_delete)
        col.addWidget(self.show_actions)
        return panel

    def _build_save_bar(self):
        self.save_bar = QFrame(self)
        t.rounded_panel(self.save_bar, "RAISED2", 16)
        row = QHBoxLayout(self.save_bar)
        row.setContentsMargins(20, 10, 10, 10)
        row.setSpacing(10)
        self.save_text = t.label("", 15, 600, wrap=True)
        row.addWidget(self.save_text, 1)
        self.btn_discard = _on_raised(_button("Discard", self.discard_changes))
        self.btn_save = _button("Save", self.save_profile, primary=True)
        row.addWidget(self.btn_discard)
        row.addWidget(self.btn_save)
        self.save_bar.hide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.list_panel.setFixedWidth(LIST_W if self.width() >= 1150 else 260)
        self._place_bar()

    def _place_bar(self):
        m = self.layout().contentsMargins()
        width = self.width() - m.left() - m.right()
        high = max(60, self.save_bar.sizeHint().height())
        self.save_bar.setGeometry(m.left(), self.height() - high - 18, width, high)

    # --------------------------------------------------------------- the list

    def _covers(self, names):
        try:
            return self.window().downloader_interface._profile_covers(names)
        except Exception:                        # on its own (a test, a preview)
            from utils import profile_covers
            return [profile_covers.cached(n) for n in names]

    @staticmethod
    def _clear(box):
        while box.count():
            w = box.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.deleteLater()

    def _draw_list(self):
        with config_lock:
            groups = site_servers.groups(sites_data)
            own = {n for _k, _h, names in groups for n in names if site_servers.has_own(sites_data, n)}
        kept = self.list_scroll.verticalScrollBar().value()
        self.list_scroll.setUpdatesEnabled(False)
        self._clear(self.list_box)
        self._rows = {}
        for i, (_key, host, names) in enumerate(groups):
            self.list_box.addWidget(self._group_head(host, len(names), first=i == 0))
            for name, cover in zip(names, self._covers(names)):
                row = ShowRow(name, cover, name in own)
                row.clicked.connect(lambda n=name: self._pick(n))
                self._rows[name] = row
                self.list_box.addWidget(row)
        self.list_box.addStretch(1)
        self.list_box.activate()
        self.list_scroll.verticalScrollBar().setValue(kept)
        self._mark_current()
        self.list_scroll.setUpdatesEnabled(True)

    @staticmethod
    def _group_head(host, count, first):
        head = QWidget()
        row = QHBoxLayout(head)
        row.setContentsMargins(8, 4 if first else 16, 8, 6)
        row.setSpacing(10)
        from ui.search_tab import site_icon
        icon = site_icon(host) if host else icons.Regular.TORRENT.at(1).icon()
        row.addWidget(t.IconView(icon, 28))
        row.addWidget(t.Elided(host or "Torrents only", 15, 600), 1)
        row.addWidget(t.label(f"{count} show" + ("" if count == 1 else "s"), 14, 400, t.MUTED))
        return head

    def _mark_current(self):
        for name, row in self._rows.items():
            row.set_current(self._mode == "show" and name == self.original_profile_name)
            if row.current:
                self.list_box.activate()
                self.list_scroll.ensureWidgetVisible(row, 0, 8)

    def _pick(self, name):
        if self._mode == "show" and name == self.original_profile_name:
            return
        if self._settled():
            self.load_profile(name)

    def add_show(self):
        if self._mode == "new" and not self.is_dirty():
            self.name_entry.setFocus()
            return
        if self._settled():
            self.load_profile("New Profile")
            self.name_entry.setFocus()

    def _find_anime(self):
        window = self.window()
        if hasattr(window, "open_tab"):
            window.open_tab("search_interface")

    # --------------------------------------------------------- opening a show

    def showEvent(self, event):
        super().showEvent(event)
        if not self._initial_load_done:
            self.refresh_combo()
        else:
            self._draw_list()                    # covers, a show followed meanwhile

    def show_profile(self, name):
        """Open show `name`, the one the Downloader is set to, instead of whichever
        is first. Not while edits are pending: opening one reads it from the saved
        profiles, which would throw away what isn't saved yet."""
        name = (name or "").strip()
        with config_lock:
            if name in NOT_NAMES or name not in site_servers.listed(sites_data):
                return
        if self.is_dirty():
            return
        self._initial_load_done = True
        self._draw_list()
        self.load_profile(name)

    def load_profile(self, choice):
        """Open show `choice`; "New Profile" is a new one, "No Profiles" none."""
        if not choice:
            return
        self._loading = True
        self._open = self._editing = self._editor = None
        self._by_site = {}
        with config_lock:
            profile = copy.deepcopy(sites_data.get(choice)) if choice not in NOT_NAMES else None
        if profile is None:
            self._mode = "empty" if choice == "No Profiles" else "new"
            self.original_profile_name = None
            name, url = "", ""
        else:
            self._mode = "show"
            self.original_profile_name = name = choice
            url = profile.get("url") or ""
        self.name_entry.setText(name)
        self.url_entry.setText(url)
        self.name_entry.setCursorPosition(0)
        self.url_entry.setCursorPosition(0)
        self.poster.set_path(self._covers([name])[0] if name else "")
        self._key = _site_of(url)
        with config_lock:
            self._base = site_servers.shared(sites_data, url)
            self._own = bool(name) and site_servers.has_own(sites_data, name)
        paths = (profile or {}).get("step_paths")
        paths = paths if isinstance(paths, dict) and paths else self._base
        self._servers = [Server(n, s if isinstance(s, list) else []) for n, s in paths.items()]
        self._start = (name, url, self._as_paths(), self._own)
        self._loading = False
        self._mark_current()
        self._draw()
        self.scroll.verticalScrollBar().setValue(0)

    def refresh_combo(self, target_name=None):
        """The saved profiles changed: list them again, and open `target_name`,
        else keep the show open, else the first."""
        self._initial_load_done = True
        self._draw_list()
        with config_lock:
            names = list(site_servers.listed(sites_data))
        if target_name and target_name in names:
            self.load_profile(target_name)
        elif self.is_dirty():
            return                               # what isn't saved stays on screen
        elif self.original_profile_name in names:
            self.load_profile(self.original_profile_name)
        else:
            self.load_profile(names[0] if names else "No Profiles")

    # ------------------------------------------------------------- the address

    def auto_decode_url(self, text):
        prev = getattr(self, '_url_len', 0)
        self._url_len = len(text)
        if self._loading or getattr(self, '_url_busy', False):
            return
        self._url_busy = True
        try:
            decoded = unquote(text)
            if text != decoded:
                pos = self.url_entry.cursorPosition()
                self.url_entry.setText(decoded)
                self.url_entry.setCursorPosition(max(0, pos - (len(text) - len(decoded))))
                text = decoded
            # A jump of >1 char at once = a paste -> tidy it now.
            if len(text) - prev > 1:
                self.format_url()
        finally:
            self._url_busy = False

    def format_url(self):
        text = self.url_entry.text()
        if text != self._start[1]:                # one already saved is left as it is
            tidy = tidy_address(text)
            if tidy != text:
                self.url_entry.setText(tidy)
        self._follow_site()

    def _follow_site(self):
        """The address names another website now: show that one's servers. Those of
        the site it was on are kept until the show is saved or closed, so going
        back to it brings them back."""
        url = self.url_entry.text().strip()
        key = _site_of(url)
        if self._loading or key == self._key:
            return
        self._by_site[self._key] = (self._servers, self._base, self._own)
        self._key = key
        if key in self._by_site:
            self._servers, self._base, self._own = self._by_site[key]
        else:
            with config_lock:
                self._base = site_servers.shared(sites_data, url)
            self._servers = [Server(n, s) for n, s in self._base.items()]
            self._own = False
        self._open = self._editing = self._editor = None
        self._draw()

    # ------------------------------------------------------------- the servers

    def _as_paths(self):
        """The servers as a profile keeps them, without steps left empty."""
        return {s.name: [dict(step) for step in s.steps if step.get("script") or (step.get("xpath") or "").strip()]
                for s in self._servers}

    def _before(self):
        """The servers the edits started from: the show's, or its website's when it
        changed website or gave up its own."""
        moved = self._key != _site_of(self._start[1]) or (self._start[3] and not self._own)
        return self._base if moved else self._start[2]

    def _servers_changed(self):
        return not site_servers.same(self._as_paths(), self._before())

    def is_dirty(self):
        if self._mode == "empty":
            return False
        name, url, _paths, own = self._start
        return (self.name_entry.text().strip() != name or self.url_entry.text().strip() != url.strip()
                or self._own != own or self._servers_changed())

    def _changed(self, *_args):
        if not self._loading:
            self._sync_bar()

    def _shared_with(self):
        """The other shows a change to the servers reaches."""
        if self._own or not self._key:
            return []
        with config_lock:
            names = site_servers.sharing(sites_data, self.url_entry.text().strip())
        return [n for n in names if n != self.original_profile_name]

    def _sync_bar(self):
        dirty = self.is_dirty()
        if dirty:
            self.save_text.setText(self._what_changed())
            label = "Save"
            if self._servers_changed():
                reach = 1 + len(self._shared_with())
                label = f"Save for {reach} shows" if reach > 1 else "Save for this show" if self._own else "Save"
            self.btn_save.setText(label)
            self.btn_save.setEnabled(bool(self.name_entry.text().strip()))
        t.set_shown(self.save_bar, dirty)
        t.set_shown(self.show_actions, self._mode == "show" and not dirty)     # the bar takes their place
        # Room to scroll the last server out from behind the bar.
        m = self.servers_box.contentsMargins()
        self.servers_box.setContentsMargins(m.left(), 0, m.right(), 74 if dirty else 0)
        if dirty:
            self._place_bar()
            self.save_bar.raise_()

    def _what_changed(self):
        name = self.name_entry.text().strip()
        if self._mode == "new":
            return "This show isn't saved yet." if name else "Give the show a name to save it."
        if not name:
            return "The show needs a name."
        if not self._servers_changed():
            if self._start[3] and not self._own:
                return f"{name} will use the website's servers."
            return "The show has changes that aren't saved."
        before = self._before()
        now, url = self._as_paths(), self.url_entry.text().strip()
        gone = [n for n in before if n not in now]
        new = [n for n in now if n not in before]
        edited = [n for n in now if n in before and not site_servers.same({"": now[n]}, {"": before[n]})]
        if len(gone) == 1 and not new and not edited:
            return f"{site_servers.display_name(gone[0])} will be removed."
        if not gone and not new and not edited:
            return "The order of the servers has changed."
        if len(edited) == 1 and not gone and not new:
            shown, whose = site_servers.display_name(edited[0]), site_servers.whose(edited[0], now[edited[0]], url)
            if whose == site_servers.EDITED:
                return f"{shown} is yours after saving: the app stops updating it."
            if whose == site_servers.APP:
                return f"{shown} goes back to the app's version, and is updated again."
            return f"{shown} has changed."
        return "The servers have changed."

    def _order_line(self):
        url = self.url_entry.text().strip()
        app = site_servers.built_in(url)
        if not app:
            return "Tried in this order until one works."
        if site_servers.same(self._as_paths(), app):
            return "Tried in this order until one works. The app keeps them up to date."
        return "Tried in your order until one works. The app keeps the ones you haven't edited up to date."

    def _draw(self, focus=None):
        """Everything on the right, from what is being edited. `focus`: (Server,
        the button of its row to give the keyboard back to)."""
        host = host_of(self.url_entry.text().strip())
        empty = self._mode == "empty"
        t.set_shown(self.who, not empty)
        has = bool(self._servers) and not empty
        t.set_shown(self.servers_head, has)
        t.set_shown(self.scroll, has)
        t.set_shown(self.blank, not has)
        if empty:
            self.blank.show_as("empty", "No shows yet",
                               "Shows appear here by themselves when you download one from Search. "
                               "Nothing on this page needs setting up first.")
        elif not self._key:
            if self._mode == "new":
                self.blank.show_as("", "Where is it?", "Paste the address of one of its episodes. On a website "
                                                       "the app knows, that's all it needs.")
            else:
                self.blank.show_as("", "This show downloads from torrents only",
                                   "To get episodes from a website too, paste the address of one of them above.")
        elif not has:
            self.blank.show_as("unknown", "The app doesn't know this website yet",
                               "Record how to reach the download once, and the app repeats it for every episode. "
                               "In the browser that opens, hold Shift while you click each button.")
        if has:
            others = self._shared_with()
            self.servers_title.setText("Its own download servers" if self._own
                                       else f"Download servers of {host}")
            line = self._order_line()
            if self._own:
                line = "Different from the website's other shows. Tried in this order until one works."
            elif others:
                line = f"Shared by {len(others) + 1} shows. " + line
            self.servers_line.setText(line)
            t.set_shown(self.btn_use_site, self._own)
        self._draw_servers(focus)
        self._sync_bar()

    def _draw_servers(self, focus=None):
        kept = self.scroll.verticalScrollBar().value()
        self.scroll.setUpdatesEnabled(False)
        self._clear(self.servers_box)
        self._editor = None
        self.server_rows = []
        url = self.url_entry.text().strip()
        for i, server in enumerate(self._servers):
            row = self._server_row(server, i, url)
            self.server_rows.append(row)
            self.servers_box.addWidget(row)
            if focus and focus[0] is server and focus[1] in row.tools:
                row.tools[focus[1]].setFocus()
        self.servers_box.addStretch(1)
        self.servers_box.activate()
        self.scroll.verticalScrollBar().setValue(kept)
        self.scroll.setUpdatesEnabled(True)
        if self._editor is not None:
            self._editor.text.setFocus()

    def _server_row(self, server, i, url):
        shown = site_servers.display_name(server.name)
        is_open = server is self._open
        row = t.rounded_panel(QFrame(), "RAISED", 14)
        row.server, row.tools = server, {}
        col = QVBoxLayout(row)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        head = ServerHead()
        head.setFixedHeight(56)
        head.setToolTip("" if shown == server.name else server.name)
        head.setAccessibleName(shown)
        head.clicked.connect(lambda: self._toggle(server))
        line = QHBoxLayout(head)
        line.setContentsMargins(16, 0, 10, 0)
        line.setSpacing(4)
        num = t.label(str(i + 1), 15, 700, t.MUTED)
        num.setFixedWidth(28)
        line.addWidget(num)
        row.title = t.label(shown, 16, 600)
        line.addWidget(row.title)
        whose = site_servers.whose(server.name, server.steps, url)
        row.note = t.label({site_servers.EDITED: "Edited by you",
                            site_servers.ADDED: "Added by you"}.get(whose, ""), 14, 400, t.AMBER)
        row.note.setContentsMargins(10, 0, 0, 0)
        line.addWidget(row.note)
        line.addStretch(1)
        for key, icon, tip, act, on in (
                ("up", icons.Regular.UP, "Move up", lambda: self._move(server, -1), i > 0),
                ("down", icons.Regular.DOWN, "Move down", lambda: self._move(server, 1),
                 i < len(self._servers) - 1),
                ("more", icons.MORE, f"More for {shown}", lambda: self._server_menu(server), True),
                ("open", icons.Regular.COLLAPSE if is_open else icons.Regular.EXPAND,
                 "Close" if is_open else "Show the steps", lambda: self._toggle(server), True)):
            row.tools[key] = btn = _more(tip, act, 36) if key == "more" else _tool(icon, tip, act)
            btn.setEnabled(on)
            line.addWidget(btn)
        col.addWidget(head)
        row.head = head
        if is_open:
            col.addLayout(self._steps(server, whose))
        return row

    def _steps(self, server, whose):
        col = QVBoxLayout()
        col.setContentsMargins(48, 2, 16, 16)
        col.setSpacing(6)
        for k, step in enumerate(server.steps):
            if self._editing == (server, k):
                self._editor = StepEditor(step, self._step_done, self._step_cancel, self._step_remove)
                col.addWidget(self._editor)
                continue
            line = QWidget()
            line.setMinimumHeight(40)
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(12)
            words = t.label(site_servers.say(step), 15, 600, wrap=True)
            detail = step.get("script") or step.get("xpath") or ""
            words.setToolTip(detail if len(detail) <= 400 else detail[:400] + "…")
            row.addWidget(words, 1)
            row.addWidget(t.label(site_servers.wait_words(step), 14, 400, t.MUTED))
            if step.get("script"):
                row.addSpacing(32)                    # kept as it is: nothing to edit in words
            else:
                row.addWidget(_tool(icons.Regular.EDIT, "Edit this step",
                                    lambda k=k: self._edit_step(server, k), 32))
            col.addWidget(line)
        if whose == site_servers.EDITED:
            own = QHBoxLayout()
            own.setContentsMargins(0, 8, 0, 0)
            own.addWidget(t.label("You edited this one, so the app no longer updates it.", 14, 400, t.MUTED,
                                  wrap=True), 1)
            own.addWidget(_button("Use the app's version", lambda: self._use_apps(server), icons.Regular.RESET))
            col.addLayout(own)
        acts = QHBoxLayout()
        acts.setContentsMargins(0, 8, 0, 0)
        acts.setSpacing(8)
        record = _button("Record the steps in a browser", lambda: self._start_picker(server), icons.Regular.WEBSITE)
        record.setToolTip("Opens the first episode. Hold Shift while you click each button on the way to the\n"
                          "download: every one is added here as a step.")
        acts.addWidget(record)
        acts.addWidget(_button("Add a step", lambda: self._add_step(server), icons.Regular.ADD))
        acts.addStretch(1)
        col.addLayout(acts)
        return col

    # --- a server's actions

    def _toggle(self, server):
        self._commit_step()
        self._open = None if self._open is server else server
        self._draw((server, "open"))

    def _move(self, server, by):
        self._commit_step()
        i = self._servers.index(server)
        j = i + by
        if not 0 <= j < len(self._servers):
            return
        self._servers[i], self._servers[j] = self._servers[j], self._servers[i]
        key = "up" if by < 0 else "down"
        if (by < 0 and j == 0) or (by > 0 and j == len(self._servers) - 1):
            key = "down" if by < 0 else "up"          # at the end: the way back
        self._draw((server, key))

    def _menu(self, anchor, *items):
        menu = RoundMenu(parent=self)
        for item in items:
            if item:
                text, icon, act = item
                action = Action(icon, text, menu)
                action.triggered.connect(lambda _checked=False, a=act: a())
                menu.addAction(action)
        menu.exec(anchor.mapToGlobal(QPoint(0, anchor.height() + 4)), aniType=MenuAnimationType.NONE)

    def _server_menu(self, server):
        self._commit_step()
        row = next((r for r in self.server_rows if r.server is server), None)
        if row is None:
            return
        whose = site_servers.whose(server.name, server.steps, self.url_entry.text().strip())
        self._menu(row.tools["more"],
                   # One of the app's keeps its name: updates find it by it.
                   ("Rename…", icons.Regular.EDIT, lambda: self._rename(server))
                   if whose in (None, site_servers.ADDED) else None,
                   ("Duplicate", icons.Regular.COPY, lambda: self._copy_server(server)),
                   ("Use the app's version", icons.Regular.RESET, lambda: self._use_apps(server))
                   if whose == site_servers.EDITED else None,
                   ("Remove", icons.Regular.DELETE.colored_as(t.CORAL), lambda: self._remove(server)))

    def _names(self):
        return [s.name for s in self._servers]

    def _ask_name(self, title, text, default=""):
        """A server name no other one here has, or None."""
        dlg = FluentInputDialog(title, text, default, self.window())
        if not dlg.exec():
            return None
        return _free_name(dlg.result_text, [n for n in self._names() if n != default])

    def add_server(self):
        self._commit_step()
        name = self._ask_name("Add a server", "Its name on the website, for example Mediafire.")
        if name:
            self._new_server(name)

    def _new_server(self, name):
        server = Server(name)
        self._servers.append(server)
        self._open = server
        self._draw((server, "open"))
        self.scroll.verticalScrollBar().setValue(self.scroll.verticalScrollBar().maximum())
        return server

    def _record_first(self):
        self._start_picker(self._new_server("Server 1"))

    def _type_first(self):
        self._add_step(self._new_server("Server 1"))

    def _rename(self, server):
        name = self._ask_name("Rename the server", "Its new name.", server.name)
        if name:
            server.name = name
            self._draw((server, "more"))

    def _copy_server(self, server):
        twin = Server(_free_name(f"{server.name} (copy)", self._names()), copy.deepcopy(server.steps))
        self._servers.insert(self._servers.index(server) + 1, twin)
        self._draw((twin, "more"))

    def _remove(self, server):
        self._servers.remove(server)
        if self._open is server:
            self._open = None
        self._draw()

    def _use_apps(self, server):
        self._editing = None
        app = site_servers.built_in(self.url_entry.text().strip())
        steps = app.get(server.name.strip())
        if steps is not None:
            server.name = server.name.strip()
            server.steps = steps
        self._draw((server, "open"))

    def use_website_servers(self):
        """This show gives up its own servers for the website's."""
        self._servers = [Server(n, s) for n, s in self._base.items()]
        self._own = False
        self._open = self._editing = None
        self._draw()

    def reset_servers(self):
        """The website's servers as the app ships them, in its order."""
        self._servers = [Server(n, s) for n, s in
                         site_servers.built_in(self.url_entry.text().strip()).items()]
        self._open = self._editing = None
        self._draw()

    # --- a step's editor

    def _add_step(self, server):
        self._commit_step()
        server.steps.append({"xpath": "", "delay": 5.0})
        self._open, self._editing = server, (server, len(server.steps) - 1)
        self._draw()

    def _edit_step(self, server, k):
        at = server.steps[k]
        self._commit_step()                       # may drop an empty step before it
        self._open = server
        self._editing = (server, next(i for i, s in enumerate(server.steps) if s is at))
        self._draw()

    def _commit_step(self):
        """What is typed in the open editor goes into its step (an empty one is
        dropped), so nothing typed is lost to another button."""
        if self._editing is None:
            return
        (server, k), editor = self._editing, self._editor
        self._editing = self._editor = None
        if editor is None or k >= len(server.steps):
            return
        step, text = server.steps[k], editor.text.text().strip()
        if not text:
            del server.steps[k]
            return
        step["xpath"] = text
        step["delay"] = _seconds(editor.wait.text(), _seconds(step.get("delay"), 5.0))

    def _step_done(self):
        server = self._editing[0] if self._editing else None
        self._commit_step()
        self._draw((server, "open") if server else None)

    def _step_cancel(self):
        if self._editing:
            server, k = self._editing
            self._editing = None
            if not (server.steps[k].get("xpath") or "").strip():
                del server.steps[k]               # one just added
            self._draw((server, "open"))

    def _step_remove(self):
        if self._editing:
            server, k = self._editing
            self._editing = None
            del server.steps[k]
            self._draw((server, "open"))

    # --- recording steps

    def _start_picker(self, server):
        """Not while a download runs: the picker closes the browser it uses."""
        self._commit_step()
        self._draw()
        if getattr(self.window(), "_download_running", False):
            InfoBar.warning("A download is running", "Steps can be recorded once it has finished.",
                            position=InfoBarPosition.TOP, duration=4000, parent=self.window())
            return
        threading.Thread(target=launch_path_picker, args=(server, self.url_entry.text().strip()),
                         daemon=True).start()

    def _picked(self, server, xpath):
        if any(s is server for s in self._servers):      # else: closed, or removed, meanwhile
            self._commit_step()
            server.steps.append({"xpath": xpath, "delay": 5.0})
            self._open = server
            self._draw()

    # --------------------------------------------------------- saving, leaving

    def discard_changes(self):
        self._editing = None
        if self._mode == "show":
            self.load_profile(self.original_profile_name)
            return
        with config_lock:
            names = list(site_servers.listed(sites_data))
        self.load_profile(names[0] if names else "No Profiles")

    def _settled(self):
        """Nothing unsaved is in the way: True once saved or given up, False to stay."""
        self._commit_step()
        if not self.is_dirty():
            return True
        name = self.name_entry.text().strip() or "this show"
        box = MessageBox("Save your changes?", f"The changes to {name} aren't saved yet.", self.window())
        selectable_in(box, name)
        box.yesButton.setText(self.btn_save.text())
        box.cancelButton.setText("Keep editing")
        drop = PushButton("Don't save")
        drop.setCursor(Qt.CursorShape.PointingHandCursor)
        box.dropped = False

        def give_up():
            box.dropped = True
            box.accept()
        drop.clicked.connect(give_up)
        box.buttonLayout.insertWidget(1, drop, 1)
        if not box.exec():
            self._draw()
            return False
        return True if box.dropped else self.save_profile()

    def _blocked_by_download(self, name, what):
        """A profile a download needs can't be renamed or deleted under it."""
        in_use = getattr(self.window(), "profile_in_use", None)
        if in_use is None or not in_use(name):
            return False
        InfoBar.warning(f"Can't {what} this show now",
                        f"{name} is downloading or waiting in the queue. Try again once that's done.",
                        position=InfoBarPosition.TOP, duration=5000, parent=self.window())
        return True

    def _taken(self, name):
        with config_lock:
            taken = name in site_servers.listed(sites_data)
        if taken or name in NOT_NAMES:
            InfoBar.warning("Choose another name", f"There's already a show called {name}." if taken
                            else f"{name} can't be used as a name.",
                            position=InfoBarPosition.TOP, duration=5000, parent=self.window())
            return True
        return False

    def save_profile(self):
        """Save the show, and the servers for every show that shares them. True
        when it was saved."""
        self._commit_step()
        self.format_url()
        name, url = self.name_entry.text().strip(), self.url_entry.text().strip()
        original = self.original_profile_name
        if self._mode == "empty" or not name:
            return False
        if name != original and (self._taken(name) or
                                 (original and self._blocked_by_download(original, "rename"))):
            return False
        paths = self._as_paths()
        changed = self._servers_changed()
        others = self._shared_with() if changed else []

        def _episodes_of(cfg):
            # Keep the saved episode spec; legacy profiles have a start and an end.
            spec = cfg.get("last_episodes")
            if spec:
                return spec
            s, e = cfg.get("last_start"), cfg.get("last_end")
            return (s if s == e else f"{s}-{e}") if s and e else "1"

        with config_lock:
            # Fields this page doesn't show (episode limits from Search, skip-filler,
            # the filler cache...) are carried over, but never the in-memory flags
            # ("_transient").
            previous = (sites_data.get(original) or {}) if original else {}
            kept = {k: v for k, v in previous.items()
                    if not k.startswith("_") and k not in ("url", "step_paths", "last_episodes")}
            if (previous.get("url") or "").strip() != url:
                # Pointed at another anime: what was known about the old one is wrong.
                for k in ANIME_SPECIFIC_FIELDS:
                    kept.pop(k, None)
            if original and original != name:
                sites_data.pop(original, None)
            kept.setdefault("next_btn_xpath", "")
            sites_data[name] = {**kept, "url": url, "step_paths": paths,
                                "last_episodes": _episodes_of(previous)}
            for other in others:
                if other in sites_data:
                    sites_data[other]["step_paths"] = copy.deepcopy(paths)
            if changed and not self._own and self._key:
                # New shows on this website get the user's list from now on, until it
                # is the app's own again (ui/search_tab.resolve_site_flow).
                marked = [k for k in app_settings.get("changed_sites") or [] if k != self._key]
                if not site_servers.same(paths, site_servers.built_in(url)):
                    marked.append(self._key)
                app_settings["changed_sites"] = marked
        save_config()
        self.refresh_combo(name)
        self.profile_saved_signal.emit()
        return True

    # ------------------------------------------------------------ the ⋯ menus

    def _page_menu(self):
        url = self.url_entry.text().strip()
        app = site_servers.built_in(url) if self._mode != "empty" and self._key else {}
        can_reset = bool(app) and not site_servers.same(self._as_paths(), app)
        self._menu(self.btn_more,
                   ("Import a show…", icons.Regular.DOWNLOAD, self.import_profile),
                   ("Reset the servers to the app's", icons.Regular.RESET, self.reset_servers)
                   if can_reset else None)

    def import_profile(self):
        if not self._settled():
            return
        file_path, _ = QFileDialog.getOpenFileName(self, "Import a show", "", "JSON Files (*.json)")
        if not file_path:
            return
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            why = site_servers.problem_with(data)
            if why:
                raise ValueError(why)
        except Exception as e:
            _message(self.window(), "The show couldn't be imported", str(e))
            return
        scripts = site_servers.foreign_scripts(data)
        if scripts:
            names = ", ".join(site_servers.display_name(n) for n in scripts)
            box = MessageBox("This show runs its own scripts",
                             f"The app didn't write the scripts of: {names}.\n\n"
                             "A script can read and press anything on the pages it opens, also where "
                             "you are signed in. Import it only if you trust who made the file.", self.window())
            selectable_in(box, [site_servers.display_name(n) for n in scripts])
            box.yesButton.setText("Import anyway")
            if not box.exec():
                return
        dlg = FluentInputDialog("Import a show", "Its name in the app.",
                                os.path.splitext(os.path.basename(file_path))[0], self.window())
        if not dlg.exec() or self._taken(dlg.result_text):
            return
        with config_lock:
            sites_data[dlg.result_text] = data
        save_config()
        self.refresh_combo(dlg.result_text)
        self.profile_saved_signal.emit()

    def export_profile(self):
        """The show as it is saved."""
        name = self.original_profile_name
        with config_lock:
            data = copy.deepcopy(sites_data.get(name))
        if not isinstance(data, dict):
            return
        from utils.naming import safe_folder_name
        file_path, _ = QFileDialog.getSaveFileName(self, "Export the show", f"{safe_folder_name(name)}.json",
                                                   "JSON Files (*.json)")
        if not file_path:
            return
        try:
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=4, ensure_ascii=False)
        except OSError as e:
            _message(self.window(), "The show couldn't be exported", str(e))
            return
        InfoBar.success("Exported", f"{name} is in {os.path.basename(file_path)}.",
                        position=InfoBarPosition.TOP, duration=4000, parent=self.window())

    def duplicate_profile(self):
        if self._mode != "show" or not self._settled():
            return
        name = self.original_profile_name
        dlg = FluentInputDialog("Duplicate the show", "The copy's name. Its address can be changed after.",
                                f"{name} (copy)", self.window())
        if not dlg.exec() or self._taken(dlg.result_text):
            return
        with config_lock:
            data = {k: v for k, v in copy.deepcopy(sites_data[name]).items() if not k.startswith("_")}
            sites_data[dlg.result_text] = data
        save_config()
        self.refresh_combo(dlg.result_text)
        self.profile_saved_signal.emit()

    def delete_profile(self):
        name = self.original_profile_name
        if not name or self._blocked_by_download(name, "delete"):
            return
        box = MessageBox(f"Delete {name}?", "It leaves this page and the Downloader. Episodes already "
                                            "downloaded stay on the PC.", self.window())
        selectable_in(box, name)
        box.yesButton.setText("Delete")
        if not box.exec():
            return
        self._mode, self._editing = "empty", None          # nothing left of it to save
        self.remove_profile(name, f"{name} was deleted.")

    def remove_profile(self, name, said):
        """Take a show off this page and the Downloader, say so, and offer Undo."""
        with config_lock:
            removed = sites_data.pop(name, None)
        save_config()
        self.refresh_combo()
        self.profile_saved_signal.emit()
        if removed is not None:
            # Profiles went missing several times before this existed; a few
            # seconds to change your mind costs nothing.
            from ui.styles import show_undo
            show_undo(self.window(), said, lambda: self._undo_delete(name, removed))

    def _undo_delete(self, name, data):
        with config_lock:
            if name in sites_data:          # a new show took the name meanwhile
                return
            sites_data[name] = data
        save_config()
        self.refresh_combo(None if self.is_dirty() else name)
        self.profile_saved_signal.emit()
