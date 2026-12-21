"""The Downloader's background work: a profile's filler episodes, whether its
site can be reached before a download starts, and AniList covers for profiles
with none. Moved out of ui/downloader_tab.py."""
from PyQt6.QtCore import QThread, pyqtSignal
from utils.app_log import get as _get_log

_log = _get_log(__name__)          # app.log (utils/app_log.py)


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
            except Exception as e:
                _log.info("Filler: the other site couldn't be asked: %s", e)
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
            except Exception as e:
                _log.info("No cover for the %s profile: %s", name, e)
                continue
