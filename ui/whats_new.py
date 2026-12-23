"""The "What's new" window: shown once, on the first launch after an update.

A few pages: the main features of the new version (or of each version since the
one last shown), each with a real screenshot across the top (assets/whats_new),
its title, one or two sentences and a button that opens its tab; then "Also in
this version", short lines in groups. What goes where is marked in the bundled
CHANGELOG.md (utils/changelog.py, tour). The last page's "View all release notes"
shows the full notes in the window, and "Back to summary" returns.

Next / Done and Back turn the pages, so do the arrow keys; the X in the corner and
Esc close from any of them. A page's tab button closes the window there, where a
notice offers to continue with the next page. Closing it any way counts as seen.
It can be opened again from "Check for updates" when the app is up to date.
"""
import os
import sys

from PyQt6.QtCore import QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QImage, QPainter, QPainterPath
from PyQt6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QStackedWidget, QVBoxLayout,
                             QWidget)

from qfluentwidgets import MessageBoxBase, PushButton, SmoothScrollArea, ToolButton

from utils import changelog
from utils.config import APP_VERSION, app_settings, config_lock, save_config
from ui import icons
from ui import theme as t


# Which tab a feature is about, by words in its title: (words, tab, button text).
# First match wins, so the specific come before the general.
TARGETS = (
    ("watch order", "watch_later_interface", "Open the Library"),
    ("website downloads", "manager_interface", "Open Website downloads"),
    ("anime news", "news_interface", "Open Anime news"),
    ("skip opening", "player_interface", "Open Video Player"),
    ("video player", "player_interface", "Open Video Player"),
    ("free up space", "watch_later_interface", "Open the Library"),
    ("library", "watch_later_interface", "Open the Library"),
    ("watchlist", "watchlist_interface", "Open the Watchlist"),
    ("settings", "settings_interface", "Open Settings"),
    ("search", "search_interface", "Open Search"),
    ("profile", "manager_interface", "Open Website downloads"),
    ("witanime", "manager_interface", "Open Website downloads"),
    ("download", "downloader_interface", "Open the Downloader"),
)

PICTURE_DIR = os.path.join("assets", "whats_new")


def target_for(title):
    """(tab key, button text) for a feature title, or None."""
    low = (title or "").lower()
    for words, key, label in TARGETS:
        if words in low:
            return key, label
    return None


def picture_path(name):
    """The bundled file a "picture:" line names, or None when there is none. Only
    a file name counts: a path in the changelog never leaves assets/whats_new."""
    name = os.path.basename((name or "").strip())
    if not name:
        return None
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(base, PICTURE_DIR, name)
    return path if os.path.isfile(path) else None


def _long_date(iso):
    """"3 November 2026" from "2026-11-03"."""
    import datetime
    try:
        d = datetime.date.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    return f"{d.day} {d.strftime('%B %Y')}"


def _label(text, size, color=None, weight=400, rich=False):
    label = QLabel(text)
    label.setWordWrap(True)
    if rich:
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setOpenExternalLinks(True)
    label.setStyleSheet(f"color: {color or t.TEXT}; background: transparent; "
                        f"font-family: {t.css_family()}; font-size: {size}px; font-weight: {weight};")
    return label


def _button(cls, *args):
    button = cls(*args)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    return button


def _scroll(content):
    """`content` in a transparent area that scrolls when it is too tall."""
    area = SmoothScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setStyleSheet("QScrollArea { border: none; background: transparent; }")
    content.setObjectName("whatsNewScrolled")
    content.setStyleSheet("#whatsNewScrolled { background: transparent; }")
    area.setWidget(content)
    return area


class Picture(QWidget):
    """A feature's picture across the top of the window, cropped to fill it, its
    top corners rounded with the window's."""

    RADIUS = 19                          # the window's 20 px, inside its 1 px border

    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.image = QImage(path) if path else QImage()
        self._scaled = None              # (key, image) at the size last painted

    @property
    def has_image(self):
        return not self.image.isNull()

    def _cover(self, w, h, dpr):
        """The middle of the picture at the box's proportions, scaled to its
        pixels once. Scaling while painting left stray white pixels."""
        key = (w, h, dpr)
        if self._scaled is None or self._scaled[0] != key:
            pw, ph = max(1, round(w * dpr)), max(1, round(h * dpr))
            iw, ih = self.image.width(), self.image.height()
            scale = max(pw / iw, ph / ih)
            sw, sh = min(iw, round(pw / scale)), min(ih, round(ph / scale))
            crop = self.image.copy((iw - sw) // 2, (ih - sh) // 2, sw, sh)
            img = crop.scaled(pw, ph, Qt.AspectRatioMode.IgnoreAspectRatio,
                              Qt.TransformationMode.SmoothTransformation)
            img.setDevicePixelRatio(dpr)
            self._scaled = (key, img)
        return self._scaled[1]

    def paintEvent(self, _e):
        if not self.has_image:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(r.x(), r.y(), r.width(), r.height() + 2 * self.RADIUS),
                            self.RADIUS, self.RADIUS)
        p.setClipPath(clip)
        p.drawImage(0, 0, self._cover(self.width(), self.height(), self.devicePixelRatioF()))
        p.end()


class FeaturePage(QWidget):
    """One feature: picture, title, what it does, and its tab's button. The
    window's last page also has `notes_button`."""
    show_me = pyqtSignal(str)            # tab key

    TEXT_HEIGHT = 216                    # px under the picture: title, summary, buttons

    def __init__(self, page, picture_height=300, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.picture = Picture(picture_path(page["picture"]))
        self.picture.setFixedHeight(picture_height)
        root.addWidget(self.picture)

        text = QVBoxLayout()
        text.setContentsMargins(36, 26, 36, 0)
        text.setSpacing(10)
        root.addLayout(text, 1)
        self.title = _label(page["title"], 24, weight=800)
        text.addWidget(self.title)
        self.summary = _label(page["summary"], 17, rich=True)
        text.addWidget(self.summary)
        text.addSpacing(6)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(10)
        self.button = None
        target = target_for(page["title"])
        if target:
            key, label = target
            self.button = t.fluent_button(_button(PushButton, icons.Regular.FORWARD, label))
            self.button.clicked.connect(lambda: self.show_me.emit(key))
            self.actions.addWidget(self.button)
        self.actions.addStretch(1)
        text.addLayout(self.actions)
        text.addStretch(1)


class SummaryPage(QWidget):
    """"Also in this version": short lines under a heading for each group, and
    the way to the full notes under them."""

    def __init__(self, title, groups, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(36, 28, 12, 0)
        root.setSpacing(12)
        self.title = _label(title, 24, weight=800)
        root.addWidget(self.title)
        content = QWidget()
        col = QVBoxLayout(content)
        col.setContentsMargins(0, 0, 24, 0)
        col.setSpacing(5)
        self.headings, self.lines = [], []
        for n, (group, lines) in enumerate(groups):
            if n:
                col.addSpacing(15)                    # 20 between groups
            if group:
                self.headings.append(_label(group, 18, weight=600))
                col.addWidget(self.headings[-1])
            for line in lines:
                self.lines.append(_label(line, 15, t.MUTED, rich=True))
                col.addWidget(self.lines[-1])
        col.addStretch(1)
        root.addWidget(_scroll(content), 1)
        self.actions = QHBoxLayout()
        self.actions.addStretch(1)
        root.addLayout(self.actions)


class NotesPage(QWidget):
    """The full notes of every version shown, as on its GitHub release page."""
    back = pyqtSignal()

    def __init__(self, versions, back_words, width, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(36, 30, 12, 0)
        root.setSpacing(14)
        self.title = _label("Release notes", 24, weight=800)
        root.addWidget(self.title)
        self.back_button = t.fluent_button(_button(PushButton, icons.Regular.BACK, back_words),
                                           height=t.COMPACT_H)
        self.back_button.clicked.connect(self.back)
        root.addWidget(self.back_button, 0, Qt.AlignmentFlag.AlignLeft)
        # Each text is measured once and put in its place: a layout measured them
        # all several times, 0.6 s for 34 features. (Headings are labels of their
        # own: theme.tune_text gives a label one weight, bold inside it doesn't show.)
        content = QWidget()
        wide, self._y = width - 36 - 12 - 24, 0

        def put(label, above):
            label.setParent(content)
            label.setFixedWidth(wide)
            self._y += above
            high = label.heightForWidth(wide)
            label.setGeometry(0, self._y, wide, high)
            self._y += high
            return label

        self.headings, self.texts = [], []
        for n, (version, date, feats) in enumerate(versions):
            when = ", ".join(p for p in (f"Version {version}", _long_date(date)) if p)
            self.headings.append(put(_label(when, 18, weight=600), 28 if n else 0))
            for feature in feats:
                title, points = feature.get("title") or "", feature.get("points")
                if title:
                    put(_label(title[:1].upper() + title[1:], 16, weight=600), 18)
                if points:
                    items = "".join(f'<li style="margin-bottom: 7px;">{point}</li>' for point in points)
                    self.texts.append(put(_label(
                        f'<ul style="margin: 0 0 0 18px; -qt-list-indent: 0;">{items}</ul>',
                        15, t.MUTED, rich=True), 6))
        content.setFixedSize(wide, self._y + 8)
        area = _scroll(content)
        area.setWidgetResizable(False)
        root.addWidget(area, 1)


class WhatsNewDialog(MessageBoxBase):
    """The pages. `opened` (a tab key) is set when a page's tab button closed it."""

    MIN_WIDTH, MAX_WIDTH = 780, 900       # px; within these, 66% of the window
    PICTURE_HEIGHT = 300                  # px, less in a short window (down to 160)
    CLOSE = 32                            # px: the X, 16 px from the corner

    def __init__(self, versions, parent=None, start=0, since=None):
        super().__init__(parent)
        self.opened = None
        self._closing_to = False
        self._index = -1
        self.versions = versions
        self.notes = None                 # the full notes, made when first asked for
        several = len(versions) > 1
        since = since or self._previous(versions)
        heading = f"What's new since {since}" if several else f"What's new in {versions[0][0]}"
        features, groups = changelog.tour(versions, lambda name: picture_path(name) is not None)

        # The picture runs to the window's edges (inside its 1 px border).
        self.viewLayout.setContentsMargins(1, 1, 1, 0)
        self.viewLayout.setSpacing(0)
        tall = parent.height() if parent is not None else 900
        picture = max(160, min(self.PICTURE_HEIGHT, tall - 456))

        self.stack = QStackedWidget()
        self.stack.setObjectName("whatsNewPages")
        self.stack.setStyleSheet("#whatsNewPages, #whatsNewPages > QWidget { background: transparent; }")
        self.stack.setFixedHeight(picture + FeaturePage.TEXT_HEIGHT)
        self.pages = []
        for feature in features:
            page = FeaturePage(feature, picture)
            page.show_me.connect(self._show_me)
            self.pages.append(page)
        if groups or not features:
            self.pages.append(SummaryPage(
                heading if not features else "Also new" if several else "Also in this version", groups))
        self.notes_button = t.fluent_button(_button(PushButton, "View all release notes"))
        self.notes_button.clicked.connect(self.show_notes)
        self.pages[-1].actions.insertWidget(self.pages[-1].actions.count() - 1, self.notes_button)
        for page in self.pages:
            self.stack.addWidget(page)
        self.viewLayout.addWidget(self.stack, 1)

        # The footer: what this is and where in it, then Back and Next.
        self.heading = _label(heading, 14, t.TEXT, 600)
        self.heading.setWordWrap(False)
        self.counter = _label("", 14, t.MUTED)
        self.counter.setWordWrap(False)
        self.backButton = _button(QPushButton, "Back", self.buttonGroup)
        self.backButton.setObjectName("cancelButton")       # the dialog's own secondary look
        self.backButton.setMinimumWidth(96)
        self.backButton.clicked.connect(self.go_back)
        self.yesButton.setCursor(Qt.CursorShape.PointingHandCursor)
        self.yesButton.setMinimumWidth(124)
        self.cancelButton.hide()                            # the X closes
        lay = self.buttonLayout
        lay.removeWidget(self.yesButton)
        lay.removeWidget(self.cancelButton)
        lay.setContentsMargins(36, 14, 28, 24)
        lay.setSpacing(10)
        lay.addWidget(self.heading, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.counter, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addStretch(1)
        lay.addWidget(self.backButton, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.yesButton, 0, Qt.AlignmentFlag.AlignVCenter)
        self.buttonGroup.setFixedHeight(78)

        width = int(parent.width() * 0.66) if parent is not None else self.MIN_WIDTH
        width = max(self.MIN_WIDTH, min(self.MAX_WIDTH, width))
        self.widget.setFixedWidth(width)
        # Over the picture, so on its own dark ground.
        self.close_button = _button(ToolButton, icons.CLOSE, self.widget)
        self.close_button.setFixedSize(self.CLOSE, self.CLOSE)
        self.close_button.setToolTip("Close")
        self.close_button.setAccessibleName("Close")
        t.fluent(self.close_button, lambda: (
            f"ToolButton {{ background: {t.SHEET}; border: none; border-radius: {self.CLOSE // 2}px; }}"
            f"ToolButton:hover, ToolButton:focus {{ background: {t.RAISED3}; }}"))
        self.close_button.clicked.connect(self.reject)
        self.close_button.move(width - self.CLOSE - 16, 16)
        self.close_button.raise_()
        self.go(start)

    @property
    def current(self):
        """The page showing (0-based)."""
        return self._index

    @staticmethod
    def _previous(versions):
        """The version before the oldest one shown, as the user knew it."""
        seen = (app_settings.get("whats_new_seen") or "").strip()
        return seen or versions[-1][0]

    @property
    def in_notes(self):
        return self.notes is not None and self.stack.currentWidget() is self.notes

    def go(self, index):
        index = max(0, min(index, len(self.pages) - 1))
        if index == self._index and not self.in_notes:
            return
        self._index = index
        self.stack.setCurrentWidget(self.pages[index])
        last = index == len(self.pages) - 1
        self.yesButton.setText("Done" if last else "Next")
        self.counter.setText(f"{index + 1} of {len(self.pages)}" if len(self.pages) > 1 else "")
        t.set_shown(self.backButton, index > 0)

    def go_back(self):
        """To the page before; from the full notes, to the page they came from
        (which is where it was scrolled to)."""
        self.go(self._index if self.in_notes else self._index - 1)

    def show_notes(self):
        if self.notes is None:
            summary = isinstance(self.pages[-1], SummaryPage)
            self.notes = NotesPage(self.versions, "Back to summary" if summary else "Back",
                                   self.widget.width() - 2)
            self.notes.back.connect(self.go_back)
            self.stack.addWidget(self.notes)
        self.stack.setCurrentWidget(self.notes)
        t.set_shown(self.backButton, False)       # its own is at the top

    def validate(self):
        """Next turns the page; only the last page's button closes."""
        if self._closing_to:
            return True
        if self._index < len(self.pages) - 1:
            self.go(self._index + 1)
            return False
        return True

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key.Key_Right, Qt.Key.Key_PageDown):
            if not self.in_notes:
                self.go(self._index + 1)
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_PageUp):
            self.go_back()
        else:
            super().keyPressEvent(event)

    def _show_me(self, key):
        self.opened = key
        self._closing_to = True
        self.accept()


def mark_seen(version=APP_VERSION):
    with config_lock:
        app_settings["whats_new_seen"] = version
    save_config()


def pending():
    """The versions to show on this launch, from the bundled changelog."""
    return changelog.whats_new(changelog.read_bundled(),
                               app_settings.get("whats_new_seen") or "", APP_VERSION)


def show(window, versions, open_tab, start=0, since=None):
    """Show the window for `versions` over `window`, from page `start`; afterwards
    it counts as seen. A page's tab button opens its tab through open_tab(key), and
    when pages are left, a notice there offers to continue from the next one.

    `since`, the version the footer names, is read once, before this marks the
    current version seen: the continued window read it after, and said "since"
    the version the user is on."""
    if not versions:
        return None
    since = since or WhatsNewDialog._previous(versions)
    dlg = WhatsNewDialog(versions, window, start, since)
    dlg.exec()
    mark_seen()
    if dlg.opened:
        open_tab(dlg.opened)
        if dlg.current < len(dlg.pages) - 1:
            offer_to_continue(window, versions, open_tab, dlg.current + 1, len(dlg.pages),
                              since=since)
    return dlg


def offer_to_continue(window, versions, open_tab, start, total, since=None):
    """A notice at the bottom of the tab just opened: the tour isn't over. It stays
    until used or closed."""
    from qfluentwidgets import InfoBar, InfoBarPosition
    left = total - start
    bar = InfoBar.info("What's new", f"{left} more to see.", isClosable=True,
                       position=InfoBarPosition.BOTTOM, duration=-1, parent=window)
    button = PushButton(icons.Regular.FORWARD, "Continue")
    button.setCursor(Qt.CursorShape.PointingHandCursor)

    def resume():
        bar.close()
        show(window, versions, open_tab, start, since)
    button.clicked.connect(resume)
    bar.addWidget(button)
    return bar
