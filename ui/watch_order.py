"""The Watch order window: a story's seasons, films and specials in the order to
watch them, opened from a show's "…" menu in the Library or the Watchlist
(design A of .taste-skill/watch_order_compare).

What the order is comes from core/watch_order.py (AniList); what is watched,
downloaded or downloading, from the Library. Each step has its one button:
Watch / Continue plays it in mpv.net, Download puts it in the Downloader as
Search does -- a film or special as an anime of its own. A story told twice
(Mugen Train, the film and the seven episodes) is one step with a choice, the
newer version chosen to begin with.
"""
from concurrent.futures import ThreadPoolExecutor

from PyQt6.QtCore import QRectF, QSize, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPen
from PyQt6.QtWidgets import (QAbstractButton, QButtonGroup, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel,
                             QVBoxLayout, QWidget)

from qfluentwidgets import (InfoBar, InfoBarPosition, MessageBoxBase, PrimaryPushButton, PushButton,
                            SmoothScrollArea, ToolButton)

from core import watch_order as wo
from ui import icons
from ui import theme as t
from ui.name_select import selectable

POSTER_W, POSTER_H = 58, 82
WIDTH, HEIGHT = 880, 700
_COVERS = {}                       # cover address -> QImage, for this run


def title_of(m):
    from core.anilist_search import result
    return result(m)["title"]


def cover_url(m):
    c = m.get("coverImage") or {}
    return c.get("large") or c.get("extraLarge") or ""


def detail_words(m, said=None):
    """"7 episodes, 2021", "Film, 1 h 57 min, 2020", "23 episodes, 2023, 8 watched"."""
    words = [wo.kind_words(m)]
    year = (m.get("startDate") or {}).get("year")
    if year and wo.is_out(m):
        words.append(str(year))
    if said and said["seen"] and said["state"] != wo.WATCHED:
        words.append(f"{said['seen']} watched")
    return ", ".join(words)


def running_ids(window):
    """The AniList ids of what is downloading now."""
    from utils.config import config_lock, sites_data
    tab = getattr(window, "downloader_interface", None)
    name = getattr(tab, "_live_profile", "") if getattr(window, "_download_running", False) else ""
    with config_lock:
        data = sites_data.get(name) if name else None
    return {data["anilist_id"]} if isinstance(data, dict) and data.get("anilist_id") else set()


class OrderThread(QThread):
    """The order and where each step stands, then its posters one by one."""
    found = pyqtSignal(list, dict)        # steps, states
    failed = pyqtSignal(str)              # "unknown" (not on AniList) or why AniList couldn't be asked
    poster = pyqtSignal(str, QImage)      # cover address, picture

    def __init__(self, entry, download_dir, running=(), order=None):
        super().__init__()
        self.entry, self.download_dir, self.running = entry, download_dir, set(running)
        self._order = order

    def run(self):
        from utils import watch_later as wl
        try:
            steps = self._order or self._ask()
            if steps is None:
                self.failed.emit("unknown")
                return
            said = wo.states(steps, wl.entries(), self.download_dir, self.running, wl.seen_elsewhere())
        except Exception as e:
            self.failed.emit(str(e) or type(e).__name__)
            return
        self.found.emit(steps, said)
        load_covers([m for s in steps for v in s["versions"] for m in v], self.poster.emit, self.isInterruptionRequested)

    def _ask(self):
        from utils import anime_news
        record = anime_news.load()["shows"].get(self.entry.get("url"))
        aid = wo.find_id(self.entry, record)
        return wo.order(aid) if aid else None


def load_covers(entries, arrived, stopped=lambda: False):
    """Hand each entry's cover to `arrived(address, QImage)`: from memory, else AniList."""
    from ui.next_season import _download

    def one(url):
        if stopped():
            return url, None
        try:
            image = QImage.fromData(_download(url))
        except Exception:
            return url, None
        return url, None if image.isNull() else image
    urls = dict.fromkeys(filter(None, map(cover_url, entries)))
    for url in [u for u in urls if u in _COVERS]:
        arrived(url, _COVERS[url])
    with ThreadPoolExecutor(6) as pool:
        for url, image in pool.map(one, [u for u in urls if u not in _COVERS]):
            if image is not None:
                _COVERS[url] = image
                arrived(url, image)


class RadioMark(QAbstractButton):
    """The round mark of a choice."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(22, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self):
        return QSize(22, 22)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        wide = 6 if self.isChecked() else 2
        p.setPen(QPen(QColor(t.ACCENT if self.isChecked() or self.hasFocus() else t.FAINT), wide))
        edge = 1 + wide / 2
        p.drawEllipse(QRectF(self.rect()).adjusted(edge, edge, -edge, -edge))
        p.end()


class EntryLine(QWidget):
    """One season, film or special: poster, name, what it is, its button."""
    act = pyqtSignal(dict, dict)          # the AniList entry, its state
    marked = pyqtSignal(dict, bool)       # the AniList entry, watched or not

    def __init__(self, m, said=None, note="", newer=False, main=False, raised=False, parent=None):
        super().__init__(parent)
        self.media, self.said, self.url = m, said, cover_url(m)
        self._raised = raised                 # on a RAISED2 box, where a RAISED2 button can't be seen
        self.setStyleSheet("background: transparent;")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        self.poster = QLabel()
        self.poster.setFixedSize(POSTER_W, POSTER_H)
        self.poster.setStyleSheet("background: transparent;")
        self.set_cover(None)
        row.addWidget(self.poster)
        done = bool(said) and said["state"] == wo.WATCHED
        if done:
            faded = QGraphicsOpacityEffect(self.poster)
            faded.setOpacity(.55)
            self.poster.setGraphicsEffect(faded)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addStretch(1)
        words.addWidget(selectable(t.Elided(title_of(m), 16, 700, t.MUTED if done else t.TEXT)))
        about = QHBoxLayout()
        about.setSpacing(0)
        if newer:
            about.addWidget(t.label("Newer version", 14, 650, t.ACCENT))
        self.detail = t.label((", " if newer else "") + detail_words(m, said), 14, 400, t.MUTED)
        about.addWidget(self.detail)
        about.addStretch(1)
        words.addLayout(about)
        if note:
            words.addWidget(t.Elided(note, 14, 400, t.MUTED))
        words.addStretch(1)
        row.addLayout(words, 1)
        self.button = None
        self.action = self._action(main) if said else None
        self.mark = self._mark_button() if said and said.get("mark") is not None else None
        # "Watched" with its undo after it; Download last, where every row's button is.
        both = [self.mark, self.action] if self.mark is not None and said["mark"] else [self.action, self.mark]
        for w in filter(None, both):
            row.addWidget(w, 0, Qt.AlignmentFlag.AlignVCenter)
            if w is both[0] and both[1] is not None:
                row.addSpacing(-8)                       # one group: 8 px apart

    def _mark_button(self):
        """Seen somewhere else, or before the app: say so here, or take it back."""
        to_watched = self.said["mark"]
        btn = ToolButton(icons.Regular.CHECK if to_watched else icons.Regular.RESET)
        t.fluent_tool(btn, level=0 if not to_watched else 4 if self._raised else 2)
        words = "Mark as watched" if to_watched else "Mark as not watched"
        btn.setToolTip(words)
        btn.setAccessibleName(f"{words}: {title_of(self.media)}")
        btn.clicked.connect(lambda: self.marked.emit(self.media, to_watched))
        return btn

    def _action(self, main):
        state, m = self.said["state"], self.media
        if state in (wo.WATCHED, wo.BUSY, wo.NOT_OUT, wo.UP_TO_DATE):
            year = (m.get("startDate") or {}).get("year")
            icon, words, color = {wo.WATCHED: (icons.Regular.CHECK, "Watched", t.MUTED),
                                  wo.UP_TO_DATE: (icons.Regular.CHECK, "Up to date", t.MUTED),
                                  wo.BUSY: (icons.Regular.DOWNLOAD, "Downloading", t.AMBER),
                                  wo.NOT_OUT: (icons.Regular.CLOCK, f"Out in {year}" if year else "No date yet", t.MUTED),
                                  }[state]
            box = QWidget()
            box.setStyleSheet("background: transparent;")
            line = QHBoxLayout(box)
            line.setContentsMargins(0, 0, 4, 0)
            line.setSpacing(8)
            line.addWidget(t.IconView(t.tinted(icon, color), 18))
            line.addWidget(t.label(words, 14, 600, color))
            return box
        icon, words = {wo.READY: (icons.Regular.PLAY, "Watch"),
                       wo.GOING: (icons.Regular.PLAY, "Continue" if m.get("format") == "MOVIE"
                                  else f"Continue, episode {self.said['ep']}")}.get(
            state, (icons.Regular.DOWNLOAD, "Download"))
        self.button = (PrimaryPushButton if main else PushButton)(icon, words)
        t.fluent_button(self.button, "primary" if main else "normal", level=2)
        self.button.setAccessibleName(f"{words}: {title_of(m)}")
        self.button.clicked.connect(lambda: self.act.emit(self.media, self.said))
        return self.button

    def set_cover(self, image):
        from ui.styles import placeholder_poster, rounded_from_image
        self.poster.setPixmap(rounded_from_image(image, POSTER_W, POSTER_H, 9) if image is not None
                              else placeholder_poster(POSTER_W, POSTER_H, 9))


class Version(QFrame):
    """One telling of a story told twice: its mark and its entries. The chosen
    one is outlined, and only its buttons are shown."""

    def __init__(self, entries, said=None, newer=False, main=False, level="RAISED2", parent=None):
        super().__init__(parent)
        self.entries, self._level = entries, level
        self.setObjectName("orderVersion")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 10, 12, 10)
        row.setSpacing(14)
        self.mark = RadioMark()
        self.mark.setAccessibleName(title_of(entries[0]))
        self.mark.toggled.connect(self._show)
        row.addWidget(self.mark)
        col = QVBoxLayout()
        col.setSpacing(10)
        self.lines = [EntryLine(m, said and said[m["id"]], newer=newer and i == 0, main=main and i == 0,
                                raised=level == "RAISED2")
                      for i, m in enumerate(entries)]
        for line in self.lines:
            col.addWidget(line)
        row.addLayout(col, 1)
        t.styled(self, self._qss)
        self._show()

    def _qss(self):
        edge = t.ACCENT if self.mark.isChecked() else getattr(t, self._level)
        return (f"#orderVersion {{ background: {getattr(t, self._level)}; border: 2px solid {edge};"
                " border-radius: 12px; }")

    def _show(self, *_):
        self.setStyleSheet(self._qss())
        for line in self.lines:
            for button in filter(None, (line.button, line.mark)):
                t.set_shown(button, self.mark.isChecked())

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.mark.setChecked(True)


class Versions(QWidget):
    """The tellings of one story, one of them chosen."""

    def __init__(self, versions, said=None, main=False, level="RAISED2", parent=None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(8)
        self.group = QButtonGroup(self)
        self.versions = [Version(v, said, newer=i == 0 and wo.is_out(v[0]), main=main, level=level)
                         for i, v in enumerate(versions)]
        for v in self.versions:
            self.group.addButton(v.mark)
            col.addWidget(v)
        started = [i for i, v in enumerate(versions) if said and any(
            said[m["id"]]["state"] in (wo.GOING, wo.READY, wo.BUSY) or said[m["id"]]["seen"] for m in v)]
        self.versions[started[0] if started else 0].mark.setChecked(True)

    def chosen(self):
        return next(v.entries for v in self.versions if v.mark.isChecked())

    def lines(self):
        return [line for v in self.versions for line in v.lines]


class StepRow(QFrame):
    """A numbered step; the one to watch next is on a lighter row."""

    def __init__(self, number, step, said, is_next, parent=None):
        super().__init__(parent)
        self.setObjectName("orderStep")
        t.styled(self, lambda: "#orderStep { border-radius: 14px; background: %s; }"
                 % (t.RAISED if is_next else "transparent"))
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 12, 10)
        row.setSpacing(16)
        n = t.label(str(number), 15, 700, t.FAINT)
        n.setFixedWidth(24)
        n.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        versions = step["versions"]
        done = next((v for v in versions if all(said[m["id"]]["state"] == wo.WATCHED for m in v)), None)
        if len(versions) > 1 and done is None:
            row.addWidget(n, 0, Qt.AlignmentFlag.AlignTop)
            col = QVBoxLayout()
            col.setSpacing(8)
            col.addWidget(t.label("The same story, told twice. Choose one." if len(versions) == 2
                                  else "The same story, told more than once. Choose one.", 14, 400, t.MUTED))
            self.versions = Versions(versions, said, main=is_next, level="RAISED2" if is_next else "RAISED")
            col.addWidget(self.versions)
            row.addLayout(col, 1)
            self.lines = self.versions.lines()
            return
        row.addWidget(n)
        col = QVBoxLayout()
        col.setSpacing(10)
        note = f"Takes place before {title_of(step['before'])}" if step.get("before") else ""
        self.lines = [EntryLine(m, said[m["id"]], note=note if i == 0 else "", main=is_next and i == 0)
                      for i, m in enumerate(done or versions[0])]
        for line in self.lines:
            col.addWidget(line)
        row.addLayout(col, 1)


class WatchOrderDialog(MessageBoxBase):
    """The window. `chosen` is (AniList entry, its state) when a button closed it."""

    def __init__(self, entry, download_dir, parent=None, running=(), thread=None):
        super().__init__(parent)
        self.entry, self.chosen, self.rows = entry, None, []
        self.download_dir, self.running = download_dir, set(running)
        self.steps = []
        self._make = thread or (lambda: OrderThread(entry, download_dir, running))
        self._thread = None
        self.buttonGroup.hide()
        self.setClosableOnMaskClicked(True)
        self.widget.setFixedSize(min(WIDTH, parent.width() - 60), min(HEIGHT, parent.height() - 80))
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.viewLayout.setSpacing(0)

        head = QHBoxLayout()
        head.setContentsMargins(30, 24, 20, 14)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(selectable(t.Elided(entry.get("title") or "Anime", 24, 800)))
        self.lead = t.label("", 15, 400, t.MUTED)
        words.addWidget(self.lead)
        head.addLayout(words, 1)
        self.close_button = ToolButton(icons.CLOSE)
        t.fluent_tool(self.close_button, level=0)
        self.close_button.setToolTip("Close")
        self.close_button.setAccessibleName("Close")
        self.close_button.clicked.connect(self.reject)
        head.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)
        self.viewLayout.addLayout(head)

        self.scroll = SmoothScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        self.viewLayout.addWidget(self.scroll, 1)
        self.look()

    # ---- what is shown
    def _host(self):
        host = QWidget()
        host.setStyleSheet("background: transparent;")
        col = QVBoxLayout(host)
        col.setContentsMargins(18, 4, 18, 20)
        col.setSpacing(4)
        self.scroll.setWidget(host)
        return col

    def look(self):
        """Ask for the order (again)."""
        self.rows = []
        self.lead.setText("Asking AniList for the order...")
        col = self._host()
        col.setSpacing(14)
        for _ in range(5):                              # where the steps will be
            block = QFrame()
            block.setFixedHeight(88)
            col.addWidget(t.rounded_panel(block, "RAISED", 14))
        col.addStretch(1)
        th = self._make()
        th.found.connect(self.show_steps)
        th.failed.connect(self.show_problem)
        th.poster.connect(self.set_cover)
        self._thread = th
        keep(th)
        th.start()

    def show_steps(self, steps, said):
        if len(steps) == 1 and len(steps[0]["versions"]) == 1:
            self._message("This is the whole story",
                          "AniList lists no other season, film or special that continues it.")
            return
        self.steps, first = steps, not self.steps
        at = self.scroll.verticalScrollBar().value()
        nxt = wo.up_next(steps, said)
        done = sum(wo.seen_step(s, said) for s in steps)
        self.lead.setText(f"Watch order, {done} of {len(steps)} watched")
        col = self._host()
        self.rows = []
        for i, step in enumerate(steps):
            row = StepRow(i + 1, step, said, i == nxt)
            for line in row.lines:
                line.act.connect(self._chose)
                line.marked.connect(self._mark)
            self.rows.append(row)
            col.addWidget(row)
        col.addStretch(1)
        for url, image in list(_COVERS.items()):
            self.set_cover(url, image)
        from PyQt6.QtCore import QTimer
        if not first:                                    # a mark changed: stay where the click was
            QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(at))
        elif nxt:                                        # the next one in view, the one before it above
            QTimer.singleShot(0, lambda: self._bring(self.rows[nxt - 1]) if self.rows else None)

    def _bring(self, row):
        bar = self.scroll.verticalScrollBar()
        bar.setValue(min(bar.maximum(), max(0, row.y() - 4)))

    def show_problem(self, why):
        if why == "unknown":
            self._message("AniList doesn't know this one",
                          "No anime there matches its title, so the order can't be told.")
            return
        again = PushButton("Try again")
        t.fluent_button(again)
        again.clicked.connect(self.look)
        self._message("AniList didn't answer", "The order comes from there. Check your internet, then try again.", again)

    def _message(self, title, hint, action=None):
        self.lead.setText("Watch order")
        col = self._host()
        col.addStretch(1)
        self.empty = t.EmptyState(icons.Regular.ORDER, title, hint, action)
        col.addWidget(self.empty)
        col.addStretch(1)

    def set_cover(self, url, image):
        for row in self.rows:
            for line in row.lines:
                if line.url == url:
                    line.set_cover(image)

    # ---- what is done
    def _mark(self, media, watched):
        from utils import watch_later as wl
        wl.mark_seen_elsewhere(media["id"], watched)
        self.show_steps(self.steps, wo.states(self.steps, wl.entries(), self.download_dir, self.running,
                                              wl.seen_elsewhere()))

    def _chose(self, media, said):
        self.chosen = (media, said)
        self.accept()

    def done(self, code):
        th = self._thread
        if th is not None:
            th.requestInterruption()
            for signal in (th.found, th.failed, th.poster):
                try:
                    signal.disconnect()
                except TypeError:
                    pass
        super().done(code)


_RUNNING = set()


def keep(th):
    """Hold a thread until it ends: a window closed while AniList is slow leaves it running."""
    _RUNNING.add(th)
    th.finished.connect(lambda: _RUNNING.discard(th))


def running_threads():
    """For the app's exit: the threads still out."""
    return [th for th in _RUNNING if th.isRunning()]


def show_watch_order(window, entry):
    """Open the window for a Library or Watchlist entry and do what was pressed."""
    from ui.watch_later_tab import _download_dir
    dlg = WatchOrderDialog(entry, _download_dir(), window, running_ids(window))
    dlg.exec()
    chosen = dlg.chosen
    dlg.deleteLater()
    if chosen:
        act(window, *chosen)


def act(window, media, said):
    """Play an entry of the order, or put it in the Downloader."""
    from utils import watch_later as wl
    from ui.watch_later_tab import _download_dir
    entry = wl.find(said["url"]) if said.get("url") else None
    part = said.get("part")
    held = entry is not None and part is not None and part < len(entry.get("parts") or [])
    if said["state"] in (wo.READY, wo.GOING) and held:
        files = wl.playlist_from(entry, part, said["ep"], _download_dir())
        try:
            from utils.mpvnet import open_videos
            open_videos(files)
        except Exception as e:
            InfoBar.warning("Playback Error", f"Couldn't play it: {e}", position=InfoBarPosition.TOP,
                            duration=4000, parent=window)
            return
        if entry.get("status") == wl.LATER:
            wl.set_status(entry["url"], wl.WATCHING)
        return
    library = getattr(window, "watch_later_interface", None)
    if held and library is not None and (entry["parts"][part].get("template") or wl.torrent_only(entry)):
        library.download(entry, part)                    # its own page or profile, as its row does
        return
    window.open_tab("search_interface")
    window.search_interface.download_anilist(media)
