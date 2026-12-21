"""The Library's background work: a show's seasons from AniList, and posters
for entries that have none. Moved out of ui/watch_later_tab.py."""
from PyQt6.QtCore import Qt, QThread, pyqtSignal

from utils import watch_later as wl
from utils.app_log import get as _get_log

_log = _get_log(__name__)          # app.log (utils/app_log.py)


class AniListEpisodesThread(QThread):
    """The episodes out of a show no site has (its Library address is its AniList
    page): every season of it, as AniList chains them (core/anilist_link.
    season_chain) -- one row per show -- each with its count, its AniList id and
    the names torrents are searched by. Same signals as AnimeDetailsThread,
    which reads a site's page."""
    # [{"label", "template": "", "max_ep", "first_ep", "names", "anilist_id", "season"}]
    finished = pyqtSignal(list)
    error = pyqtSignal(str)

    def __init__(self, url, media_of=None):
        super().__init__()
        self.url = url
        self.media_of = media_of        # tests: anilist id -> AniList's record (with relations)

    def run(self):
        from core import anilist_link, anilist_search as al
        try:
            chain = anilist_link.season_chain(al.anilist_id_of(self.url), media_of=self.media_of,
                                              gap=0 if self.media_of else 0.7)
        except al.SearchError as e:
            self.error.emit(str(e))
            return
        except Exception as e:                       # utils.anime_news.NewsError: unreachable
            self.error.emit(al._problem(e))
            return
        if not chain:
            self.error.emit("AniList doesn't have this show anymore.")
            return
        if not self.isInterruptionRequested():
            self.finished.emit(anilist_link.season_parts(chain))


class PosterThread(QThread):
    """Find posters for Library entries that have none (anime imported from the
    download folder or from saved profiles), one at a time, in the background.

    Uses the Search tab's own search, run inside this thread: its results and
    covers arrive through direct connections, so no browser or network object is
    shared with the GUI thread.
    """
    updated = pyqtSignal()
    # A folder-only anime got its page: look its episodes up, so it can download.
    linked = pyqtSignal(str)

    def __init__(self, entries):
        super().__init__()
        self.entries = entries

    def _search(self, query, search_url, title, template):
        """(the result that is this anime or None, its cover or None). Only that
        result's cover is fetched -- not the 60 a search page would load."""
        from ui.search_tab import AnimeSearchThread
        from utils.library_scan import match_result
        found, covers = [], {}
        th = AnimeSearchThread(query, search_url)
        # run() below happens on this thread, so th's own interruption flag is
        # never set; closing the app has to reach its cover loop through ours.
        th.isInterruptionRequested = self.isInterruptionRequested

        def on_results(results):
            match = match_result(title, template, results)
            found.append(match)
            th.cover_links = {match["link"]} if match else set()

        direct = Qt.ConnectionType.DirectConnection
        th.finished.connect(on_results, direct)
        th.cover_loaded.connect(lambda link, img: covers.__setitem__(link, img), direct)
        th.error.connect(lambda _m: None, direct)
        th.run()                       # synchronously, on this thread
        match = found[0] if found else None
        return match, (covers.get(match["link"]) if match else None)

    def _anilist_cover(self, entry):
        """The stored poster of a show no site has, from AniList; "" if none."""
        from PyQt6.QtGui import QImage
        from core import anilist_search as al
        from ui.watchlist_tab import _persist_cover
        try:
            cover = al.media(al.anilist_id_of(entry["url"])).get("coverImage") or {}
            link = cover.get("extraLarge") or cover.get("large")
            img = QImage()
            if not link or not img.loadFromData(al._request(link, timeout=8)):
                return ""
        except Exception as e:
            _log.info("No AniList poster for %s: %s", entry.get("title"), e)
            return ""
        return _persist_cover(entry["url"], img)

    def run(self):
        from ui.search_tab import SUPPORTED_SITES, site_of, extract_domain
        from ui.watchlist_tab import _persist_cover
        from utils.library_scan import query_variants
        for entry in self.entries:
            if self.isInterruptionRequested():
                return
            if wl.torrent_only(entry):
                # A show no site has: its AniList poster.
                path = self._anilist_cover(entry)
                wl.set_poster(entry["url"], path)
                if path:
                    self.updated.emit()
                continue
            template = next((p.get("template") for p in entry.get("parts", [])
                             if p.get("template")), "")
            known = site_of(extract_domain(template)) if template else ""
            sites = [d for d in SUPPORTED_SITES if site_of(d) == known] or list(SUPPORTED_SITES)
            found = cover = None
            domain = ""
            try:
                for domain in sites:
                    for query in query_variants(entry.get("title")):
                        if self.isInterruptionRequested():
                            return
                        found, cover = self._search(query, SUPPORTED_SITES[domain],
                                                    entry.get("title"), template)
                        if found:
                            break
                    if found:
                        break
            except Exception:
                _log.exception("Looking for %s's poster failed", entry.get("title"))
                found = None
            if self.isInterruptionRequested():
                return
            path = _persist_cover(found["link"], cover) if (found and cover is not None) else ""
            new_url = wl.set_poster(entry["url"], path, found["link"] if found else "",
                                    domain if found else "")
            if found:                  # nothing on screen changes for a miss
                self.updated.emit()
            if new_url != entry["url"] and not template:
                self.linked.emit(new_url)
