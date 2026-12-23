"""Choose the torrent release for a download (the Downloader's Torrent source,
quality "Choose from the list").

Nyaa's and Torrentio's releases of the first episode, filtered by resolution and codec. Each row
says the group, resolution, codec, how many people share it and whether the file
carries Arabic subtitles, with the download's time and size in a column of their
own on the right. The pick is that episode's release; its group, resolution and
codec are looked for in the next episodes, and in Watchlist downloads
(core/torrent.preference, saved as torrent_pick).

Active Tasks opens it with `current` to change an episode's release while it
downloads: only that episode's, and the pick isn't remembered.
"""

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (BodyLabel, ComboBox, IconWidget,
                            IndeterminateProgressRing, MessageBoxBase, PushButton,
                            SmoothScrollArea, SubtitleLabel)

from core.release_names import readable_title, time_words, without_audio
from ui import icons
from ui import theme as t
from ui.name_select import selectable

MUTED = t.MUTED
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


# ------------------------------------------------------------------ plain words
#
# Each row names the release in words (core/release_names.py). The numbers to
# choose by, its time and size, are down the right edge, one under the other from
# row to row. The release's own name and where it was found stay in the tooltips.

def meta_line(r):
    """'1080p, HEVC, 1,361 people sharing'"""
    n = r["seeders"]
    return ", ".join(p for p in (r.get("res"), r.get("codec"),
                                 f"{n:,} {'person' if n == 1 else 'people'} sharing") if p)


def found_line(r):
    """Where the release was found, for the tooltip; '' for Nyaa's own."""
    text = ""
    if r.get("source") == "torrentio":
        text = f"Found through Torrentio ({r['tracker']})." if r.get("tracker") else "Found through Torrentio."
    if r.get("cat") == "1_3":
        text += " Listed with other-language subtitles."
    return text.strip()


def numbers(r, speed=0):
    """(verdict, time and size) of the row's right-hand column: ('Best quality, fast',
    'About 25 min, 2.2 GB'). speed: the usual one here (0: none measured yet). No time
    for a slow release: its speed is up to the few who share it."""
    from core import torrent, torrent_speed
    size = torrent.size_bytes(r.get("size"))
    takes = "" if torrent_speed.expect(r) == torrent_speed.SLOW else time_words(size, speed)
    return torrent.label(r), ", ".join(p for p in (takes, human_size(size)) if p)


VERDICT_TIP = ("Quality: \"best\" is a full-size Blu-ray or the anime community's pick (SeaDex), \"good\" a normal "
               "stream, \"lower\" a small file or under 1080p. Speed: how such releases downloaded on this internet "
               "connection, and how many people share it.")


def same_release(a, b):
    """Are these two the same torrent?"""
    if not a or not b:
        return False
    one, other = ((r.get("hash") or r.get("title") or "").lower() for r in (a, b))
    return bool(one) and one == other


def seadex_line(r, several=False):
    """The SeaDex pick or season pack the release comes from, in words, or ''
    for a release of its own. Audio tracks are never mentioned: the player
    starts on the Japanese one (mpv.conf alang). several: the download is for
    more than one episode."""
    only = "Only the episodes you chose are" if several else "Only this episode is"
    if r.get("seadex"):
        pick = ("The anime community's top pick (SeaDex)" if r["seadex"] == "best"
                else "A community-approved alternative (SeaDex)")
        return f"{pick}. {only} downloaded from the season pack."
    if not r.get("pack"):
        return ""
    from core.packs import seasons_in
    seasons = sorted(seasons_in(r["pack"]))
    if len(seasons) > 1 and seasons == list(range(seasons[0], seasons[-1] + 1)):
        where = f"From a pack of seasons {seasons[0]} to {seasons[-1]}"
    elif len(seasons) > 1:
        where = "From a pack of seasons " + ", ".join(map(str, seasons[:-1])) + f" and {seasons[-1]}"
    else:
        where = "From a season pack"
    return f"{where}. {only} downloaded."


def arabic_line(r, lender=False):
    """(text, has Arabic) for a row's subtitle line. lender: another release in
    the list has Arabic: a release without it takes that one's track after the
    download (core/torrent.arabic_donors)."""
    if r.get("sure") is False:
        return "This may be another anime: its name doesn't say which one. Check it before you download.", False
    if r.get("arabic") is True:
        return "Arabic subtitles inside", True
    if r.get("arabic") is None:
        return "Several subtitle languages inside; Arabic not checked", False
    if lender:
        return "No Arabic subtitles inside. They're taken from a release that has them.", False
    return "No Arabic subtitles inside. They're added after the download.", False


_RUNNING = set()     # searches still running after their dialog closed: kept alive until done


class ReleaseSearch(QThread):
    found = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(self, names, season, ep, lister=None):
        super().__init__()
        self.args = (names, season, ep)
        self.lister = lister

    def run(self):
        from core import torrent, torrent_engine, torrent_speed
        torrent_engine.learn_speeds()           # the rows' times, before the rows
        torrent_speed.network(look=True)        # on this connection: not in the window's thread
        try:
            self.found.emit((self.lister or torrent.list_releases)(*self.args))
        except torrent.TorrentError as e:
            self.failed.emit(str(e))


class ReleaseRow(QFrame):
    """One release: clicked or Enter/Space selects it, a double click downloads it."""
    picked = pyqtSignal(object)
    confirmed = pyqtSignal(object)

    def __init__(self, release, parent=None, lender=False, speed=0, several=False, now=False):
        """now: the episode is downloading from it."""
        super().__init__(parent)
        self.release, self.now = release, now
        self.setObjectName("releaseRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(4)
        # What differs between the rows, in words; the release's own name
        # (the group's shorthand) in the tooltip.
        title = QLabel(readable_title(release))
        title.setToolTip(without_audio(release["title"]))
        title.setWordWrap(True)
        title.setStyleSheet(f"font-family: {t.css_family()}; font-size: 14px; font-weight: 600;"
                            f" color: {t.TEXT}; background: transparent;")
        verdict, facts_right = numbers(release, speed)
        top = QHBoxLayout()
        top.setSpacing(16)
        lay.addLayout(top)
        top.addWidget(title, 1)
        rated = QLabel(verdict)
        rated.setToolTip(VERDICT_TIP)
        rated.setStyleSheet(title.styleSheet().replace(t.TEXT, t.AMBER) if verdict.endswith("slow")
                            else title.styleSheet())
        top.addWidget(rated, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        facts = QHBoxLayout()
        facts.setSpacing(16)
        lay.addLayout(facts)
        meta = QLabel(meta_line(release))
        meta.setToolTip(found_line(release))
        meta.setWordWrap(True)
        meta.setStyleSheet(f"font-family: {t.css_family()}; font-size: 13px; color: {MUTED};"
                           f" background: transparent;")
        facts.addWidget(meta, 1)
        weight = QLabel(facts_right)
        if facts_right.startswith(("About", "Under")):
            weight.setToolTip(f"At the usual speed of your last torrents, {human_size(speed)}/s")
        weight.setStyleSheet(meta.styleSheet())
        facts.addWidget(weight, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        if seadex_line(release):
            pick = QLabel(seadex_line(release, several))
            pick.setWordWrap(True)
            pick.setToolTip(without_audio(release["pack"]) if release.get("pack") and not release.get("seadex")
                            else "SeaDex (releases.moe): the anime community's pick of the best release "
                                 "of a finished show")
            colour = t.ACCENT if release.get("seadex") == "best" else MUTED
            pick.setStyleSheet(f"font-size: 12px; color: {colour}; background: transparent;")
            lay.addWidget(pick)
        text, arabic = arabic_line(release, lender)
        row = QHBoxLayout()
        row.setSpacing(6)
        if arabic:
            icon = IconWidget(icons.CHECK.at(1))
            icon.setFixedSize(12, 12)
            row.addWidget(icon)
        sub = QLabel(text)
        sub.setWordWrap(True)
        sub.setStyleSheet(f"font-size: 12px; color: {t.ACCENT if arabic else MUTED}; background: transparent;")
        row.addWidget(sub, 1)               # the row's width: a stretch beside it halved the wrap
        lay.addLayout(row)
        if now:
            here = QLabel("The episode is downloading from this one.")
            here.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {t.TEXT}; background: transparent;")
            lay.addWidget(here)
        self.set_selected(False)

    def set_selected(self, on):
        self.selected = on
        # Design A (ui/theme.py): raised rows on the dialog's sheet, the pick
        # outlined in the accent.
        border = t.ACCENT if on else "transparent"
        back = t.RAISED2 if on else t.RAISED
        self.setStyleSheet(
            f"QFrame#releaseRow {{ background: {back}; border: 1px solid {border}; border-radius: 14px; }}"
            f"QFrame#releaseRow:hover {{ background: {t.RAISED2}; }}"
            f"QFrame#releaseRow:focus {{ border: 1px solid {t.ACCENT}; }}")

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
                 website_backup=False, episodes=(), changing=False, current=None):
        """episodes: all those the download is for; the list shows `ep`'s releases,
        and the one picked is followed for the others. changing: `ep` is downloading,
        from `current` (None while it is still looked for)."""
        super().__init__(parent)
        episodes = sorted({ep, *episodes})
        self.several = len(episodes) > 1
        self.chosen = None
        self.changing, self.current = changing, current
        self.use_website = False          # nothing seeded: "Download from the website" picked
        self.website_backup = website_backup
        self.ep = ep
        self.preferred_res = preferred_res
        self.releases = []
        self.rows = []
        # Said in the title and on the button: under "Choose a release for Ep 1",
        # the other chosen episodes seemed to be left out (2026-12-22).
        from ui.progress_tab import _is_film
        self.film = _is_film(show)
        everything = "both episodes" if len(episodes) == 2 else f"all {len(episodes)} episodes"
        if self.several:
            from ui.progress_tab import episodes_words
            title = f"Choose one release for {everything}"
            text = (f"{show}, {episodes_words(episodes)}. An episode the group you choose doesn't have comes from "
                    f"another release{' or the website' if website_backup else ''}. "
                    "Times and sizes are for one episode.")
        elif changing:
            title = f"Change the release of {'the film' if self.film else f'Ep {ep}'}"
            text = (f"{show}. " + ("It" if self.film else "Only this episode changes. It")
                    + " starts again from the release you choose, and what it has now is deleted.")
        else:
            title = f"Choose a release for {'the film' if self.film else f'Ep {ep}'}"
            text = (f"{show}." if self.film else f"{show}. The next episodes come from the same group, in the same quality"
                    + ("; episodes without a torrent come from the website." if website_backup else "."))
        self.title = SubtitleLabel(title)
        self.viewLayout.addWidget(self.title)
        self.hint = hint = selectable(BodyLabel(text), show)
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
        self.state_text = BodyLabel(f"Looking for {'the film' if self.film else f'Ep {ep}'} on SeaDex, Nyaa and Torrentio...")
        self.state_text.setWordWrap(True)
        self.retry = PushButton(icons.Regular.REFRESH, "Try again")
        self.retry.hide()
        self.btn_website = PushButton(icons.Regular.WEBSITE, "Download from the website")
        self.btn_website.hide()
        self.btn_website.clicked.connect(self._website)
        state.addWidget(self.ring)
        state.addWidget(self.state_text, 1)
        state.addWidget(self.retry)
        state.addWidget(self.btn_website)
        self.viewLayout.insertWidget(3, self.state)

        self.yesButton.setText(f"Download {everything}" if self.several else
                               "Change release" if changing else "Download")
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
            # One fill, below: the index change filling the list too built it twice.
            self.combo_res.blockSignals(True)
            self.combo_res.setCurrentIndex(1 + RESOLUTIONS.index(self.preferred_res))
            self.combo_res.blockSignals(False)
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
                # Hidden and deleted in place. setParent(None) made it a window of
                # its own, and the show Qt had queued when the row joined the list
                # then opened it as an empty "python" window.
                w.hide()
                w.deleteLater()
        self.rows = []
        shown = self.visible_releases()
        self.count.setText(f"{len(shown)} of {len(self.releases)}" if self.releases else "")
        # "Recommended" (core.torrent.recommended), then everything else under
        # "All releases".
        from core.torrent import recommended as recommended_of, seadex_tier
        recommended = recommended_of(shown)
        others = [r for r in shown if r not in recommended]
        # Filtered out or not, a release with Arabic lends it to the one picked.
        lender = any(r.get("arabic") is True and r.get("hash") and r.get("sure") is not False
                     for r in self.releases)
        from core import torrent_speed
        speed = torrent_speed.usual()
        for heading, group in (("Recommended", recommended), ("All releases", others)):
            if not group:
                continue
            if others:                          # headings only when there are two groups' worth
                label = QLabel(heading)
                label.setStyleSheet("font-size: 13px; font-weight: 600; color: #d6d6d6; background: transparent;"
                                    f" margin-top: {0 if heading == 'Recommended' else 8}px;")
                label.setIndent(0)              # a label with a margin gets one: 5 px off the other
                self.list_layout.addWidget(label)
            for r in group:
                row = ReleaseRow(r, self.list, lender, speed, self.several,
                                 now=self.changing and same_release(r, self.current))
                row.picked.connect(self._pick)
                row.confirmed.connect(self._confirm)
                self.list_layout.addWidget(row)
                self.rows.append(row)
        self.list_layout.addStretch(1)
        if not shown and self.releases:
            empty = BodyLabel("No release matches these filters.")
            empty.setStyleSheet(f"color: {MUTED};")
            self.list_layout.insertWidget(0, empty)
        # Preselect, of the recommended: the first with Arabic in the file, else a
        # well-seeded SeaDex pick (core.torrent.seadex_tier), else the most seeded.
        top = self.rows[:len(recommended)]
        first = next((row for row in top if row.release.get("arabic") is True),
                     next((row for row in top if seadex_tier(row.release) < 2), top[0] if top else None))
        self._pick(None if first is not None and first.now else first)

    def _pick(self, row):
        for r in self.rows:
            r.set_selected(r is row)
        self.chosen = row.release if row and not row.now else None
        self.yesButton.setEnabled(self.chosen is not None)
        # The whole dialog painted again. At 125% scaling an edge can fall on half a
        # pixel, and Qt leaves that line out when only the widget changes: a pink
        # line stayed under the greyed-out Download, a strip of the old rows below
        # the emptied list (2026-12-22).
        self.widget.update()

    def _confirm(self, row):
        self._pick(row)
        if self.chosen is not None:
            self.accept()

    def validate(self):
        return self.chosen is not None or self.use_website
