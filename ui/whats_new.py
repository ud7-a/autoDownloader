"""The "What's new" window: shown once, on the first launch after an update.

One page per feature of the new version (or of each version since the one last
shown), from the bundled CHANGELOG.md (utils/changelog.py), in the "spotlight"
layout: the feature's picture across the top (a real screenshot from
assets/whats_new, named by its "picture:" line; a feature without one gets its
icon on a tinted field), then its title, the short "app:" line written for
users and its buttons. "More details" swaps the picture for the full notes.
At the bottom: one bar per page (click one to go there), Close or Back, and
Next / Got it; the arrow keys turn pages too. A page about a tab has a button
that closes the window there, where a notice offers to continue with the next
page. Closing it any way counts as seen. It can be opened again from "Check
for updates" when the app is up to date.
"""
import os
import sys

from PyQt6.QtCore import QRect, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPainterPath
from PyQt6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QStackedWidget, QVBoxLayout,
                             QWidget)

from qfluentwidgets import (MessageBoxBase, PushButton, SmoothScrollArea,
                            TransparentPushButton)

from utils import changelog
from utils.config import APP_VERSION, app_settings, config_lock, save_config
from ui import icons
from ui import theme as t


# Which tab a feature is about, by words in its title: (words, tab, button text).
# First match wins, so the specific come before the general.
TARGETS = (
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

# The icon a feature gets where it has no picture, by words in its title (the
# changelog's emoji are not used: Windows draws them poorly). First match wins.
ICONS = (
    ("what's new", icons.Regular.TAG),
    ("settings", icons.Regular.SETTINGS),
    ("anime news", icons.Regular.NEWS),
    ("skip opening", icons.Regular.SKIP_OPENING),
    ("free up space", icons.Regular.CLEAN),
    ("video player", icons.Regular.PLAYER),
    ("library", icons.Regular.LIBRARY),
    ("witanime", icons.Regular.TORRENT),
    ("download", icons.Regular.DOWNLOAD),
    ("notification", icons.Regular.BELL),
    ("faster", icons.Regular.FASTER),
    ("look", icons.Regular.LOOK),
    ("update", icons.Regular.UPDATE),
    ("fix", icons.Regular.FIX),
)

PICTURE_DIR = os.path.join("assets", "whats_new")


def target_for(title):
    """(tab key, button text) for a feature title, or None."""
    low = (title or "").lower()
    for words, key, label in TARGETS:
        if words in low:
            return key, label
    return None


def icon_for(title):
    low = (title or "").lower()
    return next((icon for words, icon in ICONS if words in low), icons.Regular.INFO)


def picture_path(name):
    """The bundled file a "picture:" line names, or None when there is none. Only
    a file name counts: a path in the changelog never leaves assets/whats_new."""
    name = os.path.basename((name or "").strip())
    if not name:
        return None
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(base, PICTURE_DIR, name)
    return path if os.path.isfile(path) else None


def pages_from(versions):
    """[(version, date, feature)] in the order shown: newest version first."""
    return [(v, d, f) for v, d, feats in versions for f in feats]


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


class Picture(QWidget):
    """A feature's picture across the top of the window, cropped to fill it, its
    top corners rounded with the window's. No picture: the feature's icon on a
    field tinted with the main colour."""

    RADIUS = 19                          # the window's 20 px, inside its 1 px border

    def __init__(self, path, icon, parent=None):
        super().__init__(parent)
        self.image = QImage(path) if path else QImage()
        self.icon = icon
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
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(r.x(), r.y(), r.width(), r.height() + 2 * self.RADIUS),
                            self.RADIUS, self.RADIUS)
        p.setClipPath(clip)
        if self.has_image:
            p.drawImage(0, 0, self._cover(self.width(), self.height(), self.devicePixelRatioF()))
        else:
            p.fillRect(r, QColor(t.blend(t.ACCENT, t.SHEET, 0.09)))
            size = 76
            box = QRect(int(r.center().x() - size / 2), int(r.center().y() - size / 2), size, size)
            t.tinted(self.icon, t.ACCENT).paint(p, box)
        p.end()


class Progress(QWidget):
    """One bar per page: the one showing long and in the main colour, the pages
    seen in a softer shade. Clicking a bar goes to its page."""
    currentIndexChanged = pyqtSignal(int)

    GAP, HEIGHT, MAX_BAR, BUDGET = 6, 4, 22, 170     # px; BUDGET: the bars' width at most

    def __init__(self, count, parent=None):
        super().__init__(parent)
        self.count = count
        self.index = 0
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(20)
        self.setFixedWidth(self._width())

    def _bar(self):
        """(width of a bar, of the current one)."""
        n = max(1, self.count)
        bar = max(6, min(self.MAX_BAR, (self.BUDGET - self.GAP * (n - 1)) // (n + 0.6)))
        return bar, round(bar * 1.6)

    def _width(self):
        bar, current = self._bar()
        return int(bar * (self.count - 1) + current + self.GAP * max(0, self.count - 1))

    def setCurrentIndex(self, index):
        self.index = index
        self.update()

    def _spans(self):
        bar, current = self._bar()
        x, out = 0.0, []
        for i in range(self.count):
            w = current if i == self.index else bar
            out.append((x, w))
            x += w + self.GAP
        return out

    def mousePressEvent(self, e):
        x = e.position().x()
        for i, (left, w) in enumerate(self._spans()):
            if left - self.GAP / 2 <= x <= left + w + self.GAP / 2:
                self.currentIndexChanged.emit(i)
                return

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        y = (self.height() - self.HEIGHT) / 2
        done = QColor(t.blend(t.ACCENT, t.RAISED3, 0.45))
        for i, (x, w) in enumerate(self._spans()):
            p.setBrush(QColor(t.ACCENT) if i == self.index else done if i < self.index else QColor(t.RAISED3))
            p.drawRoundedRect(QRectF(x, y, w, self.HEIGHT), 2, 2)
        p.end()


class FeaturePage(QWidget):
    show_me = pyqtSignal(str)            # tab key

    TEXT_HEIGHT = 230                    # px under the picture: title, summary, buttons
    DETAILS_HEIGHT = 310                 # px the notes get at most, then scroll (set per page)

    def __init__(self, version, date, feature, several_versions, parent=None, picture_height=300):
        super().__init__(parent)
        # The notes take the picture's place, so they get its height.
        self.DETAILS_HEIGHT = picture_height + self.TEXT_HEIGHT - 220
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.picture = Picture(picture_path(feature.get("picture")), icon_for(feature.get("title")))
        self.picture.setFixedHeight(picture_height)
        root.addWidget(self.picture)

        text = QVBoxLayout()
        text.setContentsMargins(36, 26, 36, 0)
        text.setSpacing(12)
        root.addLayout(text, 1)

        title = feature.get("title") or "Other changes"
        top = QHBoxLayout()
        top.setSpacing(10)
        if title.lower().startswith("new:"):
            title = title[4:].strip() or "New feature"
            # "New" in the design's mint, as words beside the title.
            badge = _label("New", 16, t.MINT, 700)
            badge.setWordWrap(False)
            top.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
        self.title = _label(title[:1].upper() + title[1:], 24, weight=800)
        top.addWidget(self.title, 1)
        text.addLayout(top)
        when = (", ".join(p for p in (f"Version {version}", _long_date(date)) if p) if several_versions
                else f"Released {_long_date(date)}" if _long_date(date) else "")
        if when:
            when_label = _label(when, 13, t.MUTED, 600)
            text.addWidget(when_label)

        # The short version, for everyone; the full notes on request.
        self.summary = _label(feature.get("summary") or "", 17, t.TEXT, rich=True)
        text.addWidget(self.summary)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        target = target_for(feature.get("title"))
        self.button = None
        if target:
            key, label = target
            self.button = PushButton(icons.Regular.FORWARD, label)
            self.button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.button.setMinimumHeight(40)
            self.button.clicked.connect(lambda: self.show_me.emit(key))
            actions.addWidget(self.button)
        self.details_button = None
        self.details = None
        self.points = []
        if feature.get("points"):
            self.details_button = TransparentPushButton(icons.Regular.EXPANDABLE, "More details")
            self.details_button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.details_button.setMinimumHeight(40)
            self.details_button.clicked.connect(self.toggle_details)
            actions.addWidget(self.details_button)
        actions.addStretch(1)
        text.addLayout(actions)
        if feature.get("points"):
            self.details = SmoothScrollArea()
            self.details.setMaximumHeight(self.DETAILS_HEIGHT)
            self.details.setWidgetResizable(True)
            self.details.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.details.setStyleSheet("QScrollArea { border: none; background: transparent; }")
            host = QWidget()
            host.setStyleSheet("background: transparent;")
            col = QVBoxLayout(host)
            col.setContentsMargins(0, 4, 10, 8)
            col.setSpacing(10)
            col.setAlignment(Qt.AlignmentFlag.AlignTop)
            for point in feature["points"]:
                row = QHBoxLayout()
                row.setSpacing(10)
                row.addWidget(_label("•", 15, t.ACCENT), 0, Qt.AlignmentFlag.AlignTop)
                line = _label(point, 15, t.MUTED, rich=True)
                row.addWidget(line, 1)
                col.addLayout(row)
                self.points.append(line)
            self.details.setWidget(host)
            self.details.hide()
            text.addWidget(self.details)
        text.addStretch(1)

    def toggle_details(self):
        show = not self.details.isVisibleTo(self)
        self.details.setVisible(show)
        self.picture.setVisible(not show)
        self.details_button.setText("Fewer details" if show else "More details")
        self.details_button.setIcon(icons.Regular.EXPAND if show else icons.Regular.EXPANDABLE)


class WhatsNewDialog(MessageBoxBase):
    """Pages of features. `opened` (a tab key) is set when "Show me" closed it."""

    MIN_WIDTH, MAX_WIDTH = 780, 900       # px; within these, 66% of the window
    PICTURE_HEIGHT = 300                  # px, less in a short window (down to 160)

    def __init__(self, versions, parent=None, start=0, since=None):
        super().__init__(parent)
        self.opened = None
        self._closing_to = False
        self._index = -1
        pages = pages_from(versions)
        several = len(versions) > 1
        if several:
            heading = f"What's new since version {since or self._previous(versions)}"
        else:
            heading = f"What's new in version {versions[0][0]}"

        # The picture runs to the window's edges (inside its 1 px border).
        self.viewLayout.setContentsMargins(1, 1, 1, 0)
        self.viewLayout.setSpacing(0)
        tall = parent.height() if parent is not None else 900
        picture = max(160, min(self.PICTURE_HEIGHT, tall - 470))

        self.stack = QStackedWidget()
        self.stack.setObjectName("whatsNewPages")
        self.stack.setStyleSheet("#whatsNewPages, #whatsNewPages > QWidget { background: transparent; }")
        # Tall enough for a page with its notes open: opening them doesn't resize
        # the window.
        self.stack.setMinimumHeight(picture + FeaturePage.TEXT_HEIGHT)
        self.pages = []
        for version, date, feature in pages:
            page = FeaturePage(version, date, feature, several, picture_height=picture)
            page.show_me.connect(self._show_me)
            self.stack.addWidget(page)
            self.pages.append(page)
        self.viewLayout.addWidget(self.stack, 1)

        # The footer: the bars, what this is, then Close or Back and Next.
        self.pager = Progress(len(pages))
        self.pager.currentIndexChanged.connect(self.go)
        self.heading = _label(heading, 14, t.MUTED, 600)
        self.heading.setWordWrap(False)
        self.counter = _label("", 14, t.MUTED, 600)
        self.counter.setWordWrap(False)
        self.backButton = QPushButton("Back", self.buttonGroup)
        self.backButton.setObjectName("cancelButton")       # the dialog's own secondary look
        self.backButton.setCursor(Qt.CursorShape.PointingHandCursor)
        self.backButton.clicked.connect(lambda: self.go(self._index - 1))
        self.cancelButton.setText("Close")
        self.cancelButton.setCursor(Qt.CursorShape.PointingHandCursor)
        self.yesButton.setCursor(Qt.CursorShape.PointingHandCursor)
        for b in (self.backButton, self.cancelButton):
            b.setMinimumWidth(96)
        self.yesButton.setMinimumWidth(124)
        lay = self.buttonLayout
        lay.removeWidget(self.yesButton)
        lay.removeWidget(self.cancelButton)
        lay.setContentsMargins(36, 14, 28, 24)
        lay.setSpacing(10)
        lay.addWidget(self.pager, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addSpacing(8)
        lay.addWidget(self.heading, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.counter, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addStretch(1)
        lay.addWidget(self.backButton, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.cancelButton, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.yesButton, 0, Qt.AlignmentFlag.AlignVCenter)
        self.buttonGroup.setFixedHeight(78)
        t.set_shown(self.pager, len(pages) > 1)

        width = int(parent.width() * 0.66) if parent is not None else self.MIN_WIDTH
        self.widget.setFixedWidth(max(self.MIN_WIDTH, min(self.MAX_WIDTH, width)))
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

    def go(self, index):
        index = max(0, min(index, len(self.pages) - 1))
        if index == self._index:
            return
        self._index = index
        self.stack.setCurrentIndex(index)
        self.pager.setCurrentIndex(index)
        last = index == len(self.pages) - 1
        self.yesButton.setText("Got it" if last else "Next")
        self.counter.setText(f"{index + 1} of {len(self.pages)}" if len(self.pages) > 1 else "")
        # Close on the first page, Back after it (Esc still closes).
        t.set_shown(self.cancelButton, index == 0)
        t.set_shown(self.backButton, index > 0)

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
            self.go(self._index + 1)
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_PageUp):
            self.go(self._index - 1)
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

    `since`, the version the heading names, is read once, before this marks the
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
