import os
import threading
import sys
from urllib.parse import unquote

from PyQt6.QtCore import Qt, QTimer, QThread, pyqtSignal
from PyQt6.QtGui import QIntValidator
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFileDialog, QSizePolicy)

# THE UPGRADE: We are using Fluent Widgets for everything!
from qfluentwidgets import (PushButton, LineEdit, CheckBox,
                            ComboBox, Slider, SmoothScrollArea, SpinBox, ToolButton,
                            InfoBar, InfoBarPosition)

from utils.config import app_settings, sites_data, save_config, config_lock
from core.signals import signals
from core.selenium_engine import run_selenium_task, launch_visible_browser
from ui import icons
from ui import theme as t
from ui.styles import apply_danger_style
from ui.secret_field import SecretLineEdit
from utils.naming import safe_folder_name


# Sentinel stored in selected_sound to mean "no finish sound". Distinct from ""
# (unset), which falls back to the built-in default.
SOUND_NONE = "__none__"


class FillerLookupThread(QThread):
    """A profile's filler episode numbers, once: from animefillerlist.com by the
    anime's names (the profile's, and its AniList names), whatever it downloads
    from; from its download site only when that list hasn't got the anime.

    Both sites list every episode of the show on any single episode page -- witanime
    badges them "فيلر", animerco writes "- فلر" into the list item -- so one page is
    enough, whichever episode it is. Runs off the GUI thread because witanime's page
    is ~900 KB.
    """
    done = pyqtSignal(list, str, str)   # (episode numbers, error message, source site)
    LIST_NAME = "animefillerlist.com"

    def __init__(self, url_template, title="", parent=None, names=()):
        super().__init__(parent)
        self.url_template = url_template or ""
        self.title = title or ""
        self.names = [self.title] + [n for n in names or () if n]

    def run(self):
        from core.anilist_search import anilist_id_of
        from core.filler import fillerlist_filler
        problem = ""
        try:
            found = fillerlist_filler(self.names)
        except Exception as err:
            found, problem = None, f"{self.LIST_NAME} couldn't be reached ({type(err).__name__})"
        if found is not None:
            self.done.emit(list(found[0]), "", self.LIST_NAME)
            return
        url = self.url_template.replace("{x}", "1")
        if not url.startswith("http") or anilist_id_of(url) or self.isInterruptionRequested():
            # No download site to ask (a show from torrents): the list was the answer.
            self.done.emit([], problem, self.LIST_NAME)
            return
        self._from_sites(url)

    def _from_sites(self, url):
        from core.filler import parse_filler_episodes
        from ui.search_tab import site_display_name, extract_domain
        here = site_display_name(extract_domain(url))
        try:
            episodes = parse_filler_episodes(self._page(url))
        except Exception as err:
            self.done.emit([], f"{type(err).__name__}: {err}", "")
            return
        # Ask the other site as well, and merge -- filler numbering belongs to the
        # anime, so both lists describe the same episodes.
        #
        # "Only when this site found nothing" was the obvious rule and it is wrong:
        # animerco marks 2 of Bleach's 366 episodes where witanime marks 163, so a
        # non-empty answer there is not a complete one. An animerco profile
        # therefore always asks witanime (one fetch, about a second, far better
        # data), while a witanime profile only bothers when it came up empty --
        # animerco needs a browser, takes ~5 s, and rarely adds anything.
        from core.filler import wants_other_site
        want_other = wants_other_site(url, episodes)
        other, source = [], ""
        if want_other and not self.isInterruptionRequested():
            try:
                other, source = self._from_other_site(url)
            except Exception:
                other, source = [], ""      # a failed fallback is just "none found"

        merged = sorted(set(episodes) | set(other))
        if episodes and other:
            label = f"{here} + {source}"
        elif other:
            label = source
        else:
            label = here
        self.done.emit(merged, "", label if merged else here)

    def _page(self, url):
        """The page's HTML, fetched the way the app already reaches that site."""
        if "witanime" in url:
            from ui.search_tab import fetch_anime_page
            return fetch_anime_page(url)
        # animerco serves this list to a normal headless browser.
        from ui.search_tab import _make_headless_driver
        driver = _make_headless_driver()
        try:
            driver.get(url)
            return driver.page_source
        finally:
            try:
                driver.quit()
            except Exception:
                pass

    def _from_other_site(self, url):
        """(episodes, site name) for the same anime on the other supported site."""
        from urllib.parse import quote
        from core.filler import parse_filler_episodes, pick_cross_site_match
        from ui.search_tab import (SUPPORTED_SITES, fetch_anime_page,
                                   parse_witanime_results, site_display_name,
                                   page_anchors, _make_headless_driver)
        if not self.title or self.isInterruptionRequested():
            return [], ""

        if "witanime" in url:               # witanime profile -> ask animerco
            domain = "eta.animerco.org"
            search = SUPPORTED_SITES[domain].replace("{query}", quote(self.title))
            driver = _make_headless_driver()
            try:
                driver.get(search)
                rows = [{"title": (r.get("title") or r.get("text") or "").strip(),
                         "link": r.get("href", "")}
                        for r in page_anchors(driver) if "/animes/" in (r.get("href") or "")]
                hit = pick_cross_site_match(self.title, rows)
                if not hit:
                    return [], ""
                driver.get(hit["link"])
                page = driver.page_source
            finally:
                try:
                    driver.quit()
                except Exception:
                    pass
            # animerco marks filler on EPISODE pages, so follow the first episode.
            first = self._first_animerco_episode(page)
            return (parse_filler_episodes(self._page(first)) if first else []), "animerco"

        domain = "witanime.site"            # animerco profile -> ask witanime
        search = SUPPORTED_SITES[domain].replace("{query}", quote(self.title))
        hit = pick_cross_site_match(self.title, parse_witanime_results(fetch_anime_page(search)))
        if not hit:
            return [], ""
        return parse_filler_episodes(fetch_anime_page(hit["link"])), site_display_name(domain)

    @staticmethod
    def _first_animerco_episode(html):
        import re
        found = re.search(r'''href=['"]([^'"]*/episodes/[^'"]+)['"]''', html or "", re.I)
        return found.group(1) if found else ""


from ui.section_panel import setting_label  # noqa: E402  (shared with Settings)


def builtin_sound_path():
    """Absolute path to the app's bundled default finish sound (frozen or source)."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, "assets", "finishingDownloadSound.wav")
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "assets", "finishingDownloadSound.wav")


def site_newest(template):
    """The newest episode the website has for a followed anime's episode link,
    as its last Watchlist check found (site_max); a huge number when unknown,
    so nothing is taken for torrent-only."""
    from utils.config import get_watchlist
    key = (template or "").rstrip("/")
    for w in get_watchlist():
        if key and (w.get("latest_template") or "").rstrip("/") == key and w.get("site_max") is not None:
            return int(w["site_max"])
    return 10 ** 9


def watch_search_names(title, template):
    """([names], season) a Watchlist download of `title` searches the torrent
    sites by: those of the profile start_watch_download runs it under (the
    release picker lists what that run will find)."""
    from core import torrent
    from core.anilist_search import anilist_id_of
    from ui.search_tab import torrent_profile_for
    from utils.config import get_watchlist
    aid = anilist_id_of(template)
    with config_lock:
        key = (torrent_profile_for(sites_data, aid) if aid else None) or safe_folder_name(title) or "Anime"
        known = key in sites_data
    names, season = torrent.show_names(key)
    if aid and not known:
        # Held for the run only (_start_torrent_watch): AniList's names from the Watchlist.
        entry = next((w for w in get_watchlist() if w.get("url") == template), {})
        names += [n for n in (entry.get("torrent_names") or [title]) if n and n not in names]
    return names, season


_transient_runs = iter(range(1, 10 ** 9))


def hold_transient(site_key, profile):
    """Put an in-memory profile under `site_key` for one run, removed when that
    run ends. Returns the clean-up (connected to the run's end).

    Each run owns its copy: two queued downloads of the same show (Discord's Ep 5,
    then Ep 6) share the key, and the first run's clean-up removed the profile
    the second had just started on -- "Invalid Profile" (2026-12-09)."""
    token = next(_transient_runs)
    with config_lock:
        sites_data[site_key] = dict(profile, _transient=token)

    def cleanup(*_a):
        with config_lock:
            if (sites_data.get(site_key) or {}).get("_transient") == token:
                sites_data.pop(site_key, None)
        for sig in (signals.task_finished, signals.task_cancelled):
            try:
                sig.disconnect(cleanup)
            except Exception:
                pass
    signals.task_finished.connect(cleanup)
    signals.task_cancelled.connect(cleanup)
    return cleanup


def _is_transient(site_key):
    with config_lock:
        return site_key not in sites_data or bool((sites_data.get(site_key) or {}).get("_transient"))


def compact_episode_spec(nums):
    """Collapse a list of episode numbers into a compact spec string ('1-5, 8-12')."""
    nums = sorted(set(nums))
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
        i = j + 1
    return ", ".join(out)


def episodes_phrase(nums):
    """What a download would fetch, as the Downloader says it: "Episode 7",
    "4 episodes: 9, 10, 11 and 12", "24 episodes: 1 to 24". Runs of five or more
    are given as "from to", shorter ones listed."""
    nums = sorted(set(nums))
    if not nums:
        return "No episodes chosen"
    if len(nums) == 1:
        return f"Episode {nums[0]}"
    parts = []
    for token in compact_episode_spec(nums).split(", "):
        a, _, b = token.partition("-")
        if not b:
            parts.append(a)
        elif int(b) - int(a) >= 4:
            parts.append(f"{a} to {b}")
        else:
            parts.extend(str(n) for n in range(int(a), int(b) + 1))
    listed = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return f"{len(nums)} episodes: {listed}"


def spec_to_ranges(text):
    """Parse a spec string ('1-5, 8-12', '5') into a list of (from, to) tuples.
    Tolerant -- unparseable tokens are skipped. Used to seed the range picker."""
    ranges = []
    for tok in (text or "").split(","):
        tok = tok.strip().replace("–", "-").replace("—", "-")   # normalize en/em dashes
        if not tok:
            continue
        if "-" in tok:
            parts = [p.strip() for p in tok.split("-")]
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                ranges.append((int(parts[0]), int(parts[1])))
        elif tok.isdigit():
            ranges.append((int(tok), int(tok)))
    return ranges


def opening_spec(stored, missing):
    """The episodes shown chosen when an anime is opened in the Downloader: the
    ones remembered from last time -- unless nothing is remembered, or all of it
    is downloaded already while the Library knows of episodes that aren't. Then
    the first of those (it offered episode 1 of a show watched up to 5 and
    downloaded up to 8)."""
    if missing:
        remembered = {ep for a, b in spec_to_ranges(stored) for ep in range(a, min(b, a + 5000) + 1)}
        if not remembered & set(missing):
            return str(min(missing))
    return stored or "1"


def library_missing(profile, download_dir):
    """The episodes of `profile`'s season the Library knows of but that aren't
    downloaded; [] when it isn't in the Library (or the Library can't be read)."""
    from ui.downloader_overview import describe, library_part
    try:
        entry, part = library_part(profile)
        return describe(entry, part, download_dir)[2] if entry is not None else []
    except Exception:
        return []


class EpisodeRangePicker(QWidget):
    """Pick episodes as one or more inclusive From/To ranges.

    One range is always shown; 'Add range' (at the end of the last range) adds
    more so gaps are possible (e.g. 1-5 and 8-12). No syntax for the user to get
    wrong -- the number boxes can't hold letters or negatives. Emits `changed`
    on any edit, and serializes to/from the compact spec string used elsewhere.
    """
    changed = pyqtSignal()
    LABEL_W = 80                   # the Download form's label column: "Episodes" / "and" / "Save to"
    ROW_SPACING = 12

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows = []
        self._limits = None        # (first, last) episode the anime has, if known

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._rows_box = QVBoxLayout()
        self._rows_box.setSpacing(8)
        root.addLayout(self._rows_box)

        # Rides at the end of the last range (moved there as ranges come and go),
        # not on a row of its own under them.
        self.btn_add = t.make_button("Add range", "normal", icons.Regular.ADD)
        self.btn_add.setParent(self)
        self.btn_add.clicked.connect(self._on_add_clicked)

        self._add_row()   # always start with one range

    def _on_add_clicked(self):
        self._add_row()
        self.changed.emit()

    def _add_row(self, a=1, b=1):
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(self.ROW_SPACING)

        # "Episodes [− 9 +] to [− 12 +]", and "and [..] to [..]" for each extra range.
        lbl_from = t.label("Episodes", 14, 600)
        lbl_from.setFixedWidth(self.LABEL_W)
        sp_from = t.Stepper()
        sp_to = t.Stepper()
        for sp, val in ((sp_from, a), (sp_to, b)):
            self._apply_limits(sp)
            sp.setValue(val)          # clamped into the anime's episodes when known
            sp.setFixedWidth(136)
        lbl_to = t.label("to", 14, 400, t.MUTED)
        sp_from.valueChanged.connect(self.changed.emit)
        sp_to.valueChanged.connect(self.changed.emit)

        btn_rm = t.make_button("", "normal", icons.Regular.CLOSE,
                               extra="QPushButton { padding: 0; }")    # the icon centred in 40 x 40
        btn_rm.setFixedSize(40, 40)
        btn_rm.setToolTip("Remove this range")

        h.addWidget(lbl_from)
        h.addWidget(sp_from)
        h.addWidget(lbl_to)
        h.addWidget(sp_to)
        h.addWidget(btn_rm)
        h.addStretch(1)

        entry = {"widget": row, "from": sp_from, "to": sp_to, "rm": btn_rm, "label": lbl_from}
        btn_rm.clicked.connect(lambda: self._remove_row(entry))
        self._rows.append(entry)
        self._rows_box.addWidget(row)
        self._update_remove_buttons()
        return entry

    def _remove_row(self, entry):
        if len(self._rows) <= 1:
            return
        self._rows.remove(entry)
        self._drop_row(entry["widget"])
        self._update_remove_buttons()
        self.changed.emit()

    def _drop_row(self, widget):
        # Hidden and deleted in place. setParent(None) made the row a window of
        # its own, and the show Qt queued when it joined the layout then opened it
        # as an empty "python" window (set_spec runs twice in a row on a load).
        if self.btn_add.parent() is widget:      # 'Add range' lives on; the row doesn't
            widget.layout().removeWidget(self.btn_add)
            self.btn_add.setParent(self)
        self._rows_box.removeWidget(widget)
        widget.hide()
        widget.deleteLater()

    def _update_remove_buttons(self):
        # No point removing the only range -- hide its ✕.
        only = len(self._rows) <= 1
        for i, e in enumerate(self._rows):
            e["rm"].setVisible(not only)
            e["label"].setText("Episodes" if i == 0 else "and")
        self._dock_add_button()

    def _dock_add_button(self):
        """Put 'Add range' after the last range's boxes (and its ✕)."""
        if not self._rows:
            return
        row = self._rows[-1]["widget"]
        if self.btn_add.parent() is row:
            return
        old = self.btn_add.parentWidget()
        if old is not None and old is not self and old.layout() is not None:
            old.layout().removeWidget(self.btn_add)
        h = row.layout()
        h.insertWidget(h.count() - 1, self.btn_add)      # before the row's stretch
        self.btn_add.show()

    def _apply_limits(self, sp):
        if self._limits:
            first, last = self._limits
            sp.setRange(first, last)
            sp.setToolTip(f"This anime has episodes {first}–{last}.")
        else:
            sp.setRange(0, 99999)
            sp.setToolTip("")

    def set_limits(self, limits):
        """Cap every box to (first, last) -- the anime's real episodes -- or lift
        the cap with None. Values already outside are pulled inside."""
        self._limits = tuple(limits) if limits else None
        for e in self._rows:
            for sp in (e["from"], e["to"]):
                self._apply_limits(sp)

    def limits(self):
        return self._limits

    def ranges(self):
        return [(e["from"].value(), e["to"].value()) for e in self._rows]

    def episodes(self):
        """Return (sorted_unique_episode_list, None) or ([], error_message)."""
        eps = set()
        for a, b in self.ranges():
            if a > b:
                return [], f"{a} to {b} runs backwards. Put the smaller number first."
            eps.update(range(a, b + 1))
        if not eps:
            return [], "Pick at least one episode."
        return sorted(eps), None

    def spec(self):
        """Compact spec string for saving/history; falls back to raw ranges if invalid."""
        eps, err = self.episodes()
        if not err:
            return compact_episode_spec(eps)
        return ", ".join(f"{a}-{b}" if a != b else str(a) for a, b in self.ranges())

    def set_spec(self, text):
        """Fill the boxes with a spec ("1-5, 8-12").

        A spec handed in -- a saved range, a History re-download -- names episodes
        that do exist (they were picked or downloaded before), so it widens the
        limits rather than being bent to fit them: replacing it once turned a "25-26"
        re-download into all 24 episodes. The limits only stop typing past them.
        """
        ranges = spec_to_ranges(text) or [(1, 1)]
        if self._limits:
            first, last = self._limits
            lo = min([first] + [a for a, _b in ranges])
            hi = max([last] + [b for _a, b in ranges])
            if (lo, hi) != (first, last):
                self.set_limits((lo, hi))
        for e in list(self._rows):
            self._drop_row(e["widget"])
        self._rows.clear()
        for a, b in ranges:
            self._add_row(a, b)
        self._update_remove_buttons()


def encode_check_url(url):
    """Percent-encode a Base URL's path/query so it can be requested.

    These profiles' Base URLs often hold raw Arabic (…/episode/one-piece-الحلقة-444/),
    and urllib's Request() raises UnicodeEncodeError on a non-ASCII URL before any
    request goes out. Already-encoded URLs pass through unchanged ('%' stays safe), so
    this is idempotent.
    """
    import urllib.parse
    sp = urllib.parse.urlsplit(url or "")
    return urllib.parse.urlunsplit((
        sp.scheme,
        sp.netloc,
        urllib.parse.quote(sp.path, safe="/%~"),
        urllib.parse.quote(sp.query, safe="=&%~"),
        "",
    ))


class ConnectionCheckThread(QThread):
    """Check a profile's Base URL is reachable, off the UI thread -- so clicking
    Start never freezes the window while the network connection times out."""
    result = pyqtSignal(bool, str)   # (ok, error_message)

    def __init__(self, url):
        super().__init__()
        self.url = url

    def run(self):
        ok, err = False, ""
        try:
            import urllib.request, urllib.parse, ssl, socket
            from urllib.error import HTTPError
            # Encode first: a raw-Arabic Base URL would otherwise raise
            # UnicodeEncodeError here and skip both reachability tiers below.
            check_url = encode_check_url(self.url)
            req = urllib.request.Request(
                check_url,
                headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                         'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'}
            )
            if self.isInterruptionRequested():
                self.result.emit(False, "cancelled")
                return
            try:
                # Tier 1: standard TLS-verified reach.
                with urllib.request.urlopen(req, timeout=5.0):
                    ok = True
            except HTTPError:
                ok = True   # any HTTP status means the server is alive
            except Exception as first_err:
                s = str(first_err).lower()
                if any(w in s for w in ["ssl", "cert", "handshake", "verification", "untrusted"]):
                    # Tier 2: only if it failed on TLS validation, retry unverified.
                    try:
                        ctx = ssl._create_unverified_context()
                        with urllib.request.urlopen(req, timeout=5.0, context=ctx):
                            ok = True
                    except HTTPError:
                        ok = True
                    except Exception as fb:
                        err = str(fb)
                else:
                    err = str(first_err)
            # Tier 3: DNS resolves -> site is up even if Cloudflare reset the socket.
            if not ok:
                host = urllib.parse.urlsplit(self.url).netloc.split(':')[0]
                try:
                    if host:
                        socket.gethostbyname(host)
                        ok = True
                except Exception as dns_err:
                    # Tier 4: the machine's resolver is the problem, not the site. ISP
                    # resolvers routinely return NXDOMAIN for these domains, and every
                    # tier above this one goes through that same resolver, so the check
                    # failed while the download would have worked: all three browsers
                    # pass --host-resolver-rules built from Google Public DNS (see
                    # utils.browser_flags). Ask the same resolver they use before
                    # blocking Start over a name the browser can resolve fine.
                    resolved = False
                    if host:
                        try:
                            from utils.browser_flags import google_resolve
                            resolved = bool(google_resolve(host))
                        except Exception:
                            resolved = False
                    if resolved:
                        ok = True
                    else:
                        err = f"DNS resolution failed: {dns_err}"
        except Exception as e:
            # Any unexpected failure must still report back, or Start stays disabled.
            err = str(e)
        self.result.emit(ok, err)


class ProfileCoverThread(QThread):
    """AniList covers for profiles with none (utils/profile_covers.py), one at a
    time; found() after each one saved."""
    found = pyqtSignal()

    def __init__(self, profiles):
        super().__init__()
        self.profiles = profiles

    def run(self):
        from core.torrent import show_names
        from utils import profile_covers
        for name in self.profiles:
            if self.isInterruptionRequested():
                return
            try:
                names, _season = show_names(name)
                if profile_covers.fetch(name, names):
                    self.found.emit()
            except Exception:
                continue


class DownloaderWidget(QWidget):
    goto_profiles_signal = pyqtSignal()   # asks the main window to open Profile Manager
    webhook_changed = pyqtSignal(str)     # notifies when Discord webhook is edited

    def __init__(self, parent=None):
        super().__init__(parent)

        self._episodes_valid = True
        self._checking = False   # True while the async connection check is in flight
        self._conn_infobar = None   # the on-screen connection-failure bar, if any
        # True whenever the inputs are disabled -- a task is running OR there is no
        # profile to run. Toggling auto/manual must not re-enable controls in either.
        self._inputs_locked = False
        self.last_download_folder = ""    # set per task, used by "Start Watching"
        self.last_download_episodes = []  # episode numbers of the most recent task
        self.last_download_params = None  # full task args, for retrying failed episodes
        self.last_watch_meta = None       # (title, template, domain) of a Watchlist task

        # Debounced config saver -- coalesces rapid setting edits into one disk write.
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(save_config)

        # Design A (ui/theme.py): the page on its own ground colour.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        t.styled(self, lambda: f"DownloaderWidget {{ background: {t.GROUND}; }}")
        # What is downloading right now, for the season bar: {episode: percent}.
        self._live, self._live_profile = {}, ""
        self._failed = {}            # {profile: episodes that failed in this session}

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)

        # Fluent Scroll Area
        self.scroll = SmoothScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        self.content = QWidget()
        self.content.setStyleSheet("QWidget { background: transparent; }")

        main_layout = QVBoxLayout(self.content)
        main_layout.setSpacing(0)
        main_layout.setContentsMargins(28, 4, 28, 48)

        # The Downloader asks only what to download. Every preference is built
        # here too (same widgets, same code) but into panels the Settings page
        # shows (ui/settings_tab.py): download_settings, notify_settings and
        # btn_profile. They stay hidden children of this page until then.
        self.download_settings = QWidget(self)
        settings_layout = QVBoxLayout(self.download_settings)
        settings_layout.setContentsMargins(0, 0, 0, 0)
        settings_layout.setSpacing(12)
        self.notify_settings = QWidget(self)
        notify_layout = QVBoxLayout(self.notify_settings)
        notify_layout.setContentsMargins(0, 0, 0, 0)
        notify_layout.setSpacing(12)
        for panel in (self.download_settings, self.notify_settings):
            panel.setStyleSheet("QWidget { background: transparent; }")
            panel.hide()

        # "This week": the heading, then the week board (ui/week_board.py). With
        # nothing followed there is no week to show, and the page says what it does.
        head = QVBoxLayout()
        head.setContentsMargins(*t.HEADER_MARGINS)
        head.setSpacing(t.LEAD_GAP)
        self.lbl_title = t.page_title("This week")
        self.lbl_subtitle = t.label("Pick a show to download its episodes.", 15, 400, t.MUTED)
        head.addWidget(self.lbl_title)
        head.addWidget(self.lbl_subtitle)
        main_layout.addLayout(head)
        from ui.week_board import WeekBoard
        self.week = WeekBoard()
        self.week.show_chosen.connect(self._choose_profile)
        self.week.needs_profile.connect(self._no_profile_for)
        self.week.download_requested.connect(self.download_from_board)
        self.week.watch_requested.connect(self.watch_from_board)
        main_layout.addWidget(self.week)
        main_layout.addSpacing(12)
        # Today is the board's first box: just after midnight it moves on a day,
        # even with the window left open on this tab.
        self._day_timer = QTimer(self)
        self._day_timer.setSingleShot(True)
        self._day_timer.timeout.connect(self._new_day)
        self._arm_day_timer()

        self.btn_profile = PushButton(icons.Regular.WEBSITE, "Open the app's browser", self)
        self.btn_profile.setToolTip("For site logins and browser extensions: the website downloads "
                                    "use this browser's profile.")
        self.btn_profile.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_profile.clicked.connect(lambda: threading.Thread(target=launch_visible_browser, daemon=True).start())
        self.btn_profile.hide()

        settings_layout.addWidget(setting_label("Download folder", first=True))
        dir_layout = QHBoxLayout()
        
        # Fluent LineEdit
        self.txt_dir = LineEdit()
        self.txt_dir.setText(app_settings.get("download_dir", r"C:\Downloads"))
        self.txt_dir.setReadOnly(True)
        
        btn_browse_dir = PushButton(icons.Regular.FOLDER, "Browse")
        btn_browse_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_browse_dir.setMinimumWidth(105)
        btn_browse_dir.clicked.connect(self.browse_folder)
        
        dir_layout.addWidget(self.txt_dir, 1)
        dir_layout.addWidget(btn_browse_dir)
        settings_layout.addLayout(dir_layout)

        # Profile dropdown + a "Create Profile" button shown only when there are none.
        site_row = QHBoxLayout()
        site_row.setSpacing(8)
        self.combo_site = ComboBox()
        self.combo_site.setToolTip("Any anime you have a profile for, followed or not")
        self.combo_site.setMinimumWidth(240)
        self.combo_site.setMaximumWidth(320)
        from qfluentwidgets import setCustomStyleSheet

        def style_combo():
            qss = (f"ComboBox {{ background: {t.RAISED}; border: none; border-radius: 11px;"
                   f" padding: 0 34px 0 14px; min-height: 40px; color: {t.TEXT};"
                   f" font-family: {t.css_family()}; font-size: 14px; font-weight: 600;"
                   f" text-align: left; }}"
                   f"ComboBox:hover {{ background: {t.RAISED2}; }}"
                   f"ComboBox:pressed {{ background: {t.RAISED2}; }}"
                   f"ComboBox:disabled {{ color: {t.FAINT}; }}")
            setCustomStyleSheet(self.combo_site, qss, qss)
        style_combo()
        t.on_change(style_combo)                 # follows the background colour
        self.combo_site.currentTextChanged.connect(self.on_site_select)
        site_row.addWidget(self.combo_site, 1)

        self.btn_goto_profiles = t.make_button("Create Profile", "normal", icons.Regular.ADD)
        self.btn_goto_profiles.setToolTip("Open Profile Manager to add a website profile")
        self.btn_goto_profiles.clicked.connect(self.goto_profiles_signal.emit)
        self.btn_goto_profiles.hide()
        site_row.addWidget(self.btn_goto_profiles)

        # The profile's address template ("https://site/episode/name-{x}"): for
        # the Profile Manager, not here. Kept (code reads and writes it), not shown.
        self.lbl_url = QLabel("No profile selected", self)
        self.lbl_url.hide()

        # The chosen anime as the Library knows it (ui/downloader_overview.py), as
        # the head of design A's sheet: cover, title, one line; the picker beside it.
        from ui.downloader_overview import AnimeOverview
        self.overview = AnimeOverview()
        self.overview.missing_requested.connect(self._select_episodes)
        # The anime is picked on the overview's carousel of covers; the dropdown
        # stays, hidden, as the list behind it (everything reads combo_site). A
        # pick is loaded once the carousel stops moving: loading it (the Library,
        # the folder, the settings file) in the middle of the move made it stutter,
        # and scrolling past five anime loads the fifth only.
        self.combo_site.hide()
        self._carousel_pending = False
        self._carousel_apply = QTimer(self)
        self._carousel_apply.setSingleShot(True)
        self._carousel_apply.setInterval(15)      # the move's last frame is drawn first
        self._carousel_apply.timeout.connect(self._apply_carousel_pick)
        self.overview.carousel.picked.connect(self._on_carousel_pick)
        self.overview.carousel.settled.connect(self._on_carousel_settled)
        from PyQt6.QtWidgets import QFrame
        self.sheet = QFrame()
        self.sheet.setObjectName("ASheet")
        t.rounded_panel(self.sheet, "SHEET", 24)
        sheet = QVBoxLayout(self.sheet)
        sheet.setContentsMargins(26, 24, 26, 26)
        sheet.setSpacing(0)
        top = QHBoxLayout()
        top.setSpacing(22)
        top.addWidget(self.overview, 1)
        top.addLayout(site_row)
        top.setAlignment(site_row, Qt.AlignmentFlag.AlignTop)
        sheet.addLayout(top)

        # The season as one bar (ui/episode_bar.py); clicking picks the range.
        from ui.episode_bar import EpisodeBar
        self.ep_bar = EpisodeBar()
        self.ep_bar.range_picked.connect(self._on_bar_picked)
        sheet.addSpacing(26)
        sheet.addWidget(self.ep_bar)

        # Source first (it decides what Start does), then which episodes.
        self._build_source_options(main_layout)

        concurrency_label = setting_label("Downloads at once", hint="")
        settings_layout.addWidget(concurrency_label)
        self.chk_auto_concurrency = CheckBox("Choose automatically from my connection speed")
        self.chk_auto_concurrency.setChecked(app_settings.get("concurrency_auto", True))
        self.chk_auto_concurrency.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chk_auto_concurrency.stateChanged.connect(self.on_auto_concurrency_toggled)
        settings_layout.addWidget(self.chk_auto_concurrency)

        self.spin_concurrency = SpinBox()
        self.spin_concurrency.setRange(1, 6) # Allow 1 to 6 simultaneous downloads
        self.spin_concurrency.setValue(app_settings.get("concurrency", 3)) # Default to 3
        self.spin_concurrency.valueChanged.connect(self.save_settings)
        self.spin_concurrency.setFocusPolicy(Qt.FocusPolicy.StrongFocus) # Click and Tab focus only, no Wheel focus!
        self.spin_concurrency.wheelEvent = lambda e: e.ignore() # Pass scroll events to parent
        settings_layout.addWidget(self.spin_concurrency)

        self.lbl_concurrency_hint = concurrency_label.info      # its text changes with the mode

        # A switch, like the app's other on/off preferences (a checkbox is for a
        # choice inside a form, such as "Use my connection speed" beside its number).
        self.chk_headless = t.SwitchRow("Hide the browser while downloading")
        self.chk_headless.setToolTip("Website downloads load the site in a hidden browser window. Turn "
                                     "this off to watch what it does, for example when a site changes.")
        self.chk_headless.setChecked(app_settings.get("headless", True))
        self.chk_headless.toggled.connect(self.save_settings)
        settings_layout.addWidget(self.chk_headless)

        # A new episode only out in HD so far, for Watchlist and Discord downloads
        # (core/hd_choice.py). "Do this every time" in that question sets it too.
        from core import hd_choice
        settings_layout.addWidget(self.torrent_settings_box)
        settings_layout.addWidget(setting_label(
            "When 1080p isn't available yet",
            hint="For website episodes the Watchlist and Discord download. Sites often post HD first and "
                 "FHD a few minutes later; downloads you start yourself take HD when FHD isn't there."))
        self._hd_choices = [hd_choice.ASK, hd_choice.HD, hd_choice.WAIT]
        self.combo_hd = ComboBox()
        self.combo_hd.addItems(["Ask me each time", "Download HD (720p) right away",
                                f"Wait up to {hd_choice.WAIT_SECONDS // 60} minutes for FHD (1080p)"])
        self.sync_hd_choice()
        self.combo_hd.currentIndexChanged.connect(self._on_hd_choice_changed)
        settings_layout.addWidget(self.combo_hd)

        notify_layout.addWidget(setting_label("Sound when downloads finish", first=True))
        sound_layout = QHBoxLayout()
        
        self.combo_sound = ComboBox()
        self.combo_sound.currentTextChanged.connect(self.on_sound_change)
        self.combo_sound.setFixedHeight(40)
        sound_layout.addWidget(self.combo_sound, 1) 
        
        self.btn_play_sound = PushButton(icons.Regular.PLAY, "Play")
        self.btn_play_sound.setFixedHeight(40)
        self.btn_play_sound.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play_sound.clicked.connect(self.preview_sound)
        sound_layout.addWidget(self.btn_play_sound)
        
        self.btn_add_sound = PushButton(icons.Regular.ADD, "Add Sound")
        self.btn_add_sound.setFixedHeight(40)
        self.btn_add_sound.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_sound.clicked.connect(self.browse_custom_sound)
        sound_layout.addWidget(self.btn_add_sound)
        
        self.btn_delete_sound = ToolButton(icons.DELETE, self)
        self.btn_delete_sound.setObjectName("Danger")
        apply_danger_style(self.btn_delete_sound)
        self.btn_delete_sound.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_delete_sound.setFixedSize(40, 40)
        self.btn_delete_sound.clicked.connect(self.delete_custom_sound)
        sound_layout.addWidget(self.btn_delete_sound)

        notify_layout.addLayout(sound_layout)
        
        self.volume_container = QWidget()
        vol_layout = QHBoxLayout(self.volume_container)
        vol_layout.setContentsMargins(0, 0, 0, 0)
        
        self.unmute_volume = app_settings.get("volume", 100)
        
        self.btn_mute = ToolButton(icons.VOLUME, self)
        self.btn_mute.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mute.setFixedSize(40, 32)
        self.btn_mute.clicked.connect(self.toggle_mute)
        vol_layout.addWidget(self.btn_mute)
        
        # Fluent Slider
        self.slider_vol = Slider(Qt.Orientation.Horizontal)
        self.slider_vol.setCursor(Qt.CursorShape.PointingHandCursor)
        self.slider_vol.setRange(0, 100)
        self.slider_vol.setValue(app_settings.get("volume", 100))
        self.slider_vol.valueChanged.connect(self.on_volume_change)
        vol_layout.addWidget(self.slider_vol, 1)
        
        self.txt_vol = LineEdit()
        self.txt_vol.setText(str(self.slider_vol.value()))
        self.txt_vol.setValidator(QIntValidator(0, 100))
        self.txt_vol.setFixedWidth(50) 
        self.txt_vol.textEdited.connect(self.on_volume_typed)
        vol_layout.addWidget(self.txt_vol)

        notify_layout.addWidget(self.volume_container)

        self.chk_win_notify = CheckBox("Show Windows notifications")
        self.chk_win_notify.setToolTip("When downloads finish or new episodes are found, "
                                       "while the app isn't the window you're using.")
        self.chk_win_notify.setChecked(bool(app_settings.get("windows_notifications", True)))
        self.chk_win_notify.toggled.connect(self._on_win_notify_toggled)
        notify_layout.addWidget(self.chk_win_notify)

        self.refresh_sound_dropdown()
        self.on_volume_change(self.slider_vol.value())

        notify_layout.addWidget(setting_label(
            "Discord webhook", hint="Posts in your Discord channel when downloads finish or new "
                                    "episodes are found."))
        # Masked, with an eye button that toggles it visible: anyone holding this URL
        # can post to the channel, and it used to sit in plain text in every screenshot.
        self.txt_webhook = SecretLineEdit()
        self.txt_webhook.setText(app_settings.get("discord_webhook", ""))
        self.txt_webhook.setPlaceholderText("https://discord.com/api/webhooks/...")
        self.txt_webhook.textChanged.connect(self.save_settings)
        notify_layout.addWidget(self.txt_webhook)

        self.ep_picker = EpisodeRangePicker()
        self.ep_picker.changed.connect(self.save_settings)
        self.ep_picker.changed.connect(self._update_episode_feedback)

        # Leave out the anime's filler episodes (core/filler.py: animefillerlist.com,
        # the download site only for an anime that list hasn't got).
        self._filler_thread = None
        self._filler_pending = False
        self.chk_skip_filler = t.SwitchRow("Skip filler episodes")
        self.chk_skip_filler.setToolTip(
            "Leave out the anime's filler episodes, wherever it downloads from. The list "
            "comes from animefillerlist.com, or the anime's website when that hasn't got it.")
        self.chk_skip_filler.toggled.connect(self.on_skip_filler_toggled)

        # The Download form: a label column ("Episodes", "Save to") with its
        # controls in one column beside it, then the action under both.
        indent = EpisodeRangePicker.LABEL_W + EpisodeRangePicker.ROW_SPACING
        self.ep_picker.changed.connect(self._refresh_bar_selection)
        sheet.addSpacing(22)
        sheet.addWidget(self.ep_picker)
        # The filler switch narrows the episodes, so it sits under the ranges.
        filler_row = QHBoxLayout()
        filler_row.setContentsMargins(indent, 0, 0, 0)
        filler_row.addWidget(self.chk_skip_filler)
        filler_row.addStretch(1)
        sheet.addSpacing(6)
        sheet.addLayout(filler_row)

        # Where they go: the folder as a field, its Change button beside it (the
        # folder itself is a setting: Settings > Downloads). Shortened in the
        # middle when it must, the whole path on hover, so a long folder name
        # can't widen the page or wrap.
        lbl_where = t.label("Save to", 14, 600)
        lbl_where.setFixedWidth(EpisodeRangePicker.LABEL_W)
        self.folder_field = QFrame()
        self.folder_field.setObjectName("AFolderField")
        self.folder_field.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.folder_field.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.folder_field.setCursor(Qt.CursorShape.PointingHandCursor)
        self.folder_field.setFixedHeight(44)                 # the number boxes' height
        self.folder_field.setMaximumWidth(620)
        self.folder_field.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        t.styled(self.folder_field, lambda: (
            f"#AFolderField {{ background: {t.RAISED}; border-radius: 14px; }}"
            f"#AFolderField:hover {{ background: {t.RAISED2}; }}"))
        self.folder_field.mousePressEvent = lambda _e: self.browse_folder()
        field = QHBoxLayout(self.folder_field)
        field.setContentsMargins(16, 0, 16, 0)
        self.lbl_saving_to = t.Elided("", 14, 500, t.TEXT, mode=Qt.TextElideMode.ElideMiddle)
        field.addWidget(self.lbl_saving_to)
        btn_change_dir = t.make_button("Browse", "normal", icons.Regular.FOLDER)
        btn_change_dir.setToolTip("Choose another download folder")
        btn_change_dir.clicked.connect(self.browse_folder)
        where_row = QHBoxLayout()
        where_row.setSpacing(EpisodeRangePicker.ROW_SPACING)
        where_row.addWidget(lbl_where)
        where_row.addWidget(self.folder_field, 1)
        where_row.addWidget(btn_change_dir)
        where_row.addStretch(0)
        sheet.addSpacing(16)
        sheet.addLayout(where_row)

        # The page's one action, with what it will do beside it: which episodes
        # (or what's wrong with the choice) and where from.
        self.btn_start = t.make_button("Start download", "primary", icons.Regular.DOWNLOAD)
        self.btn_start.clicked.connect(lambda: self.start_task())   # not clicked's `checked`
        self.lbl_ep_feedback = QLabel("")
        self.lbl_ep_feedback.setWordWrap(True)
        self.lbl_ep_feedback.setTextFormat(Qt.TextFormat.PlainText)
        self._feedback_style(t.TEXT)
        self.lbl_source = t.Elided("", 14, 400, t.MUTED)
        what = QVBoxLayout()
        what.setSpacing(3)
        what.addStretch(1)
        what.addWidget(self.lbl_ep_feedback)
        what.addWidget(self.lbl_source)
        what.addStretch(1)
        go = QHBoxLayout()
        go.setSpacing(20)
        go.addWidget(self.btn_start, 0, Qt.AlignmentFlag.AlignVCenter)
        go.addLayout(what, 1)
        sheet.addSpacing(32)
        sheet.addLayout(go)
        main_layout.addWidget(self.sheet)
        self.txt_dir.textChanged.connect(self._on_folder_changed)
        main_layout.addStretch()
        signals.history_updated.connect(self._on_history_updated)

        # The season bar shows downloads as they happen.
        signals.add_active_download.connect(lambda ep: self._on_live(ep, 0))
        signals.update_active_bar.connect(self._on_live)
        signals.remove_active_download.connect(self._on_live_done)
        signals.run_report.connect(self._on_run_report)
        signals.task_finished.connect(self._on_task_over)
        signals.task_cancelled.connect(self._on_task_over)
        # The week board reads the Watchlist; it is rebuilt when the page shows.

        self.scroll.setWidget(self.content)
        outer_layout.addWidget(self.scroll)

        signals.update_buttons.connect(self.set_buttons)
        signals.concurrency_changed.connect(self.on_concurrency_changed)
        signals.paused_settings_changed.connect(self.on_paused_settings_changed)
        signals.profile_limits_changed.connect(self.on_profile_limits_changed)
        self.refresh_dropdown()
        self._on_folder_changed(self.txt_dir.text())
        self._update_episode_feedback()   # populate the live preview for the initial value
        self.on_auto_concurrency_toggled()   # sync the spin box + hint to the saved mode

        # The session to offer is the one left over from the LAST run, captured now,
        # before anything in this run can start a download. Reading it a second
        # later offered to "resume" the very download a Discord command had just
        # started: that command runs 600 ms after launch and records itself as the
        # unfinished session, and the prompt read that record at 1000 ms.
        import copy
        with config_lock:
            self._session_at_launch = copy.deepcopy(app_settings.get("unfinished_session"))
        self._download_started_this_launch = False
        signals.task_started.connect(self._note_download_started)
        # Whether a run is going: the Start button's state also means "this range
        # is all filler", so it can't say so (download_from_board, retry_episodes).
        self._task_running = False
        signals.task_started.connect(lambda: setattr(self, "_task_running", True))
        signals.task_finished.connect(lambda *_a: setattr(self, "_task_running", False))
        signals.task_cancelled.connect(lambda *_a: setattr(self, "_task_running", False))
        QTimer.singleShot(1000, self.check_and_prompt_resume)

    def _note_download_started(self):
        self._download_started_this_launch = True

    # ------------------------------------------------------------ overview

    def _current_profile(self):
        profile = self.combo_site.currentText() if hasattr(self, "combo_site") else ""
        return "" if profile in ("No Profiles", "No profile selected") else profile

    def _watch_entry(self, profile):
        """The Watchlist entry that downloads with `profile`, or None."""
        if not profile:
            return None
        from ui.week_board import profile_for
        from utils.config import get_watchlist
        with config_lock:
            profiles = dict(sites_data)
        for entry in get_watchlist():
            if profile_for(entry, profiles) == profile:
                return entry
        return None

    def _refresh_overview(self):
        if not hasattr(self, "overview"):
            return                       # on_site_select runs before it is built
        profile = self._current_profile()
        try:
            watch = self._watch_entry(profile) or {}
            self.overview.set_profile(profile, self.txt_dir.text(),
                                      day=watch.get("release_day") or "", cover=watch.get("cover") or "")
        except Exception:
            pass                         # a broken Library file must not break the Downloader
        if hasattr(self, "_carousel_apply"):
            self._sync_choices()
        self._refresh_bar()

    def _on_carousel_pick(self, index):
        self.overview.count.setText(f"{index + 1} of {self.combo_site.count()}")
        self._carousel_pending = True
        self._carousel_apply.stop()
        if not self.overview.carousel.moving():          # not animated (hidden): now
            self._carousel_apply.start()

    def _on_carousel_settled(self):
        if self._carousel_pending:
            self._carousel_apply.start()

    def _apply_carousel_pick(self):
        self._carousel_pending = False
        index = self.overview.carousel.current
        if 0 <= index < self.combo_site.count() and index != self.combo_site.currentIndex():
            self.combo_site.setCurrentIndex(index)         # on_site_select does the rest

    def _profile_covers(self, names):
        """A cover for each profile: its Library anime's, else its followed anime's,
        else the one looked up on AniList for it (utils/profile_covers.py)."""
        from utils import profile_covers
        from ui.week_board import profile_for
        from utils.config import get_watchlist
        from utils import watch_later as wl
        covers = {}
        for e in wl.entries():
            for p in e.get("parts") or []:
                if p.get("profile") and e.get("cover"):
                    covers.setdefault(p["profile"], e["cover"])
        with config_lock:
            profiles = dict(sites_data)
        for entry in get_watchlist():
            name = profile_for(entry, profiles)
            if name and entry.get("cover"):
                covers.setdefault(name, entry["cover"])
        out = []
        for name in names:
            cover = covers.get(name, "")
            if not cover or not os.path.exists(cover):
                cover = profile_covers.cached(name)
            out.append(cover)
        return out

    COVER_LOOKUP_DELAY_MS = 2500

    def _fetch_profile_covers(self, names, covers):
        """Look covers up, in the background, for the profiles that have none;
        the carousel is filled in again when they arrive. Only once the page has
        been on screen a moment (a widget built and dropped -- a test, a tab
        switched past -- asks no one), and never twice at once."""
        from utils import profile_covers
        self._cover_todo = [n for n, c in zip(names, covers) if not c and profile_covers.wanted(n)]
        timer = getattr(self, "_cover_timer", None)
        if timer is None:
            timer = self._cover_timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(self.COVER_LOOKUP_DELAY_MS)
            timer.timeout.connect(self._start_cover_lookup)
        if self._cover_todo and self.isVisible():
            timer.start()
        else:
            timer.stop()

    def _start_cover_lookup(self):
        todo = getattr(self, "_cover_todo", [])
        th = getattr(self, "_cover_thread", None)
        if not todo or not self.isVisible() or (th is not None and th.isRunning()):
            return
        th = ProfileCoverThread(todo)
        th.found.connect(self._sync_choices)
        self._cover_thread = th
        th.start()

    def _sync_choices(self):
        """The carousel shows every profile, the chosen one in the middle."""
        if self._carousel_pending:
            return                       # still being scrolled: don't pull it back
        names = ([self.combo_site.itemText(i) for i in range(self.combo_site.count())]
                 if self._current_profile() else [])
        try:
            covers = self._profile_covers(names)
        except Exception:
            covers = [""] * len(names)   # a broken Library file: placeholders
        self.overview.set_choices(names, covers, max(0, self.combo_site.currentIndex()))
        try:
            self._fetch_profile_covers(names, covers)
        except Exception:
            pass                         # covers are a nicety: never in the way

    def _arm_day_timer(self, now=None):
        """Fire the day timer a few seconds after the next midnight."""
        import datetime
        now = now or datetime.datetime.now()
        next_day = datetime.datetime.combine(now.date() + datetime.timedelta(days=1), datetime.time(0, 0, 5))
        self._day_timer.start(max(1000, int((next_day - now).total_seconds() * 1000)))

    def _new_day(self):
        self._refresh_week()
        self._arm_day_timer()

    def _refresh_week(self):
        """Rebuild the week board from the Watchlist (cheap: settings and folder
        listings). With nothing followed, the board is hidden and the page is
        just the Downloader."""
        if not hasattr(self, "week"):
            return
        import datetime
        from ui.week_board import build_week, profile_for
        from utils.config import get_watchlist
        from utils import watch_later as wl
        watchlist = get_watchlist()
        with config_lock:
            profiles = dict(sites_data)
        folder = self.txt_dir.text()

        def downloaded(name):
            return set(wl.episode_files(os.path.join(folder, safe_folder_name(name)))) if folder else set()

        try:
            with wl.cached_listing():
                week = build_week(watchlist, datetime.date.today(),
                                  lambda e: profile_for(e, profiles), downloaded,
                                  lambda name: self._failed.get(name, set()))
        except Exception:
            week = {"days": [], "unknown": []}
        followed = bool(watchlist) and bool(week["days"])
        self.week.setVisible(followed)
        if followed:
            self.week.set_week(week)
            self.week.set_selected(self._current_profile())
        self.lbl_title.setText("This week" if followed else "Downloader")
        self.lbl_subtitle.setText("Pick a show to download its episodes." if followed else
                                  "Choose episodes to download. Shows you follow are grouped "
                                  "by release day.")

    def _choose_profile(self, profile):
        """A show on the week board was clicked: open it below."""
        if profile and profile != self.combo_site.currentText():
            self.combo_site.setCurrentText(profile)        # on_site_select does the rest

    def download_from_board(self, profile, episodes):
        """Download (or Try again) on the week board: open the anime below with
        just those episodes chosen, then start as the Start button does."""
        episodes = sorted(set(int(e) for e in episodes or []))
        if not profile or not episodes or profile not in sites_data:
            return
        if self._checking or self._task_running:
            self._warn("A download is running",
                       "Wait for it to finish, then download these episodes.")
            return
        self._choose_profile(profile)
        if self.combo_site.currentText() != profile:
            return
        self.ep_picker.set_spec(compact_episode_spec(episodes))
        self._update_episode_feedback()
        self.save_settings()
        self.start_task()

    def watch_from_board(self, profile, episode):
        """Watch on the week board: play that episode and the ones after it."""
        from utils import watch_later as wl
        folder = self.txt_dir.text()
        files = wl.episode_files(os.path.join(folder, safe_folder_name(profile))) if folder else {}
        playlist = [files[e] for e in sorted(files) if e >= int(episode)]
        if not playlist:
            self._warn("Not on disk", f"Episode {episode} isn't in the download folder anymore.")
            self._refresh_week()
            return
        try:
            from utils.mpvnet import open_videos
            open_videos(playlist)
        except Exception as e:
            self._warn("Playback Error", f"Couldn't play it: {e}")

    def _no_profile_for(self, title):
        InfoBar.info(title="No profile yet",
                     content=f"{title} has no download profile. Find it in Search and create one "
                             "there, or download its new episodes from the Watchlist.",
                     orient=Qt.Orientation.Horizontal, isClosable=True,
                     position=InfoBarPosition.TOP, duration=5000, parent=self)

    # --------------------------------------------------------- season bar

    def _bar_episodes(self, profile):
        """[(episode, state, percent)] for the season bar."""
        from ui import episode_bar as eb
        from ui.downloader_overview import library_part
        from utils import watch_later as wl
        folder = self.txt_dir.text()
        files = set(wl.episode_files(os.path.join(folder, safe_folder_name(profile)))) if folder else set()
        _entry, part = library_part(profile)
        watched = set((part or {}).get("watched") or [])
        # The season as the website lists it, whatever the source: the boxes'
        # limits are lifted for a torrent (_profile_limits), the season isn't.
        from ui.search_tab import episode_bounds
        with config_lock:
            limits = episode_bounds(sites_data.get(profile, {}) or {}) or self.ep_picker.limits()
        known = set()
        if limits:
            known = set(range(limits[0], limits[1] + 1))
        elif part and part.get("max_ep"):
            known = set(range(int(part.get("first_ep") or 1), int(part["max_ep"]) + 1))
        chosen, _err = self.ep_picker.episodes()
        live = self._live if profile == self._live_profile else {}
        failed = self._failed.get(profile, set())
        eps = known | files | watched | set(live) | set(chosen or [])
        out = []
        for ep in sorted(eps or {1}):
            if ep in live:
                out.append((ep, eb.DOWNLOADING, int(live[ep])))
            elif ep in watched:
                out.append((ep, eb.WATCHED, 0))
            elif ep in files:
                out.append((ep, eb.READY, 0))
            elif ep in failed:
                out.append((ep, eb.FAILED, 0))
            else:
                out.append((ep, eb.MISSING, 0))
        return out

    def _refresh_bar(self):
        if not hasattr(self, "ep_bar") or not hasattr(self, "ep_picker"):
            return
        profile = self._current_profile()
        self.ep_bar.setVisible(bool(profile))
        if not profile:
            return
        try:
            self.ep_bar.set_episodes(self._bar_episodes(profile))
        except Exception:
            self.ep_bar.set_episodes([])     # a broken Library file must not break the page
            return
        chosen, err = self.ep_picker.episodes()
        self.ep_bar.set_selection([] if err else chosen)

    def _refresh_bar_selection(self):
        if not hasattr(self, "ep_bar"):
            return
        chosen, err = self.ep_picker.episodes()
        chosen = [] if err else chosen
        if self._current_profile() and not set(chosen) <= set(self.ep_bar.episodes()):
            self._refresh_bar()               # episodes past the bar's end: redraw it whole
            return
        self.ep_bar.set_selection(chosen)

    def _on_bar_picked(self, first, last):
        """An episode on the bar was clicked: the boxes follow."""
        self.ep_picker.set_spec(f"{first}-{last}" if first != last else str(first))
        self._update_episode_feedback()
        self.save_settings()

    def _on_live(self, ep, percent):
        if not self._live_profile:
            return
        self._live[ep] = percent
        if hasattr(self, "week"):
            self.week.set_live(self._live_profile, self._live)
        if self._live_profile == self._current_profile() and self.isVisible():
            self._refresh_bar()

    def _on_live_done(self, ep):
        self._live.pop(ep, None)
        if hasattr(self, "week"):
            self.week.set_live(self._live_profile, self._live)
        if self._live_profile == self._current_profile():
            self._refresh_bar()

    def _on_run_report(self, report):
        profile = (report or {}).get("profile") or ""
        failed = set((report or {}).get("failed") or [])
        if profile:
            done = set((report or {}).get("episodes") or []) - failed
            self._failed[profile] = (self._failed.get(profile, set()) - done) | failed

    def _on_task_over(self, *_args):
        self._live, self._live_profile = {}, ""
        if hasattr(self, "week"):
            self.week.set_live("", {})
        self._refresh_overview()
        self._refresh_week()

    # ------------------------------------------------------------ the summary

    def _feedback_style(self, color, weight=600):
        self.lbl_ep_feedback.setStyleSheet(
            f"background: transparent; color: {color}; font-family: {t.css_family()};"
            f" font-size: 14px; font-weight: {weight};")

    def _on_folder_changed(self, folder):
        # Where from is a setting now (Settings > Downloads), so the page says it.
        self.lbl_source.set_full_text("From a torrent first, the website as a backup."
                                      if self.download_source() == "torrent" else "From the website.")
        profile = self._current_profile()
        target = os.path.join(folder, safe_folder_name(profile)) if folder and profile else folder
        # One line that shortens itself (t.Elided), so a long path can't set the
        # page's minimum width either.
        self.lbl_saving_to.set_full_text(target or "No download folder set")
        self._refresh_overview()

    def _on_history_updated(self):
        self._refresh_overview()

    def _select_episodes(self, spec):
        """The overview's "episodes not downloaded yet": select them."""
        self.ep_picker.set_spec(spec)
        self._update_episode_feedback()
        self.save_settings()

    def check_and_prompt_resume(self):
        # A download already under way (typically one queued from Discord) replaces
        # the old session; offering to resume would start the same episodes twice.
        if self._download_started_this_launch:
            return
        session = self._session_at_launch
        if not session or not session.get("episodes"):
            return
        site = session.get("site")
        episodes = session.get("episodes", [])
        target_dir = session.get("target_dir")
        # The preferences are today's (Settings), not the session's: writing the
        # session's back into Settings brought back a webhook removed since, the
        # old volume and browser choice, and sent every later download to the
        # session's folder (the folder field) while Settings kept the other.
        with config_lock:
            headless = bool(app_settings.get("headless", session.get("headless", True)))
            webhook = (app_settings.get("discord_webhook") or "").strip()
            selected_sound = app_settings.get("selected_sound", session.get("selected_sound", ""))
            volume = app_settings.get("volume", session.get("volume", 100))
            concurrency = app_settings.get("concurrency", session.get("concurrency", 3))

        from qfluentwidgets import MessageBox
        title = "🔄 Resume Unfinished Session?"
        content = f"The application detected an unfinished download session for '{site}'.\n\nWould you like to resume downloading the remaining {len(episodes)} episodes?"
        w = MessageBox(title, content, self.window())
        w.yesButton.setText("Resume")
        w.cancelButton.setText("Discard")

        answered_yes = w.exec()
        # The dialog is modal but other code keeps running: a Discord command can
        # start a download while it is on screen. Then neither answer applies.
        if self._download_started_this_launch:
            return
        if answered_yes:
            # The profile may be gone: a Watchlist run's was only in memory, or it
            # was deleted since. The engine said "Invalid Profile" and then showed
            # the success screen; and the session came back at every launch.
            with config_lock:
                profile_gone = site not in sites_data
            if profile_gone:
                with config_lock:
                    app_settings.pop("unfinished_session", None)
                    save_config()
                self._warn("Can't resume", f"The profile '{site}' doesn't exist anymore. Download "
                                           "the episodes again from the Watchlist or the Library.")
                return
            # The folder's drive unplugged: kept, to resume once it's back.
            if not target_dir or not os.path.isdir(target_dir):
                self._warn("Can't resume", f"The download folder isn't there: {target_dir}. "
                                           "Connect its drive and start the app again.")
                return
            # The page shows the anime resumed; Settings stay as they are.
            if site in [self.combo_site.itemText(i) for i in range(self.combo_site.count())]:
                self.combo_site.setCurrentText(site)

            signals.update_buttons.emit(False, True, False)
            signals.task_started.emit()
            if session.get("source") == "torrent":
                from core.torrent_engine import run_torrent_task
                threading.Thread(target=run_torrent_task,
                                 args=(site, episodes, target_dir, webhook, selected_sound, volume),
                                 kwargs={"site_fallback": session.get("site_fallback"),
                                         "prefer": session.get("prefer")},
                                 daemon=True).start()
                return
            threading.Thread(
                target=run_selenium_task,
                args=(site, episodes, target_dir, headless, webhook, selected_sound, volume, concurrency,
                      session.get("step_paths_override"), bool(session.get("ask_hd"))),
                daemon=True
            ).start()
        else:
            with config_lock:
                app_settings.pop("unfinished_session", None)
                save_config()

    # KEEP ALL YOUR EXISTING FUNCTIONS BELOW HERE EXACTLY THE SAME!
    # (refresh_sound_dropdown, browse_folder, save_settings, start_task, etc.)
    # I have omitted them here to save space, but DO NOT delete your functions!

    def on_sound_change(self, text):
        data = self.combo_sound.currentData()   # file path, or SOUND_NONE, for None
        app_settings["selected_sound"] = data if data else ""
        save_config()
        self._update_sound_controls()

    def browse_custom_sound(self):
        file_path, _ = QFileDialog.getOpenFileName(self, "Select Audio File", "", "Audio Files (*.mp3 *.wav *.ogg)")
        if file_path:
            file_path = os.path.normpath(file_path)
            sounds = app_settings.get("custom_sounds", [])
            # One already in the list is chosen (picking it again did nothing).
            same = [s for s in sounds if os.path.normcase(s) == os.path.normcase(file_path)]
            if same:
                file_path = same[0]
            else:
                sounds.append(file_path)
                app_settings["custom_sounds"] = sounds
            app_settings["selected_sound"] = file_path
            save_config()
            self.refresh_sound_dropdown()

    def delete_custom_sound(self):
        selected = app_settings.get("selected_sound", "")
        sounds = app_settings.get("custom_sounds", [])
        if selected not in sounds:
            # The built-in default (and None) can't be deleted.
            InfoBar.info("Built-in sound", "Only sounds you added can be removed.",
                         orient=Qt.Orientation.Horizontal, isClosable=True,
                         position=InfoBarPosition.TOP, duration=3000, parent=self)
            return
        sounds.remove(selected)
        app_settings["custom_sounds"] = sounds
        app_settings["selected_sound"] = sounds[0] if sounds else builtin_sound_path()
        save_config()
        self.refresh_sound_dropdown()

    def preview_sound(self):
        selected = app_settings.get("selected_sound", "")
        if selected and os.path.exists(selected):
            vol = app_settings.get("volume", 100)
            def play_preview():
                try:
                    import ctypes
                    mci_vol = int(vol * 10)
                    mci_path = selected.replace("\\", "/")
                    ctypes.windll.winmm.mciSendStringW('close custom_audio', None, 0, None)
                    # Always open via mpegvideo: the waveaudio device rejects
                    # "setaudio volume" (so the slider had no effect on .wav files).
                    ctypes.windll.winmm.mciSendStringW(f'open "{mci_path}" type mpegvideo alias custom_audio', None, 0, None)
                    ctypes.windll.winmm.mciSendStringW(f'setaudio custom_audio volume to {mci_vol}', None, 0, None)
                    ctypes.windll.winmm.mciSendStringW('play custom_audio', None, 0, None)
                except Exception:
                    pass
            import threading
            threading.Thread(target=play_preview, daemon=True).start()
    def toggle_mute(self):
        if self.slider_vol.value() > 0:
            self.unmute_volume = self.slider_vol.value()
            self.slider_vol.setValue(0)
        else:
            target = self.unmute_volume if hasattr(self, 'unmute_volume') and self.unmute_volume > 0 else 100
            self.slider_vol.setValue(target)
    def on_volume_typed(self, text):
        if text:
            try:
                val = int(text)
            except ValueError:
                return
            if val > 100:
                # The box kept "150" (the validator lets it through while typing)
                # beside a volume of 100.
                self.txt_vol.setText("100")
                return
            self.slider_vol.setValue(val)
    def on_volume_change(self, value):
        if self.txt_vol.text() != str(value):
            self.txt_vol.setText(str(value))
        if value == 0: self.btn_mute.setIcon(icons.MUTE)
        else: self.btn_mute.setIcon(icons.VOLUME)
        self.save_settings()
    def save_settings(self):
        app_settings["headless"] = self.chk_headless.isChecked()

        if hasattr(self, 'txt_webhook'):
            new_wh = self.txt_webhook.text().strip()
            if app_settings.get("discord_webhook") != new_wh:
                app_settings["discord_webhook"] = new_wh
                self.webhook_changed.emit(new_wh)

        if hasattr(self, 'slider_vol'):
            app_settings["volume"] = self.slider_vol.value()

        # Everything below used to sit inside on_webhook_updated (a method had been
        # pasted into the middle of this one), so the concurrency number, auto mode
        # and the episode range were only kept in memory -- and nothing here ever
        # wrote to disk -- unless the webhook happened to change in the same session.
        site = self.combo_site.currentText()
        app_settings["concurrency"] = self.spin_concurrency.value()
        if hasattr(self, 'chk_auto_concurrency'):
            app_settings["concurrency_auto"] = self.chk_auto_concurrency.isChecked()

        with config_lock:
            if site and site != "No Profiles" and site in sites_data:
                if hasattr(self, 'ep_picker'):
                    sites_data[site]["last_episodes"] = self.ep_picker.spec()
        # Debounce the disk write: rapid edits (e.g. holding a spinbox arrow) update
        # memory instantly but coalesce into a single save ~400ms after the last change.
        self._save_timer.start(400)

    def on_webhook_updated(self, webhook_url: str):
        """The webhook was changed elsewhere (the Watchlist's cloud dialog): show it here."""
        if hasattr(self, 'txt_webhook') and self.txt_webhook.text().strip() != (webhook_url or "").strip():
            self.txt_webhook.blockSignals(True)
            self.txt_webhook.setText(webhook_url or "")
            self.txt_webhook.blockSignals(False)

    def browse_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Select Download Folder", app_settings["download_dir"])
        if folder:
            self.txt_dir.setText(os.path.normpath(folder))
            app_settings["download_dir"] = os.path.normpath(folder)
            save_config()
    def refresh_sound_dropdown(self):
        self.combo_sound.blockSignals(True)
        self.combo_sound.clear()
        builtin = builtin_sound_path()
        self.combo_sound.addItem("🔕 None", userData=SOUND_NONE)
        self.combo_sound.addItem("🔔 Default (Built-in)", userData=builtin)
        sounds = app_settings.get("custom_sounds", [])
        for s in sounds:
            self.combo_sound.addItem(os.path.basename(s), userData=s)

        all_paths = [SOUND_NONE, builtin] + sounds
        selected = app_settings.get("selected_sound", "")
        if selected in all_paths:
            self.combo_sound.setCurrentIndex(all_paths.index(selected))
        else:
            self.combo_sound.setCurrentIndex(1)   # unset -> default to built-in
            app_settings["selected_sound"] = builtin

        self._update_sound_controls()
        self.combo_sound.blockSignals(False)

    def _update_sound_controls(self):
        # Hide preview/volume when "None" is selected -- there is nothing to play.
        selected = app_settings.get("selected_sound", "")
        is_none = selected == SOUND_NONE
        if hasattr(self, 'btn_play_sound'): self.btn_play_sound.setVisible(not is_none)
        if hasattr(self, 'volume_container'): self.volume_container.setVisible(not is_none)
        # Delete only applies to user-added sounds. Disable it for None and the
        # built-in default so it can't be spam-clicked (which stacked InfoBars).
        if hasattr(self, 'btn_delete_sound'):
            deletable = selected in app_settings.get("custom_sounds", [])
            self.btn_delete_sound.setVisible(not is_none)
            self.btn_delete_sound.setEnabled(deletable)
    def _profile_filler(self):
        """(cached filler numbers, whether they have ever been looked up) for the
        selected profile."""
        with config_lock:
            data = sites_data.get(self.combo_site.currentText(), {}) or {}
            # A list read off a download site before animefillerlist.com was asked
            # ("filler_list_checked" missing) is looked up once more.
            return (list(data.get("filler_episodes") or []),
                    "filler_episodes" in data and bool(data.get("filler_list_checked")))

    def selected_episodes(self):
        """The episodes a download would actually fetch: the picker's list, minus
        filler when that box is ticked. Returns (episodes, error, skipped count)."""
        from core.filler import strip_filler
        eps, err = self.ep_picker.episodes()
        if err or not self.chk_skip_filler.isChecked():
            return eps, err, 0
        if getattr(self, "_filler_pending", False) and not self._has_filler_list():
            # Start during the first lookup downloaded every episode: no list
            # yet, nothing left out (2026-12-09). An older list is used meanwhile.
            return [], "Looking up which episodes are filler…", 0
        filler, _ = self._profile_filler()
        kept = strip_filler(eps, filler)
        return kept, err, len(eps) - len(kept)

    def _has_filler_list(self):
        """Whether the selected profile has any filler list saved, old or new."""
        with config_lock:
            return "filler_episodes" in (sites_data.get(self.combo_site.currentText(), {}) or {})

    def on_skip_filler_toggled(self, checked):
        with config_lock:
            site = self.combo_site.currentText()
            if site in sites_data:
                sites_data[site]["skip_filler"] = bool(checked)
        save_config()

        _, looked_up = self._profile_filler()
        if checked and not looked_up:
            self._start_filler_lookup()
        else:
            self._update_episode_feedback()

    def _refresh_old_filler(self):
        """Skip filler on, with a list read off a download site before
        animefillerlist.com was asked (or none yet): ask now, once."""
        if self.chk_skip_filler.isChecked() and not self._profile_filler()[1]:
            self._start_filler_lookup(quiet=True)

    def _start_filler_lookup(self, quiet=False):
        """Fetch this anime's filler list once, then keep it on the profile."""
        if self._filler_thread is not None and self._filler_thread.isRunning():
            return
        with config_lock:
            data = sites_data.get(self.combo_site.currentText(), {}) or {}
            template = data.get("url", "")
            names = list(data.get("torrent_names") or [])      # its AniList names
        if not self.combo_site.currentText():
            return
        self.chk_skip_filler.setEnabled(False)
        self._filler_pending = True
        self._update_episode_feedback()          # holds Start when there's no list yet
        self.lbl_ep_feedback.setText("Looking up which episodes are filler…")
        self._feedback_style(t.MUTED, 500)
        self._filler_thread = FillerLookupThread(template, self.combo_site.currentText(), self,
                                                 names=names)
        self._filler_thread.done.connect(
            lambda eps, err, src, site=self.combo_site.currentText(), q=quiet:
            self._on_filler_ready(eps, err, src, quiet=q, site=site))
        self._filler_thread.start()

    def _on_filler_ready(self, episodes, error, source, quiet=False, site=None):
        self.chk_skip_filler.setEnabled(True)
        self._filler_pending = False
        if site is not None and site != self.combo_site.currentText():
            quiet = True               # another anime picked meanwhile: saved, not announced
        if error and quiet:
            # A refresh nobody asked for: the old list and the switch stay.
            self._update_episode_feedback()
            return
        if error:
            # Nothing is cached on failure, so ticking the box again retries.
            self.chk_skip_filler.setChecked(False)
            InfoBar.warning(
                title="Couldn't read the filler list",
                content=f"{error}. The episode list was left unchanged.",
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=5000, parent=self)
            self._update_episode_feedback()
            return
        with config_lock:
            site = site or self.combo_site.currentText()
            if site in sites_data:
                sites_data[site]["filler_episodes"] = list(episodes)
                sites_data[site]["filler_source"] = source
                sites_data[site]["filler_list_checked"] = True
        save_config()
        if quiet:
            pass                       # the count under the episodes says it
        elif not episodes:
            InfoBar.info(
                title="No filler episodes marked",
                content="No episode of this anime is marked as filler, "
                        "so nothing will be skipped.",
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=5000, parent=self)
        else:
            InfoBar.success(
                title=f"{len(episodes)} filler episodes found",
                content=f"Taken from {source}." if source else "",
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=4000, parent=self)
        self._update_episode_feedback()

    def _update_episode_feedback(self):
        """Live total under the picker: friendly count + normalized spec when valid,
        or a red hint when a range is backwards. Also gates the Start button while idle."""
        eps, err, skipped = self.selected_episodes()
        self._refresh_bar_selection()
        if err:
            self._episodes_valid = False
            self.lbl_ep_feedback.setText(err)
            self._feedback_style(t.CORAL)
        else:
            self._episodes_valid = bool(eps)
            if not eps:
                self.lbl_ep_feedback.setText("Every episode in this range is filler, so there's nothing "
                                             "to download.")
                self._feedback_style(t.CORAL)
                if self.ep_picker.isEnabled() and not self._checking:
                    self.btn_start.setEnabled(False)
                return
            extra = f" ({skipped} filler skipped)" if skipped else ""
            self.lbl_ep_feedback.setText(episodes_phrase(eps) + extra)
            self._feedback_style(t.TEXT)
            limits = self.ep_picker.limits()
            self.lbl_ep_feedback.setToolTip(
                f"This anime has episodes {limits[0]} to {limits[1]}. Newer ones show up after a "
                f"Watchlist check or loading it from Search again." if limits else "")
        # Only touch the button while idle -- during a task the picker is disabled,
        # and during a connection check we must not re-enable Start under the checker.
        if self.ep_picker.isEnabled() and not self._checking:
            site = self.combo_site.currentText()
            valid_site = site not in ("No Profiles", "No profile selected", "")
            self.btn_start.setEnabled(self._episodes_valid and valid_site)

    def on_profile_limits_changed(self, name):
        """A Watchlist check raised this profile's last episode: if it is the one
        open here, let the boxes reach the new episodes now (not after a reselect)."""
        if self.combo_site.currentText() != name:
            return
        with config_lock:
            limits = self._profile_limits(name)
        if limits:
            self.ep_picker.set_limits(limits)
            self._update_episode_feedback()

    def _profile_limits(self, name):
        """The episode boxes' (first, last) for profile `name`: the episodes its
        website lists, or no limit for a torrent -- Nyaa and Torrentio often have
        an airing show's new episode first (Black Clover S2 Ep 9 was out while the
        website still ended at Ep 8). The release picker says when there's none."""
        from ui.search_tab import episode_bounds
        if hasattr(self, "combo_episode_source") and self.download_source() == "torrent":
            return None
        return episode_bounds(sites_data.get(name, {}))

    def on_paused_settings_changed(self, values):
        """Mirror what was changed on the paused screen, so these controls -- and the
        next download -- agree with what the running one now uses."""
        for widget, value in ((self.spin_concurrency, values.get("limit")),
                              (self.chk_auto_concurrency, values.get("auto")),
                              (self.chk_headless, values.get("headless"))):
            if value is None:
                continue
            widget.blockSignals(True)
            if hasattr(widget, "setChecked"):
                widget.setChecked(bool(value))
            else:
                widget.setValue(int(value))
            widget.blockSignals(False)
        # Signals were blocked above, so refresh what the auto toggle normally drives.
        self.spin_concurrency.setEnabled(not self.chk_auto_concurrency.isChecked()
                                         and not self._inputs_locked)

        # The resume-after-restart record and "retry failed episodes" re-run with
        # the launch settings -- carry the new ones into both.
        updates = {k: values[src] for k, src in (("headless", "headless"),
                                                 ("concurrency", "limit"))
                   if values.get(src) is not None}
        with config_lock:
            for k, v in updates.items():
                app_settings[k] = v
            session = app_settings.get("unfinished_session")
            if session:
                session.update(updates)
        if getattr(self, "last_download_params", None):
            self.last_download_params.update(updates)
        self.save_settings()

    def on_auto_concurrency_toggled(self, _state=None):
        """Auto mode owns the value, so the spin box becomes a starting point only."""
        auto = self.chk_auto_concurrency.isChecked()
        self.spin_concurrency.setEnabled(not auto and not self._inputs_locked)
        self.lbl_concurrency_hint.setText(
            "Starts here, then adjusts during the download to keep each episode "
            "around a minute to a minute and a half."
            if auto else
            "Fixed at this value for every download."
        )
        self.save_settings()

    def on_concurrency_changed(self, text):
        """Live state from the running task (e.g. 'Concurrent: 3 (auto, ~72s per episode)')."""
        self.lbl_concurrency_hint.setText(text)

    def set_inputs_enabled(self, enabled):
        self._inputs_locked = not enabled
        self.btn_start.setEnabled(enabled)
        self.ep_picker.setEnabled(enabled)
        # In auto mode the controller owns the value, so the box stays read-only.
        self.spin_concurrency.setEnabled(enabled and not self.chk_auto_concurrency.isChecked())
        self.chk_auto_concurrency.setEnabled(enabled)
        self.txt_webhook.setEnabled(enabled)
        self.chk_headless.setEnabled(enabled)
        self.btn_profile.setEnabled(enabled)
        if enabled:
            self._update_episode_feedback()   # re-apply the invalid-spec Start gate

    def refresh_dropdown(self):
        self.combo_site.blockSignals(True)
        self.combo_site.clear()
        with config_lock:
            has_sites = len(sites_data) > 0
            keys = list(sites_data.keys())
        if not has_sites:
            self.combo_site.addItem("No Profiles")
            self.lbl_url.setText("No profile selected")
            self.set_inputs_enabled(False)
            self.btn_goto_profiles.show()
        else:
            self.set_inputs_enabled(True)
            self.btn_goto_profiles.hide()
            self.combo_site.addItems(keys)
            last = app_settings.get("last_profile", "")
            if last and last in keys:
                self.combo_site.setCurrentText(last)
            else:
                self.combo_site.setCurrentIndex(0)
            self.on_site_select(self.combo_site.currentText())
        self.combo_site.blockSignals(False)
    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_overview()         # the Library may have changed meanwhile
        self._refresh_week()             # and so may the Watchlist
        if getattr(self, "_cover_todo", None) and getattr(self, "_cover_timer", None):
            self._cover_timer.start()    # covers still to look up (utils/profile_covers.py)

    def hideEvent(self, event):
        timer = getattr(self, "_cover_timer", None)
        if timer is not None:
            timer.stop()                 # off screen: no look-up
        super().hideEvent(event)

    def on_site_select(self, text):
        with config_lock:
            if text in sites_data: 
                self.lbl_url.setText(unquote(sites_data[text].get("url", "")))
                app_settings["last_profile"] = text
                spec = sites_data[text].get("last_episodes")
                if not spec:
                    # Migrate old profiles that stored separate start/end fields.
                    s = sites_data[text].get("last_start")
                    e = sites_data[text].get("last_end")
                    if s and e:
                        spec = s if s == e else f"{s}-{e}"
                if hasattr(self, 'txt_dir'):
                    spec = opening_spec(spec, library_missing(text, self.txt_dir.text()))
                spec = spec or "1"
                if hasattr(self, 'ep_picker'):
                    self.ep_picker.blockSignals(True)
                    # Profiles made from Search know the site's first/last episode;
                    # the boxes can't go outside them. Older profiles stay open.
                    self.ep_picker.set_limits(self._profile_limits(text))
                    self.ep_picker.set_spec(spec)
                    self.ep_picker.blockSignals(False)
                # Filler is per anime, so the setting and the cached list both
                # belong to the profile, not to the app.
                if hasattr(self, 'chk_skip_filler'):
                    self.chk_skip_filler.blockSignals(True)
                    self.chk_skip_filler.setChecked(bool(sites_data[text].get("skip_filler")))
                    self.chk_skip_filler.setEnabled(True)
                    self.chk_skip_filler.blockSignals(False)
                    if sites_data[text].get("skip_filler"):
                        # After the lock is let go: the lookup takes it.
                        QTimer.singleShot(0, self._refresh_old_filler)
                if hasattr(self, 'ep_picker'):
                    self._update_episode_feedback()
                save_config()
            else:
                self.lbl_url.setText("No profile selected")
        # The sheet follows: its header, season bar and "Saving to" (the folder
        # is per anime), and the week board's outline.
        if hasattr(self, "lbl_saving_to"):
            self._on_folder_changed(self.txt_dir.text())
        else:
            self._refresh_overview()
        if hasattr(self, "week"):
            self.week.set_selected(self._current_profile())

    def set_buttons(self, start_en, _close_en, prof_en):
        if self.combo_site.currentText() == "No Profiles":
            self.btn_start.setEnabled(False)
            self.btn_profile.setEnabled(False)
        else:
            self.btn_start.setEnabled(start_en)
            self.btn_profile.setEnabled(prof_en)

    def retry_episodes(self, episodes):
        """Re-download just `episodes` from the most recent task.

        A Watchlist download runs against a transient profile that is discarded when
        the task ends, so in that case the task is rebuilt from the stored template
        rather than looked up by name.
        """
        episodes = sorted(set(episodes or []))
        if not episodes:
            return False
        if getattr(self, "_task_running", False):
            # The batch's next show already runs: a second run would take its
            # task id, and it would stop as if cancelled.
            self._warn("A download is running", "Try these episodes again once it has finished.")
            return False
        params = self.last_download_params
        if not params:
            self._warn("Nothing to Retry", "The previous download's details are no longer available.")
            return False

        if params["site"] not in sites_data:
            meta = self.last_watch_meta
            if not meta:
                self._warn("Nothing to Retry",
                           "That download used a temporary profile that no longer exists.")
                return False
            title, template, domain = meta
            return bool(self.start_watch_download(title, template, domain, compact_episode_spec(episodes),
                                                  getattr(self, "last_watch_prefer", None)))

        if not os.path.isdir(params.get("target_dir") or ""):
            self._warn("Can't retry", f"The download folder isn't there: {params.get('target_dir')}.")
            return False
        retry = dict(params)
        retry["episodes_list"] = episodes
        self._begin_download(retry)
        return True

    def _warn(self, title, content):
        InfoBar.warning(title=title, content=content, orient=Qt.Orientation.Horizontal,
                        isClosable=True, position=InfoBarPosition.TOP, duration=4000, parent=self)

    def start_watch_download(self, title, template, domain, episodes_str, prefer=None):
        """Download the given episodes for a watched anime WITHOUT creating a saved
        profile. Reuses an existing same-name profile if one exists, otherwise runs
        against a transient in-memory profile that is discarded when the task ends.
        True when the run began (the Watchlist queue moves on otherwise).
        `prefer`: the release picked on the Watchlist (core.torrent.preference),
        followed for every episode; "website": nothing seeded, so the site's;
        None: the release picked last (torrent_pick), as Discord's downloads."""
        if self._checking:
            return False
        ranges = spec_to_ranges(episodes_str)
        episodes_list = sorted({e for a, b in ranges for e in range(a, b + 1)})
        if not episodes_list:
            self._warn("Nothing to Download", "No new episodes to download.")
            return False

        target_dir = self.txt_dir.text().strip() or app_settings.get("download_dir", "")
        if not target_dir or not os.path.exists(target_dir):
            self._warn("Invalid Path", "Set a valid download folder in the Downloader tab first.")
            return False

        # Folder / lookup key = the anime name (so videos land in a sensible folder).
        site_key = safe_folder_name(title) or "Anime"
        # Kept so a retry can rebuild the transient profile after it is cleaned up.
        self.last_watch_meta = (title, template, domain)
        self.last_watch_prefer = prefer          # a retry follows the same pick

        from core.anilist_search import anilist_id_of
        if anilist_id_of(template):
            self._start_torrent_watch(title, template, episodes_list, episodes_str, target_dir,
                                      prefer if isinstance(prefer, dict) else None)
            return True

        # Watchlist downloads always run the built-in flow on supported sites, so an
        # existing profile with the same name and hand-edited steps can't change how
        # the episode is fetched. The flow is pinned for this run only and passed to
        # the engine directly: sites_data is left alone because that profile is the
        # user's, and save_config() (which _begin_download calls) drops _transient
        # entries -- shadowing a real profile under its own key would delete it.
        from ui.search_tab import resolve_site_flow, DEFAULT_SITE_FLOWS
        from core.site_health import lookup as site_lookup
        step_paths, next_btn = resolve_site_flow(domain)
        # Match by site name, not the exact host: the flow table is keyed "witanime.life"
        # while entries now say "witanime.site", and a remote command can pass a bare
        # "witanime". An exact `in` check missed all of those and left the built-in flow
        # unpinned even though resolve_site_flow (which also matches by name) returned it.
        pinned_flow = step_paths if site_lookup(DEFAULT_SITE_FLOWS, domain) else None

        # A transient one left by a run of the same show still finishing is this
        # run's to replace (hold_transient), not a saved profile.
        transient = _is_transient(site_key)
        if not transient:
            # The show's torrent profile (followed by torrent before it turned up
            # on this site): it takes the site, or its empty link would break the
            # site part of the run (give_site_to_torrent_profile).
            from ui.search_tab import give_site_to_torrent_profile
            give_site_to_torrent_profile(site_key, template, domain)
        if transient:
            if not any(isinstance(v, list) and v for v in step_paths.values()):
                self._warn("No Download Steps",
                           f"No automation steps configured for {domain}. Set up one "
                           f"profile for this site in Profile Manager first.")
                return False
            # In memory only: never saved, removed when this run ends.
            hold_transient(site_key, {"url": template, "next_btn_xpath": next_btn,
                                      "step_paths": step_paths, "last_episodes": episodes_str})
        elif pinned_flow is None:
            # Only an unsupported site falls back to the existing profile's steps, so
            # that profile is the one that has to be configured.
            with config_lock:
                sp = sites_data[site_key].get("step_paths", {}) or {}
            if not any(isinstance(v, list) and v for v in sp.values()):
                self._warn("No Download Steps",
                           f"The profile '{site_key}' has no automation steps. Configure it first.")
                return False

        params = {
            "site": site_key,
            "episodes_list": episodes_list,
            "target_dir": target_dir,
            "headless": self.chk_headless.isChecked(),
            "webhook": self.txt_webhook.text().strip(),
            "selected_sound": app_settings.get("selected_sound", ""),
            "volume": app_settings.get("volume", 100),
            "concurrency": app_settings.get("concurrency", 3),
            "step_paths_override": pinned_flow,
            # Not started by hand here (Watchlist, Discord): an episode only out in
            # HD asks before taking it (core/hd_choice.py).
            "ask_hd": True,
        }
        with config_lock:
            torrent_first = app_settings.get("watchlist_source", "torrent") == "torrent"
        # An episode the Watchlist found only on torrent (not on the site yet)
        # can only come from a torrent, whatever the setting says. A release
        # picked by hand is a torrent too; "website" was picked instead of one.
        torrent_first = (isinstance(prefer, dict) or torrent_first
                         or max(episodes_list) > site_newest(template)) and prefer != "website"
        if torrent_first:
            # Nyaa first (the release picked now, else the one picked last);
            # whatever it doesn't have comes from the site in the same run.
            params["source"] = "torrent"
            if isinstance(prefer, dict):
                params["prefer"] = prefer
            params["site_fallback"] = {k: params[k] for k in
                                       ("headless", "concurrency", "step_paths_override", "ask_hd")}
        self._begin_download(params)
        return True

    def _start_torrent_watch(self, title, link, episodes_list, episodes_str, target_dir, prefer=None):
        """A Watchlist download of a show no site has (`link`: its AniList page):
        torrents only. Its torrent profile when one was made from Search, else a
        profile kept in memory for this run, searched by the names the Watchlist
        got from AniList."""
        from core.anilist_search import anilist_id_of
        from ui.search_tab import torrent_profile_for
        from utils.config import get_watchlist
        aid = anilist_id_of(link)
        entry = next((w for w in get_watchlist() if w.get("url") == link), {})
        names = list(entry.get("torrent_names") or []) or [title]
        with config_lock:
            site_key = torrent_profile_for(sites_data, aid) or safe_folder_name(title) or "Anime"
        if _is_transient(site_key):
            hold_transient(site_key, {"url": "", "next_btn_xpath": "", "step_paths": {},
                                      "last_episodes": episodes_str, "anilist_id": aid,
                                      "torrent_names": names})
        self._begin_download({
            "site": site_key, "episodes_list": episodes_list, "target_dir": target_dir,
            "headless": self.chk_headless.isChecked(), "webhook": self.txt_webhook.text().strip(),
            "selected_sound": app_settings.get("selected_sound", ""),
            "volume": app_settings.get("volume", 100),
            "concurrency": app_settings.get("concurrency", 3), "source": "torrent", "prefer": prefer})

    def start_task(self, from_website=False):
        """Start: a torrent first (the Settings choice), the website for what no
        torrent has; or straight from the website (`from_website`: the setting
        says so, or the release picker found nothing and the user chose it)."""
        # Guard re-entry: a connection check already in flight (rapid clicks, or a
        # History/Watchlist re-download firing while one runs) must not spawn a second
        # ConnectionCheckThread and orphan the first (which would crash on GC).
        if self._checking:
            return
        site = self.combo_site.currentText()
        if not site or site in ["No Profiles", "No profile selected"]:
            InfoBar.warning(
                title="Profile Required",
                content="Please select a valid site profile from the dropdown before starting.",
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=4000,
                parent=self
            )
            return

        with config_lock:
            profile_data = sites_data.get(site, {})
            step_paths = profile_data.get("step_paths", {})
            base_url = profile_data.get("url", "").strip()

        # A profile with no website (made from Search for a show no site has)
        # downloads from torrents whatever the source setting says.
        torrent_only = not base_url and bool(profile_data.get("torrent_names"))
        if (self.download_source() == "torrent" or torrent_only) and not from_website:
            self._start_torrent(site)
            return

        if not base_url:
            InfoBar.warning(
                title="URL Required",
                content="The selected profile has no Base URL. Please configure it in the Profile Manager first.",
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=4000,
                parent=self
            )
            return

        # Read the episode ranges up front so we can both validate them and use the
        # first episode for the reachability check below.
        # Filtered, so "Skip filler episodes" applies to the download itself and not
        # only to the preview under the picker.
        episodes_list, ep_err, _skipped = self.selected_episodes()
        if not ep_err and not episodes_list:
            InfoBar.warning(
                title="Nothing to download",
                content="Every episode in this range is marked as filler. Untick "
                        "\"Skip filler episodes\" or pick a different range.",
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=5000, parent=self)
            return
        if ep_err:
            InfoBar.warning(
                title="Invalid Episodes",
                content=ep_err,
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=4000,
                parent=self
            )
            return

        # Fail fast on instant, local problems BEFORE the (blocking) network check,
        # so a misconfigured profile or a bad folder reports immediately instead of
        # freezing the UI for the connection timeout.
        total_steps = 0
        for _, steps in step_paths.items():
            if isinstance(steps, list):
                for step in steps:
                    if step.get("xpath", "").strip():
                        total_steps += 1
        if total_steps == 0:
            InfoBar.warning(
                title="No Automation Steps",
                content="The selected profile has no automation steps in any path. Please add steps in the Profile Manager first.",
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=4000,
                parent=self
            )
            return

        target_dir = self.txt_dir.text().strip()
        if not target_dir or not os.path.exists(target_dir):
            InfoBar.warning(
                title="Invalid Path",
                content="Please specify a valid and existing download folder path.",
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=4000,
                parent=self
            )
            return

        url_to_check = base_url.replace("{x}", str(episodes_list[0]))
        if not url_to_check.startswith(("http://", "https://")):
            url_to_check = "https://" + url_to_check

        import urllib.parse
        # Proper URL encoding of non-ascii characters in URL components (e.g. Arabic)
        try:
            url_parsed = urllib.parse.urlsplit(url_to_check)
            url_to_check = urllib.parse.urlunsplit((
                url_parsed.scheme,
                url_parsed.netloc,
                urllib.parse.quote(url_parsed.path),
                urllib.parse.quote(url_parsed.query),
                url_parsed.fragment
            ))
        except Exception:
            pass

        # Everything else is validated; the only remaining step is a network
        # reachability check, which we run off the UI thread so the Start click
        # never freezes the window while the connection times out.
        params = {
            "site": site,
            "episodes_list": episodes_list,
            "target_dir": target_dir,
            "headless": self.chk_headless.isChecked(),
            "webhook": self.txt_webhook.text().strip(),
            "selected_sound": app_settings.get("selected_sound", ""),
            "volume": app_settings.get("volume", 100),
            "concurrency": app_settings.get("concurrency", 3),
        }

        self._checking = True
        self.btn_start.setEnabled(False)
        self.btn_start.setText("Checking connection…")
        self._conn_thread = ConnectionCheckThread(url_to_check)
        self._conn_thread.result.connect(
            lambda ok, err: self._on_connection_checked(ok, err, params))
        self._conn_thread.start()

    def _start_torrent(self, site):
        """Start with the Torrent source: the profile names the anime and its
        folder; no site, steps or connection check are needed."""
        episodes_list, ep_err, _skipped = self.selected_episodes()
        target_dir = self.txt_dir.text().strip()
        problem = (ep_err or ("Every episode in this range is marked as filler." if not episodes_list else "")
                   or ("" if target_dir and os.path.exists(target_dir)
                       else "Please specify a valid and existing download folder path."))
        if problem:
            InfoBar.warning(title="Can't start", content=problem, orient=Qt.Orientation.Horizontal,
                            isClosable=True, position=InfoBarPosition.TOP, duration=4000, parent=self)
            return
        params = {"site": site, "episodes_list": episodes_list, "target_dir": target_dir,
                  "headless": self.chk_headless.isChecked(), "webhook": self.txt_webhook.text().strip(),
                  "selected_sound": app_settings.get("selected_sound", ""),
                  "volume": app_settings.get("volume", 100),
                  "concurrency": app_settings.get("concurrency", 3), "source": "torrent"}
        with config_lock:
            has_site = bool(sites_data.get(site, {}).get("url", "").strip())
        if has_site:
            # Episodes no torrent has (or whose torrent fails) come from the
            # profile's website in the same run, as Watchlist downloads do.
            params["site_fallback"] = {"headless": params["headless"], "concurrency": params["concurrency"],
                                       "step_paths_override": None, "ask_hd": False}
        release = self._pick_release(site, episodes_list[0])
        if release is None:
            return                                      # cancelled
        if release == "website":
            self.start_task(from_website=True)          # nothing seeded: the picker offered the site
            return
        from core.torrent import preference
        params["prefer"] = preference(release)
        with config_lock:
            app_settings["torrent_pick"] = params["prefer"]          # Watchlist follows it
        save_config()
        if self._confirm_disk_space(params):
            self._begin_download(params)

    def _pick_release(self, site, ep):
        """The release chosen in the picker for the first episode, or None."""
        from core.torrent import show_names
        from ui.release_picker import ReleasePickerDialog
        names, season = show_names(site)
        with config_lock:
            last = (app_settings.get("torrent_pick") or {}).get("res") or "1080p"
        with config_lock:
            has_site = bool(sites_data.get(site, {}).get("url", "").strip())
        dialog = ReleasePickerDialog(site, names, season, ep, self.window(), preferred_res=last,
                                     website_backup=has_site)
        if not dialog.exec():
            return None
        return "website" if dialog.use_website else dialog.chosen

    def _on_connection_checked(self, ok, err, params):
        self._checking = False
        self.btn_start.setText("Start download")
        self.btn_start.setEnabled(True)
        if not ok:
            # Pressing Start again while the previous failure is still on screen used
            # to stack a second identical bar -- easy to do, since a failed check looks
            # like nothing happened. Replace the old one rather than pile up copies.
            try:
                if self._conn_infobar is not None:
                    self._conn_infobar.close()
            except Exception:
                pass      # already dismissed or destroyed by Qt
            self._conn_infobar = InfoBar.warning(
                title="Connection Failed",
                content=f"Could not connect to the profile Base URL. Please check your internet connection or the URL itself.\nError: {err}",
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=5000,
                parent=self
            )
            return
        if not self._confirm_disk_space(params):
            return
        self._begin_download(params)

    def _on_win_notify_toggled(self, on):
        with config_lock:
            app_settings["windows_notifications"] = bool(on)
        save_config()

    def sync_hd_choice(self):
        """Show the saved FHD/HD choice (it is also set from the question itself)."""
        from core import hd_choice
        with config_lock:
            value = hd_choice.saved(app_settings)
        self.combo_hd.blockSignals(True)
        self.combo_hd.setCurrentIndex(self._hd_choices.index(value))
        self.combo_hd.blockSignals(False)

    SOURCES = ("site", "torrent")

    # "When SubDL has no Arabic subtitles yet": app_settings["machine_translation"].
    # "google" (Google Translate, removed) was saved by older versions: it shows
    # as "auto", the first choice.
    TRANSLATE = (("auto", "Translate the English subtitles with Gemini"),
                 ("off", "Don't translate; wait for SubDL"))

    def _build_source_options(self, _layout):
        """Where episodes come from: ONE choice in Settings, for the Downloader,
        the Watchlist and Discord alike -- a torrent first (core/torrent_engine.py;
        Arabic subtitles added by utils/arabic_subs.py) with the website as a
        backup for the episodes no torrent has, or the website only. The Downloader
        page no longer asks. torrent_settings_box goes into Settings > Downloads;
        subtitle_settings (the keys and machine translation) into Settings >
        Subtitles."""
        self.torrent_settings_box = QWidget()
        layout = QVBoxLayout(self.torrent_settings_box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(setting_label(
            "Download source",
            hint="Torrents are the release groups' own files, often the sharpest picture; the app adds "
                 "Arabic subtitles. Website episodes have the Arabic in the picture. For the Downloader, "
                 "the Watchlist and Discord."))
        self.combo_episode_source = ComboBox()
        self.combo_episode_source.addItems(["Torrent first, the website as a backup", "The website only"])
        with config_lock:
            source = app_settings.get("watchlist_source", "torrent")
        self.combo_episode_source.setCurrentIndex(1 if source == "site" else 0)
        self.combo_episode_source.currentIndexChanged.connect(self._on_source_changed)
        layout.addWidget(self.combo_episode_source)
        self._build_subtitle_settings()

    def _build_subtitle_settings(self):
        self.subtitle_settings = QWidget(self)
        self.subtitle_settings.setStyleSheet("QWidget { background: transparent; }")
        self.subtitle_settings.hide()
        lay = QVBoxLayout(self.subtitle_settings)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        def key_row(title, placeholder, setting, hint, first=False):
            head = QHBoxLayout()
            head.addWidget(setting_label(title, first=first, hint=hint), 1)
            status = QLabel()
            head.addWidget(status, 0, Qt.AlignmentFlag.AlignBottom)
            lay.addLayout(head)
            field = SecretLineEdit()
            field.setPlaceholderText(placeholder)
            with config_lock:
                field.setText(app_settings.get(setting, ""))
            field.editingFinished.connect(self._save_torrent_settings)
            field.textChanged.connect(lambda _text, s=status, f=field: self._show_key_status(s, f))
            lay.addWidget(field)
            self._show_key_status(status, field)
            return field, status

        self.txt_subdl_key, self.lbl_subdl_status = key_row(
            "Human Arabic subtitles: SubDL key", "Paste your SubDL API key", "subdl_api_key",
            "Free from subdl.com (your account's API page). Without it, torrent episodes only get "
            "machine translations.", first=True)
        self.txt_gemini_key, self.lbl_gemini_status = key_row(
            "Natural machine translation: Gemini key", "Paste your Gemini API key", "gemini_api_key",
            "Free from aistudio.google.com. Translates the English subtitles when SubDL has no Arabic "
            "yet. Without it, those episodes wait for SubDL.")

        lay.addWidget(setting_label(
            "When SubDL has no Arabic subtitles yet",
            hint="Translated with Gemini (needs its key above). The Library's "
                 "\"Find Arabic subtitles\" swaps a translation for SubDL's human one once it's there."))
        self.combo_translate = ComboBox()
        self.combo_translate.addItems([label for _value, label in self.TRANSLATE])
        with config_lock:
            mode = app_settings.get("machine_translation", "auto")
        values = [value for value, _label in self.TRANSLATE]
        self.combo_translate.setCurrentIndex(values.index(mode) if mode in values else 0)
        self.combo_translate.currentIndexChanged.connect(self._save_torrent_settings)
        lay.addWidget(self.combo_translate)

    @staticmethod
    def _show_key_status(label, field):
        """"Set" / "Missing" next to a key, so a wiped or never-entered key shows."""
        if field.text().strip():
            label.setText("Set")
            t.set_state(label, t.MINT)
        else:
            label.setText("Missing")
            t.set_state(label, t.CORAL)

    def download_source(self):
        """"torrent" (first, the website as a backup) or "site" -- the setting."""
        return "site" if self.combo_episode_source.currentIndex() == 1 else "torrent"

    def watchlist_source(self):
        return self.download_source()

    def _on_source_changed(self, _index):
        name = self.combo_site.currentText() if hasattr(self, "combo_site") else ""
        with config_lock:
            app_settings["download_source"] = self.download_source()
            app_settings["watchlist_source"] = self.watchlist_source()
            limits = self._profile_limits(name) if name in sites_data else False
        save_config()
        if limits is not False and hasattr(self, "ep_picker"):
            self.ep_picker.set_limits(limits)       # a torrent can go past the website
            self._update_episode_feedback()
        if hasattr(self, "lbl_saving_to"):
            self._on_folder_changed(self.txt_dir.text())

    def _save_torrent_settings(self, *_args):
        with config_lock:
            app_settings["subdl_api_key"] = self.txt_subdl_key.text().strip()
            app_settings["gemini_api_key"] = self.txt_gemini_key.text().strip()
            app_settings["machine_translation"] = self.TRANSLATE[max(0, self.combo_translate.currentIndex())][0]
        save_config()

    def _on_hd_choice_changed(self, index):
        from core import hd_choice
        if 0 <= index < len(self._hd_choices):
            with config_lock:
                app_settings[hd_choice.SETTING] = self._hd_choices[index]
            save_config()

    def _confirm_disk_space(self, p):
        """Before a Start: warn when the run likely won't fit on the drive.
        True to go ahead. (Watchlist and Discord downloads aren't asked -- nobody
        may be at the PC to answer.)"""
        import tempfile
        from qfluentwidgets import MessageBox
        from utils.disk import check_space, human
        from core.concurrency import ConcurrencyController
        safe = safe_folder_name(p["site"])
        # Auto concurrency may climb to its maximum, so plan for that many at once.
        parallel = (ConcurrencyController.MAX_LIMIT if app_settings.get("concurrency_auto", True)
                    else int(p.get("concurrency") or 1))
        per_ep, short = check_space(p["target_dir"], os.path.join(p["target_dir"], safe),
                                    len(p["episodes_list"]), temp_dir=tempfile.gettempdir(),
                                    parallel=parallel)
        if not short:
            return True
        n = len(p["episodes_list"])
        lines = []
        for drive, needed, free in short:
            role = ("the download folder's drive"
                    if drive == os.path.splitdrive(os.path.abspath(p["target_dir"]))[0].upper()
                    else "the temporary folder's drive (episodes download there first)")
            lines.append(f"{drive} — {role}: needs about {human(needed)}, "
                         f"only {human(free)} free.")
        box = MessageBox(
            "Not enough disk space",
            f"{n} episode{'s' if n != 1 else ''} at ~{human(per_ep)} each:\n"
            + "\n".join(lines)
            + "\n\nFree up space, pick fewer episodes, or choose another download folder.",
            self.window())
        box.yesButton.setText("Start anyway")
        box.cancelButton.setText("Cancel")
        return bool(box.exec())

    def _begin_download(self, p):
        # Remember where these episodes land, and which ones they are, so
        # "Start Watching" opens the first episode of THIS session rather than
        # whatever happens to sort first in a folder full of older downloads.
        safe = safe_folder_name(p["site"])
        self.last_download_folder = os.path.join(p["target_dir"], safe)
        self.last_download_episodes = list(p["episodes_list"])
        self._live, self._live_profile = {}, p["site"]      # for the season bar
        self.last_download_params = dict(p)   # lets us re-run just the failed episodes
        with config_lock:
            app_settings["unfinished_session"] = {
                "site": p["site"],
                "episodes": list(p["episodes_list"]),
                "target_dir": p["target_dir"],
                "headless": p["headless"],
                "webhook": p["webhook"],
                "selected_sound": p["selected_sound"],
                "volume": p["volume"],
                "concurrency": p["concurrency"],
                "source": p.get("source", "site"),
                "site_fallback": p.get("site_fallback"),
                # What a resume needs to run the same way: the release picked, and
                # a Watchlist run's pinned site steps and HD question.
                "prefer": p.get("prefer"),
                "step_paths_override": p.get("step_paths_override"),
                "ask_hd": bool(p.get("ask_hd")),
            }
            save_config()

        signals.update_buttons.emit(False, True, False)
        signals.task_started.emit()
        if p.get("source") == "torrent":
            from core.torrent_engine import run_torrent_task
            threading.Thread(
                target=run_torrent_task,
                args=(p["site"], p["episodes_list"], p["target_dir"], p["webhook"],
                      p["selected_sound"], p["volume"]),
                kwargs={"prefer": p.get("prefer"), "site_fallback": p.get("site_fallback")},
                daemon=True).start()
            return
        threading.Thread(
            target=run_selenium_task,
            args=(p["site"], p["episodes_list"], p["target_dir"], p["headless"],
                  p["webhook"], p["selected_sound"], p["volume"], p["concurrency"],
                  p.get("step_paths_override"), bool(p.get("ask_hd"))),
            daemon=True
        ).start()