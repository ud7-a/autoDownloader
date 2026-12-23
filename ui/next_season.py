"""After a season is finished: offer the next one, or pin the anime on Anime news.

The Library moves an anime to Completed when its last episode is watched and the
season is over, and marks it to be looked at (utils/watch_later.next_season_due).
NextSeason, owned by the window, looks every few seconds; when the user isn't
busy (no download running, mpv.net closed, no dialog open, the window on screen)
it asks AniList about the oldest one in the background (core/next_season.resolve):

  * the next season (or the film or special before it) is out: "Start
    watching" puts it in the Downloader, the way
    Download on its Search result does (torrents first, then the sites); "Not
    now" leaves it;
  * no next season out yet: the anime is pinned at the top of Anime news under
    "Waiting for next season", with a note saying so;
  * the next season is already in the Downloader or the Library: nothing.

Each finished anime is asked about once. AniList not answering tries again later.

The Library reads mpv.net's progress log only while it is on screen, so each
look first reads whatever mpv.net added to it (read_progress): a season finished
with another tab open is noticed as mpv.net closes, not at the next visit to
the Library.
"""
import os
import time

from PyQt6.QtCore import QObject, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout

from qfluentwidgets import InfoBar, InfoBarPosition, MessageBoxBase, PushButton

from ui import theme as t
from ui.name_select import selectable

POLL_MS = 15 * 1000               # how often finished anime are looked for
RETRY_SECONDS = 30 * 60           # AniList didn't answer: asked again after this
POSTER_W, POSTER_H = 104, 148


def _download(url, timeout=10):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "AutoEpisodesDownloader"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


class LookupThread(QThread):
    """core/next_season.resolve for one Library entry, and the next season's
    cover when it is out."""
    done = pyqtSignal(dict, dict, object)        # entry, answer, cover (QImage or None)
    failed = pyqtSignal(dict, str)               # entry, why

    def __init__(self, entry, resolve=None, download=_download):
        super().__init__()
        self.entry = entry
        self._resolve = resolve
        self._download = download

    def run(self):
        from core import next_season as ns
        from utils import anime_news, watch_later as wl
        from utils.config import config_lock, sites_data
        try:
            record = anime_news.load()["shows"].get(self.entry.get("url"))
            with config_lock:
                profiles = dict(sites_data)
            answer = (self._resolve or ns.resolve)(self.entry, record, profiles, wl.entries(),
                                                        elsewhere=wl.seen_elsewhere())
        except Exception as e:
            self.failed.emit(self.entry, str(e))
            return
        cover = None
        media = answer.get("media") or {}
        address = (media.get("coverImage") or {}).get("extraLarge") or (media.get("coverImage") or {}).get("large")
        if answer.get("others"):                 # two posters to choose from: ui/watch_order's own
            from ui.watch_order import load_covers
            load_covers([media, *answer["others"]], lambda *_: None)
            address = ""
        if answer.get("kind") == ns.OUT and address:
            try:
                image = QImage.fromData(self._download(address))
                cover = None if image.isNull() else image
            except Exception:
                cover = None
        self.done.emit(self.entry, answer, cover)


def season_words(entry_title, media, episodes, before=None, others=()):
    """(heading, body) for the dialog."""
    from core import watch_order as wo
    from core.anilist_search import result
    name = result(media)["title"]
    where = f" It takes place before {result(before)['title']}." if before else ""
    if others:
        return ("What comes next was told twice",
                f"You finished {entry_title}. These tell the same story, so one of them is enough.")
    if (media or {}).get("format") not in wo.SERIES:
        film = media.get("format") == "MOVIE"
        about = wo.kind_words(media).partition(", ")[2]
        return ("A film comes next" if film else "A special comes next",
                f"You finished {entry_title}. {name} is part of the same story{f' ({about})' if about else ''}.{where}")
    if episodes is None:
        count = "is airing"
    elif (media or {}).get("status") == "RELEASING":
        count = f"is airing, {episodes} episode{'s' if episodes != 1 else ''} out so far"
    else:
        count = f"is out, all {episodes} episode{'s' if episodes != 1 else ''}"
    return ("The next season is out",
            f"You finished {entry_title}. {name} {count}.{where}")


class NextSeasonDialog(MessageBoxBase):
    """The next season of an anime just finished is out: start it?"""

    def __init__(self, entry_title, media, episodes, cover=None, parent=None, before=None, others=()):
        super().__init__(parent)
        heading, body = season_words(entry_title, media, episodes, before, others)
        from core.anilist_search import result
        self._names = [entry_title, *(result(m)["title"] for m in (media, before) if m)]
        self._media, self.versions = media, None
        if others:
            self._choice(heading, body, [[m] for m in (media, *others)])
            return
        row = QHBoxLayout()
        row.setSpacing(22)
        poster = QLabel()
        poster.setFixedSize(POSTER_W, POSTER_H)
        if cover is not None and not cover.isNull():
            from ui.styles import rounded_from_image
            poster.setPixmap(rounded_from_image(cover, POSTER_W, POSTER_H, 12))
        else:
            from ui.styles import placeholder_poster
            poster.setPixmap(placeholder_poster(POSTER_W, POSTER_H, 12))
        poster.setStyleSheet("background: transparent;")
        row.addWidget(poster, 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(10)
        self.heading = t.label(heading, 24, 800)
        text.addWidget(self.heading)
        self.body = selectable(t.label(body, 15, 400, t.TEXT, wrap=True), self._names)
        text.addWidget(self.body)
        comes = "It comes" if media.get("format") == "MOVIE" else "Its episodes come"
        self.how = t.label("Start watching puts it in the Downloader as an anime of its own, "
                           f"in its own folder. {comes} from a torrent first, the "
                           "website as a backup.", 14, 400, t.MUTED, wrap=True)
        text.addWidget(self.how)
        text.addStretch(1)
        row.addLayout(text, 1)
        self.viewLayout.addLayout(row)
        self._finish()

    def _finish(self):
        self.widget.setMinimumWidth(560)
        self.yesButton.setText("Start watching")
        self.cancelButton.setText("Not now")

    def _choice(self, heading, body, versions):
        """A story told twice: both, the newer one chosen (ui/watch_order.Versions)."""
        from ui import watch_order
        self.heading = t.label(heading, 24, 800)
        self.body = selectable(t.label(body, 15, 400, t.TEXT, wrap=True), self._names)
        self.viewLayout.addWidget(self.heading)
        self.viewLayout.addWidget(self.body)
        self.versions = watch_order.Versions(versions, level="RAISED")
        for line in self.versions.lines():
            image = watch_order._COVERS.get(line.url)
            if image is not None:
                line.set_cover(image)
        self.viewLayout.addWidget(self.versions)
        self.how = t.label("Start watching puts the one you chose in the Downloader, in its own folder.",
                           14, 400, t.MUTED, wrap=True)
        self.viewLayout.addWidget(self.how)
        self._finish()

    def chosen(self):
        """The AniList record to start."""
        return self.versions.chosen()[0] if self.versions is not None else self._media


class NextSeason(QObject):
    """Looks for anime just finished and acts on each (see the module's text).
    `window`: the AppWindow (its tabs, its busy flags)."""

    def __init__(self, window, resolve=None, is_busy=None, progress_log=None):
        super().__init__(window)
        self.window = window
        self._resolve = resolve
        self._is_busy = is_busy
        self._progress_log = progress_log    # () -> mpv.net's progress log path, "" when none
        self._found_log = None               # the path found by the default look-up
        self._log_size = None                # its size when last read
        self._thread = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poke)

    def start(self, first_ms=5000):
        QTimer.singleShot(first_ms, self.poke)
        self.timer.start(POLL_MS)

    def stop_threads(self):
        th = self._thread
        return [th] if th is not None and th.isRunning() else []

    # ---- when
    def busy(self):
        """Not now: a download running, a dialog open, mpv.net playing (the last
        episode's credits), or the window not on screen."""
        if self._is_busy is not None:
            return self._is_busy()
        w = self.window
        if not w.isVisible() or w.isMinimized():
            return True
        if getattr(w, "_download_running", False) or getattr(w, "_update_busy", False) \
                or getattr(w, "_remote_start", False):
            return True
        from PyQt6.QtWidgets import QApplication
        if QApplication.activeModalWidget() is not None:
            return True
        if any(d.isVisible() for d in w.findChildren(MessageBoxBase)):
            return True
        from utils import mpvnet
        return mpvnet.is_running()

    def log_path(self):
        """mpv.net's progress log: the Library's once it has looked, else found
        here once per run (a registry walk: never on every tick); "" without
        mpv.net."""
        if self._progress_log is not None:
            return self._progress_log()
        lib = getattr(self.window, "watch_later_interface", None)
        if getattr(lib, "_log_path", ""):
            return lib._log_path
        if self._found_log is None:
            self._found_log = ""
            if os.environ.get("AED_NO_MPVNET_LOOKUP"):        # tests: never the real mpv.net
                return ""
            try:
                if lib is not None:
                    # The Library's own look-up: it also puts the progress
                    # script in, as a visit to the tab does.
                    lib._mpv_config_dir()
                    self._found_log = lib._log_path
                else:
                    from utils.mpvnet import PROGRESS_LOG, config_dir, find_mpvnet
                    exe = find_mpvnet()[0]
                    if exe:
                        self._found_log = os.path.join(config_dir(exe), PROGRESS_LOG)
            except Exception:
                pass
        return self._found_log

    def read_progress(self):
        """Fold in what mpv.net logged since the last look, when the log grew:
        through the Library (which also runs its automatic clean-up and, when on
        screen, redraws), or straight into the Library's file before it exists."""
        path = self.log_path()
        if not path:
            return
        try:
            size = os.path.getsize(path)
        except OSError:
            return
        if size == self._log_size:
            return
        self._log_size = size
        lib = getattr(self.window, "watch_later_interface", None)
        try:
            if lib is not None and getattr(lib, "_log_path", "") == path:
                lib._poll_progress(refresh=lib.isVisible())
            else:
                from utils import watch_later as wl
                wl.ingest_log(path)
        except Exception:
            pass

    def poke(self):
        if self._thread is not None:
            return
        self.read_progress()
        from utils import watch_later as wl
        due = wl.next_season_due()
        if not due or self.busy():
            return
        th = LookupThread(due[0], resolve=self._resolve)
        th.done.connect(self._answered)
        th.failed.connect(self._failed)
        th.finished.connect(self._ended)
        self._thread = th
        th.start()

    def _ended(self):
        th, self._thread = self._thread, None
        if th is not None:
            th.deleteLater()

    # ---- what
    def _failed(self, entry, _why):
        from utils import watch_later as wl
        wl.next_season_done(entry["url"], retry_at=time.time() + RETRY_SECONDS)

    def _answered(self, entry, answer, cover):
        from core import next_season as ns
        from utils import watch_later as wl
        kind = answer.get("kind")
        if kind == ns.OUT and self.busy():
            return               # busy since it was asked: offered on a later look
        wl.next_season_done(entry["url"])
        if kind == ns.OUT:
            self.offer(entry, answer, cover)
        elif kind == ns.NOT_OUT:
            self.pin(entry, answer)

    def offer(self, entry, answer, cover=None):
        dlg = NextSeasonDialog(entry.get("title") or "this anime", answer["media"], answer.get("episodes"),
                               cover, self.window, answer.get("before"), answer.get("others") or ())
        start = bool(dlg.exec())
        media = dlg.chosen() if start and answer.get("others") else answer["media"]
        dlg.deleteLater()
        if start:
            self.start_watching(media)
        return start

    def start_watching(self, media):
        """Into the Downloader, as Download on its Search result: Search shows
        what it's doing, then opens it in the Downloader."""
        w = self.window
        w.open_tab("search_interface")
        w.search_interface.download_anilist(media)

    def pin(self, entry, answer):
        from utils import anime_news
        title = entry.get("title") or "This anime"
        try:
            anime_news.pin(entry["url"], answer.get("after"))
        except anime_news.NewsError:
            return
        if getattr(self.window, "news_interface", None) is not None:
            self.window.news_interface.refresh()
        coming = answer.get("coming") or {}
        if coming.get("status") == "NOT_YET_RELEASED":
            what = "A film that continues it" if coming.get("format") == "MOVIE" else "Its next season"
            text = f"{what} is announced but not out yet. {title} waits at the top of Anime news until it is."
        else:
            text = f"No next season of {title} yet. It waits at the top of Anime news until one is out."
        bar = InfoBar.info("Finished", text, isClosable=True, position=InfoBarPosition.TOP,
                           duration=10000, parent=self.window)
        button = PushButton("Show")
        button.setCursor(Qt.CursorShape.PointingHandCursor)

        def show():
            bar.close()
            self.window.open_tab("news_interface")
        button.clicked.connect(show)
        bar.addWidget(button)
        return bar
