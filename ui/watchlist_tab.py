import os
import sys
import time
import hashlib
import shutil

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame

from qfluentwidgets import (PushButton, PrimaryPushButton, SimpleCardWidget, SmoothScrollArea,
                            ToolButton, InfoBar, InfoBarPosition,
                            IndeterminateProgressRing, MessageBoxBase, SubtitleLabel,
                            BodyLabel, CheckBox, SwitchButton)

from utils.config import (get_watchlist, remove_watch, update_watch, app_settings, APP_DIR,
                          cloud_register_and_sync, cloud_unsubscribe, save_config)
from ui import icons
from ui import theme as t
from ui.name_select import selectable
from ui.styles import rounded_pixmap, show_undo
from ui.search_tab import extract_domain, site_display_name, site_icon, is_movie_link


# Favicon size on a watchlist card. Sits next to the 11px site name, so it reads as
# part of that line rather than as a second poster.
SITE_BADGE_PX = 14


def _today_key():
    """Today as one of the schedule's canonical day keys."""
    from core.schedule import DAY_ORDER
    # DAY_ORDER starts on Saturday; Python's weekday() has Monday as 0.
    return DAY_ORDER[(time.localtime().tm_wday + 2) % 7]


def days_from_today(today):
    """The week's day keys starting at today: today, tomorrow, ... yesterday.

    The Watchlist used to list days in fixed schedule order (Saturday first), so on
    a Wednesday today's show sat third, under two days that had already passed.
    """
    from core.schedule import DAY_ORDER
    if today not in DAY_ORDER:
        return list(DAY_ORDER)
    i = DAY_ORDER.index(today)
    return list(DAY_ORDER[i:]) + list(DAY_ORDER[:i])


def display_title(title):
    """A title without the stray separator some sites leave on the end.

    witanime's search alt text for Bleach is "BLEACH: Sennen Kessen-hen -
    Kashin-tan -"; the trailing " -" is noise, not part of the name.
    """
    import re
    return re.sub(r"[\s\-–—:|·,]+$", "", (title or "").strip()) or (title or "")


def entries_airing_today(entries, today):
    """The watchlist entries the automatic check should look at.

    Anime with no release_day are included, not skipped. The day is filled in
    asynchronously by the schedule scrape, and on a first run no entry has one at all,
    so matching strictly on the day would quietly check nothing -- a failure that looks
    exactly like "no new episodes".

    A show checked on AniList is checked every time: its day is when it airs in Japan,
    and the torrent can come out after midnight here -- the next day, which the
    day match would have skipped for a week. Its check is one AniList request,
    and a torrent search only once an episode has aired.
    """
    return [w for w in (entries or [])
            if not w.get("release_day") or w.get("release_day") == today or on_anilist(w)]


# Sites the cloud service checks and announces on Discord by itself. animerco
# blocks requests from cloud servers, so its anime are still announced by the app.
CLOUD_CHECKED_SITES = ("witanime",)


def episodes_to_announce(entry, latest_max, cloud_on):
    """The episodes the app should post to Discord after a check: each new episode
    once, ever.

    The check runs every 30 minutes, and "new" (latest_max > seen_max) stays true
    until the episodes are downloaded from the Watchlist -- so announcing every
    "new" episode re-posted the same one every half hour. notified_max remembers
    what was already announced. With cloud notifications on, the cloud announces
    the sites it checks itself (with its download button), so the app stays quiet
    for those instead of posting a second copy."""
    seen = entry.get("seen_max")
    if seen is None:
        return []                                  # first check: just the baseline
    start = max(int(seen or 0), int(entry.get("notified_max") or 0))
    if latest_max <= start:
        return []
    where = (entry.get("domain") or entry.get("url") or "").lower()
    if cloud_on and any(site in where for site in CLOUD_CHECKED_SITES):
        return []
    return list(range(start + 1, latest_max + 1))


# Covers saved this session, kept decoded. A card built right after Follow would
# otherwise open the file that was written a moment earlier, on the GUI thread --
# and the first read of freshly written image bytes on Windows can take seconds
# (the same thing that froze the Search grid).
_saved_covers = {}


def _persist_cover(url, cover):
    """Store a cover in the durable Watchlist folder so it survives temp pruning.

    `cover` is a decoded QImage (what Search hands over now) or a path to a cached
    file. Returns the persistent path, or "" if there is nothing to store.
    """
    from PyQt6.QtGui import QImage
    if isinstance(cover, QImage):
        if cover.isNull():
            return ""
    elif not cover or not os.path.exists(cover):
        return ""
    try:
        dest_dir = os.path.join(APP_DIR, "watchlist_covers")
        os.makedirs(dest_dir, exist_ok=True)
        key = hashlib.md5(url.encode("utf-8", "replace")).hexdigest()[:16]
        dest = os.path.join(dest_dir, f"{key}.img")
        if isinstance(cover, QImage):
            if not cover.save(dest, "JPEG", 90):
                return ""
            _saved_covers[dest] = cover
        else:
            shutil.copy2(cover, dest)
        return dest
    except Exception:
        return ""


def _cover_is_missing(entry):
    c = (entry or {}).get("cover", "")
    return not c or not os.path.exists(c)


def _builtin_sound_path():
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, "assets", "finishingDownloadSound.wav")
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "assets", "finishingDownloadSound.wav")


_last_notify_sound_time = 0.0


def latest_found_on(url, latest_max, today=None):
    """{"latest_on": today} when a check finds a newer episode than the entry
    had: the week board dates missed episodes from it (ui/week_board.air_date)."""
    import datetime
    prev = next((w for w in get_watchlist() if w.get("url") == url), {})
    if latest_max and int(latest_max) > int(prev.get("latest_max") or 0):
        return {"latest_on": (today or datetime.date.today()).isoformat()}
    return {}


def seen_after_downloads(entry, downloaded):
    """seen_max moved past the episodes already on disk, however they got there
    (the Downloader, a torrent, by hand). Only across an unbroken run from the
    last one seen, as "Download new" and the episode picker count them, so an
    episode skipped in between stays new."""
    seen = entry.get("seen_max")
    latest = int(entry.get("latest_max") or 0)
    if seen is None or not latest:
        return seen
    seen = int(seen)
    while seen < latest and seen + 1 in downloaded:
        seen += 1
    return seen


def downloaded_episodes(entry, download_dir=None):
    """The episodes of a followed anime in the download folder: its profile's
    folder, and the one a Watchlist download names after the anime."""
    from utils import watch_later as wl
    from utils.config import sites_data, config_lock
    from utils.naming import safe_folder_name
    from ui.week_board import profile_for
    folder = download_dir if download_dir is not None else app_settings.get("download_dir", "")
    if not folder:
        return set()
    with config_lock:
        profiles = dict(sites_data)
    names = {safe_folder_name(entry.get("title") or "")}
    profile = profile_for(entry, profiles)
    if profile:
        names.add(safe_folder_name(profile))
    found = set()
    for name in names - {""}:
        found |= set(wl.episode_files(os.path.join(folder, name)))
    return found


def acknowledge_downloaded(entries=None, download_dir=None):
    """Mark as taken the new episodes that are already downloaded, so a show
    downloaded from the Downloader stops being "new" in the Watchlist (and
    isn't offered or announced again). Returns the urls that changed."""
    changed = []
    for entry in entries if entries is not None else get_watchlist():
        try:
            new_seen = seen_after_downloads(entry, downloaded_episodes(entry, download_dir))
        except Exception:
            continue                     # an unreadable folder: leave it as it was
        if new_seen is None or new_seen == entry.get("seen_max"):
            continue
        latest = int(entry.get("latest_max") or 0)
        update_watch(entry["url"], seen_max=new_seen, new_count=max(0, latest - new_seen),
                     notified_max=max(new_seen, int(entry.get("notified_max") or 0)))
        changed.append(entry["url"])
    return changed


def torrent_names(entry):
    """([names to search the torrent sites for], season) for a followed anime:
    its profile's names (core/torrent.show_names) when it has one, its title."""
    from core import right_show, torrent
    from core.anilist_search import anilist_of
    from utils.config import sites_data, config_lock
    from ui.week_board import profile_for
    title = entry.get("title") or ""
    with config_lock:
        profiles = dict(sites_data)
    profile = profile_for(entry, profiles)
    names, season = torrent.show_names(profile) if profile else ([], torrent.season_of(title))
    if title and title not in names:
        names.append(title)
    if not right_show.id_of(names):
        names = right_show.with_id(names, anilist_of(entry))
    return names, season


def torrent_latest(entry, site_max):
    """The newest episode out, counting torrents released before the website
    has the episode; `site_max` when there's none, or no way to ask."""
    try:
        from core import torrent
        names, season = torrent_names(entry)
        return torrent.newest_on_torrent(names, season, site_max) if names else site_max
    except Exception:
        return site_max                  # a torrent look-up never breaks the check


def is_torrent_only(entry):
    """A followed show no download site has (followed from Search by its AniList
    page): checked on AniList and the torrent sites, downloaded from torrents."""
    from core.anilist_search import anilist_id_of
    return anilist_id_of((entry or {}).get("url")) is not None


def on_anilist(entry):
    """A followed show checked through AniList and the torrent sites: one kept by
    its AniList page, or one on a site that was matched to its AniList entry
    (core/anilist_link.py). Its site, if it has one, is the fallback."""
    from core.anilist_search import anilist_of
    return anilist_of(entry) is not None


def has_site(entry):
    """A followed show with a download site's page (not only its AniList page)."""
    url = (entry or {}).get("url") or ""
    return url.startswith("http") and not is_torrent_only(entry)


# An aired episode no torrent seeds yet: after this long the show's site is read
# for it. The groups are usually out within the hour; a show they skip, or one
# whose torrent is named in a way the search can't find, still comes through.
SITE_FALLBACK_HOURS = 4


def site_check_due(entry, latest, aired, now=None):
    """(read the site now, the entry's new site_wait_since) for a show checked on
    AniList that has a site too. The site is read when the show has no episode
    link from it yet (its first check, so downloads can fall back to it), when
    AniList and the torrents told nothing, and when an aired episode has had no
    torrent for SITE_FALLBACK_HOURS -- counted from the check that first saw it."""
    now = time.time() if now is None else now
    waiting = entry.get("site_wait_since")
    if not has_site(entry):
        return False, None
    if not entry.get("latest_template") or latest is None:
        return True, waiting
    if aired is None or latest >= aired:
        return False, None
    if not waiting:
        return False, now
    return now - float(waiting) >= SITE_FALLBACK_HOURS * 3600, waiting


def pending_download(w):
    """(title, template, domain, latest, episodes_str) for an entry with new
    episodes it can download, or None. The one test of "has something to
    download": the row's Download new, its group and "Download all new (N)" all
    ask it, so the header button never disagrees with the rows under it.

    A torrent-only show's episode link is its own AniList page (what its check
    stores), so one not yet re-checked still downloads."""
    seen = w.get("seen_max") or 0
    latest = w.get("latest_max") or 0
    template = w.get("latest_template") or (w.get("url", "") if is_torrent_only(w) else "")
    if not template or latest <= seen or int(w.get("new_count", 0) or 0) <= 0:
        return None
    episodes_str = f"{seen + 1}-{latest}" if latest > seen + 1 else str(latest)
    return (w.get("title", "Anime"), template, w.get("domain", ""), latest, episodes_str)


# A show AniList gives no episode count for, followed: how far up the first
# check asks the torrent sites, one episode at a time.
FIRST_PROBE = 30


def check_torrent_only(entry, media_of=None, out=None):
    """(newest episode out, what AniList said) for a show checked on AniList (one
    no site has, or one matched to its AniList entry), or (None, ...) when
    nothing could be learned. What AniList said: {"torrent_names",
    "release_day", "finished", "cover_url", "aired"}; the first three are kept on the entry,
    "aired" (the episodes AniList says are out, or None) is for site_check_due.

    The first check takes the episodes aired so far as seen, as a site's first
    check takes the episodes it lists. After that a new episode is one AniList
    says has aired AND a torrent seeds: aired alone isn't downloadable yet. The
    newest aired is asked first -- usually the only question, where counting up
    from the last one found asked once per episode (16 after a season away).
    `out(ep)`: tests; is episode `ep` on torrent (raises when nobody answers)."""
    from core import anilist_search as al, right_show, torrent
    before = int(entry.get("latest_max") or 0)
    try:
        m = (media_of or al.media)(al.anilist_of(entry))
    except Exception:
        m = None
    info, names = {}, list(entry.get("torrent_names") or [])
    if m is not None:
        names = al.names_of(m) or names
        cover = m.get("coverImage") or {}
        info = {"torrent_names": names, "release_day": al.release_day(m),
                "finished": al.season_over(m),
                "cover_url": cover.get("extraLarge") or cover.get("large") or ""}
        if not info["release_day"] and not info["finished"]:
            # Between episodes with no date given yet (a break): the day it
            # aired on stays until AniList gives the next one.
            del info["release_day"]
    names = names or [entry.get("title") or ""]
    season = torrent.season_of(names[0])
    search = right_show.with_id(names, al.anilist_of(entry))
    if has_site(entry) and out is None:
        # A show on a site: its profile's names too (what its downloads search).
        try:
            search += [n for n in torrent_names(entry)[0] if n not in search]
        except Exception:
            pass
    is_out = out or (lambda ep: torrent.episode_out(search, season, ep))
    aired = al.aired_episodes(m) if m is not None else None
    if m is not None:
        info["aired"] = aired

    def upward(start, most):
        """Counting up from `start` while each next episode is out."""
        ep = start
        while ep - start < most:
            try:
                if not is_out(ep + 1):
                    break
            except Exception:
                break
            ep += 1
        return ep

    if entry.get("seen_max") is None:
        if aired is not None:
            return aired, info
        # AniList doesn't say how many are out (no schedule, on hiatus): what
        # the torrents have is the baseline.
        return (upward(0, FIRST_PROBE) if m is not None else None), info
    if aired is None:
        latest = upward(before, 3)
        # AniList unreachable and no torrent newer: nothing learned, as a site
        # that couldn't be loaded.
        return (None if m is None and latest <= before else latest), info
    for ep in range(aired, before, -1):
        try:
            if is_out(ep):
                return ep, info
        except Exception:
            break                                 # nobody answered: nothing new learned
    return before, info


def _play_notify_sound():
    """Play the app's finish sound to signal new episodes (best-effort, non-blocking)."""
    global _last_notify_sound_time
    try:
        import ctypes, threading, time
        now = time.time()
        # Debounce: Do not play if a sound was played within the last 15 seconds
        if now - _last_notify_sound_time < 15.0:
            return
        _last_notify_sound_time = now

        selected = app_settings.get("selected_sound", "")
        if selected == "__none__":
            return
        path = selected if (selected and os.path.exists(selected)) else _builtin_sound_path()
        if not os.path.exists(path):
            return
        vol = int(app_settings.get("volume", 100)) * 10

        def play():
            try:
                p = path.replace("\\", "/")
                ctypes.windll.winmm.mciSendStringW('close watch_audio', None, 0, None)
                ctypes.windll.winmm.mciSendStringW(f'open "{p}" type mpegvideo alias watch_audio', None, 0, None)
                ctypes.windll.winmm.mciSendStringW(f'setaudio watch_audio volume to {vol}', None, 0, None)
                ctypes.windll.winmm.mciSendStringW('play watch_audio', None, 0, None)
            except Exception:
                pass
        threading.Thread(target=play, daemon=True).start()
    except Exception:
        pass


class WatchlistCheckThread(QThread):
    """Re-detect the current episode count for followed anime and report which have
    grown since they were last acknowledged. Reuses the search detection engine."""
    entry_status = pyqtSignal(str, str)                       # (url, live status text)
    # (url, latest_max, new_count, template, first_time, site_max): latest_max
    # counts the episodes out on torrent; site_max what the website has.
    entry_done = pyqtSignal(str, int, int, str, bool, int)
    # (url, {"torrent_names", "release_day", "finished"}): what AniList says of the show
    entry_info = pyqtSignal(str, dict)
    all_done = pyqtSignal(int)                                # total new episodes found

    def __init__(self, entries, torrent_check=None):
        super().__init__()
        self.entries = entries
        self.torrent_check = torrent_check or check_torrent_only   # tests: entry -> (latest, info)

    MAX_PARALLEL = 3

    @staticmethod
    def _poster(url, link):
        """AniList's poster stored for the Watchlist (_persist_cover), or ""."""
        from PyQt6.QtGui import QImage
        from core.anilist_search import _request
        try:
            img = QImage()
            if not img.loadFromData(_request(link, timeout=8)):
                return ""
        except Exception:
            return ""
        return _persist_cover(url, img)

    def _check_torrent_only(self, w, add, now=None):
        """A show checked on AniList: AniList and the torrent sites, no browser.
        Returns the newest episode they found (None: nothing learned) when the
        show's site is to be read as well (site_check_due); the site check then
        finishes the entry. Else the entry is finished here and None returned."""
        url = w.get("url", "")
        self.entry_status.emit(url, "Checking torrents…")
        latest, info = self.torrent_check(w)
        if self.isInterruptionRequested():
            return None
        info = dict(info or {})
        aired = info.pop("aired", None)
        link = info.pop("cover_url", "")
        if link and _cover_is_missing(w):
            # Followed before Search's poster had loaded: AniList's, once.
            path = self._poster(url, link)
            if path:
                info["cover"] = path
        read_site, waiting = site_check_due(w, latest, aired, now)
        if has_site(w) and waiting != w.get("site_wait_since"):
            info["site_wait_since"] = waiting
        if info:
            self.entry_info.emit(url, info)
        if read_site:
            return {"latest": latest}
        if latest is None:
            self.entry_status.emit(url, "Check failed")
            return None
        if has_site(w):
            # The site wasn't read: its episode link and count stay as they were.
            self._finish_with(w, latest, add)
            return None
        seen = w.get("seen_max")
        first_time = seen is None
        new_count = 0 if first_time else max(0, latest - int(seen))
        add(0 if waiting_from_start(w) else new_count)
        # Its AniList page is its episode link: what "Download new" hands over.
        self.entry_done.emit(url, latest, new_count, url, first_time, latest)
        return None

    def _finish_with(self, w, latest, add):
        """Finish a show on a site from AniList's and the torrents' answer alone
        (its site couldn't be read): its episode link and site count stay."""
        url = w.get("url", "")
        seen = w.get("seen_max")
        first_time = seen is None
        new_count = 0 if first_time else max(0, latest - int(seen))
        add(0 if waiting_from_start(w) else new_count)
        self.entry_done.emit(url, latest, new_count, w.get("latest_template") or "", first_time,
                             int(w.get("site_max") or 0))

    def run(self):
        import queue as _queue
        import threading
        from concurrent.futures import ThreadPoolExecutor
        from ui.search_tab import AnimeDetailsThread, _make_headless_driver

        total = [0]
        total_lock = threading.Lock()

        def add(n):
            with total_lock:
                total[0] += n

        # Shows on AniList first (one request, and a torrent search once an
        # episode has aired); the site is read only for those that need it.
        # floors: url -> newest episode AniList and the torrents found.
        entries, floors = [], {}
        for w in self.entries:
            if self.isInterruptionRequested():
                break
            if not on_anilist(w):
                entries.append(w)
                continue
            try:
                site = self._check_torrent_only(w, add)
            except Exception:
                site = {"latest": None} if has_site(w) else None
                if site is None:
                    self.entry_status.emit(w.get("url", ""), "Check failed")
            if site is not None:
                entries.append(w)
                floors[w.get("url", "")] = site["latest"]
        if not entries:
            self.all_done.emit(total[0])
            return
        n = min(self.MAX_PARALLEL, len(entries)) or 1

        # A small pool of lean, short-lived headless browsers -- each worker borrows
        # one, so up to `n` anime are checked at the same time.
        drivers = []
        pool = _queue.Queue()
        for _ in range(n):
            try:
                d = _make_headless_driver()
                drivers.append(d)
                pool.put(d)
            except Exception:
                break
        if not drivers:
            # No browser: a show checked on AniList still has what that found.
            for w in entries:
                floor = floors.get(w.get("url", ""))
                if floor is not None:
                    self._finish_with(w, int(floor), add)
            self.all_done.emit(total[0])
            return

        def check(w):
            if self.isInterruptionRequested():
                return
            url = w.get("url", "")
            self.entry_status.emit(url, "Checking…")
            drv = pool.get()
            try:
                found = AnimeDetailsThread("").detect_entries(
                    url, want_covers=False, driver=drv,
                    should_cancel=self.isInterruptionRequested)
                reached = True
            except Exception:
                found, reached = [], False
            finally:
                pool.put(drv)
            if self.isInterruptionRequested():
                return
            prior = w.get("site_max") if w.get("site_max") is not None else w.get("latest_max")
            if reached and not found and int(prior or 0) > 0:
                # A page that had episodes and now lists none didn't load: witanime's
                # fast path answers [] for any error (offline, Cloudflare). Taken as
                # "0 episodes", it wiped the show's new episodes and episode link
                # until the next check, and dated them anew on the week board.
                reached = False
            if reached:
                # Page reached. Empty = the anime exists but has no episodes yet -> treat
                # as 0 so we baseline it and notify once the first episode drops.
                if found:
                    current = max(found, key=lambda e: e.get("max_ep", 0))
                    site_max = int(current.get("max_ep", 0))
                    template = current.get("template", "")
                else:
                    site_max, template = 0, ""
            else:
                # The site couldn't be loaded: a torrent can still say the next
                # episode is out, counted from the newest the site had last time.
                site_max = int(w.get("site_max") or w.get("latest_max") or 0)
                template = w.get("latest_template") or ""
            # The groups often release before the site has the episode: ask
            # Nyaa and Torrentio for the next ones too -- or, for a show checked
            # on AniList, take what that check found (floors).
            latest_max = site_max
            if url in floors:
                if floors[url] is not None:
                    latest_max = max(latest_max, int(floors[url]))
            elif site_max and w.get("seen_max") is not None and not self.isInterruptionRequested():
                self.entry_status.emit(url, "Checking torrents…")
                latest_max = torrent_latest(w, site_max)
            # An episode found on torrent last time is still out, even if its
            # seeders have gone and the site hasn't caught up.
            before, before_site = int(w.get("latest_max") or 0), w.get("site_max")
            if before_site is not None and before > int(before_site) and before > site_max:
                latest_max = max(latest_max, before)
            if self.isInterruptionRequested():
                return
            if not reached and latest_max <= int(w.get("latest_max") or 0):
                # Nothing learned -> leave the entry untouched.
                self.entry_status.emit(url, "Check failed")
                return
            seen = w.get("seen_max")
            first_time = seen is None
            new_count = 0 if first_time else max(0, latest_max - int(seen))
            add(0 if waiting_from_start(w) else new_count)
            self.entry_done.emit(url, latest_max, new_count, template, first_time, site_max)

        try:
            with ThreadPoolExecutor(max_workers=len(drivers)) as ex:
                list(ex.map(check, entries))
        finally:
            for d in drivers:
                try: d.quit()
                except Exception: pass

        self.all_done.emit(total[0])


class AniListLinkThread(QThread):
    """Ties the followed and saved shows still kept by their site alone to their
    AniList entries (core/anilist_link.link_all), so they're checked there."""
    done = pyqtSignal(list, list)          # Watchlist urls tied, Library urls tied

    def __init__(self, link_all=None):
        super().__init__()
        self.link_all = link_all

    def run(self):
        from core import anilist_link
        try:
            watch, library = (self.link_all or anilist_link.link_all)(stop=self.isInterruptionRequested)
        except Exception:
            watch, library = [], []
        self.done.emit(watch, library)


class AwaitingSubsThread(QThread):
    """Torrent episodes set aside for want of Arabic subtitles (utils/
    awaiting_subs.py): checked again, and swapped in for the website's episode
    once they have some."""
    done = pyqtSignal(object)              # awaiting_subs.swap_all's result

    def __init__(self, download_dir, swap=None):
        super().__init__()
        self.download_dir, self.swap = download_dir, swap

    def run(self):
        from utils import awaiting_subs
        try:
            out = (self.swap or awaiting_subs.swap_all)(self.download_dir, stop=self.isInterruptionRequested)
        except Exception:
            out = {"swapped": [], "given_up": []}
        self.done.emit(out)


_awaiting_thread = [None]


def check_awaiting_subs(parent, download_dir=None):
    """Start AwaitingSubsThread when episodes are waiting (and it isn't running).
    A swap is told with an InfoBar on `parent`'s window. True when started."""
    from utils import awaiting_subs
    folder = download_dir if download_dir is not None else app_settings.get("download_dir", "")
    th = _awaiting_thread[0]
    if not folder or not awaiting_subs.load(folder) or (th is not None and th.isRunning()):
        return False
    th = AwaitingSubsThread(folder)

    def done(out):
        if out["swapped"] and parent is not None:
            from utils.storage import episode_spec
            shows = {}
            for profile, ep in out["swapped"]:
                shows.setdefault(profile, []).append(ep)
            what = "; ".join(f"{p} Ep {episode_spec(eps)}" for p, eps in shows.items())
            InfoBar.success("Arabic subtitles found",
                            f"{what}: the torrent episode with subtitles replaced the website's "
                            "(that one is in the Recycle Bin).",
                            position=InfoBarPosition.TOP, duration=7000, parent=parent.window())
    th.done.connect(done)
    _awaiting_thread[0] = th
    th.start()
    return True


class ScheduleThread(QThread):
    """Scrape both sites' weekly schedules and work out each followed anime's day."""
    done = pyqtSignal(dict)      # {watch url -> day key}
    failed = pyqtSignal(str)

    def __init__(self, entries):
        super().__init__()
        self.entries = list(entries)

    def run(self):
        from core.schedule import fetch_schedule, find_day, SCHEDULE_URLS
        from ui.search_tab import _make_headless_driver
        driver = None
        try:
            driver = _make_headless_driver()
            items = []
            for domain in SCHEDULE_URLS:
                if self.isInterruptionRequested():
                    return
                try:
                    items += fetch_schedule(driver, domain)
                except Exception:
                    continue     # one site being down shouldn't lose the other
            if not items:
                self.failed.emit("Couldn't read the release schedules.")
                return
            self.done.emit({w.get("url"): find_day(w, items) for w in self.entries})
        except Exception as e:
            self.failed.emit(str(e))
        finally:
            if driver is not None:
                try: driver.quit()
                except Exception: pass


class EpisodeSelectDialog(MessageBoxBase):
    """Tick which of an anime's new episodes to download.

    Everything starts checked, so confirming without touching anything behaves the
    same as the plain "Download new" button. `selected` holds the chosen episode
    numbers once the dialog is accepted.
    """

    def __init__(self, title, episodes, parent=None):
        super().__init__(parent)
        self.selected = []
        self._boxes = {}

        heading = selectable(SubtitleLabel(f"Select episodes — {title}"), title)
        heading.setWordWrap(True)
        self.viewLayout.addWidget(heading)

        n = len(episodes)
        self.lbl_count = BodyLabel("")
        self.viewLayout.addWidget(self.lbl_count)

        # Scrolls, so a long backlog stays usable instead of a dialog taller than the screen.
        scroll = SmoothScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedHeight(260 if n > 6 else max(80, n * 36))
        scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        host = QWidget()
        host.setStyleSheet("background: transparent;")
        col = QVBoxLayout(host)
        col.setContentsMargins(4, 4, 4, 4)
        col.setSpacing(6)
        col.setAlignment(Qt.AlignmentFlag.AlignTop)
        for ep in episodes:
            cb = CheckBox(f"Episode {ep}")
            cb.setChecked(True)
            cb.setCursor(Qt.CursorShape.PointingHandCursor)
            cb.stateChanged.connect(self._refresh_count)
            self._boxes[ep] = cb
            col.addWidget(cb)
        scroll.setWidget(host)
        self.viewLayout.addWidget(scroll)

        # Bulk actions sit under the list, aligned left, with solid backgrounds so
        # they read as buttons rather than plain text.
        tools = QHBoxLayout()
        tools.setSpacing(8)
        btn_all = PushButton("Select all")
        btn_none = PushButton("Clear")
        # Both plain buttons: "Download selected" is the dialog's one primary
        # action (this was Windows' blue, whatever the accent).
        for b in (btn_all, btn_none):
            t.fluent_button(b, "normal", level=2)
        btn_all.clicked.connect(lambda: self._set_all(True))
        btn_none.clicked.connect(lambda: self._set_all(False))
        tools.addWidget(btn_all)
        tools.addWidget(btn_none)
        tools.addStretch()
        self.viewLayout.addLayout(tools)

        self.widget.setMinimumWidth(420)
        self.yesButton.setText("Download selected")
        self.cancelButton.setText("Cancel")
        self.yesButton.clicked.connect(self._collect)
        self._refresh_count()

    def _set_all(self, state):
        for cb in self._boxes.values():
            cb.setChecked(state)

    def _refresh_count(self):
        chosen = sum(1 for cb in self._boxes.values() if cb.isChecked())
        self.lbl_count.setText(f"{chosen} of {len(self._boxes)} selected")
        self.yesButton.setEnabled(chosen > 0)

    def _collect(self):
        self.selected = [ep for ep, cb in self._boxes.items() if cb.isChecked()]


class CloudSettingsDialog(MessageBoxBase):
    """Modal dialog for configuring Discord Webhook for cloud notifications."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.titleLabel = SubtitleLabel("Discord notifications while your PC is off", self)
        self.descLabel = BodyLabel(
            "Enter your Discord Webhook URL to receive automatic release alerts\n"
            "on Discord even when your PC is turned off.", self)
        self.descLabel.setStyleSheet("color: #888888; font-size: 12px;")

        self.wh_label = BodyLabel("Discord Webhook URL:", self)
        # Masked like the Downloader's copy: the URL alone is enough to post there.
        from ui.secret_field import SecretLineEdit
        self.wh_input = SecretLineEdit(self)
        self.wh_input.setPlaceholderText("https://discord.com/api/webhooks/...")
        self.wh_input.setText(app_settings.get("discord_webhook", ""))

        self.hintLabel = BodyLabel(
            "💡 How to get one: Discord Channel Settings ➔ Integrations ➔ Webhooks ➔ Copy Webhook URL", self)
        self.hintLabel.setStyleSheet("color: #666666; font-size: 11px;")

        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addWidget(self.descLabel)
        self.viewLayout.addSpacing(8)
        self.viewLayout.addWidget(self.wh_label)
        self.viewLayout.addWidget(self.wh_input)
        self.viewLayout.addSpacing(4)
        self.viewLayout.addWidget(self.hintLabel)

        self.widget.setMinimumWidth(480)
        self.yesButton.setText("Save and connect")   # a lone "&" is a shortcut mark: "Save _Connect"
        self.cancelButton.setText("Cancel")


COVER_W, COVER_H = 60, 84       # a row's poster, as Anime news


def waiting_from_start(entry):
    """Followed from its first episode on (a first season taken instead of a
    later one, ui/follow_start.py) and not checked yet: what its first check
    finds is there to download, and isn't news."""
    return bool(entry.get("from_start")) and not entry.get("checked")


def status_words(entry):
    """(words, colour) under a followed anime's name (design A's Watchlist):
    "2 new episodes, up to episode 12" in amber (waiting for you to download\n    them, as the Library says it), "Up to date, episode 10"."""
    seen = entry.get("seen_max")
    latest = entry.get("latest_max")
    new_count = int(entry.get("new_count", 0) or 0)
    # Out on torrent before the website has it (a show no site has always is).
    site = entry.get("site_max")
    where = ", on torrent" if (site is not None and int(latest or 0) > int(site)
                               and not is_torrent_only(entry)) else ""
    if entry.get("from_start") and new_count and entry.get("finished"):
        n = f"{new_count} episode{'s' if new_count != 1 else ''}"
        return (f"{n} left to download, up to episode {latest}" if seen else f"{n} to download"), t.AMBER
    if new_count > 1:
        return f"{new_count} new episodes, up to episode {latest}{where}", t.AMBER
    if new_count == 1:
        return f"New: episode {latest}{where}", t.AMBER
    if seen is None:
        return "Not checked yet", t.MUTED
    if not seen:
        return "No episodes yet, watching for the first one", t.MUTED
    return f"Up to date, episode {seen}", t.MUTED


class WatchCard(t.HoverRow):
    """One followed anime (design A's .w-wr): its poster, name, what's new and
    where it comes from; Download new when there is something, Check when not,
    and ⋯ for the rest."""
    check_one = pyqtSignal(str)                  # url
    remove_one = pyqtSignal(str)                 # url
    watch_order = pyqtSignal(str)                # url
    download_new = pyqtSignal(str)               # url
    select_episodes = pyqtSignal(str)            # url -- pick a subset to download

    def __init__(self, entry, parent=None):
        super().__init__(parent)
        self.url = entry.get("url", "")
        root = QHBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(20)

        # Poster (rounded corners), or the placeholder tile if none stored.
        poster = QLabel()
        poster.setFixedSize(COVER_W, COVER_H)
        poster.setAlignment(Qt.AlignmentFlag.AlignCenter)
        poster.setStyleSheet("background: transparent;")
        cover = entry.get("cover", "")
        held = _saved_covers.get(cover) if cover else None
        if held is not None:
            from ui.styles import rounded_from_image
            pix = rounded_from_image(held, COVER_W, COVER_H, 12)
        else:
            pix = rounded_pixmap(cover, COVER_W, COVER_H, 12) if cover else None
        if pix is None:
            from ui.styles import placeholder_poster
            pix = placeholder_poster(COVER_W, COVER_H, 12)
        poster.setPixmap(pix)
        # Same flag as the Search cards, scaled down to this poster.
        self.lbl_movie = None
        if is_movie_link(entry.get("url", "")):
            from ui.styles import add_movie_badge
            self.lbl_movie = add_movie_badge(poster, font_px=9, padding="1px 5px", offset=4)
        root.addWidget(poster, 0, Qt.AlignmentFlag.AlignVCenter)

        info = QVBoxLayout()
        info.setSpacing(5)
        root.addLayout(info, 1)
        info.addStretch(1)
        info.addWidget(selectable(t.Elided(display_title(entry.get("title", "Anime")), 17, 600)))
        self.lbl_status = t.label("", 14, 600, t.MUTED)
        self.lbl_status.setMinimumWidth(1)
        info.addWidget(self.lbl_status)

        # Website: favicon + name without the TLD, same as the Search tab's
        # dropdown, and the day it comes out. Entries followed before the domain
        # was stored fall back to the host of the anime URL.
        domain = entry.get("domain") or extract_domain(entry.get("url", ""))
        site = QHBoxLayout()
        site.setContentsMargins(0, 0, 0, 0)
        site.setSpacing(6)
        # A show no site has comes from torrents: it says so instead of a site.
        torrent_only = is_torrent_only(entry)
        icon = icons.Regular.TORRENT.at(1).icon() if torrent_only else site_icon(domain)
        favicon = t.IconView(icon, SITE_BADGE_PX)
        site.addWidget(favicon)
        from core.schedule import DAY_LABELS
        day = entry.get("release_day") or ""
        where = "Torrent" if torrent_only else site_display_name(domain)
        if day:
            where += ", " + ("airs today" if day == _today_key() else f"{DAY_LABELS.get(day, day)}s")
        elif entry.get("finished"):
            where += ", season finished"
        self.lbl_site = t.label(where, 13, 400, t.MUTED)
        self.lbl_site.setMinimumWidth(1)
        site.addWidget(self.lbl_site)
        site.addStretch(1)
        info.addLayout(site)
        info.addStretch(1)

        acts = QHBoxLayout()
        acts.setSpacing(6)
        root.addLayout(acts)
        # Only worth showing when there is an actual choice to make (2+ new episodes).
        self.btn_select = t.fluent_button(PushButton("Select episodes"), level=3)
        self.btn_select.setToolTip("Pick which of the new episodes to download")
        self.btn_select.clicked.connect(lambda: self.select_episodes.emit(self.url))
        acts.addWidget(self.btn_select)
        self.btn_download = t.fluent_button(PrimaryPushButton(icons.Regular.DOWNLOAD, "Download new"), "primary")
        self.btn_download.clicked.connect(lambda: self.download_new.emit(self.url))
        acts.addWidget(self.btn_download)
        self.btn_check = t.fluent_button(PushButton(icons.Regular.REFRESH, "Check"), level=3)
        self.btn_check.setToolTip("Look for new episodes of this anime now")
        self.btn_check.clicked.connect(lambda: self.check_one.emit(self.url))
        acts.addWidget(self.btn_check)
        more = t.fluent_tool(ToolButton(icons.MORE), level=3)
        more.setToolTip("Check now, or stop following")
        more.setAccessibleName("More")
        more.clicked.connect(lambda: self._menu(more))
        acts.addWidget(more)

        self.apply_entry(entry)

    def _menu(self, anchor):
        from ui.menus import QuietMenu
        menu = QuietMenu(parent=self)
        menu.add(icons.Regular.REFRESH, "Check now", lambda: self.check_one.emit(self.url))
        menu.add(icons.Regular.ORDER, "Watch order", lambda: self.watch_order.emit(self.url))
        menu.addSeparator()
        menu.add(icons.Regular.REMOVE, "Stop following", lambda: self.remove_one.emit(self.url))
        menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))

    @property
    def has_new(self):
        return int(self._entry.get("new_count", 0) or 0) > 0

    def apply_entry(self, entry):
        self._entry = entry
        words, color = status_words(entry)
        self._paint_status(words, color)
        new_count = int(entry.get("new_count", 0) or 0)
        can = pending_download(entry) is not None
        # Download new when there is something; Check when there isn't. Hidden
        # rather than greyed out: a disabled button on every up-to-date row was
        # noise, and made the one row that DID have something new harder to spot.
        # New episodes with no link to fetch them from (a site page with none
        # yet) get Check: Download new there only said "Nothing New".
        self.btn_download.setEnabled(can)
        self.btn_download.setText("Download all" if entry.get("from_start") and entry.get("finished")
                                  else "Download new")
        self.btn_download.setVisible(can)
        self.btn_check.setVisible(not can)
        # With a single new episode there is nothing to choose between.
        self.btn_select.setVisible(can and new_count > 1)

    def _paint_status(self, words, color):
        self.lbl_status.setText(words)
        self.lbl_status.setStyleSheet(
            f"background: transparent; color: {color}; font-family: {t.css_family()};"
            " font-size: 14px; font-weight: 600;")

    def set_status_text(self, text):
        self._paint_status(text, t.AMBER)


class WatchlistWidget(QWidget):
    # (title, template, domain, max_ep, episodes_str) -> create/refresh profile + download
    # + the release picked (core.torrent.preference), "website", or None (_choose_release)
    download_new_signal = pyqtSignal(str, str, str, int, str, object)
    download_all_signal = pyqtSignal(list)  # [(title, template, domain, max_ep, episodes_str), ...]
    new_episodes_found = pyqtSignal(int)   # total new episodes -> main window opens this tab
    webhook_changed = pyqtSignal(str)     # notifies when Discord webhook is edited
    search_requested = pyqtSignal()       # the empty state's "Find anime": open Search
    # The cloud registration's answer, from its thread: (ok, message). A
    # QTimer.singleShot there never ran (that thread has no event loop), so the
    # switch said "Registering…" for ever and a failure left it on.
    cloud_answered = pyqtSignal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cloud_answered.connect(self._on_cloud_answer)
        self._cards = {}          # url -> WatchCard
        self._check_thread = None
        self._schedule_thread = None

        # Design A (ui/theme.py), as the Library and Anime news: the page on its
        # own ground, all of it scrolling; the heading with its two actions, then
        # New episodes and Up to date, each on a sheet.
        t.page_ground(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = SmoothScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        self.host = QWidget()
        self.host.setStyleSheet("background: transparent;")
        page = QVBoxLayout(self.host)
        page.setContentsMargins(28, 4, 28, 48)
        page.setSpacing(0)
        self.scroll.setWidget(self.host)
        outer.addWidget(self.scroll)

        header = QHBoxLayout()
        header.setContentsMargins(*t.HEADER_MARGINS)
        header.setSpacing(10)
        heading = QVBoxLayout()
        heading.setSpacing(t.LEAD_GAP)
        heading.addWidget(t.page_title("Watchlist"))
        heading.addWidget(t.label("New episodes of the shows you follow. Checked when the app starts.",
                                  15, 400, t.MUTED))
        header.addLayout(heading, 1)
        self.spinner = IndeterminateProgressRing()
        self.spinner.setFixedSize(24, 24)
        self.spinner.hide()
        header.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignBottom)
        # Filled, as Anime news' "Check now": the same kind of button on both pages.
        self.btn_check_all = t.fluent_button(PushButton(icons.Regular.REFRESH, "Check all now"))
        self.btn_check_all.setToolTip("Check every followed anime, not just the ones airing today")
        self.btn_check_all.clicked.connect(self.check_all)
        header.addWidget(self.btn_check_all, 0, Qt.AlignmentFlag.AlignBottom)
        self.btn_download_all = t.fluent_button(PrimaryPushButton(icons.Regular.DOWNLOAD, "Download all new"),
                                                "primary")
        self.btn_download_all.setToolTip("Download the new episodes of every followed anime, one after another")
        self.btn_download_all.clicked.connect(self.download_all_new)
        header.addWidget(self.btn_download_all, 0, Qt.AlignmentFlag.AlignBottom)
        page.addLayout(header)

        # Two groups: what has something to download, and the rest. Each in a
        # box of its own, hidden whole when empty: their fixed gaps stayed on the
        # page and pushed "not following any anime yet" 80 px down.
        self._groups = {}
        self._group_boxes = {}
        self._counts = {}
        for key, title in (("new", "New episodes"), ("rest", "Up to date")):
            box = QWidget()
            box_lay = QVBoxLayout(box)
            box_lay.setContentsMargins(0, 0, 0, 32)
            box_lay.setSpacing(12)
            head, heading, self._counts[key] = t.section_heading(title, 0)
            sheet = QFrame()
            sheet.setObjectName("WatchlistSheet")
            t.rounded_panel(sheet, "SHEET", 20)
            rows = QVBoxLayout(sheet)
            rows.setContentsMargins(8, 8, 8, 10)
            rows.setSpacing(0)
            box_lay.addLayout(head)
            box_lay.addWidget(sheet)
            page.addWidget(box)
            box.hide()
            self._groups[key] = (heading, sheet, rows)
            self._group_boxes[key] = box

        # Nothing followed: the app's one empty state (theme.EmptyState), its
        # action straight to Search. The header's actions hide meanwhile: there
        # is nothing to check or download.
        btn_find = t.fluent_button(PushButton(icons.Regular.SEARCH, "Find anime"))
        btn_find.clicked.connect(self.search_requested.emit)
        self.empty_sheet = t.EmptyState(icons.Regular.HEART, "You're not following any anime yet",
                                        "Load an anime in Search and press its heart.",
                                        btn_find)
        self.empty = self.empty_sheet.hint
        # The whole page empty: centred in the space under the header, as
        # Search's is (its stretch outweighs the page's closing one).
        page.addWidget(self.empty_sheet, 100)

        # Cloud Notification Settings Card (syncs with cloud service for alerts
        # when PC is off). Settings shows it (settings_tab.flatten_cloud_card).
        self.cloud_card = SimpleCardWidget()
        self.cloud_card.setFixedHeight(54)
        c_layout = QHBoxLayout(self.cloud_card)
        c_layout.setContentsMargins(14, 6, 14, 6)
        c_layout.setSpacing(12)

        c_info = QVBoxLayout()
        c_info.setSpacing(1)
        lbl_cloud_t = QLabel("Discord notifications while your PC is off")
        lbl_cloud_t.setFont(t.font(13, 700))
        lbl_cloud_t.setStyleSheet("color: #ffffff; background: transparent;")
        c_info.addWidget(lbl_cloud_t)

        self.lbl_cloud_status = QLabel("Disabled")
        self.lbl_cloud_status.setStyleSheet("color: #888888; font-size: 11px; background: transparent;")
        c_info.addWidget(self.lbl_cloud_status)
        c_layout.addLayout(c_info, 1)

        self.btn_cloud_cfg = ToolButton(icons.SETTINGS, self.cloud_card)
        self.btn_cloud_cfg.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cloud_cfg.setToolTip("Configure Cloud Service URL & Discord Webhook")
        self.btn_cloud_cfg.clicked.connect(self._open_cloud_config)
        c_layout.addWidget(self.btn_cloud_cfg)

        self.switch_cloud = SwitchButton(self.cloud_card)
        self.switch_cloud.setCursor(Qt.CursorShape.PointingHandCursor)
        self.switch_cloud.setChecked(bool(app_settings.get("cloud_notify_enabled", False)))
        self.switch_cloud.checkedChanged.connect(self._on_cloud_toggle)
        c_layout.addWidget(self.switch_cloud)
        # Settings sets this to show its own webhook field when the switch is
        # turned on with no webhook yet (instead of the dialog).
        self.ask_webhook = None
        self._cloud_webhook = app_settings.get("discord_webhook", "")   # the one registered

        page.addWidget(self.cloud_card)
        page.addStretch(1)

        self.refresh_cards()
        self._update_cloud_ui()

    # ---- data <-> cards ----
    def refresh_cards(self):
        self._update_cloud_ui()
        # Hidden and deleted in place: setParent(None) made each old row a
        # parentless top-level widget until deleteLater ran.
        for c in self._cards.values():
            c.hide()
            c.deleteLater()
        self._cards.clear()

        acknowledge_downloaded()         # downloaded from the Downloader: not new anymore
        entries = get_watchlist()
        self.empty_sheet.setVisible(not entries)
        for btn in (self.btn_check_all, self.btn_download_all):
            btn.setVisible(bool(entries))
        pending = sum(1 for e in entries if self._pending_download(e) is not None)
        self.btn_download_all.setEnabled(pending > 0)
        self.btn_download_all.setText(
            f"Download all new ({pending})" if pending else "Download all new")

        # Within each group: today first, then the days coming up, unscheduled last.
        today = _today_key()
        order = {d: i for i, d in enumerate(days_from_today(today))}
        entries = sorted(entries, key=lambda e: order.get(e.get("release_day") or "", len(order)))
        counts = {"new": 0, "rest": 0}
        for e in entries:
            key = "new" if int(e.get("new_count", 0) or 0) > 0 else "rest"
            card = WatchCard(e)
            card.check_one.connect(self.check_one)
            card.remove_one.connect(self.remove_one)
            card.watch_order.connect(self.on_watch_order)
            card.download_new.connect(self.on_download_new)
            card.select_episodes.connect(self.on_select_episodes)
            self._groups[key][2].addWidget(card)
            self._cards[e.get("url", "")] = card
            counts[key] += 1
        for key, box in self._group_boxes.items():
            box.setVisible(bool(counts[key]))
            self._counts[key].setText(str(counts[key]))
        # Everything up to date: the group says "Following" rather than nothing new.
        self._groups["rest"][0].setText("Up to date" if counts["new"] else "Following")


    def follow(self, title, url, domain, cover="", replaces="", from_start=None):
        """Add an anime to the watchlist (called from Search) and check it once.
        Returns its entry when it wasn't followed yet, else None.
        `from_start`: how many episodes are out, for a show to be watched from
        the first one: they are there to download, not taken as seen.
        `replaces`: the show's AniList page. Followed under it (no site had the
        show), that entry moves to this site page instead of a second one."""
        from core.anilist_search import anilist_id_of, anilist_of
        from utils.config import add_watch, update_watch, move_watch
        if replaces and move_watch(replaces, url, domain):
            self.refresh_cards()
            InfoBar.success("Found on the site",
                            f"'{title}' is on {site_display_name(domain)} too: its episodes still come "
                            f"from torrents first, with {site_display_name(domain)} as the backup.",
                            position=InfoBarPosition.TOP, duration=5000, parent=self.window())
            self._start_check([w for w in get_watchlist()
                               if (w.get("url") or "").rstrip("/") == url.rstrip("/")])
            return
        # Match ignoring a trailing slash: restored entries end in "/" while search
        # links may not, and an exact match would add the same anime twice. A show
        # tied to the same AniList entry (followed on its site) is the same show.
        aid = anilist_id_of(url) or anilist_id_of(replaces)
        existing = next((w for w in get_watchlist()
                         if (w.get("url") or "").rstrip("/") == url.rstrip("/")
                         or (aid and anilist_of(w) == aid)), None)
        entry = {"title": title, "url": url, "domain": domain,
                 "cover": _persist_cover(url, cover),
                 "seen_max": None, "latest_max": None,
                 "latest_template": "", "new_count": 0, "checked": 0}
        if aid and not anilist_id_of(url):
            entry["anilist_id"] = aid             # picked on AniList: checked there first
        if from_start is not None:
            # notified_max: they came out long ago, so none is announced on Discord.
            entry.update(seen_max=0, notified_max=int(from_start or 0), from_start=True)
        added = existing is None and add_watch(entry)
        self.refresh_cards()
        if added:
            InfoBar.success("Now Watching", f"'{title}' added to your Watchlist.",
                            position=InfoBarPosition.TOP, duration=3000, parent=self.window())
            self._start_check([w for w in get_watchlist() if w.get("url") == url])
            self.refresh_schedule()   # a new follow has no release day yet
            return entry
        else:
            # Following again is how a lost poster comes back: the file can go
            # missing (three restored entries pointed at covers that no longer
            # existed), and nothing else would ever replace it.
            healed = ""
            if existing is not None and _cover_is_missing(existing):
                healed = _persist_cover(existing.get("url", url), cover)
                if healed:
                    update_watch(existing.get("url", url), cover=healed)
                    self.refresh_cards()
            InfoBar.info("Already Watching",
                         f"'{title}' is already in your Watchlist."
                         + (" Its poster has been restored." if healed else ""),
                         position=InfoBarPosition.TOP, duration=3000, parent=self.window())

    def on_watch_order(self, url):
        entry = next((w for w in get_watchlist() if w.get("url") == url), None)
        if entry:
            from ui.watch_order import show_watch_order
            show_watch_order(self.window(), entry)

    def remove_one(self, url):
        """Stop following, with an Undo that brings the entry back intact."""
        entries = get_watchlist()
        index = next((i for i, w in enumerate(entries) if w.get("url") == url), None)
        if index is None:
            return
        entry = dict(entries[index])
        remove_watch(url)
        self.refresh_cards()
        show_undo(self.window(), f"Stopped following '{entry.get('title', 'anime')}'.",
                  lambda: self._undo_remove(entry, index))

    def _undo_remove(self, entry, index):
        from utils.config import restore_watch
        if restore_watch(entry, index):
            self.refresh_cards()

    # ---- checking ----
    def check_all(self):
        self._start_check(get_watchlist())

    def check_today(self):
        """Check the anime airing today, plus any whose day isn't known yet.

        This is the automatic check on launch. Sweeping the whole watchlist there was
        slow and mostly re-read anime that cannot have a new episode today; "Check all
        now" remains the way to force a full pass.

        See entries_airing_today() for why anime with no known day are included.
        """
        self._start_check(entries_airing_today(get_watchlist(), _today_key()))

    def check_one(self, url):
        self._start_check([w for w in get_watchlist() if w.get("url") == url])

    def _start_check(self, entries):
        if not entries:
            return
        if self._check_thread and self._check_thread.isRunning():
            # A follow, or Check on a row, while a check runs: next, once it's
            # done. Dropped, a new follow said "Not checked yet" for half an hour.
            queued = getattr(self, "_queued", [])
            queued += [w.get("url") for w in entries if w.get("url") not in queued]
            self._queued = queued
            for w in entries:
                card = self._cards.get(w.get("url"))
                if card:
                    card.set_status_text("Waiting to check…")
            return
        self.spinner.show()
        self.btn_check_all.setEnabled(False)
        for w in entries:
            card = self._cards.get(w.get("url"))
            if card:
                card.set_status_text("Checking…")
        th = WatchlistCheckThread(entries)
        th.entry_status.connect(self._on_entry_status)
        th.entry_info.connect(self._on_entry_info)
        th.entry_done.connect(self._on_entry_done)
        th.all_done.connect(self._on_all_done)
        self._check_thread = th
        th.start()

    def _on_entry_status(self, url, text):
        card = self._cards.get(url)
        if card:
            card.set_status_text(text)

    def _on_entry_info(self, url, info):
        """AniList's names, airing day and whether the season has ended, for a
        show checked on AniList (the sites' schedules are only read for the
        shows AniList couldn't be matched to)."""
        fields = {k: v for k, v in (info or {}).items()
                  if k in ("torrent_names", "release_day", "finished", "cover", "site_wait_since")}
        entry = next((w for w in get_watchlist() if w.get("url") == url), None)
        if entry is None or all(entry.get(k) == v for k, v in fields.items()):
            return
        # Before the update: get_watchlist() hands out the stored dicts themselves.
        moved = (entry.get("release_day") != fields.get("release_day", entry.get("release_day"))
                 or bool(entry.get("finished")) != bool(fields.get("finished", entry.get("finished")))
                 or ("cover" in fields and entry.get("cover") != fields["cover"]))
        update_watch(url, **fields)
        if moved:
            self.refresh_cards()      # the row moves to its day

    def _on_entry_done(self, url, latest_max, new_count, template, first_time, site_max=None):
        fields = {"latest_max": latest_max, "latest_template": template,
                  "new_count": new_count, "checked": time.time(),
                  "site_max": latest_max if site_max is None else site_max}
        if first_time:
            fields["seen_max"] = latest_max
        elif waiting_from_start(next((w for w in get_watchlist() if w.get("url") == url), {})):
            fields["notified_max"] = latest_max
        fields.update(latest_found_on(url, latest_max))
        update_watch(url, **fields)
        # Already on disk (downloaded from the Downloader): not new.
        acknowledge_downloaded([w for w in get_watchlist() if w.get("url") == url])
        # A profile for this anime may cap its episode boxes at the count it was
        # made with; let it reach the episodes this check just found.
        if template and latest_max:
            from ui.search_tab import raise_episode_bound
            from utils.config import sites_data, config_lock, save_config
            with config_lock:
                raised = raise_episode_bound(sites_data, template, latest_max)
            if raised:
                save_config()
                from core.signals import signals as _signals
                _signals.profile_limits_changed.emit(raised)
        card = self._cards.get(url)
        entry = next((w for w in get_watchlist() if w.get("url") == url), {})
        if card:
            card.apply_entry(entry)

        # Discord: each new episode once (see episodes_to_announce).
        if new_count > 0 and not first_time and entry:
            cloud_on = bool(app_settings.get("cloud_notify_enabled")
                            and app_settings.get("cloud_subscriber_id"))
            episodes = episodes_to_announce(entry, latest_max, cloud_on)
            prior = max(int(entry.get("seen_max") or 0), int(entry.get("notified_max") or 0))
            if latest_max > prior:
                # Recorded before sending, whether or not the app posts them: a
                # check that overlaps this one, or the next one, must not post again.
                update_watch(url, notified_max=latest_max)
            webhook = app_settings.get("discord_webhook", "").strip()
            if episodes and webhook:
                anime_title = entry.get("title") or url
                import threading
                # The app's own sender, never the cloud service's: importing
                # service.checker here killed the installed app (see utils/discord_notify).
                from utils.discord_notify import release_embed, send

                def _bg_notify(title, a_url, eps, wh):
                    for ep in eps:
                        send(wh, release_embed(title, a_url, ep))
                        time.sleep(0.2)
                threading.Thread(target=_bg_notify, args=(anime_title, url, episodes, webhook),
                                 daemon=True).start()

    def refresh_schedule(self):
        """Look up each followed anime's release day from the sites' schedule pages."""
        # A show checked on AniList gets its day from there (_on_entry_info).
        entries = [w for w in get_watchlist() if not on_anilist(w)]
        if not entries or (self._schedule_thread and self._schedule_thread.isRunning()):
            return
        th = ScheduleThread(entries)
        th.done.connect(self._on_schedule_done)
        th.failed.connect(lambda _msg: None)   # a missing schedule is not worth nagging about
        self._schedule_thread = th
        th.start()

    def _on_schedule_done(self, days):
        changed = False
        for url, day in days.items():
            existing = next((w for w in get_watchlist() if w.get("url") == url), None)
            if existing is not None and existing.get("release_day") != day:
                update_watch(url, release_day=day)
                changed = True
        if changed:
            self.refresh_cards()

    def _on_all_done(self, total_new):
        self.spinner.hide()
        self.btn_check_all.setEnabled(True)
        self.refresh_cards()      # rows with something new move up to New episodes
        self.refresh_schedule()   # days can change between seasons, so re-read them
        check_awaiting_subs(self)  # torrent episodes waiting for Arabic subtitles
        queued, self._queued = getattr(self, "_queued", []), []
        if queued:
            # Read again: an entry may have gone (Stop following) meanwhile. The
            # finished thread may still be unwinding run(): kept referenced, so
            # it is never collected while Qt thinks it runs.
            self._retired_check, self._check_thread = self._check_thread, None
            self._start_check([w for w in get_watchlist() if w.get("url") in queued])
        if total_new > 0:
            # Only play local new-episode chime if cloud notification is off and no download is active
            if not app_settings.get("cloud_notify_enabled") and not getattr(self.window(), "progress_added", False):
                _play_notify_sound()
            # Bring the user straight here so the new episodes are actually seen.
            self.new_episodes_found.emit(total_new)
            InfoBar.success(
                "New Episodes Available",
                f"{total_new} new episode{'s' if total_new != 1 else ''} across your Watchlist.",
                position=InfoBarPosition.TOP, duration=6000, parent=self.window())

    # ---- download new ----
    _pending_download = staticmethod(pending_download)

    def on_download_new(self, url):
        w = next((x for x in get_watchlist() if x.get("url") == url), None)
        if not w:
            return
        item = self._pending_download(w)
        if item is None:
            InfoBar.info("Nothing New", "No new episodes to download right now.",
                         position=InfoBarPosition.TOP, duration=3000, parent=self.window())
            return
        title, template, _domain, latest, _spec = item
        go, prefer = self._choose_release(w, title, template,
                                          range(int(w.get("seen_max") or 0) + 1, latest + 1))
        if not go:
            return
        # Not marked seen here: acknowledge_downloaded() does it once the files
        # are on disk. Marked up front, a download that couldn't start, failed,
        # or was still queued when the app closed lost its episodes' "new"
        # (2026-12-09).
        self.download_new_signal.emit(*item, prefer)

    def _choose_release(self, w, title, template, episodes):
        """(go on, release) for downloading `episodes` of followed anime `w`: the
        release picker for the first of them, as the Downloader's Start does,
        when they come from a torrent -- a show no site has, Settings' Watchlist
        source "Torrent first", or an episode only out on torrent. The release:
        core.torrent.preference of the pick (saved as the one to follow next
        time, as the Downloader's), "website" (nothing seeded, the site picked
        instead), or None when no torrent is involved. (False, None): cancelled.
        Before, a Watchlist download took the release picked last in the
        Downloader, with no say in it."""
        from core import torrent
        from utils.config import config_lock
        from ui.downloader_tab import site_newest, watch_search_names
        from ui.release_picker import ReleasePickerDialog
        with config_lock:
            torrent_first = app_settings.get("watchlist_source", "torrent") == "torrent"
            last = (app_settings.get("torrent_pick") or {}).get("res") or "1080p"
        site = has_site(w)
        if site and not torrent_first and max(episodes) <= site_newest(template):
            return True, None                  # from the site: its own FHD / HD question
        names, season = watch_search_names(title, template)
        dlg = ReleasePickerDialog(title, names, season, min(episodes), self.window(),
                                  preferred_res=last, website_backup=site, episodes=episodes)
        if not dlg.exec():
            return False, None
        if dlg.use_website:
            return True, "website"
        prefer = torrent.preference(dlg.chosen)
        with config_lock:
            app_settings["torrent_pick"] = prefer
        save_config()
        return True, prefer

    def on_select_episodes(self, url):
        """Let the user pick a subset of one anime's new episodes, then download those."""
        from ui.downloader_tab import compact_episode_spec
        w = next((x for x in get_watchlist() if x.get("url") == url), None)
        if not w:
            return
        item = self._pending_download(w)
        if item is None:
            InfoBar.info("Nothing New", "No new episodes to download right now.",
                         position=InfoBarPosition.TOP, duration=3000, parent=self.window())
            return
        title, template, domain, latest, _spec = item
        seen = w.get("seen_max") or 0
        new_eps = list(range(seen + 1, latest + 1))

        dlg = EpisodeSelectDialog(title, new_eps, self.window())
        if not dlg.exec() or not dlg.selected:
            return
        chosen = sorted(dlg.selected)
        go, prefer = self._choose_release(w, title, template, chosen)
        if not go:
            return
        # "Seen" moves once they're on disk, across the unbroken run from the last
        # one seen (acknowledge_downloaded): an episode skipped here stays new.
        self.download_new_signal.emit(title, template, domain, latest,
                                      compact_episode_spec(chosen), prefer)

    def download_all_new(self):
        """Queue every followed anime that has new episodes. They download one after
        another (the engine runs a single task at a time)."""
        items = []
        for w in get_watchlist():
            item = self._pending_download(w)
            if item is not None:
                items.append((w["url"], item))
        if not items:
            InfoBar.info("Nothing New", "No new episodes across your Watchlist.",
                         position=InfoBarPosition.TOP, duration=3000, parent=self.window())
            return
        # Marked seen as each one lands (acknowledge_downloaded), not up front.
        InfoBar.success("Queued", f"Downloading new episodes for {len(items)} anime.",
                        position=InfoBarPosition.TOP, duration=4000, parent=self.window())
        self.download_all_signal.emit([i for _, i in items])

    # ---- Cloud sync handlers ----
    def _update_cloud_ui(self):
        enabled = bool(app_settings.get("cloud_notify_enabled", False))
        sub_id = app_settings.get("cloud_subscriber_id", "")
        self.switch_cloud.blockSignals(True)
        self.switch_cloud.setChecked(enabled)
        self.switch_cloud.blockSignals(False)

        if enabled and sub_id:
            # Shows no site has aren't sent (utils/config.cloud_sync_watchlist).
            n = sum(1 for w in get_watchlist() if not is_torrent_only(w))
            self.lbl_cloud_status.setText(f"✓ Active — {n} anime synced to cloud (checks even when PC is off)")
            self.lbl_cloud_status.setStyleSheet("color: #51cf66; font-size: 11px; background: transparent;")
        elif enabled:
            self.lbl_cloud_status.setText("Connecting / Registering with cloud...")
            self.lbl_cloud_status.setStyleSheet("color: #f39c12; font-size: 11px; background: transparent;")
        else:
            self.lbl_cloud_status.setText("Off: new episodes are only checked while your PC is on")
            self.lbl_cloud_status.setStyleSheet("color: #888888; font-size: 11px; background: transparent;")

    def _open_cloud_config(self):
        from utils.config import DEFAULT_CLOUD_SERVICE_URL
        dlg = CloudSettingsDialog(self.window())
        if not dlg.exec():
            # If user cancelled and cloud is not actively registered, turn switch back off
            if not app_settings.get("cloud_subscriber_id"):
                self.switch_cloud.blockSignals(True)
                self.switch_cloud.setChecked(False)
                self.switch_cloud.blockSignals(False)
            self._update_cloud_ui()
            return

        new_wh = dlg.wh_input.text().strip()
        if not new_wh:
            # User submitted an empty webhook
            if not app_settings.get("cloud_subscriber_id"):
                self.switch_cloud.blockSignals(True)
                self.switch_cloud.setChecked(False)
                self.switch_cloud.blockSignals(False)
            self._update_cloud_ui()
            InfoBar.warning("Webhook Required", "A Discord Webhook URL is required to enable cloud notifications.",
                            position=InfoBarPosition.TOP, duration=4000, parent=self.window())
            return

        s_url = app_settings.get("cloud_service_url") or DEFAULT_CLOUD_SERVICE_URL
        app_settings["cloud_service_url"] = s_url
        app_settings["discord_webhook"] = new_wh
        save_config()
        self.webhook_changed.emit(new_wh)

        self._connect_cloud(s_url, new_wh)

    def on_webhook_updated(self, webhook_url: str):
        self._update_cloud_ui()

    def webhook_edited(self, webhook_url):
        """The webhook was edited and left (Settings' field): a cloud registration
        moves to the new one, as the dialog's Save and connect did; emptied, the
        cloud notifications turn off (the server would still send to the old one)."""
        from utils.config import DEFAULT_CLOUD_SERVICE_URL
        webhook_url = (webhook_url or "").strip()
        if not webhook_url:
            if app_settings.get("cloud_notify_enabled") or self.switch_cloud.isChecked():
                self.switch_cloud.blockSignals(True)
                self.switch_cloud.setChecked(False)
                self.switch_cloud.blockSignals(False)
                self._on_cloud_toggle(False)
            return
        if (webhook_url != self._cloud_webhook
                and app_settings.get("cloud_notify_enabled") and self.switch_cloud.isChecked()):
            self._connect_cloud(app_settings.get("cloud_service_url") or DEFAULT_CLOUD_SERVICE_URL,
                                webhook_url)

    def _on_cloud_toggle(self, checked):
        from utils.config import DEFAULT_CLOUD_SERVICE_URL
        if checked:
            s_url = app_settings.get("cloud_service_url") or DEFAULT_CLOUD_SERVICE_URL
            wh_url = app_settings.get("discord_webhook", "")
            if not wh_url and self.ask_webhook is not None:
                self.switch_cloud.blockSignals(True)
                self.switch_cloud.setChecked(False)
                self.switch_cloud.blockSignals(False)
                self._update_cloud_ui()
                self.ask_webhook()
                InfoBar.warning("Webhook required", "Paste your Discord webhook URL in the Discord webhook "
                                "row, then turn this on.",
                                position=InfoBarPosition.TOP, duration=4000, parent=self.window())
                return
            if not wh_url:
                self._open_cloud_config()
                return
            self._connect_cloud(s_url, wh_url)
        else:
            import threading
            from utils.config import config_lock
            # Off now: cloud_unsubscribe() clears the flag only after its request
            # (up to 10 s), and _update_cloud_ui() below read the old True and
            # turned the switch back on under the mouse -- a pink track with the
            # knob on the left.
            with config_lock:
                app_settings["cloud_notify_enabled"] = False

            def _bg_unsub():
                from utils.config import set_windows_autostart
                cloud_unsubscribe()
                set_windows_autostart(False)
            threading.Thread(target=_bg_unsub, daemon=True).start()
            self._update_cloud_ui()
            InfoBar.info("Cloud Sync Disabled", "Removed registration from cloud service.",
                         position=InfoBarPosition.TOP, duration=3000, parent=self.window())

    def _connect_cloud(self, service_url, webhook_url):
        import threading
        self._cloud_webhook = webhook_url
        self.lbl_cloud_status.setText("Registering with cloud service...")
        self.lbl_cloud_status.setStyleSheet("color: #f39c12; font-size: 11px; background: transparent;")

        def _bg_reg():
            try:
                ok, msg = cloud_register_and_sync(service_url, webhook_url)
            except Exception as e:
                ok, msg = False, f"{type(e).__name__}: {e}"
            try:
                self.cloud_answered.emit(bool(ok), str(msg))
            except RuntimeError:            # the window closed meanwhile
                pass

        threading.Thread(target=_bg_reg, daemon=True).start()

    def _on_cloud_answer(self, ok, msg):
        (self._on_reg_success if ok else self._on_reg_failed)(msg)

    def _on_reg_success(self, msg):
        self._update_cloud_ui()
        # Startup entry AND a watcher right now -- registering alone left nothing
        # to react to a Discord click until the next launch or login.
        from utils.config import start_background_watcher
        start_background_watcher()
        InfoBar.success("Cloud Notifications & Remote Queue Active", msg,
                        position=InfoBarPosition.TOP, duration=4000, parent=self.window())

    def _on_reg_failed(self, msg):
        self.switch_cloud.blockSignals(True)
        self.switch_cloud.setChecked(False)
        self.switch_cloud.blockSignals(False)
        self._update_cloud_ui()
        InfoBar.error("Cloud Connection Failed", msg,
                      position=InfoBarPosition.TOP, duration=5000, parent=self.window())
