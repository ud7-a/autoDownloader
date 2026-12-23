"""What the Downloader shows besides its form (ui/downloader_tab.py).

AnimeOverview: the chosen anime, as the Library knows it -- cover, title, how
many episodes are downloaded and watched, and one click to select the episodes
the site has that aren't downloaded yet. It reads local files only (the
Library's JSON, the anime's folder), so it costs nothing at start-up beyond a
directory listing. Past downloads are on the Watchlist tab's history.
"""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ui import icons
from ui import theme as t
from ui.name_select import selectable

MUTED = t.MUTED
POSTER_W, POSTER_H = 76, 108


def _label(text="", size=14, color=None, weight=400):
    return t.label(text, size, weight, color or t.TEXT)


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
        title = f"{title}: {part['label']}"
    if total:
        bits = [f"{downloaded} of {total} episodes downloaded"]
    else:
        bits = [f"{downloaded} episode{'s' if downloaded != 1 else ''} downloaded"]
    if watched:
        bits.append(f"{watched} watched")
    found = wl.missing_episodes(one, download_dir)
    return title, " · ".join(bits), (found[1] if found else [])


def meta_line(details, day=""):
    """The line under the title: "New episode every Sunday. 8 of 12 episodes
    downloaded, 5 watched." `details` is describe()'s second value."""
    from core.schedule import DAY_LABELS
    text = (details or "").replace(" · ", ", ")
    text = text + "." if text and not text.endswith(".") else text
    if day in DAY_LABELS:
        text = f"New episode every {DAY_LABELS[day]}. {text}".strip()
    return text


class AnimeOverview(QWidget):
    """The chosen anime, as design A's show header: cover, big title, one line of
    what's downloaded and watched. missing_requested(spec) asks the Downloader to
    select the episodes the site has that aren't downloaded yet."""
    missing_requested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        self._missing = []
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(22)
        from PyQt6.QtWidgets import QLabel
        self.poster = QLabel()
        self.poster.setFixedSize(POSTER_W, POSTER_H)
        self.poster.setStyleSheet("background: transparent;")
        row.addWidget(self.poster, 0, Qt.AlignmentFlag.AlignVCenter)
        # With anime to choose from, the carousel takes the poster's place and is
        # the picker (ui/cover_carousel.py); set_choices() fills it.
        from ui.cover_carousel import CoverCarousel
        self.carousel = CoverCarousel()
        self.carousel.hide()
        row.addWidget(self.carousel, 0, Qt.AlignmentFlag.AlignVCenter)
        text = QVBoxLayout()
        text.setSpacing(8)
        text.addStretch(1)
        self.count = _label(size=14, color=t.MUTED, weight=600)
        self.count.hide()
        text.addWidget(self.count)
        # One line, ending in "…" if it must (the whole name on hover): a name that
        # wrapped to two lines made the sheet taller for that anime only.
        # 28/700: under the page's 36 px "Downloader", not competing with it.
        self._name = ""
        self.title = selectable(t.Elided("", 28, 700), lambda: self._name)
        self.details = _label(color=MUTED)
        self.details.setWordWrap(True)
        text.addWidget(self.title)
        text.addWidget(self.details)
        self.btn_missing = t.make_button("", "normal", icons.Regular.DOWNLOAD)
        self.btn_missing.clicked.connect(self._select_missing)
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.addWidget(self.btn_missing)
        buttons.addStretch(1)
        text.addLayout(buttons)
        text.addStretch(1)
        row.addLayout(text, 1)

    def set_profile(self, profile, download_dir, day="", cover=""):
        """Show `profile`'s anime. `day` and `cover` are the Watchlist's release
        day and poster, for an anime it follows (the Library's poster wins)."""
        entry, part = library_part(profile) if profile else (None, None)
        self._cover_path = (entry or {}).get("cover") or cover or ""
        self._show_poster()
        if entry is None:
            self._missing = []
            self._name = profile or ""
            self.title.set_full_text(profile or "No anime chosen")
            self.details.setText(meta_line("Not in your Library yet. It's added after the first download"
                                           if profile else "Create a profile from Search to start", day))
            self.btn_missing.hide()
            return
        title, details, self._missing = describe(entry, part, download_dir)
        self._name = title
        self.title.set_full_text(title)
        self.details.setText(meta_line(details, day))
        if self._missing:
            from ui.downloader_tab import compact_episode_spec
            spec = compact_episode_spec(self._missing)
            self.btn_missing.setText(f"Select missing episodes ({spec})")
            self.btn_missing.show()
        else:
            self.btn_missing.hide()

    def show_film(self, words):
        """The profile is for one film: what it is and where it stands, in place
        of episode counts."""
        self.details.setText(words)
        self.btn_missing.hide()

    def _show_poster(self):
        """The poster made for this screen's pixels (ui/sharp_cover.py)."""
        from ui.sharp_cover import cover_or_placeholder
        self.poster.setPixmap(cover_or_placeholder(getattr(self, "_cover_path", ""), POSTER_W, POSTER_H,
                                                   14, self.poster.devicePixelRatioF()))

    def event(self, e):
        from PyQt6.QtCore import QEvent
        if e.type() == QEvent.Type.DevicePixelRatioChange:
            self._show_poster()                    # moved to the other screen
        return super().event(e)

    def set_choices(self, titles, covers, current):
        """The anime to pick from, in order, with a cover each (an image path or
        ""), and the one shown. Fewer than two: just the poster, no picker."""
        several = len(titles) > 1
        self.carousel.setVisible(several)
        self.poster.setVisible(not several)
        self.count.setVisible(several)
        if several:
            self.carousel.set_items(titles, covers)
            self.carousel.set_current(current)
            self.count.setText(f"{current + 1} of {len(titles)}")

    def _select_missing(self):
        if self._missing:
            from ui.downloader_tab import compact_episode_spec
            self.missing_requested.emit(compact_episode_spec(self._missing))
