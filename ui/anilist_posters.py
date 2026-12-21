"""Search's AniList side: the posters (fetched over kept-open connections, kept
on disk) and the pages it shows before you type (a season's anime, the top
anime). Split out of ui/search_tab.py, which uses its threads."""
import os
import tempfile
import threading

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from utils.app_log import get as _get_log

_log = _get_log(__name__)          # app.log (utils/app_log.py)


def _prune_cover_cache(cache_dir, max_files=800):
    """Keep the cover cache bounded -- drop the oldest files beyond max_files.

    Uses scandir so the is-file check and mtime come from the directory entry that
    was already read, instead of two extra stat() syscalls per cached cover.
    """
    try:
        with os.scandir(cache_dir) as it:
            files = [(e.stat().st_mtime, e.path) for e in it if e.is_file()]
        if len(files) <= max_files:
            return
        files.sort(key=lambda t: t[0])
        for _mtime, path in files[:len(files) - max_files]:
            try: os.remove(path)
            except Exception: pass
    except Exception:
        pass


def _covers_cache_dir():
    d = os.path.join(tempfile.gettempdir(), "AnimeSearchCovers")
    os.makedirs(d, exist_ok=True)
    return d


def core_start_words(media):
    from core.anilist_search import start_words
    return start_words(media)


def browse_heading(key, now_key):
    """(heading, what it is) over a browse page: the season airing now, one
    before it, one to come, or the top anime."""
    from core import anilist_search as al
    if key == al.TOP:
        return "Top anime", "Highest rated on AniList"
    season, _, year = str(key).partition("-")
    label = al.season_label(season, year)
    order = lambda k: int(k.partition("-")[2] or 0) * 4 + al.SEASONS.index(k.partition("-")[0])  # noqa: E731
    try:
        later = order(key) > order(now_key)
        same = key == now_key
    except ValueError:
        later = same = False
    if same:
        return "Airing now", f"{label}, most watched first"
    if later:
        return f"Coming in {label}", "Most anticipated first"
    return label, "Most watched first"


COVER_TIMEOUT = 8   # seconds for one AniList poster
COVER_WORKERS = 8   # posters fetched at once


# Posters come from one CDN host, a page of 24 at a time: each worker keeps its
# HTTPS connection open between them (and between pages), which halves a cold
# page's wait -- most of a poster's 0.3 s was the TLS handshake (2026-12-21:
# 24 posters 1.29 s with a new connection each, 0.72 s kept open).
_cover_conns = threading.local()
_cover_pool = []


def _shared_cover_pool():
    """The poster workers, kept for the app's life so their connections are."""
    if not _cover_pool:
        from concurrent.futures import ThreadPoolExecutor
        _cover_pool.append(ThreadPoolExecutor(max_workers=COVER_WORKERS, thread_name_prefix="covers"))
    return _cover_pool[0]


def _cover_bytes(url, timeout=COVER_TIMEOUT):
    """A poster's bytes, on this worker's open connection to its host. Anything
    else than a plain 200 (a redirect, an error) goes through the app's usual
    request, which follows redirects and says what went wrong."""
    import http.client
    from urllib.parse import urlsplit
    from core.anilist_search import _request
    from utils.config import APP_VERSION
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.netloc:
        return _request(url, timeout=timeout)
    conns = getattr(_cover_conns, "by_host", None)
    if conns is None:
        conns = _cover_conns.by_host = {}
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    while True:
        conn = conns.get(parts.netloc)
        fresh = conn is None
        if fresh:
            conn = conns[parts.netloc] = http.client.HTTPSConnection(parts.netloc, timeout=timeout)
        try:
            conn.timeout = timeout
            conn.request("GET", path, headers={"User-Agent": f"AutoEpisodesDownloader/{APP_VERSION}",
                                               "Accept": "image/*"})
            resp = conn.getresponse()
            data = resp.read()
        except (OSError, http.client.HTTPException):
            conn.close()
            conns.pop(parts.netloc, None)
            if fresh:
                raise
            continue                  # the server closed a kept connection: once on a new one
        if resp.status == 200:
            return data
        return _request(url, timeout=timeout)


def cached_cover(url, cache_dir, fetch=None, scale_to=(400, 560), stop=None, keep_only=False):
    """The poster at `url` as a QImage scaled to `scale_to`, from `cache_dir`
    when it is there, else fetched (`fetch(url, timeout=)`) and kept. None when
    it can't be had, or `stop()` says it's no longer wanted. `keep_only`: only
    see it's kept (True), without reading one already there."""
    import hashlib
    from PyQt6.QtGui import QImage
    path = os.path.join(cache_dir, "al-" + hashlib.md5(url.encode("utf-8")).hexdigest()[:16] + ".img")
    img = QImage()
    if keep_only and os.path.exists(path):
        return True
    if os.path.exists(path) and img.load(path) and not img.isNull():
        return img
    if stop is not None and stop():
        return None
    try:
        # A bounded wait: closing the app waits for the posters being fetched.
        data = (fetch or _cover_bytes)(url, timeout=COVER_TIMEOUT)
    except Exception as e:
        _log.info("A poster didn't load (%s): %s", url, e)
        return None
    if not img.loadFromData(data) or img.isNull():
        return None
    img = img.scaled(*scale_to, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                     Qt.TransformationMode.SmoothTransformation)
    # Written whole, then put in place: a page reading it meanwhile never
    # gets half a file (the warm-up below fetches the same posters).
    part = f"{path}.{threading.get_ident()}.part"
    try:
        if img.save(part, "JPEG", 88):
            os.replace(part, path)
    except OSError:
        pass
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass
    return img


class AniListSearchThread(QThread):
    """The Search tab's search (core/anilist_search.py): results first, then the
    posters, each downloaded, decoded and scaled here -- the GUI thread only
    paints them -- and cached like the sites' covers."""
    finished = pyqtSignal(list, bool)       # (results, more pages)
    error = pyqtSignal(str)
    cover_loaded = pyqtSignal(str, object)  # (link, QImage)
    posters_done = pyqtSignal()             # every poster of the page tried

    # Twice the card's 200 x 280, for sharp posters on high-DPI screens.
    COVER_PX = (400, 560)

    def __init__(self, query, page=1, request=None):
        super().__init__()
        self.query, self.page, self.request = query, page, request

    def _cover(self, url, cache_dir):
        return cached_cover(url, cache_dir, self.request, self.COVER_PX, self.isInterruptionRequested)

    def _fetch(self):
        from core import anilist_search
        return anilist_search.search(self.query, self.page, self.request)

    def run(self):
        from concurrent.futures import ThreadPoolExecutor, as_completed
        from core import anilist_search
        try:
            results, more = self._fetch()
        except anilist_search.SearchError as e:
            self.error.emit(str(e))
            return
        if self.isInterruptionRequested():
            return
        self.finished.emit(results, more)
        wanted = [r for r in results if r["cover_url"]]
        if not wanted:
            return
        cache_dir = _covers_cache_dir()
        _prune_cover_cache(cache_dir)
        # A test's own request: a pool of its own, gone when the page is.
        own = ThreadPoolExecutor(max_workers=COVER_WORKERS) if self.request else None
        pool = own or _shared_cover_pool()
        jobs = {pool.submit(self._cover, r["cover_url"], cache_dir): r for r in wanted}
        try:
            for job in as_completed(jobs):
                if self.isInterruptionRequested():
                    return
                img = job.result()
                if img is not None:
                    self.cover_loaded.emit(jobs[job]["link"], img)
            if not self.isInterruptionRequested():
                self.posters_done.emit()
        finally:
            # Leaving a page drops the posters not started yet, and doesn't wait
            # for the ones under way (they check the interruption themselves).
            for job in jobs:
                job.cancel()
            if own is not None:
                own.shutdown(wait=False, cancel_futures=True)


class BrowseThread(AniListSearchThread):
    """A page of what Search shows before you type (core/anilist_search.browse):
    a season's anime or the top anime, kept for a while beside the posters."""

    def __init__(self, key, page=1, request=None):
        super().__init__("", page, request)
        self.key = key

    def _fetch(self):
        from core import anilist_search
        return anilist_search.browse(self.key, self.page, self.request, cache_dir=_covers_cache_dir())


class BrowseWarmThread(QThread):
    """Fetches browse pages and their posters ahead, into the same caches, so a
    tab opens from disk: the season airing now a little after start-up, the
    other tabs once the one on screen has its posters. Four posters at a time,
    behind the page on screen; a page shown meanwhile stops it."""

    WORKERS = 4

    def __init__(self, keys, request=None):
        super().__init__()
        self.keys, self.request = list(keys), request

    def run(self):
        from concurrent.futures import ThreadPoolExecutor
        from core import anilist_search
        cache_dir = _covers_cache_dir()
        pool = ThreadPoolExecutor(max_workers=self.WORKERS, thread_name_prefix="covers-ahead")
        try:
            for key in self.keys:
                if self.isInterruptionRequested():
                    return
                try:
                    results, _more = anilist_search.browse(key, 1, self.request, cache_dir=cache_dir)
                except anilist_search.SearchError:
                    return                    # AniList unreachable: the tab says so when opened
                jobs = [pool.submit(cached_cover, r["cover_url"], cache_dir, self.request,
                                    AniListSearchThread.COVER_PX, self.isInterruptionRequested, True)
                        for r in results if r["cover_url"]]
                for job in jobs:
                    job.result()
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
