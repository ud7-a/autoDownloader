"""Following a later season, adding it to the Library, or downloading it from
Search: start from the first one?

Search takes exactly the season picked. When it isn't the story's first, and
the seasons before it weren't watched (core/watch_order.skipped), the Watch
order window opens and asks (ui/watch_order.WatchOrderDialog, following=...):

  * "Follow the first season instead": that one goes on the Watchlist, with its
    episodes there to download, and only then is the later season taken off --
    with no torrent and no site for the first one, the later one stays. "Add"
    and "Download the first season instead" do the same in the Library and the
    Downloader;
  * "I've watched them": they are marked as watched, as the window's own ticks
    do, and aren't asked about again. A show added from AniList lists all its
    seasons in the Library, and starts at the first: theirs are ticked there;
  * closing it changes nothing.

AniList is asked in the background, once the season is followed, added or in the
Downloader. No answer, or a show it doesn't know: nothing opens. Nor does it for
a season whose download began meanwhile.
"""
import time

from PyQt6.QtCore import QObject, QTimer
from PyQt6.QtWidgets import QApplication

from qfluentwidgets import InfoBar, InfoBarPosition, MessageBoxBase

from core import watch_order as wo

RETRY_MS, TRIES = 750, 80           # another window is open: waits up to a minute
READ_TRIES = 8                      # AniList is slow to list a Library show's seasons: asks without them
GIVE_UP = 10 * 60                   # s the first season has to be found on a site or torrent


class FollowStart(QObject):
    """`window`: the AppWindow. `thread`: tests; what asks for the order."""

    def __init__(self, window, thread=None):
        super().__init__(window)
        self.window, self._make = window, thread
        # ("follow", "later" or "download", AniList id being taken) -> (when, episodes out, later entry, its id)
        self._swaps = {}

    # ---- is there anything to ask
    def look(self, entry, action="follow"):
        """`entry` was just followed (on the Watchlist, or in Anime news), or
        added to the Library ("later"), or is a show Search just put in the
        Downloader ("download"; its title is the profile's name)."""
        from ui import watch_order as ui
        from ui.watch_later_tab import _download_dir
        entry = dict(entry)
        th = self._make(entry) if self._make else ui.OrderThread(entry, _download_dir(), ui.running_ids(self.window),
                                                                 covers=False)
        th.found.connect(lambda steps, said: self._found(entry, th.aid, steps, said, action))
        ui.keep(th)
        th.start()

    def _found(self, entry, aid, steps, said, action="follow"):
        now = self.kept(entry, aid, action) or {}
        if wo.skipped(steps, said, aid, self.have(aid), now.get("url") if action == "later" else None):
            self._offer(entry, aid, steps, action)

    @staticmethod
    def have(aid):
        """The AniList ids followed or in the Downloader, but this one."""
        from core.anilist_search import anilist_of
        from utils.config import config_lock, get_watchlist, sites_data
        with config_lock:
            profiles = [d for d in sites_data.values() if isinstance(d, dict) and not d.get("_transient")]
        return {anilist_of(e) for e in [*get_watchlist(), *profiles]} - {None, aid}

    def busy(self):
        w = self.window
        return (not w.isVisible() or w.isMinimized() or QApplication.activeModalWidget() is not None
                or QApplication.activePopupWidget() is not None
                or any(d.isVisible() for d in w.findChildren(MessageBoxBase)))

    def reading(self, entry):
        """Is the Library still reading this entry's seasons? What is ticked
        there waits for them."""
        library = getattr(self.window, "watch_later_interface", None)
        return not entry.get("parts") and bool(getattr(library, "_threads", None))

    def _wait(self, entry, action, tries):
        """Not yet: another window is open, or the seasons are still being read.
        AniList's are ticked when they come (watch_later.set_parts), so they are
        waited for a few seconds only; a site's don't say which season they are."""
        if self.busy():
            return True
        from utils.watch_later import torrent_only
        return (action == "later" and self.reading(entry)
                and not (torrent_only(entry) and tries <= TRIES - READ_TRIES))

    def _to_start(self, name, aid):
        """Is profile `name` in the Downloader, its download not begun?"""
        from utils.config import config_lock, sites_data
        with config_lock:
            data = sites_data.get(name)
            there = isinstance(data, dict) and not data.get("_transient") and data.get("anilist_id") == aid
        return there and not self.window.profile_in_use(name)

    def kept(self, entry, aid, action="follow"):
        """The entry `entry` is now (its site may have been found since), or None."""
        from core.anilist_search import anilist_of
        if action == "later":
            from utils import watch_later as wl
            return wl.find(entry["url"])                 # under its older address too
        if action == "download":
            return entry if self._to_start(entry["title"], aid) else None
        from utils import anime_news
        from utils.config import get_watchlist
        if anime_news.is_followed(entry["url"]):
            return next((e for e in anime_news.followed() if e["url"] == entry["url"]), None)
        return next((w for w in get_watchlist() if w.get("url") == entry["url"] or aid and anilist_of(w) == aid), None)

    def _offer(self, entry, aid, steps, action="follow", tries=TRIES):
        now = self.kept(entry, aid, action)
        if now is None:
            return                                       # taken out again
        if self._wait(now, action, tries):
            if tries:
                QTimer.singleShot(RETRY_MS, lambda: self._offer(entry, aid, steps, action, tries - 1))
            return
        self.ask(entry, aid, steps, action)

    def ask(self, entry, aid, steps, action="follow"):
        from ui import watch_order as ui
        from ui.watch_later_tab import _download_dir
        folder, running = _download_dir(), ui.running_ids(self.window)
        dlg = ui.WatchOrderDialog(entry, folder, self.window, running, following=aid, have=self.have(aid),
                                  action=action,
                                  thread=lambda: ui.OrderThread(entry, folder, running, order=steps))
        dlg.exec()
        chosen, instead, seen = dlg.chosen, dlg.instead, dlg.seen
        said = dlg.states() if seen else {}              # its seasons may have come meanwhile
        dlg.deleteLater()
        if action == "later":
            self._show_library()                         # what was ticked in the window
        if instead:
            self.take_instead(instead, entry, aid, action)
        elif seen:
            self.mark_watched(seen, said)
        elif chosen:
            ui.act(self.window, *chosen)

    def _show_library(self):
        library = getattr(self.window, "watch_later_interface", None)
        if library is not None:
            library.refresh()

    # ---- the answers
    def mark_watched(self, entries, said):
        from ui.styles import show_undo
        from ui.watch_order import mark_seen
        mark_seen(entries, said)
        self._show_library()

        def undo():
            mark_seen(entries, said, False)
            self._show_library()
        show_undo(self.window, "Marked the season before it as watched." if len(entries) == 1
                  else f"Marked the {len(entries)} seasons before it as watched.", undo)

    def take_instead(self, media, entry, aid, action="follow"):
        """Follow `media`, add it or put it in the Downloader; `entry` goes once
        that worked (took_over)."""
        from core.anilist_search import episodes_out
        from ui import watch_order as ui
        self._swaps[action, media["id"]] = (time.monotonic(), episodes_out(media) or 0, entry, aid)
        if action == "download":
            self.window.open_tab("search_interface")     # it shows the looking, and what went wrong
            self.window.search_interface.download_anilist(media)
            return
        self.window.search_interface.take_anilist(media, action, ui._COVERS.get(ui.cover_url(media)) or "")

    def _swap(self, action, url, replaces):
        from core.anilist_search import anilist_id_of
        key = action, anilist_id_of(url) or anilist_id_of(replaces)
        swap = self._swaps.get(key)
        return (key, swap) if swap and time.monotonic() - swap[0] < GIVE_UP else (key, None)

    def episodes_waiting(self, url, replaces=""):
        """How many episodes are out of a show now being followed in place of a
        later season, or None when it is followed for itself."""
        swap = self._swap("follow", url, replaces)[1]
        return swap and swap[1]

    def took_over(self, action, url, replaces=""):
        """The show is on the Watchlist, in the Library or the Downloader. Taken in
        place of a later season: that one goes. False when it was taken for itself."""
        key, swap = self._swap(action, url, replaces)
        self._swaps.pop(key, None)
        if swap is None:
            return False
        from utils import anime_news
        _when, _out, entry, aid = swap
        now = self.kept(entry, aid, action)
        if now is None:
            return True
        if action == "later":
            self.window.watch_later_interface.on_remove(now["url"])        # says so, with Undo
            return True
        if action == "download":
            self.window.manager_interface.remove_profile(
                now["title"], f"Removed {now['title']} from the Downloader.")
            return True
        if anime_news.is_followed(now["url"]):
            anime_news.unfollow(now["url"])
            self.window.news_interface.refresh()
            InfoBar.info("Stopped following", now.get("title") or "", position=InfoBarPosition.TOP, duration=4000,
                         parent=self.window)
        else:
            self.window.watchlist_interface.remove_one(now["url"])         # says so, with Undo
        if aid:
            self.window.search_interface.unmark_followed(aid)
        return True
