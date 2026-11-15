"""What the Downloader shows besides its form (ui/downloader_tab.py).

AnimeOverview: the chosen anime, as the Library knows it -- cover, title, how
many episodes are downloaded and watched, and one click to select the episodes
the site has that aren't downloaded yet.

RecentDownloads: the last few downloads, from the history table every run
writes (utils/database.log_history).

Both read local files only (the Library's JSON, the anime's folder, the history
database), so they cost nothing at start-up beyond a directory listing.
"""

import os
import sqlite3

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import PushButton, SimpleCardWidget

MUTED = "#9a9a9a"
POSTER_W, POSTER_H = 72, 108
STATUS_COLORS = {"Success": "#6ccb5f", "Partial": "#f0b866", "Failed": "#ff6b6b",
                 "Cancelled": MUTED}
RECENT_ROWS = 5


def _label(text="", size=13, color=None, weight=400):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    style = f"font-size: {size}px; font-weight: {weight}; background: transparent;"
    if color:
        style += f" color: {color};"
    label.setStyleSheet(style)
    return label


def library_part(profile):
    """(entry, part) of the Library anime whose season downloads with `profile`,
    or (None, None)."""
    from utils import watch_later as wl
    for e in wl.entries():
        for p in e.get("parts") or []:
            if p.get("profile") == profile:
                return e, p
    return None, None


def describe(entry, part, download_dir):
    """(title, details line, [missing episodes]) for one season of an anime."""
    from utils import watch_later as wl
    one = {"parts": [part]}
    watched, total, downloaded = wl.summary(one, download_dir)
    title = entry.get("title") or part.get("profile") or ""
    if len(entry.get("parts") or []) > 1 and part.get("label"):
        title = f"{title} · {part['label']}"
    if total:
        bits = [f"{downloaded} of {total} episodes downloaded"]
    else:
        bits = [f"{downloaded} episode{'s' if downloaded != 1 else ''} downloaded"]
    if watched:
        bits.append(f"{watched} watched")
    found = wl.missing_episodes(one, download_dir)
    return title, " · ".join(bits), (found[1] if found else [])


class AnimeOverview(SimpleCardWidget):
    """The chosen anime. missing_requested(spec) asks the Downloader to select
    those episodes."""
    missing_requested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._missing = []
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 14, 18, 14)
        row.setSpacing(16)
        self.poster = QLabel()
        self.poster.setFixedSize(POSTER_W, POSTER_H)
        self.poster.setStyleSheet("background: transparent;")
        row.addWidget(self.poster, 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(6)
        self.title = _label(size=17, weight=600)
        self.title.setWordWrap(True)
        self.details = _label(color=MUTED)
        self.details.setWordWrap(True)
        text.addWidget(self.title)
        text.addWidget(self.details)
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 6, 0, 0)
        self.btn_missing = PushButton(FIF.DOWNLOAD, "")
        self.btn_missing.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_missing.clicked.connect(self._select_missing)
        buttons.addWidget(self.btn_missing)
        buttons.addStretch(1)
        text.addLayout(buttons)
        text.addStretch(1)
        row.addLayout(text, 1)

    def set_profile(self, profile, download_dir):
        from ui.styles import placeholder_poster, rounded_pixmap
        entry, part = library_part(profile) if profile else (None, None)
        cover = (entry or {}).get("cover") or ""
        pix = rounded_pixmap(cover, POSTER_W, POSTER_H) if cover and os.path.exists(cover) else None
        self.poster.setPixmap(pix or placeholder_poster(POSTER_W, POSTER_H))
        if entry is None:
            self._missing = []
            self.title.setText(profile or "No anime chosen")
            self.details.setText("Not in your Library yet. It's added after the first download."
                                 if profile else "Create a profile from Search to start.")
            self.btn_missing.hide()
            return
        title, details, self._missing = describe(entry, part, download_dir)
        self.title.setText(title)
        self.details.setText(details)
        if self._missing:
            from ui.downloader_tab import compact_episode_spec
            spec = compact_episode_spec(self._missing)
            self.btn_missing.setText(f"Select the episodes not downloaded yet ({spec})")
            self.btn_missing.show()
        else:
            self.btn_missing.hide()

    def _select_missing(self):
        if self._missing:
            from ui.downloader_tab import compact_episode_spec
            self.missing_requested.emit(compact_episode_spec(self._missing))


def recent_downloads(limit=RECENT_ROWS):
    """[(date, profile, episodes, status)], newest first; [] when unreadable."""
    from utils.config import DB_FILE
    from utils.database import db_lock
    try:
        with db_lock:
            conn = sqlite3.connect(DB_FILE, check_same_thread=False)
            try:
                rows = conn.execute("SELECT date, profile, episodes, status FROM downloads_v2 "
                                    "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            finally:
                conn.close()
    except sqlite3.Error:
        return []
    return [tuple(str(x or "") for x in r) for r in rows]


class RecentDownloads(QWidget):
    """The last downloads: anime, episodes, how it went, when."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(10)
        self.refresh()

    def refresh(self):
        while self.lay.count():
            item = self.lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
            elif item.layout() is not None:
                lay = item.layout()
                while lay.count():
                    sub = lay.takeAt(0).widget()
                    if sub is not None:
                        sub.deleteLater()
        rows = recent_downloads()
        if not rows:
            self.lay.addWidget(_label("Nothing downloaded yet. Your downloads show here.", color=MUTED))
            return
        for date, profile, episodes, status in rows:
            line = QHBoxLayout()
            line.setSpacing(12)
            name = _label(profile, weight=600)
            name.setToolTip(profile)
            line.addWidget(name, 1)
            eps = _label(f"Ep {episodes}" if episodes else "", color=MUTED)
            eps.setFixedWidth(110)
            line.addWidget(eps)
            how = _label(status, color=STATUS_COLORS.get(status, MUTED))
            how.setFixedWidth(80)
            line.addWidget(how)
            when = _label(date, color=MUTED)
            when.setMinimumWidth(170)
            when.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            line.addWidget(when)
            self.lay.addLayout(line)
