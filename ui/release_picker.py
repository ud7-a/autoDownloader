"""Choose the torrent release for a download (the Downloader's Torrent source,
quality "Choose from the list").

Nyaa's and Torrentio's releases of the first episode, filtered by resolution and codec. Each row
says the group, resolution, codec, size, seeders and whether the file carries
Arabic subtitles. The pick is that episode's release; its group, resolution and
codec are looked for in the next episodes, and in Watchlist downloads
(core/torrent.preference, saved as torrent_pick).
"""

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (BodyLabel, ComboBox, FluentIcon as FIF, IconWidget,
                            IndeterminateProgressRing, MessageBoxBase, PushButton,
                            SmoothScrollArea, SubtitleLabel)

ACCENT = "#4cc2ff"
MUTED = "#9a9a9a"
RESOLUTIONS = ("4320p", "2160p", "1440p", "1080p", "720p", "480p")
CODECS = (("AVC", "AVC (H.264)"), ("HEVC", "HEVC (H.265)"))


def human_size(n):
    if not n:
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def meta_line(r):
    """'1080p · HEVC · 821.5 MB · 1,361 seeders · Erai-raws'."""
    from core.torrent import size_bytes
    torrentio = r.get("source") == "torrentio"
    parts = [r.get("res"), r.get("codec"), human_size(size_bytes(r.get("size"))),
             f"{r['seeders']:,} seeder{'s' if r['seeders'] != 1 else ''}", r.get("group"),
             (f"Torrentio ({r['tracker']})" if r.get("tracker") else "Torrentio") if torrentio else "",
             ("other-language subtitles" if torrentio else "listed under other languages")
             if r.get("cat") == "1_3" else ""]
    return " · ".join(p for p in parts if p)


def seadex_line(r):
    """'Best release on SeaDex · dual audio', or '' for releases not on SeaDex."""
    if not r.get("seadex"):
        return ""
    text = "Best release on SeaDex" if r["seadex"] == "best" else "Alternative on SeaDex"
    return text + (" · dual audio" if r.get("dual_audio") else "") + " · from the season's torrent"


def arabic_line(r):
    """(text, has Arabic) for a row's subtitle line."""
    if r.get("arabic") is True:
        return "Arabic subtitles in the file", True
    if r.get("arabic") is None:
        return "Has several subtitle tracks; Arabic not checked", False
    return "No Arabic track: added after the download (SubDL, or a translation)", False


_RUNNING = set()     # searches still running after their dialog closed: kept alive until done


class ReleaseSearch(QThread):
    found = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(self, names, season, ep, lister=None):
        super().__init__()
        self.args = (names, season, ep)
        self.lister = lister

    def run(self):
        from core import torrent
        try:
            self.found.emit((self.lister or torrent.list_releases)(*self.args))
        except torrent.TorrentError as e:
            self.failed.emit(str(e))


class ReleaseRow(QFrame):
    """One release: clicked or Enter/Space selects it, a double click downloads it."""
    picked = pyqtSignal(object)
    confirmed = pyqtSignal(object)

    def __init__(self, release, parent=None):
        super().__init__(parent)
        self.release = release
        self.setObjectName("releaseRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(4)
        # Scene-style names (Show.S01E03.1080p.BluRay...) have no spaces: let
        # them break after dots and underscores instead of widening the list.
        title = QLabel(release["title"].replace(".", ".​").replace("_", "_​"))
        title.setWordWrap(True)
        title.setStyleSheet("font-size: 13px; font-weight: 600; background: transparent;")
        lay.addWidget(title)
        meta = QLabel(meta_line(release))
        meta.setStyleSheet(f"font-size: 12px; color: {MUTED}; background: transparent;")
        lay.addWidget(meta)
        if seadex_line(release):
            pick = QLabel(seadex_line(release))
            pick.setToolTip("SeaDex (releases.moe): the anime community's pick of the best release "
                            "of a finished show")
            colour = ACCENT if release.get("seadex") == "best" else MUTED
            pick.setStyleSheet(f"font-size: 12px; color: {colour}; background: transparent;")
            lay.addWidget(pick)
        text, arabic = arabic_line(release)
        row = QHBoxLayout()
        row.setSpacing(6)
        if arabic:
            icon = IconWidget(FIF.ACCEPT)
            icon.setFixedSize(12, 12)
            row.addWidget(icon)
        sub = QLabel(text)
        sub.setStyleSheet(f"font-size: 12px; color: {ACCENT if arabic else MUTED}; background: transparent;")
        row.addWidget(sub)
        row.addStretch(1)
        lay.addLayout(row)
        self.set_selected(False)

    def set_selected(self, on):
        self.selected = on
        border = ACCENT if on else "transparent"
        back = "#2d2d2d" if on else "#232323"
        self.setStyleSheet(
            f"QFrame#releaseRow {{ background: {back}; border: 1px solid {border}; border-radius: 8px; }}"
            f"QFrame#releaseRow:hover {{ background: #2a2a2a; }}"
            f"QFrame#releaseRow:focus {{ border: 1px solid {ACCENT}; }}")

    def mousePressEvent(self, e):
        self.picked.emit(self)
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e):
        self.confirmed.emit(self)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.picked.emit(self)
            if e.key() != Qt.Key.Key_Space:
                self.confirmed.emit(self)
            return
        super().keyPressEvent(e)


class ReleasePickerDialog(MessageBoxBase):
    """exec() -> True with .chosen set to the release dict."""

    def __init__(self, show, names, season, ep, parent=None, lister=None, preferred_res="1080p",
                 website_backup=False):
        super().__init__(parent)
        self.chosen = None
        self.use_website = False          # nothing seeded: "Download from the website" picked
        self.website_backup = website_backup
        self.ep = ep
        self.preferred_res = preferred_res
        self.releases = []
        self.rows = []
        self.viewLayout.addWidget(SubtitleLabel(f"Choose a release for Ep {ep}"))
        hint = BodyLabel(f"{show} · the next episodes follow the same group, resolution and codec"
                         + ("; any no torrent has come from the website." if website_backup else "."))
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {MUTED};")
        self.viewLayout.addWidget(hint)

        filters = QHBoxLayout()
        filters.setSpacing(8)
        self.combo_res = ComboBox()
        self.combo_res.addItems(["All resolutions", *RESOLUTIONS])
        self.combo_codec = ComboBox()
        self.combo_codec.addItems(["All codecs", *(label for _c, label in CODECS)])
        for combo in (self.combo_res, self.combo_codec):
            combo.currentIndexChanged.connect(self._fill)
            filters.addWidget(combo)
        filters.addStretch(1)
        self.count = BodyLabel("")
        self.count.setStyleSheet(f"color: {MUTED};")
        filters.addWidget(self.count)
        self.viewLayout.addLayout(filters)

        self.scroll = SmoothScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setStyleSheet("background: transparent; border: none;")
        self.list = QWidget()
        self.list.setStyleSheet("background: transparent;")
        self.list_layout = QVBoxLayout(self.list)
        self.list_layout.setContentsMargins(0, 0, 4, 0)
        self.list_layout.setSpacing(8)
        self.scroll.setWidget(self.list)
        self.scroll.setMinimumHeight(360)
        self.viewLayout.addWidget(self.scroll, 1)

        self.state = QWidget()
        state = QHBoxLayout(self.state)
        state.setContentsMargins(0, 8, 0, 8)
        self.ring = IndeterminateProgressRing()
        self.ring.setFixedSize(22, 22)
        self.state_text = BodyLabel(f"Looking for Ep {ep} on SeaDex, Nyaa and Torrentio...")
        self.state_text.setWordWrap(True)
        self.retry = PushButton(FIF.SYNC, "Try again")
        self.retry.hide()
        self.btn_website = PushButton(FIF.GLOBE, "Download from the website")
        self.btn_website.hide()
        self.btn_website.clicked.connect(self._website)
        state.addWidget(self.ring)
        state.addWidget(self.state_text, 1)
        state.addWidget(self.retry)
        state.addWidget(self.btn_website)
        self.viewLayout.insertWidget(3, self.state)

        self.yesButton.setText("Download")
        self.cancelButton.setText("Cancel")
        self.yesButton.setEnabled(False)
        self.widget.setMinimumWidth(680)
        self._lister = lister
        self._args = (names, season, ep)
        self.retry.clicked.connect(self._search)
        self._search()

    # ---------------------------------------------------------------- loading

    def _search(self):
        self.retry.hide()
        self.btn_website.hide()
        self.ring.show()
        self.state.show()
        self.state_text.setText(f"Looking for Ep {self.ep} on SeaDex, Nyaa and Torrentio...")
        self.thread = ReleaseSearch(*self._args, lister=self._lister)
        self.thread.found.connect(self._found)
        self.thread.failed.connect(self._failed)
        _RUNNING.add(self.thread)
        self.thread.finished.connect(lambda t=self.thread: _RUNNING.discard(t))
        self.thread.start()

    def _found(self, releases):
        self.releases = releases
        self.ring.hide()
        if not releases:
            self.state_text.setText(f"No torrent of Ep {self.ep} has seeders yet."
                                    + (" Download it from the website, or try again later." if self.website_backup
                                       else " Try again later."))
            self.retry.show()
            self.btn_website.setVisible(self.website_backup)
            return
        self.state.hide()
        res = [r["res"] for r in releases]
        if self.preferred_res in res:
            self.combo_res.setCurrentIndex(1 + RESOLUTIONS.index(self.preferred_res))
        self._fill()

    def _failed(self, message):
        self.ring.hide()
        self.state_text.setText(f"{message}. Check your connection and try again.")
        self.retry.show()
        self.btn_website.setVisible(self.website_backup)

    def _website(self):
        self.use_website = True
        self.accept()

    # ---------------------------------------------------------------- the list

    def visible_releases(self):
        res = self.combo_res.currentIndex()
        codec = self.combo_codec.currentIndex()
        out = []
        for r in self.releases:
            if res and r.get("res") != RESOLUTIONS[res - 1]:
                continue
            if codec and r.get("codec") != CODECS[codec - 1][0]:
                continue
            out.append(r)
        return out

    def _fill(self, *_a):
        while self.list_layout.count():
            w = self.list_layout.takeAt(0).widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self.rows = []
        shown = self.visible_releases()
        self.count.setText(f"{len(shown)} of {len(self.releases)}" if self.releases else "")
        # "Recommended": Arabic subtitles in the file, or a well-seeded SeaDex
        # pick -- each row says which. Everything else under "All releases".
        from core.torrent import seadex_tier
        recommended = [r for r in shown if r.get("arabic") is True or seadex_tier(r) < 2]
        others = [r for r in shown if r not in recommended]
        for heading, group in (("Recommended", recommended), ("All releases", others)):
            if not group:
                continue
            if recommended:                     # headings only when there are two groups' worth
                label = QLabel(heading)
                label.setStyleSheet("font-size: 13px; font-weight: 600; color: #d6d6d6; background: transparent;"
                                    f" margin-top: {0 if heading == 'Recommended' else 8}px;")
                self.list_layout.addWidget(label)
            for r in group:
                row = ReleaseRow(r, self.list)
                row.picked.connect(self._pick)
                row.confirmed.connect(self._confirm)
                self.list_layout.addWidget(row)
                self.rows.append(row)
        self.list_layout.addStretch(1)
        if not shown and self.releases:
            empty = BodyLabel("No release matches these filters.")
            empty.setStyleSheet(f"color: {MUTED};")
            self.list_layout.insertWidget(0, empty)
        # Preselect: the first with Arabic in the file, else a well-seeded SeaDex
        # pick (core.torrent.seadex_tier), else the most seeded.
        first = next((row for row in self.rows if row.release.get("arabic") is True),
                     next((row for row in self.rows if seadex_tier(row.release) < 2),
                          self.rows[0] if self.rows else None))
        self._pick(first)

    def _pick(self, row):
        for r in self.rows:
            r.set_selected(r is row)
        self.chosen = row.release if row else None
        self.yesButton.setEnabled(row is not None)

    def _confirm(self, row):
        self._pick(row)
        self.accept()

    def validate(self):
        return self.chosen is not None or self.use_website
