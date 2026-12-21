import os
import re
import sys
import copy
import time
import base64
import tempfile
import threading
from collections import defaultdict
from urllib.parse import urlparse, quote, unquote

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QFontMetrics, QIcon
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel)
from qfluentwidgets import (LineEdit, PrimaryPushButton, PushButton, ToolButton,
                            SmoothScrollArea, FluentIcon as FIF,
                            InfoBar, InfoBarPosition, IndeterminateProgressRing)

from utils.config import app_settings, sites_data, save_config, config_lock
from utils.naming import safe_folder_name
from core.site_health import (site_key, lookup as site_lookup, record_landing,
                              record_detection, broken_sites)
from ui.styles import rounded_pixmap
# The built-in flows live in core/site_flows.py (shared with the config migration);
# imported here so `from ui.search_tab import DEFAULT_SITE_FLOWS` keeps working.
from core.site_flows import DEFAULT_SITE_FLOWS, site_of

# Fixed list of supported websites (domain -> search URL template). The Search tab
# only allows these; users cannot add arbitrary sites.
SUPPORTED_SITES = {
    "witanime.site": "https://witanime.site/search?q={query}",
    "eta.animerco.org": "https://eta.animerco.org/?s={query}",
}

# Built-in download click-flows for supported sites, used when a freshly created
# search profile has no existing same-domain profile to inherit steps from. Without
# this a new profile would have empty step_paths and couldn't download.
def _template_key(template):
    """What makes two episode-URL templates the same anime: the site (subdomain
    dropped -- eta.animerco.org is animerco.org), and the decoded path without a
    trailing slash. Old witanime domains are migrated first."""
    from urllib.parse import unquote, urlsplit
    from utils.config import migrate_witanime_url
    t = migrate_witanime_url((template or "").strip())
    parts = urlsplit(t)
    host = (parts.hostname or "").lower()
    site = site_of(host)
    path = unquote(parts.path).rstrip("/").lower()
    return (site, path) if site and path else None


def episode_bounds(profile):
    """(first, last) episode numbers the site listed for this profile's anime, or
    None when unknown (profiles not made from Search, or made before this)."""
    b = profile.get("episode_bounds") if isinstance(profile, dict) else None
    try:
        first, last = int(b[0]), int(b[1])
    except (TypeError, ValueError, IndexError, KeyError):
        return None
    return (first, last) if 1 <= first <= last else None


def set_episode_bounds(profile, first, last):
    """Record (first, last); an existing range only ever widens -- an ongoing show
    gains episodes, and a glitchy detection must never lock out real ones."""
    try:
        first, last = max(1, int(first or 1)), int(last or 0)
    except (TypeError, ValueError):
        return
    if last < first:
        return
    old = episode_bounds(profile)
    if old:
        first, last = min(first, old[0]), max(last, old[1])
    profile["episode_bounds"] = [first, last]


def raise_episode_bound(profiles, template, latest):
    """The Watchlist found `latest` for this anime: let its profile reach it.
    Returns the profile's name when its upper bound moved, else None. A show no
    site has (`template` its AniList page) is the torrent profile of that show."""
    from core.anilist_search import anilist_id_of
    aid = anilist_id_of(template)
    name = (torrent_profile_for(profiles, aid) if aid
            else find_profile_for_template(profiles, template))
    if not name:
        return None
    old = episode_bounds(profiles[name])
    try:
        latest = int(latest or 0)
    except (TypeError, ValueError):
        return None
    if old is None or latest <= old[1]:
        return None
    profiles[name]["episode_bounds"] = [old[0], latest]
    return name


def extend_to_new_episodes(profile, max_ep):
    """If the site now lists episodes past the profile's saved range, point the
    range at those new ones ("13-24") and return it; otherwise None.

    Re-loading an anime used to create a fresh copy covering 1-max_ep; opening the
    existing profile instead must not leave the user on an old "1-12".
    """
    from ui.downloader_tab import spec_to_ranges
    try:
        max_ep = int(max_ep or 0)
    except (TypeError, ValueError):
        return None
    ranges = spec_to_ranges(profile.get("last_episodes", ""))
    highest = max((b for _a, b in ranges), default=0)
    if max_ep <= highest:
        return None
    start = highest + 1
    spec = str(max_ep) if start == max_ep else f"{start}-{max_ep}"
    profile["last_episodes"] = spec
    return spec


def open_existing_profile(template, max_ep, first_ep=1):
    """The saved profile that already downloads `template`, with its episode range
    widened to what the site lists now: (name, new range spec or None), or
    (None, None) when there is no such profile. Saves the config when found."""
    with config_lock:
        existing = find_profile_for_template(sites_data, template)
        new_range = None
        if existing:
            set_episode_bounds(sites_data[existing], first_ep, max_ep)
            new_range = extend_to_new_episodes(sites_data[existing], max_ep)
    if existing:
        save_config()
    return existing, new_range


def _free_profile_name(name):
    """`name` made safe and unique: no profile has it, and no profile's folder is
    the one it would download into. Windows folder names ignore case and a
    trailing dot, so "Gintama." went into the "Gintama" profile's folder -- two
    seasons' episodes mixed, a torrent's Ep 1 replacing the other's (2026-12-09).
    A name that leaves no folder name at all ("...") would download into the
    download folder itself: "Anime" then. The caller holds config_lock."""
    base = re.sub(r'[\\/:*?"<>|]', "", name or "").strip()
    if not safe_folder_name(base):
        base = "Anime"
    folders = {safe_folder_name(n).casefold() for n in sites_data}
    final, n = base, 2
    while final in sites_data or safe_folder_name(final).casefold() in folders:
        final = f"{base} ({n})"
        n += 1
    return final


def create_profile(name, url_template, max_ep, domain, first_ep=1, anilist_id=None):
    """Create and save a download profile for an anime; returns its final name
    (de-duplicated). The profile inherits a working click-flow for `domain` (the
    best same-site profile, else the built-in default). `anilist_id`: the AniList
    show it was picked as, so picking it again opens this profile."""
    inherited_paths, inherited_next = resolve_site_flow(domain)
    with config_lock:
        final = _free_profile_name(name)

        first = max(1, min(int(first_ep or 1), int(max_ep or 1)))
        sites_data[final] = {
            "url": url_template,
            "next_btn_xpath": inherited_next,
            "step_paths": inherited_paths,
            "last_episodes": f"{first}-{max_ep}" if max_ep > first else str(first),
        }
        set_episode_bounds(sites_data[final], first, max_ep)
        # Picked from AniList: kept, or the next pick of this show from Search
        # missed this profile and made a torrent profile beside it (2026-12-09).
        if anilist_id:
            sites_data[final]["anilist_id"] = int(anilist_id)
    save_config()
    return final


def torrent_profile_for(profiles, anilist_id):
    """The saved torrent profile (no site) of AniList show `anilist_id`, or None."""
    if not anilist_id:
        return None
    return next((n for n, d in profiles.items() if isinstance(d, dict) and not d.get("_transient")
                 and not (d.get("url") or "").strip() and d.get("anilist_id") == anilist_id), None)


def give_site_to_torrent_profile(name, template, domain, max_ep=None, first_ep=1):
    """A torrent profile's show is on a download site now: the profile gets the
    site's episode link and click steps, so it downloads like any other (the
    source setting, the site as backup) into the same folder. Its AniList names
    stay for the torrent searches. True when it changed."""
    paths, next_btn = resolve_site_flow(domain)
    with config_lock:
        p = sites_data.get(name)
        # Only a torrent profile: a hand-made one with no link yet is the user's.
        if (not isinstance(p, dict) or p.get("_transient") or (p.get("url") or "").strip()
                or not p.get("torrent_names") or not template):
            return False
        p.update(url=template, step_paths=paths, next_btn_xpath=next_btn)
        if max_ep:
            set_episode_bounds(p, first_ep, max_ep)
    save_config()
    return True


def open_or_create_torrent_profile(name, names, anilist_id, last_ep):
    """A profile for a show no download site has: no page, no click steps --
    the Downloader takes its episodes from torrents (core/torrent_engine.py),
    searched by `names` (AniList's titles, kept as "torrent_names"). The profile
    already made for the same AniList show is opened instead, its range widened
    to the episodes out now. Returns (name, created, new range spec or None)."""
    last_ep = max(1, int(last_ep or 1))
    with config_lock:
        existing = torrent_profile_for(sites_data, anilist_id)
        if existing:
            set_episode_bounds(sites_data[existing], 1, last_ep)
            found = (existing, False, extend_to_new_episodes(sites_data[existing], last_ep))
        else:
            final = _free_profile_name(name)
            sites_data[final] = {"url": "", "next_btn_xpath": "", "step_paths": {},
                                 "last_episodes": f"1-{last_ep}" if last_ep > 1 else "1",
                                 "anilist_id": anilist_id, "torrent_names": list(names)}
            set_episode_bounds(sites_data[final], 1, last_ep)
            found = (final, True, None)
    save_config()
    return found


def find_profile_for_template(profiles, template):
    """Name of the saved profile that downloads the same anime as `template`, or
    None. The first match in saved order wins (the oldest profile)."""
    key = _template_key(template)
    if key is None:
        return None
    for name, data in profiles.items():
        # A running Watchlist download's in-memory profile is not one to open or
        # update: it is never saved and is deleted when the task ends.
        if isinstance(data, dict) and not data.get("_transient") \
                and _template_key(data.get("url", "")) == key:
            return name
    return None




def extract_domain(url):
    """Return the bare host (no scheme, no leading www.) for a URL or domain string."""
    if not url:
        return ""
    if "://" not in url:
        url = "https://" + url
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def site_display_name(domain):
    """Domain -> the site's name alone: "eta.animerco.org" becomes "animerco".

    The dropdown and the watchlist cards show this instead of the raw host. Users
    pick a website by its name; the TLD and the subdomain in front of it are
    plumbing that only makes the entries harder to tell apart at a glance.

    Same function the site tables are keyed through (site_health.site_key), on
    purpose: a second implementation of "which site is this" is how a subdomain
    move ends up fixed in one place and still broken in another.
    """
    return site_key(domain)


def parse_witanime_results(html):
    """Anime/movie cards on a witanime search page: [{"link","title","img"}].

    Shared by the Search tab and the filler lookup's cross-site fallback, so both
    read the page the same way and a layout change is fixed in one place.
    """
    out = []
    cards = re.findall(r'''<a[^>]+href=['"]([^'"]+/(?:anime|movie)/[^'"]+)['"][^>]*>(.*?)</a>''',
                       html or "", re.DOTALL | re.IGNORECASE)
    for url, inner in cards:
        img = re.search(r'''<img[^>]+src=['"]([^'"]+)['"][^>]*alt=['"]([^'"]+)['"]''',
                        inner, re.IGNORECASE)
        if img:
            cover_url, title = img.groups()
            out.append({"link": url, "title": title.strip(), "img": cover_url})
    return out


def fetch_anime_page(url, timeout=10):
    """The HTML of a witanime page, fetched the way detection already fetches it.

    Factored out of AnimeDetailsThread.detect_entries so a second reader (the filler
    list) uses the same single request rather than a copy of it.
    """
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read().decode("utf-8", "replace")


def clean_title(title):
    """A result title as a person would write it: HTML entities decoded, spaces tidied.

    Titles scraped from page markup can arrive still encoded -- witanime's live
    search page carries "I&#039;ll" -- and from the card they flow into profile
    names, download folder names and the Watchlist, and break schedule matching,
    which compares plain titles. Applied to every site's results.
    """
    import html
    text = re.sub(r"\s+", " ", html.unescape(title or "")).strip()
    # A stray trailing separator ("... Kashin-tan -") is page noise, not the name.
    return re.sub(r"[\s\-–—:|·,]+$", "", text) or text


def followed_links(results, watchlist):
    """The links of the search `results` already in the Watchlist, for the heart
    on their cards. An entry matches by its page (a site result's page, or the
    AniList page a torrent-only show is kept by), or by its title being one of
    an AniList result's names: a show followed on a site is kept under the
    site's page, which an AniList result doesn't carry."""
    from core.anilist_search import anilist_of
    def norm(s):
        return re.sub(r"[^0-9a-z]+", "", (s or "").lower())
    urls = {(w.get("url") or "").rstrip("/") for w in watchlist}
    titles = {norm(w.get("title")) for w in watchlist} - {""}
    ids = {anilist_of(w) for w in watchlist} - {None}       # tied to AniList (core/anilist_link)
    found = set()
    for r in results:
        link = r.get("link") or ""
        names = list(r.get("names") or []) + [r.get("english") or ""]
        if ((link and link.rstrip("/") in urls) or (r.get("id") and r["id"] in ids)
                or ("names" in r and any(norm(n) in titles for n in names))):
            found.add(link)
    return found


def profile_for_anilist(profiles, anilist_id, names=()):
    """The saved profile that already downloads AniList show `anilist_id`, site
    or torrent: one that carries the id (made from Search, or tied to AniList
    by core/anilist_link), else one named exactly as the show -- a profile made
    from the site before, its folder of that name. None when there is none."""
    def usable(d):
        return isinstance(d, dict) and not d.get("_transient")
    if anilist_id:
        for name, data in profiles.items():
            if usable(data) and data.get("anilist_id") == anilist_id:
                return name
    wanted = {(n or "").strip().casefold() for n in names} - {""}
    return next((name for name, data in profiles.items()
                 if usable(data) and name.strip().casefold() in wanted), None)


def kept_on_a_site(anilist_id, action):
    """True when AniList show `anilist_id` is already followed ("follow") or in
    the Library (otherwise) under a site page: it has its site, no lookup."""
    from core.anilist_search import anilist_id_of, anilist_of
    if not anilist_id:
        return False
    if action == "follow":
        with config_lock:
            entries = list(app_settings.get("watchlist") or [])
    else:
        from utils import watch_later
        entries = watch_later.entries()
    return any(anilist_of(e) == anilist_id and not anilist_id_of(e.get("url") or "") for e in entries)


def pick_season(entries, names):
    """Of a site page's detected seasons, the one that is this AniList show: the
    only one, or the one whose label states the show's season (core/torrent.
    season_of: 1 when its titles state none). None when that can't be told."""
    from core import torrent
    from core.schedule import season_number
    entries = [e for e in entries or [] if e.get("template")]
    if len(entries) == 1:
        return entries[0]
    if not entries or not names:
        return None
    want = torrent.season_of(names[0])
    same = [e for i, e in enumerate(entries)
            if (season_number(e.get("label") or "") or (i + 1)) == want]
    return same[0] if len(same) == 1 else None


def is_movie_link(url):
    """True if a search result links to a movie rather than a series.

    Both sites say so in the path: witanime uses /movie/<slug>, animerco
    /movies/<slug> (a mixed "slime" page came back as three /animes/ and one
    /movies/). Whole path segments only, so a series whose slug merely contains
    "movie" is not flagged.
    """
    try:
        segments = urlparse(url or "").path.lower().split("/")
    except Exception:
        return False
    return "movie" in segments or "movies" in segments


def site_icon_path(domain, must_exist=True):
    """Path to a supported site's bundled favicon, or "" when it has none.

    Icons ship as assets rather than being fetched: the sites reset a plain Python
    HTTPS request, and the dropdown is built on the startup path where nothing may
    touch the network. tools/fetch_site_icons.py refreshes them through Chrome.
    """
    host = extract_domain(domain)
    if not host:
        return ""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    icons = os.path.join(base, "assets", "site_icons")
    path = os.path.join(icons, f"{host}.png")
    if not must_exist or os.path.exists(path):
        return path
    # A site that moves subdomain keeps its icon: animerco now redirects
    # eta.animerco.org -> det.animerco.org, and a watchlist entry that recorded the
    # landing host would otherwise show a generic globe. Assets stay keyed by exact
    # host (that is what the fetch tool writes), so match on the name instead.
    key = site_key(host)
    for supported in SUPPORTED_SITES:
        if supported != host and site_key(supported) == key:
            alt = os.path.join(icons, f"{supported}.png")
            if os.path.exists(alt):
                return alt
    return ""


# Both favicons are hard-edged squares of solid colour, which read as stickers next
# to the app's rounded cards and buttons. The corners are softened when the icon is
# built rather than baked into the asset, so the file stays the site's real favicon
# and the radius can change without re-fetching anything. Rendered at 64px and
# scaled down by Qt, so the rounding scales with it and stays sharp on a 200% display.
SITE_ICON_PX = 64
SITE_ICON_RADIUS = 12


def site_icon(domain):
    """QIcon for a supported site: its favicon with rounded corners, else a globe."""
    path = site_icon_path(domain)
    if path:
        pix = rounded_pixmap(path, SITE_ICON_PX, SITE_ICON_PX, SITE_ICON_RADIUS)
        if pix is not None:
            return QIcon(pix)
    return FIF.GLOBE.icon()


def friendly_browser_error(message, domain=""):
    """Turn a raw Selenium/Chrome failure into something a user can act on.

    Chrome reports network problems as net::ERR_* inside a long chromedriver
    stacktrace; showing that verbatim tells the user nothing about what went wrong.
    """
    raw = str(message or "")
    # Match on the message only. The stacktrace mentions "chromedriver" on every
    # single error, which would otherwise swallow genuinely unknown failures.
    head = raw.split("Stacktrace:")[0]
    site = domain or "the website"
    mapping = [
        ("ERR_NAME_NOT_RESOLVED",
         f"Couldn't look up {site}. The address didn't resolve, which usually means "
         f"your DNS server or network is blocking it, or the site has moved."),
        ("ERR_INTERNET_DISCONNECTED",
         "No internet connection. Reconnect and try again."),
        ("ERR_PROXY_CONNECTION_FAILED",
         "Your proxy refused the connection. Check your proxy or VPN settings."),
        ("ERR_TUNNEL_CONNECTION_FAILED",
         "A proxy or VPN blocked the connection to this website."),
        ("ERR_CONNECTION_TIMED_OUT",
         f"{site} took too long to respond. It may be down or slow right now."),
        ("ERR_TIMED_OUT",
         f"{site} took too long to respond. It may be down or slow right now."),
        ("ERR_CONNECTION_REFUSED",
         f"{site} refused the connection."),
        ("ERR_CONNECTION_RESET",
         f"The connection to {site} was reset -- often a network filter or the site "
         f"blocking automated traffic."),
        ("ERR_CONNECTION_CLOSED",
         f"The connection to {site} closed unexpectedly."),
        ("ERR_CERT_", f"{site} has an invalid security certificate."),
        ("ERR_BLOCKED_BY", f"Your network or an extension blocked access to {site}."),
        ("session not created",
         "Chrome and the automation driver don't match. Updating Chrome usually fixes it."),
        ("cannot find chrome binary",
         "Google Chrome wasn't found on this computer. Install Chrome and try again."),
        ("chromedriver", "The browser engine failed to start."),
    ]
    for needle, friendly in mapping:
        if needle.lower() in head.lower():
            return friendly
    # Unknown failure: show only the first line, never the stacktrace dump.
    first = head.strip().splitlines()
    return first[0][:200] if first else "Unknown error."


def resolve_site_flow(domain):
    """Return (step_paths, next_btn_xpath) for a download on `domain`. Shared by the
    Search profile creator and the Watchlist direct downloader.

    A built-in flow always wins for the sites shipped support for. These selectors are
    maintained against the live site, whereas an older profile for the same domain can
    carry stale steps or delays that were hand-edited for one anime -- and the previous
    behaviour (inherit the same-domain profile with the most steps) copied exactly that
    into every newly loaded anime and every watchlist download.

    Domains with no built-in flow still inherit from the richest same-domain profile,
    since that is the only source of steps they have.
    """
    # Matched by site name, not exact host: animerco redirects eta.* -> det.*, and
    # keying on the host meant a profile built from the redirected page had no
    # built-in flow at all and silently fell through to inheritance.
    flow = site_lookup(DEFAULT_SITE_FLOWS, domain)
    if flow:
        return copy.deepcopy(flow["step_paths"]), flow.get("next_btn_xpath", "")

    key = site_key(domain)
    paths, nxt, best = {}, "", -1
    with config_lock:
        for cfg in sites_data.values():
            if site_key(cfg.get("url", "")) != key or not key:
                continue
            sp = cfg.get("step_paths", {}) or {}
            count = sum(len(v) for v in sp.values() if isinstance(v, list))
            if count > best:
                best = count
                paths = copy.deepcopy(sp)
                nxt = cfg.get("next_btn_xpath", "")
    return paths, nxt


def _make_headless_driver():
    from selenium import webdriver
    from selenium.webdriver.chrome.service import Service
    from subprocess import CREATE_NO_WINDOW

    options = webdriver.ChromeOptions()
    # Hand the page back once the DOM is parsed instead of waiting for every image,
    # font and ad script to settle. Search and detection only ever read the DOM, and
    # both poll for content afterwards, so anything rendered late is still picked up.
    # Measured on animerco: a search page load went 617 -> 532 ms and an anime page
    # 623 -> 355 ms -- and detection pays that once per season, up to 25 of them.
    options.page_load_strategy = "eager"
    options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--mute-audio")
    # Detection only reads the DOM (hrefs, attributes) and fetches covers via
    # fetch() -- it never needs rendered pixels. These flags trade away rendering
    # work we don't use for markedly lower RAM/CPU per browser.
    options.add_argument("--window-size=1024,768")
    options.add_argument("--disable-extensions")
    options.add_argument("--disable-plugins")
    options.add_argument("--disable-background-networking")
    options.add_argument("--disable-renderer-backgrounding")
    options.add_argument("--disable-backgrounding-occluded-windows")
    options.add_argument("--disable-client-side-phishing-detection")
    options.add_argument("--disable-sync")
    options.add_argument("--disable-default-apps")
    options.add_argument("--no-first-run")
    options.add_argument("--no-default-browser-check")
    options.add_argument("--metrics-recording-only")
    options.add_argument("--disable-software-rasterizer")
    options.add_argument("--disk-cache-size=1")
    options.add_argument("--disable-features=Translate,MediaRouter,OptimizationHints,"
                         "InterestFeedContentSuggestions,BackForwardCache")
    # Don't fetch/decode images -- the biggest per-page memory + bandwidth saver.
    options.add_experimental_option("prefs", {
        "profile.managed_default_content_settings.images": 2,
        "profile.default_content_setting_values.notifications": 2,
    })
    # "enable-logging" excluded: it makes Chrome open a separate console window.
    options.add_experimental_option("excludeSwitches", ["enable-automation", "enable-logging"])
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36")
    options.add_argument("--log-level=3")
    # Resolve the supported sites through Google Public DNS rather than the machine's
    # resolver, which on some networks fails to resolve them at all.
    from utils.browser_flags import apply_dns_flags
    apply_dns_flags(options)
    service = Service()
    service.creation_flags = CREATE_NO_WINDOW
    driver = webdriver.Chrome(options=options, service=service)
    try:
        driver.execute_cdp_cmd('Page.addScriptToEvaluateOnNewDocument', {
            'source': "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        })
    except Exception:
        pass
    driver.set_page_load_timeout(45)
    return driver


# One shared headless Chrome reused across all search/detail operations, so we pay
# the (slow) browser launch once instead of on every search. A lock serializes
# access -- searches run one at a time, so this is safe.
_shared_driver = None
_shared_lock = threading.Lock()

def acquire_driver():
    """Return the shared search driver, creating it if needed. The caller MUST
    call release_driver() when finished (the lock is held until then)."""
    global _shared_driver
    _shared_lock.acquire()
    try:
        if _shared_driver is not None:
            try:
                _ = _shared_driver.title  # health check -- raises if the browser died
            except Exception:
                try: _shared_driver.quit()
                except Exception: pass
                _shared_driver = None
        if _shared_driver is None:
            _shared_driver = _make_headless_driver()
            _shared_driver.set_script_timeout(20)
        return _shared_driver
    except Exception:
        _shared_lock.release()
        raise

def release_driver():
    try:
        _shared_lock.release()
    except RuntimeError:
        pass

# Deliberately NOT pre-warming the browser here.
#
# Launching Chrome ahead of the first search looks like free speed -- it takes ~1.4 s
# and only the first query pays it. Measured with an empty cover cache, though, doing
# it on a background thread froze the UI: 1 stall of 880 ms with the warm-up on, none
# with it off, same search. Starting a browser is not idle work. _make_headless_driver
# resolves ~15 hostnames over HTTPS through apply_dns_flags before Chrome even starts,
# and that Python work holds the GIL against the UI thread. A 1.4 s wait the user
# chose by pressing Search beats a freeze that arrives while they are typing.
def shutdown_shared_driver():
    """Tear down the shared search browser. Never blocks indefinitely: if a search
    is mid-flight holding the lock, we grab the driver reference under a bounded
    wait and quit it outside the lock, so app close can't hang on it."""
    global _shared_driver
    got = _shared_lock.acquire(timeout=3)
    try:
        drv = _shared_driver
        _shared_driver = None
    finally:
        if got:
            _shared_lock.release()
    if drv is not None:
        try: drv.quit()
        except Exception: pass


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


# JS heuristic: find result cards two ways, so it works whether the poster is an
# <img> (title usually in alt, e.g. witanime) OR a CSS background-image on an
# anchor (title in the link text, e.g. animerco). Fully generic -- no selectors.
_AUTODETECT_JS = r"""
var query = arguments[0];
var callback = arguments[1];
try {
    // Single characters are normally dropped as noise, but if that leaves nothing
    // the user really did search for one letter -- keep it, or every card is
    // rejected and a valid search returns empty. Such a query matches almost any
    // title, so `broad` then demands a poster to keep nav/genre links out.
    let all = query.toLowerCase().split(/\s+/).filter(w => w.length > 0);
    let words = all.filter(w => w.length > 1);
    let broad = false;
    if (words.length === 0) { words = all; broad = true; }
    let matches = (t) => {
        if (!t || words.length === 0) return false;
        let lt = t.toLowerCase();
        let c = 0; words.forEach(w => { if (lt.includes(w)) c++; });
        return c >= Math.max(1, Math.ceil(words.length * 0.5));
    };
    let bgUrl = (el) => {
        let s = getComputedStyle(el).backgroundImage;
        if (s && s.indexOf('url(') === 0 && s.indexOf('gradient') === -1) {
            let m = s.match(/url\(["']?(.*?)["']?\)/);
            if (m && /^https?:/.test(m[1])) return m[1];
        }
        return '';
    };
    // Lazy-loading attribute on ANY element, not just <img>. animerco hangs the real
    // poster off the card's own anchor (data-src) and only paints a spinner
    // placeholder into background-image until the card scrolls into view -- so
    // reading this is what makes covers appear without waiting on lazy-load.
    let lazyUrl = (el) => {
        if (!el || !el.getAttribute) return '';
        let ds = el.getAttribute('data-src') || el.getAttribute('data-lazy-src')
              || el.getAttribute('data-original') || el.getAttribute('data-bg') || '';
        return /^https?:/.test(ds) ? ds : '';
    };
    // Pull an image URL out of an <img> (real src or lazy attr), skipping placeholders.
    let imgUrl = (img) => {
        let src = img.getAttribute('src') || '';
        let ds = img.getAttribute('data-src') || img.getAttribute('data-lazy-src') || img.getAttribute('data-original') || '';
        if (/^https?:/.test(ds)) return ds;
        if (/^https?:/.test(src) && !/thumbnail-default|placeholder|blank\.|lazy-|spacer/i.test(src)) return src;
        return '';
    };
    let results = [];
    let seen = {};
    // Anchor-centric: for every content link, look in its card (self, parent,
    // grandparent) for a cover (sibling <img> or CSS background) and a title
    // (link text, else a nearby image's alt). Handles posters that are <img>
    // OR background-image, and cards where the img and link are siblings.
    document.querySelectorAll('a[href]').forEach(a => {
        let link = a.href;
        try { let u = new URL(link); if (u.pathname === '' || u.pathname === '/') return; } catch(e) { return; }
        if (seen[link]) return;
        let title = (a.innerText || a.title || a.getAttribute('aria-label') || '').trim();
        let cover = '', altTitle = '';
        let scopes = [a, a.parentElement, a.parentElement && a.parentElement.parentElement].filter(Boolean);
        for (let sc of scopes) {
            let img = sc.querySelector('img');
            if (img) {
                if (!cover) cover = imgUrl(img);
                if (!altTitle) altTitle = (img.getAttribute('alt') || img.getAttribute('title') || '').trim();
            }
            // Lazy attribute first: it holds the real poster even before the image
            // has loaded, whereas background-image is still a placeholder then.
            if (!cover) cover = lazyUrl(sc);
            if (!cover) {
                for (let e of sc.querySelectorAll('[data-src],[data-lazy-src],[data-original],[data-bg]')) {
                    let u = lazyUrl(e); if (u) { cover = u; break; }
                }
            }
            if (!cover) {
                let b = bgUrl(sc);
                if (b) cover = b;
                else { for (let e of sc.querySelectorAll('*')) { let u = bgUrl(e); if (u) { cover = u; break; } } }
            }
            if (cover && (title || altTitle)) break;
        }
        let finalTitle = title || altTitle;
        if (finalTitle && matches(finalTitle) && (!broad || cover)) {
            seen[link] = 1;
            results.push({ title: finalTitle, link: link, img: cover });
        }
    });
    callback(results);
} catch(e) {
    callback("Error: " + e.message);
}
"""


# Fetch many cover images at once, in parallel inside the browser. Returns an
# array of data: URLs (empty string for any that failed). One round-trip instead
# of one per image -- the main search speed-up.
_FETCH_IMGS_JS = r"""
var srcs = arguments[0];
var maxEdge = arguments[1];
var callback = arguments[2];
// Downscale inside the browser before handing the bytes back. A poster is often
// 150KB+ at full size but only ~20KB once resized to what we actually draw, and
// everything here crosses the automation channel base64-encoded (a third larger
// again) -- so shrinking first is most of the cost of loading a grid of covers.
// The blob comes from fetch(), so the canvas is not tainted and can be exported.
function shrink(blob) {
    return createImageBitmap(blob).then(function (bmp) {
        var scale = Math.min(1, maxEdge / Math.max(bmp.width, bmp.height));
        var w = Math.max(1, Math.round(bmp.width * scale));
        var h = Math.max(1, Math.round(bmp.height * scale));
        var canvas = document.createElement('canvas');
        canvas.width = w; canvas.height = h;
        canvas.getContext('2d').drawImage(bmp, 0, 0, w, h);
        bmp.close();
        return canvas.toDataURL('image/jpeg', 0.85);
    });
}
function asDataUrl(blob) {          // fallback if the canvas route is unavailable
    return new Promise(function (res) {
        var fr = new FileReader();
        fr.onloadend = function () { res(fr.result); };
        fr.onerror = function () { res(''); };
        fr.readAsDataURL(blob);
    });
}
Promise.all(srcs.map(function (src) {
    return fetch(src)
        .then(function (r) { return r.blob(); })
        .then(function (b) { return shrink(b).catch(function () { return asDataUrl(b); }); })
        .catch(function () { return ''; });
})).then(function (results) { callback(results); });
"""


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


# WordPress stores a full-res original alongside sized variants named
# "<name>-<W>x<H>.<ext>". Strip that suffix to fetch the sharp original instead of
# the tiny 90x135 thumbnail the season list lazy-loads.
_WP_SIZE_RE = re.compile(r'-\d{2,4}x\d{2,4}(?=\.(?:jpg|jpeg|png|webp)(?:$|\?))', re.I)


def _full_res(url):
    return _WP_SIZE_RE.sub("", url or "")


# Covers are drawn at 164px in search results and 56px in the Watchlist, so anything
# past ~500px is wasted download, transfer and decode time.
COVER_MAX_EDGE = 500
_WP_SIZE_DIMS = re.compile(r'-(\d{2,4})x(\d{2,4})(?=\.(?:jpg|jpeg|png|webp)(?:$|\?))', re.I)


def _best_cover_url(url):
    """Pick the cheapest version of a cover that is still sharp on screen.

    WordPress serves sized variants next to the original. A listing that already
    links a reasonably large one (witanime's 323x470) is used as-is instead of
    upgrading to the multi-hundred-KB original, while a tiny lazy-load thumbnail
    (animerco's 90x135) is still swapped for the full image so it does not look soft.
    """
    url = (url or "").strip()
    m = _WP_SIZE_DIMS.search(url)
    if m:
        width, height = int(m.group(1)), int(m.group(2))
        if width >= 300 or height >= 400:
            return url          # already big enough for the sizes we draw
        return _full_res(url)   # a thumbnail -- fetch the original instead
    return url


# Reading a cover file for the FIRST time after it was written costs around half a
# second on Windows -- the on-access scan of bytes that have just arrived from the
# net. Measured on a page of 19: downloading and decoding them all took 528 ms, the
# next search re-reading those same files took 10171 ms, and a third search over the
# now-settled files took 47 ms. So the cost is real, once per file, and serial.
#
# Two answers, both cheap. Read the cached files concurrently, which caps that tail;
# and after writing new ones, read them once in the background so the charge is paid
# while nobody is waiting. Only the read is spread across threads -- decoding and the
# signal that follows stay on the calling thread, because Qt objects belong to the
# thread that made them.
_COVER_IO_WORKERS = 8


def _read_cover_files(paths):
    """Read several cache files at once. Returns {path: bytes}, skipping failures."""
    if not paths:
        return {}

    def one(p):
        try:
            with open(p, "rb") as f:
                return p, f.read()
        except OSError:
            return p, None

    from concurrent.futures import ThreadPoolExecutor
    workers = min(_COVER_IO_WORKERS, len(paths))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return {p: data for p, data in pool.map(one, paths) if data}


def _warm_cover_files(paths):
    """Pay the first-read cost of freshly written covers off the critical path.

    One plain daemon thread reading in sequence -- deliberately not the thread pool
    above. A pool's workers are joined at interpreter exit, and closing the app while
    one was still warming left chromedriver running behind it.
    """
    paths = [p for p in paths if p]
    if not paths:
        return

    def warm():
        for p in paths:
            try:
                with open(p, "rb") as f:
                    f.read()
            except OSError:
                pass

    threading.Thread(target=warm, daemon=True, name="cover-warm").start()


def download_covers(driver, img_urls, cache_dir=None, on_image=None):
    """Download image URLs (from the current same-origin page) to local cache files.

    Returns a list of local paths aligned with img_urls ("" for any that failed or
    were empty). Cached by MD5 of the URL, batch-fetched in one round-trip.

    `on_image(index, path, image)`, if given, is called with each cover as a decoded
    QImage the moment it is ready, so a caller can show them one by one instead of
    waiting for the batch. Decoding happens HERE, from the bytes already in memory:
    reading back the file just written costs 0.7-2.9 s per cover on Windows, because
    the first access to newly-downloaded bytes waits for the virus scanner. Nineteen
    covers measured 55.6 s that way against 620 ms to download them all. Decoding a
    file the scanner has already seen is ~0.3 ms, so the cached branch below can
    still read from disk.
    """
    import hashlib
    if cache_dir is None:
        cache_dir = _covers_cache_dir()
    _prune_cover_cache(cache_dir)

    from PyQt6.QtGui import QImage

    def announce(index, path, data=None):
        """Hand a decoded cover to the caller, from memory when we have the bytes."""
        if on_image is None:
            return
        try:
            img = QImage()
            ok = img.loadFromData(data) if data is not None else img.load(path)
            if ok and not img.isNull():
                on_image(index, path, img)
        except Exception:
            pass

    paths = [""] * len(img_urls)
    to_fetch = []   # (index, url, cache_path)
    cached = []     # (index, cache_path)
    for i, url in enumerate(img_urls):
        url = _best_cover_url(url)
        if not url or url.startswith("data:"):
            continue
        key = hashlib.md5(url.encode("utf-8", "replace")).hexdigest()[:16]
        p = os.path.join(cache_dir, f"{key}.img")
        if os.path.exists(p) and os.path.getsize(p) > 500:
            paths[i] = p
            cached.append((i, p))
        else:
            to_fetch.append((i, url, p))

    if cached:
        blobs = _read_cover_files([p for _i, p in cached])
        for i, p in cached:
            announce(i, p, blobs.get(p))

    if to_fetch:
        try:
            data_urls = driver.execute_async_script(
                _FETCH_IMGS_JS, [f[1] for f in to_fetch], COVER_MAX_EDGE) or []
        except Exception:
            data_urls = []
        written = []
        for j, (i, _url, p) in enumerate(to_fetch):
            du = data_urls[j] if j < len(data_urls) else ""
            if isinstance(du, str) and du.startswith("data:image"):
                try:
                    raw = base64.b64decode(du.split(",", 1)[1])
                except Exception:
                    continue
                # Show it first, write it second. The cache write is only for the
                # next search; nothing in this one reads the file back.
                announce(i, p, raw)
                try:
                    with open(p, "wb") as f:
                        # Already downscaled in the browser, so it lands ready to draw.
                        f.write(raw)
                    paths[i] = p
                    written.append(p)
                except Exception:
                    pass
        _warm_cover_files(written)
    return paths


# Every anchor on the page, with the fields detection needs, in ONE round-trip.
#
# Selenium's get_attribute() is a separate HTTP call to chromedriver -- 2-4 ms each
# on this machine. Detection read up to four attributes plus a nested find_element
# off every anchor, and witanime's One Piece page carries 2428 of them, so a single
# _find_season_links pass measured 22.4 s and a single _derive_page pass 10.0 s
# (43.3 s for the whole detection). The same data collected here takes 26 ms.
_ANCHORS_JS = """
return Array.prototype.map.call(document.getElementsByTagName('a'), function (a) {
    var img = a.querySelector('img');
    return {
        href: a.href || '',
        onclick: a.getAttribute('onclick') || '',
        // innerText rather than textContent, to match what Selenium's .text returned
        // here (rendered text only) so season labels come out identical.
        text: (a.innerText || a.textContent || '').trim(),
        title: a.getAttribute('title') || '',
        poster: a.getAttribute('data-src') || '',
        // The poster often sits on a descendant <img> instead of the anchor itself.
        imgPoster: img ? (img.getAttribute('data-src') || img.getAttribute('src') || '') : ''
    };
});
"""


def page_anchors(driver):
    """Anchors on the currently-loaded page as plain dicts. Never raises: a page
    that navigates mid-script just yields no anchors, and the caller polls again."""
    try:
        rows = driver.execute_script(_ANCHORS_JS) or []
    except Exception:
        return []
    return [r for r in rows if isinstance(r, dict)]


class AnimeSearchThread(QThread):
    finished = pyqtSignal(list)
    error = pyqtSignal(str)
    # (link, cover) where cover is a decoded QImage whenever the worker already has
    # one -- the GUI thread must not open and decode poster files itself.
    cover_loaded = pyqtSignal(str, object)

    def __init__(self, query, search_url_template, page=1):
        super().__init__()
        self.query = query
        self.search_url_template = search_url_template
        self.page = page
        # Links whose covers to fetch; None fetches every result's. A caller that
        # wants one result's poster (the Library) sets it from a finished handler
        # connected directly, which runs before any cover is fetched.
        self.cover_links = None

    def _wants_cover(self, link):
        return self.cover_links is None or link in self.cover_links

    def _poll_heuristic(self, driver, timeout, done):
        """Repeatedly run the detector until `done(results)` is true or `timeout`
        elapses; returns the latest results (or an error string). Lets a fast page
        return in a fraction of a second instead of waiting a fixed time."""
        end = time.time() + timeout
        last = []
        while time.time() < end:
            if self.isInterruptionRequested():
                return last
            try:
                r = driver.execute_async_script(_AUTODETECT_JS, self.query)
            except Exception:
                r = []
            if isinstance(r, str):
                return r
            if r:
                last = r
                if done(r):
                    return r
            time.sleep(0.2)
        return last

    def run(self):
        search_url = self.search_url_template.replace("{query}", quote(self.query))
        
        # Inject page parameter
        if self.page > 1:
            if "witanime.site" in search_url:
                search_url += f"&page={self.page}"
            elif "animerco.org" in search_url:
                search_url = search_url.replace("/?s=", f"/page/{self.page}/?s=")

        if "witanime.site" in search_url:
            import urllib.request, os, hashlib
            from PyQt6.QtGui import QImage
            from PyQt6.QtCore import Qt
            try:
                entries, seen = [], set()
                req = urllib.request.Request(search_url, headers={"User-Agent": "Mozilla/5.0"})
                try:
                    html = urllib.request.urlopen(req, timeout=10).read().decode("utf-8")
                except urllib.error.HTTPError as e:
                    if e.code == 404:
                        html = ""
                    else:
                        raise
                        
                for found in parse_witanime_results(html):
                    if found["link"] in seen:
                        continue
                    # cover starts empty (a path, once fetched); img holds the URL.
                    entries.append({"link": found["link"], "title": found["title"],
                                    "cover": "", "img": found["img"]})
                    seen.add(found["link"])
                
                cache_dir = _covers_cache_dir()
                _prune_cover_cache(cache_dir)

                # Cards first; covers stream in behind them.
                #
                # The manager is built per search, in this worker thread, and that is
                # deliberate. Pooling one across searches was tried: a manager belongs
                # to the thread that created it, so sharing one means moving the whole
                # cover path onto the GUI thread -- and that version crashed natively
                # (0xC0000409) on every run, with and without aborting in-flight
                # replies. The only thing pooling would have saved is a DNS lookup and
                # TLS handshake per page, which measured as noise next to the download
                # itself. Not worth a crash.
                self.finished.emit(entries)
                targets = [e for e in entries[:60] if self._wants_cover(e["link"])]
                if targets:
                    from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkRequest
                    from PyQt6.QtCore import QUrl, QEventLoop

                    manager = QNetworkAccessManager()
                    loop = QEventLoop()
                    pending = [len(targets)]
                    written = []

                    def on_reply(reply, entry, url):
                        if not self.isInterruptionRequested():
                            try:
                                data = reply.readAll()
                                if data:
                                    key = hashlib.md5(url.encode("utf-8", "replace")).hexdigest()[:16]
                                    p = os.path.join(cache_dir, f"{key}.img")
                                    img = QImage()
                                    if img.loadFromData(data) and not img.isNull():
                                        img = img.scaled(164, 200,
                                                         Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                                         Qt.TransformationMode.SmoothTransformation)
                                        img.save(p, "JPEG", 50)
                                        written.append(p)
                                        # Hand over the image we already hold. Sending
                                        # the path instead made the GUI thread reopen
                                        # and decode this very file, while this thread
                                        # was still writing others -- measured freezes
                                        # of 3 to 16 s, every one of them stuck in
                                        # QImageReader.size().
                                        self.cover_loaded.emit(entry["link"], img)
                                    else:
                                        with open(p, "wb") as f:
                                            f.write(data)
                                        loaded = QImage()
                                        if loaded.load(p) and not loaded.isNull():
                                            self.cover_loaded.emit(entry["link"], loaded)
                            except Exception:
                                pass
                        reply.deleteLater()
                        pending[0] -= 1
                        if pending[0] == 0 or self.isInterruptionRequested():
                            loop.quit()

                    # Sort the page into what must be downloaded and what is already
                    # on disk, and start the downloads first: the cached ones used to
                    # be decoded inline here, which held every request behind them.
                    cached, needed = [], []
                    for entry in targets:
                        url = _best_cover_url(entry.get("img", ""))
                        if not url:
                            pending[0] -= 1
                            continue
                        key = hashlib.md5(url.encode("utf-8", "replace")).hexdigest()[:16]
                        p = os.path.join(cache_dir, f"{key}.img")
                        if os.path.exists(p) and os.path.getsize(p) > 100:
                            cached.append((entry, p))
                            pending[0] -= 1
                        else:
                            needed.append((entry, url))

                    for entry, url in needed:
                        if self.isInterruptionRequested():
                            break
                        req = QNetworkRequest(QUrl(url))
                        req.setRawHeader(b"User-Agent", b"Mozilla/5.0")
                        req.setRawHeader(b"Referer", b"https://witanime.site/")
                        # Qt waits forever by default (transferTimeout is 0) and opens
                        # at most 6 connections per host, so one stalled poster holds a
                        # slot and everything behind it waits -- measured as a page
                        # taking 16 s to deliver 6 of 24 covers that elsewhere took 1 s.
                        # A bounded wait hands the slot back.
                        req.setTransferTimeout(8000)
                        reply = manager.get(req)
                        reply.finished.connect(lambda r=reply, e=entry, u=url: on_reply(r, e, u))

                    # Now the cached ones, while those downloads run. The files are
                    # read together because the first read of a cover written by an
                    # earlier search waits on the virus scanner -- one page of 19
                    # measured 10.2 s read one after another, 47 ms once settled.
                    # Decoding stays here, on this thread, so no Qt object is shared.
                    if cached:
                        blobs = _read_cover_files([p for _e, p in cached])
                        for entry, p in cached:
                            if self.isInterruptionRequested():
                                break
                            data = blobs.get(p)
                            cached_img = QImage()
                            ok = (cached_img.loadFromData(data) if data
                                  else cached_img.load(p))
                            if ok and not cached_img.isNull():
                                self.cover_loaded.emit(entry["link"], cached_img)

                    # Leaving a page must release its connections at once. Without
                    # this the loop only ends when a reply arrives, so a page whose
                    # covers are timing out held its manager (and its slots against
                    # the image host) for the full 8 s while the next page opened 24
                    # more -- which is why covers on the following page came back as
                    # placeholders.
                    from PyQt6.QtCore import QTimer as _QTimer
                    guard = _QTimer()
                    guard.setInterval(250)

                    def _bail():
                        if self.isInterruptionRequested():
                            loop.quit()

                    guard.timeout.connect(_bail)
                    guard.start()
                    try:
                        if pending[0] > 0 and not self.isInterruptionRequested():
                            loop.exec()
                    finally:
                        guard.stop()
                        # Read what we just wrote, in the background, so the next
                        # search over this page does not pay for it.
                        _warm_cover_files(written)
            except Exception as e:
                self.error.emit(f"Witanime search failed: {e}")
            return

        try:
            driver = acquire_driver()
        except Exception as e:
            self.error.emit(str(e))
            return
        try:
            driver.get(search_url)

            # Smart wait: poll for result cards to appear instead of a fixed sleep.
            raw = self._poll_heuristic(driver, timeout=6.0, done=lambda r: len(r) >= 1)
            if isinstance(raw, str):  # JS reported an error string
                raise RuntimeError(raw)
            if not raw:
                self.finished.emit([])
                return

            # Scroll to trigger lazy poster images, then poll (briefly) until they resolve.
            try:
                driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
                driver.execute_script("window.scrollTo(0, 0);")
            except Exception:
                pass
            raw2 = self._poll_heuristic(driver, timeout=3.5,
                                        done=lambda r: bool(r) and all(x.get("img") for x in r))
            if isinstance(raw2, list) and raw2:
                raw = raw2

            items = []
            for item in raw[:60]:
                title = (item.get("title") or "").strip()
                link = (item.get("link") or "").strip()
                img = (item.get("img") or "").strip()
                if title and link:
                    items.append({"title": title, "link": link, "img": img, "cover": ""})

            # Show the cards now, with no cover; stream the covers in afterwards. The
            # covers were the whole wait on a cold cache -- the detection itself is a
            # few ms -- so emitting first is what makes results appear promptly instead
            # of after every poster has downloaded.
            self.finished.emit([{"title": it["title"], "link": it["link"], "cover": ""}
                                for it in items])
            items = [it for it in items if self._wants_cover(it["link"])]
            if not items:
                return

            # Covers are fetched through the browser (same-origin fetch), so this must
            # happen while the driver is still held. download_covers returns paths
            # aligned with the inputs; announce each one as a card update.
            # Each cover is announced as it is decoded, so the grid fills in rather
            # than staying blank until the batch ends. Decoding happens inside
            # download_covers, from the downloaded bytes -- re-reading the files it
            # had just written measured 55.6 s for 19 covers (virus scanner), and
            # sending the path instead would put that same read on the GUI thread.
            def announce(_index, _path, image, _items=items):
                if not self.isInterruptionRequested():
                    self.cover_loaded.emit(_items[_index]["link"], image)

            download_covers(driver, [it["img"] for it in items], on_image=announce)
        except Exception as e:
            self.error.emit(str(e))
        finally:
            release_driver()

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
    except Exception:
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


class SiteLookupThread(QThread):
    """The download site's page for a show picked from AniList: each site in turn
    (witanime first: one plain request, no browser), searched by the show's
    titles, the first certain match wins (core/anilist_search.site_match)."""
    found = pyqtSignal(str, str, str)       # (site's title, anime page, domain)
    # (domain, query) that returned something, or ("", ""); and whether a site was down
    missing = pyqtSignal(str, str, bool)

    def __init__(self, names, searcher=None, background=False):
        super().__init__()
        self.names = list(names)
        self.searcher = searcher            # tests: (query, domain) -> results; raises if down
        # A follow / Library add: not stopped when the grid changes hands (a new
        # search, another pick), or the heart would silently do nothing.
        self.background = background

    def _site_results(self, query, domain):
        if self.searcher is not None:
            return self.searcher(query, domain)
        out, errors = [], []
        th = AnimeSearchThread(query, SUPPORTED_SITES[domain])
        th.cover_links = set()              # titles and links only
        th.isInterruptionRequested = self.isInterruptionRequested
        direct = Qt.ConnectionType.DirectConnection
        th.finished.connect(out.extend, direct)
        th.error.connect(errors.append, direct)
        th.run()                            # on this thread
        if errors and not out:
            raise RuntimeError(errors[0])
        return out

    def run(self):
        from core.anilist_search import site_match, site_queries
        fallback, down = ("", ""), False
        for domain in SUPPORTED_SITES:
            for query in site_queries(self.names):
                if self.isInterruptionRequested():
                    return
                try:
                    results = self._site_results(query, domain)
                except Exception:
                    down = True
                    break                   # the site is down: its other queries would wait too
                if results and not fallback[0]:
                    fallback = (domain, query)
                hit = site_match(self.names, results)
                if hit:
                    self.found.emit(clean_title(hit["title"]), hit["link"], domain)
                    return
        self.missing.emit(*fallback, down)


class SiteBackupThread(QThread):
    """A show taken from the torrents (picked in Search) gets its download site as
    the backup, in the background: its page (SiteLookupThread's search), then the
    season's episode link read from it, for episodes no torrent has and for
    episodes with no Arabic subtitles yet (core/torrent_engine.py)."""
    # (site's title, anime page, domain, episode link or "", max_ep, first_ep)
    found = pyqtSignal(str, str, str, str, int, int)

    def __init__(self, names, lookup=None, detect=None):
        super().__init__()
        self.names = list(names)
        self.lookup = lookup                # tests: names -> (title, page, domain) or None
        self.detect = detect                # tests: page -> detected seasons

    def _find_page(self):
        if self.lookup is not None:
            return self.lookup(self.names)
        hit = []
        th = SiteLookupThread(self.names, background=True)
        th.isInterruptionRequested = self.isInterruptionRequested
        th.found.connect(lambda *a: hit.append(a), Qt.ConnectionType.DirectConnection)
        th.run()                            # on this thread
        return hit[0] if hit else None

    def run(self):
        try:
            page = self._find_page()
        except Exception:
            page = None
        if not page or self.isInterruptionRequested():
            return
        title, link, domain = page
        try:
            entries = (self.detect or (lambda url: AnimeDetailsThread("").detect_entries(
                url, want_covers=False, should_cancel=self.isInterruptionRequested)))(link)
        except Exception:
            entries = []
        season = pick_season(entries, self.names)
        if self.isInterruptionRequested():
            return
        self.found.emit(title, link, domain, (season or {}).get("template", ""),
                        int((season or {}).get("max_ep") or 0), int((season or {}).get("first_ep") or 1))


class TorrentCheckThread(QThread):
    """Is a show no download site has on torrent? Episode 1 seeded on Nyaa,
    SeaDex, a season pack or Torrentio (core/torrent.has_releases)."""
    answered = pyqtSignal(bool, str)        # (seeded, problem: "" or why nobody answered)

    def __init__(self, names, check=None):
        super().__init__()
        self.names = list(names)
        self.check = check                  # tests: (names, season) -> bool, or raises

    def run(self):
        from core import torrent
        season = torrent.season_of(self.names[0]) if self.names else 1
        try:
            seeded = (self.check or (lambda n, s: torrent.has_releases(n, s, 1)))(self.names, season)
        except torrent.TorrentError as e:
            self.answered.emit(False, str(e))
            return
        except Exception as e:
            # Anything else, answered all the same: unanswered, Download's
            # "Finding…" spun for ever and a heart did nothing (2026-12-09).
            self.answered.emit(False, f"{type(e).__name__}: {e}")
            return
        if not self.isInterruptionRequested():
            self.answered.emit(bool(seeded), "")


class AnimeDetailsThread(QThread):
    """Derive episode-URL template(s) + counts from an anime page.

    Flat sites (e.g. witanime) list every episode on the anime page. Seasons-based
    sites (e.g. animerco) list season pages, each of which lists that season's
    episodes -- so we detect the seasons and derive each one separately.
    """
    finished = pyqtSignal(list)   # [{"label": str, "template": str, "max_ep": int}]
    error = pyqtSignal(str)

    def __init__(self, anime_url):
        super().__init__()
        self.anime_url = anime_url

    def run(self):
        try:
            entries = self.detect_entries(self.anime_url, want_covers=True)
        except Exception as e:
            self.error.emit(str(e))
            return
        if entries:
            self.finished.emit(entries)
        elif site_key(self.anime_url) in broken_sites():
            # Repeated empty results on pages that were full of links. That is the
            # site changing its layout, not this anime lacking episodes -- saying
            # "no episodes" would send the user hunting for a fault on their end.
            self.error.emit(
                f"{site_display_name(self.anime_url)} seems to have changed its layout — "
                "episode detection is failing on every title from this site, not just "
                "this one. It needs an app update to follow the change.")
        else:
            self.error.emit("Could not detect episodes for this title.")

    def detect_entries(self, anime_url, want_covers=True, driver=None, should_cancel=None):
        """Synchronous episode detection for an anime page. Returns a list of
        entries [{"label","template","max_ep","poster","cover"}] (one per season,
        or a single flat entry), or []. Reused by search and the new-episode watcher.

        Pass an explicit `driver` to run on a caller-owned browser (the watcher's
        parallel pool); otherwise the shared search driver is acquired/released.
        `should_cancel` is a predicate polled at loop boundaries so the caller can
        abort a long detection (e.g. on app close); defaults to this thread's own
        interruption flag.
        """
        if should_cancel is None:
            should_cancel = self.isInterruptionRequested
        # _find_season_links derives the base host from self.anime_url, so keep it in
        # sync (the watcher constructs this thread with an empty url and passes it here).
        self.anime_url = anime_url
        
        # Fast path for Witanime movies: they don't have episode lists, just a single watch page.
        if "witanime.site/movie/" in anime_url:
            return [{"template": anime_url.replace("/movie/", "/watch/movie/"), "max_ep": 1,
                     "first_ep": 1}]
            
        # --- FAST PATH FOR WITANIME.SITE (Bypasses Cloudflare headless block) ---
        if "witanime.site" in anime_url:
            try:
                import re
                html = fetch_anime_page(anime_url)
                hrefs = re.findall(r'''href=['"]([^'"]+)['"]''', html, re.IGNORECASE)
                self._last_first_ep = None
                template, max_ep = self._derive_from_hrefs(hrefs)
                if template:
                    record_detection(anime_url, len(hrefs), 1)
                    return [{"label": "", "template": template, "max_ep": max_ep,
                             "first_ep": self._last_first_ep or 1, "poster": "", "cover": ""}]
                return []
            except Exception:
                return []
        # ------------------------------------------------------------------------

        own = driver is None
        if own:
            driver = acquire_driver()
        try:
            driver.get(anime_url)
            # Every detection loads a page anyway, so this is where a site move shows
            # up first -- for free, with no request of its own.
            try:
                record_landing(anime_url, driver.current_url)
            except Exception:
                pass

            # Seasons-based site FIRST: an anime page often shows a "latest episodes"
            # widget for OTHER shows, which would otherwise be grabbed as this anime's
            # episodes. Real season pages are the correct source. Smart wait: content
            # is server-rendered, so poll until seasons appear OR flat episodes are
            # already derivable, returning in a fraction of a second.
            seasons = []
            anchors = []
            end = time.time() + 5.0
            while time.time() < end:
                if should_cancel():
                    return []
                # Read the page once and let both checks work off it.
                anchors = page_anchors(driver)
                seasons = self._find_season_links(driver, anchors)
                if seasons:
                    break
                t, _ = self._derive_page(driver, anchors)
                if t:      # flat page already lists episodes -> handle below
                    break
                time.sleep(0.2)

            if seasons:
                entries = []
                for label, url, poster in seasons[:25]:
                    if should_cancel():
                        break
                    try:
                        driver.get(url)
                        tmpl, mx = self._derive_ready(driver, timeout=4.0)
                        if tmpl:
                            entries.append({"label": label, "template": tmpl, "max_ep": mx,
                                            "first_ep": self._last_first_ep or 1,
                                            "poster": poster, "cover": ""})
                    except Exception:
                        continue
                if entries:
                    if want_covers:
                        # Same origin as the current page, so fetch() works here.
                        try:
                            covers = download_covers(driver, [e["poster"] for e in entries])
                            for e, cov in zip(entries, covers):
                                e["cover"] = cov
                        except Exception:
                            pass
                    record_detection(anime_url, len(anchors), len(entries))
                    return entries

            # Flat site: episodes listed directly on the anime page (e.g. witanime).
            template, max_ep = self._derive_ready(driver, timeout=4.0)
            if template:
                record_detection(anime_url, len(anchors), 1)
                return [{"label": "", "template": template, "max_ep": max_ep,
                         "first_ep": self._last_first_ep or 1, "poster": "", "cover": ""}]
            # A page full of links that yields nothing is a layout change, not an
            # anime with no episodes -- record it so the app can say which it was.
            record_detection(anime_url, len(anchors), 0)
            return []
        finally:
            if own:
                release_driver()

    def _derive_ready(self, driver, timeout):
        """Poll _derive_page until it yields a template or `timeout` elapses.

        Returns as soon as the episode list is present (server-rendered pages
        resolve on the first pass), so it replaces a fixed per-page sleep.
        """
        end = time.time() + timeout
        while time.time() < end:
            try:
                t, m = self._derive_page(driver)
                if t:
                    return t, m
            except Exception:
                pass
            time.sleep(0.2)
        return "", 0

    def _derive_page(self, driver, anchors=None):
        """Derive (template, max_ep) from the currently-loaded page, or ('', 0).

        `anchors` lets a caller that already read the page (see detect_entries) share
        one page_anchors() round-trip across both checks instead of paying for two.
        """
        self._last_first_ep = None       # set by whichever derivation succeeds
        if anchors is None:
            anchors = page_anchors(driver)
        hrefs = [a["href"] for a in anchors if a.get("href")]
        onclicks = [a["onclick"] for a in anchors if a.get("onclick")]
        # Prefer the openEpisode/onclick signal; fall back to href-number grouping.
        template, max_ep = self._derive_from_onclick(driver, onclicks)
        if not template:
            template, max_ep = self._derive_from_hrefs(hrefs)
        if not template:
            # Last resort: a movie/OVA or a series with a single uploaded episode.
            # Both grouping strategies need >=2 links to infer a pattern, so these
            # would otherwise look like "no episodes at all".
            template, max_ep = self._derive_single(self._onclick_episode_urls(onclicks) + hrefs)
        return (template, max_ep) if template else ("", 0)

    def _find_season_links(self, driver, anchors=None):
        """Same-domain season pages (/seasons/<slug>/) linked from the anime page,
        each with its own label and (lazy-loaded) poster URL.

        Returns a list of (label, url, poster_url). poster_url may be "" if none
        was found; the real image is a data-src attribute (the visible
        background-image is a loading-spinner placeholder until scrolled into view).
        """
        if anchors is None:
            anchors = page_anchors(driver)
        # Match against the page actually loaded, not the URL that was requested.
        # animerco now redirects eta.animerco.org -> det.animerco.org, so comparing
        # with the requested host rejected every season link on the page: each anime
        # fell through to the flat branch and loaded as one fake episode.
        base = ""
        try:
            base = urlparse(driver.current_url).netloc
        except Exception:
            pass
        base = base or urlparse(self.anime_url).netloc
        by_url, order = {}, []
        for a in anchors:
            h = a.get("href") or ""
            txt = (a.get("text") or "").strip()
            title_attr = a.get("title") or ""
            poster = a.get("poster") or ""
            p = urlparse(h)
            if p.netloc != base:
                continue
            segs = [s for s in p.path.split("/") if s]
            # /seasons/<slug>/ only -- skip the /seasons/ index and the
            # /season/<year> seasonal calendar.
            if len(segs) < 2 or segs[0] != "seasons":
                continue
            clean = f"{p.scheme}://{p.netloc}{p.path}"
            # Poster may sit on a descendant <img> instead of the anchor's data-src.
            if not poster:
                poster = a.get("imgPoster") or ""
            if poster.startswith("data:"):
                poster = ""  # placeholder spinner, not a real cover
            rec = by_url.get(clean)
            if rec is None:
                by_url[clean] = {"label": self._season_label(txt or title_attr, clean),
                                 "poster": poster}
                order.append(clean)
            elif poster and not rec["poster"]:
                # A second anchor to the same season carried the poster.
                rec["poster"] = poster
        return [(by_url[u]["label"], u, by_url[u]["poster"]) for u in order]

    # Arabic season ordinals -> number (e.g. "الموسم الأول" == season 1).
    _AR_ORDINAL = [
        ("الأول", 1), ("الاول", 1), ("الثاني", 2), ("الثالث", 3), ("الرابع", 4),
        ("الخامس", 5), ("السادس", 6), ("السابع", 7), ("الثامن", 8),
        ("التاسع", 9), ("العاشر", 10),
    ]

    @staticmethod
    def _season_label(text, url):
        hay = (text or "") + " " + unquote(url)
        # Latin "season N" (in text or slug).
        m = re.search(r'season[-\s_]*(\d+)', hay, re.I)
        if m:
            return f"Season {m.group(1)}"
        # Arabic "الموسم N" with a literal digit (e.g. title attr "Bleach الموسم 1").
        m = re.search(r'الموسم[-\s_]*(\d+)', hay)
        if m:
            return f"Season {m.group(1)}"
        # Arabic ordinal (الموسم الأول / الثاني / ...). Skip teens ("... عشر"),
        # whose words overlap the single ordinals and are rare on these sites.
        if "عشر" not in hay:
            for word, n in AnimeDetailsThread._AR_ORDINAL:
                if word in hay:
                    return f"Season {n}"
        t = (text or "").strip()
        return (t[:40] or "Season")

    # URL markers that identify a real episode link (vs movie/series/related noise).
    _EP_MARKERS = ("/episode", "/watch/", "/ep-", "/ep/", "الحلقة", "حلقة")
    _last_first_ep = None    # first episode number found by the last derivation

    @staticmethod
    def _onclick_episode_urls(onclicks):
        """Decode witanime-style openEpisode('<base64>') handlers into plain URLs."""
        urls = []
        for oc in onclicks:
            m = re.search(r"openEpisode\('([a-zA-Z0-9+/=]+)'\)", oc)
            if not m:
                continue
            try:
                urls.append(base64.b64decode(m.group(1)).decode("utf-8", "ignore"))
            except Exception:
                continue
        return urls

    def _derive_single(self, urls):
        """Handle a page listing exactly ONE entry -- a movie/OVA, or a series whose
        first episode is its only upload.

        Movies have no episode number in the URL at all (e.g. .../episode/فيلم-<slug>-movie/),
        so there is nothing to parameterise: the URL itself is the whole target and the
        profile holds a single "episode 1". A lone numbered episode still gets a {x}
        template so later uploads keep working.
        """
        seen, eps = set(), []
        for u in urls:
            if not u.startswith(("http://", "https://")):
                continue
            u = unquote(u).split("#")[0]
            if not any(mk in u.lower() for mk in self._EP_MARKERS):
                continue
            if u not in seen:
                seen.add(u)
                eps.append(u)
        if len(eps) != 1:
            return "", 0
        url = eps[0]
        # A trailing episode number -> keep it parameterised (but ignore year-like runs).
        m = None
        for m in re.finditer(r'\d+', url):
            pass
        if m:
            n = int(m.group(0))
            if n >= 1 and not (1990 <= n <= 2035):
                self._last_first_ep = n
                return url[:m.start()] + "{x}" + url[m.end():], n
        self._last_first_ep = 1
        return url, 1

    def _derive_from_hrefs(self, hrefs):
        """Group episode-looking URLs by replacing their last number with {x};
        the biggest group is the episode list."""
        groups = defaultdict(list)
        decoded_eps = []
        every_ep_number = []
        for href in hrefs:
            if not href.startswith(("http://", "https://")):
                continue  # skip javascript:void(0), #, mailto:, etc.
            # Decode first: percent-encoded (e.g. Arabic) URLs otherwise expose
            # spurious digits from the %XX hex, masking the real episode number.
            href = unquote(href)
            # Only consider actual episode links -- excludes /movies/, /animes/,
            # and "related" links that would otherwise form spurious groups.
            low = href.lower()
            if not any(mk in low for mk in self._EP_MARKERS):
                continue
            decoded_eps.append(href)
            # Match the LAST run of digits in the URL (episode index).
            m = None
            for m in re.finditer(r'\d+', href):
                pass
            if not m:
                continue
            template = href[:m.start()] + "{x}" + href[m.end():]
            groups[template].append(int(m.group(0)))
            every_ep_number.append(int(m.group(0)))
        if not groups:
            return "", 0
        best = max(groups, key=lambda t: len(groups[t]))
        nums = groups[best]
        # Require >=2 links and a real episode count. Reject pure year clusters
        # (e.g. a "2021/2022/2023" recommended block) -- but NOT legit episode
        # groups that happen to start high (e.g. Bleach eps 63-366, where 1-62
        # live under a different URL slug the download engine resolves on 404).
        if len(nums) < 2 or max(nums) < 1:
            return "", 0
        if all(1990 <= n <= 2035 for n in nums):
            return "", 0
        # Extend the count to a finale episode that shares this base but carries a
        # trailing suffix after the number (e.g. animerco's "-والاخيرة" last episode).
        prefix = best.split("{x}")[0]
        all_nums = list(nums)
        for d in decoded_eps:
            if d.startswith(prefix):
                mm = re.match(r'(\d+)', d[len(prefix):])
                if mm:
                    all_nums.append(int(mm.group(1)))
        # First episode: the lowest number among ALL episode links, not just the
        # main group -- some shows list 1-62 under another slug (Bleach). Erring
        # low only ever allows more, never blocks a real episode.
        self._last_first_ep = max(1, min(every_ep_number + all_nums))
        return best, max(all_nums)

    def _derive_from_onclick(self, driver, onclicks):
        """Fallback for sites that open episodes via onclick=openEpisode('base64')."""
        ids = []
        for oc in onclicks:
            m = re.search(r"openEpisode\('([a-zA-Z0-9+/=]+)'\)", oc)
            if m:
                ids.append(m.group(1))
        if len(ids) < 2:
            return "", 0
        decoded = []
        for enc in ids:
            try:
                url = unquote(base64.b64decode(enc).decode("utf-8", "ignore"))
                m = None
                for m in re.finditer(r'\d+', url):
                    pass
                if m:
                    decoded.append((url, int(m.group(0)), m.start(), m.end()))
            except Exception:
                continue
        nums = [n for _, n, _, _ in decoded]
        if len(decoded) < 2 or max(nums) < 1:
            return "", 0
        if all(1990 <= n <= 2035 for n in nums):
            return "", 0
        # Build the template from the lowest-numbered episode so {x} lands on the
        # episode index (not a season/year number elsewhere in the URL).
        url, _, s, e = min(decoded, key=lambda d: d[1])
        template = url[:s] + "{x}" + url[e:]
        self._last_first_ep = max(1, min(nums))
        return template, max(nums)


class HeartMark(QWidget):
    """A followed show's mark in its poster's corner: the follow button's own
    icon filled in the accent (the heart, or Anime news's megaphone: `icon`),
    on the same solid square in the same place, so nothing moves when the
    pointer brings the buttons."""
    SIZE = 36
    ICON = 16           # the box it's given: a Phosphor glyph fills 20 (ui/icons.py)

    def __init__(self, parent=None, icon=None):
        super().__init__(parent)
        from ui import icons
        self.icon = icon if icon is not None else icons.HEART
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setToolTip("Following in Anime news" if self.icon.name == icons.NEWS.name else "Following")

    def paintEvent(self, _event):
        from PyQt6.QtCore import QRectF
        from PyQt6.QtGui import QColor, QPainter
        from ui import icons, theme as t
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(t.SHEET))
        p.drawRoundedRect(QRectF(self.rect()), 11, 11)
        at = (self.SIZE - self.ICON) / 2
        icons.paint_glyph(p, QRectF(at, at, self.ICON, self.ICON), self.icon.path(weight="fill"), t.ACCENT)
        p.end()


class AnimeResultCard(QWidget):
    """One search result (design A's Search grid, "quiet grid"): the poster large
    and bare, the name and what the show is under it. The actions show on the
    poster under the pointer (or with keyboard focus): Download across its
    bottom, follow and Library in its top corner. A followed show keeps a small
    heart in that corner. A show not airing (`news=True`: finished, or not out
    yet) has no new episodes for the Watchlist to watch for: its button follows
    it in Anime news, with that tab's megaphone."""
    # The cover travels as `object`: a decoded QImage (what search delivers) or a
    # path. It used to be a str path only, and once search switched to handing over
    # QImages the path stayed "" -- so Follow saved no poster to the Watchlist and
    # season cards lost the anime's poster to fall back on.
    selected = pyqtSignal(str, str, object)   # (title, href, cover)

    follow = pyqtSignal(str, str, object)   # (title, href, cover)
    watch_later = pyqtSignal(str, str, object)   # (title, href, cover)

    COVER_W, COVER_H, RADIUS = 200, 280, 14
    INSET = 8                      # the overlay's distance from the poster's edges
    LINE_H = 20                    # one line of the 15 px name
    META_H = 22

    def __init__(self, title, href, cover_path, parent=None, on_load=None,
                 button_text="Load Anime", followable=False, meta="", movie=None, followed=False,
                 news=False, downloadable=True):
        super().__init__(parent)
        self.news = bool(news)
        # A show not out yet has nothing to download: no Download button on it
        # (a click on the poster says when it starts).
        self.downloadable = bool(downloadable)
        self._hover = False
        from PyQt6.QtGui import QImage
        from ui import icons, theme as t
        self.title = title
        self.href = href
        self.cover_image = cover_path if isinstance(cover_path, QImage) else None
        self.cover_path = "" if self.cover_image is not None else (cover_path or "")
        self._on_load = on_load
        self._button_text = button_text
        self.followed = False
        self.setStyleSheet("background: transparent;")
        self.setFixedWidth(self.COVER_W)
        # The whole card is clickable, not just the button; Enter loads it too.
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setToolTip(title)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        cover = QLabel()
        cover.setFixedSize(self.COVER_W, self.COVER_H)
        cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if self.cover_image is not None:
            from ui.styles import rounded_from_image
            pix = rounded_from_image(self.cover_image, self.COVER_W, self.COVER_H, self.RADIUS)
        else:
            pix = (rounded_pixmap(self.cover_path, self.COVER_W, self.COVER_H, self.RADIUS)
                   if (self.cover_path and os.path.exists(self.cover_path)) else None)
        if pix is None:
            from ui.styles import placeholder_poster
            pix = placeholder_poster(self.COVER_W, self.COVER_H, self.RADIUS)
        cover.setStyleSheet("background: transparent;")
        cover.setPixmap(pix)
        self.lbl_cover = cover
        layout.addWidget(cover)

        # What kind of show it is goes in words under the name ("Movie, 2016"),
        # not as a badge on the poster; a site's own result has no such line, so a
        # movie link says "Movie" there.
        self.movie = bool(movie or (movie is None and is_movie_link(href)))
        if not meta and self.movie:
            meta = "Movie"

        # --- on the poster: dimmed under the pointer, the actions over it ---
        self.shade = QWidget(cover)
        self.shade.setGeometry(0, 0, self.COVER_W, self.COVER_H)
        self.shade.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.shade.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.shade.setStyleSheet(f"background: rgba(0, 0, 0, 46); border-radius: {self.RADIUS}px;")
        self.shade.hide()

        # Followable cards download; the season cards say what they load.
        btn = PrimaryPushButton(FIF.DOWNLOAD, "Download" if followable else self._button_text, cover)
        t.fluent_button(btn, "primary")
        btn.setFixedWidth(self.COVER_W - 2 * self.INSET)
        btn.setToolTip("Open it in the Downloader")
        btn.clicked.connect(self._trigger)
        btn.move(self.INSET, self.COVER_H - self.INSET - 40)
        self.btn_load = btn

        self.btn_follow = None
        self.btn_watch_later = None
        self.corner = None
        self.mark = None
        if followable:
            # Solid, not see-through: the same on every poster (option E,
            # .taste-skill/icons_compare).
            def corner_qss():
                return (f"ToolButton {{ background: {t.SHEET}; border: none; border-radius: 11px; }}"
                        f"ToolButton:hover {{ background: {t.RAISED2}; border: none; }}"
                        f"ToolButton:pressed {{ background: {t.SHEET}; border: none; }}")
            self.corner = QWidget(cover)
            row = QHBoxLayout(self.corner)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            self.btn_follow = t.fluent(ToolButton(self._follow_icon()), corner_qss)
            self.btn_follow.clicked.connect(
                lambda: self.follow.emit(self.title, self.href, self.cover()))
            # Same cards that can be followed can be saved for later; both are
            # about the anime page, not a downloaded profile. A show not out yet
            # has nothing to keep yet: its megaphone alone.
            if self.downloadable:
                self.btn_watch_later = t.fluent(ToolButton(icons.LIBRARY), corner_qss)  # the Library's icon
                self.btn_watch_later.setToolTip("Add to Library")
                self.btn_watch_later.clicked.connect(
                    lambda: self.watch_later.emit(self.title, self.href, self.cover()))
            # Library first, follow in the very corner: where its mark stays
            # once the show is followed.
            for b in (self.btn_watch_later, self.btn_follow):
                if b is None:
                    continue
                b.setFixedSize(36, 36)
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                row.addWidget(b)
            self.corner.adjustSize()
            self.corner.move(self.COVER_W - self.INSET - self.corner.width(), self.INSET)
            self.mark = HeartMark(cover, self._follow_icon())
            self.mark.move(self.COVER_W - self.INSET - HeartMark.SIZE, self.INSET)
        self.set_followed(followed)
        self._set_hover(False)

        layout.addSpacing(10)
        # Two lines at most, "…" after; the whole name is the card's tooltip.
        lbl = t.label(title, 15, 700, wrap=True)
        lbl.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        metrics = QFontMetrics(t.font(15, 700))
        lines, rest = [], title
        while rest and len(lines) < 2:
            fit = len(rest)
            while fit > 1 and metrics.horizontalAdvance(rest[:fit]) > self.COVER_W:
                fit -= 1
            cut = rest.rfind(" ", 0, fit + 1) if fit < len(rest) else fit
            cut = cut if cut > 0 else fit
            lines.append(rest[:cut].strip())
            rest = rest[cut:].strip()
        if rest:
            lines[-1] = metrics.elidedText(lines[-1] + " " + rest, Qt.TextElideMode.ElideRight,
                                           self.COVER_W)
        lbl.setText("\n".join(lines))
        lbl.setFixedHeight(self.LINE_H * max(1, len(lines)))
        self.lbl_title = lbl
        layout.addWidget(lbl)
        # What the show is ("Series, 2023, 28 episodes"), for results from AniList;
        # a show airing now says so in green, as the Library does.
        self.lbl_meta = None
        if meta:
            self.lbl_meta = t.label(QFontMetrics(t.font(13, 400)).elidedText(
                meta, Qt.TextElideMode.ElideRight, self.COVER_W), 13, 400,
                t.MINT if meta.startswith("Airing now") else t.MUTED)
            self.lbl_meta.setFixedHeight(self.META_H)
            self.lbl_meta.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            layout.addSpacing(3)
            layout.addWidget(self.lbl_meta)
        self.setFixedHeight(self.COVER_H + 10 + lbl.height() + ((3 + self.META_H) if meta else 0))

    # ---- the actions under the pointer ----
    def _set_hover(self, on):
        self._hover = bool(on)
        self.shade.setVisible(on)
        self.btn_load.setVisible(on and self.downloadable)
        if self.corner is not None:
            self.corner.setVisible(on)
            self.mark.setVisible(self.followed and not on)

    def _holds_focus(self):
        from PyQt6.QtWidgets import QApplication
        w = QApplication.focusWidget()
        return w is not None and (w is self or self.isAncestorOf(w))

    def _sync_hover(self):
        self._set_hover(self.underMouse() or self._holds_focus())

    def enterEvent(self, event):
        self._set_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._set_hover(self._holds_focus())
        super().leaveEvent(event)

    def focusInEvent(self, event):
        self._set_hover(True)
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        # Focus may have moved onto one of the card's own buttons: look once it has.
        from PyQt6.QtCore import QTimer
        QTimer.singleShot(0, self._sync_hover)
        super().focusOutEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self._trigger()
            return
        super().keyPressEvent(event)

    def set_followed(self, on):
        """Mark the show as followed: the heart in the corner, filled."""
        self.followed = bool(on)
        if self.btn_follow is None:
            return
        from PyQt6.QtGui import QColor
        from ui import theme as t
        glyph = self._follow_icon()
        self.btn_follow.setIcon(glyph.filled(QColor(t.ACCENT).name()) if self.followed else glyph)
        if self.news:
            self.btn_follow.setToolTip("Following in Anime news" if self.followed else "Follow in Anime news")
        else:
            self.btn_follow.setToolTip("Following" if self.followed else "Watch for new episodes")
        self.mark.setVisible(self.followed and not self._hover)

    def _follow_icon(self):
        """Anime news's megaphone (as in the sidebar) or the Watchlist's heart."""
        from ui import icons
        return icons.NEWS if self.news else icons.HEART

    def set_cover(self, cover):
        """Show a cover, given either a decoded QImage or a path on disk.

        A QImage is the fast road and the one the search paths use: the worker that
        downloaded the poster already holds it decoded and scaled, so the GUI thread
        only paints. Passing a path means the GUI thread opens and decodes the file,
        which is what froze the window for up to 16 s -- kept only as a fallback for
        callers that genuinely have nothing but a path.
        """
        import os
        from PyQt6.QtGui import QImage
        from ui.styles import rounded_pixmap, rounded_from_image

        if isinstance(cover, QImage):
            self.cover_image = cover
            pix = rounded_from_image(cover, self.COVER_W, self.COVER_H, self.RADIUS)
        else:
            self.cover_image = None
            self.cover_path = cover
            pix = (rounded_pixmap(cover, self.COVER_W, self.COVER_H, self.RADIUS)
                   if (cover and os.path.exists(cover)) else None)
        if pix is not None:
            self.lbl_cover.setStyleSheet("background: transparent;")
            self.lbl_cover.setText("")
            self.lbl_cover.setPixmap(pix)

    def cover(self):
        """The cover as the card holds it: a QImage if it has one, else the path."""
        return self.cover_image if self.cover_image is not None else self.cover_path

    def _trigger(self):
        if self._on_load is not None:
            self._on_load()
        else:
            self.selected.emit(self.title, self.href, self.cover())

    def mouseReleaseEvent(self, event):
        # Click anywhere on the card (outside the buttons) also loads it.
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.pos()):
            self._trigger()
        super().mouseReleaseEvent(event)


class AnimeSearchWidget(QWidget):
    profile_created_signal = pyqtSignal(str)   # new profile name -> Downloader selects it
    # (title, anime_url, domain, cover: QImage|path, AniList page it replaces or "") -> Watchlist.
    # The last: a show followed by its AniList page (no site had it) moves to
    # the site page it turned up on, rather than being followed twice.
    follow_signal = pyqtSignal(str, str, str, object, str)
    watch_later_signal = pyqtSignal(str, str, str, object, str)  # same shape -> Watch later tab
    # A show not out yet, followed from the browse, goes to Anime news, which
    # says when it starts: news_follow(AniList record, poster) -> its entry, or
    # None (followed already). The main window sets it (news_tab.follow).
    news_follow = None
    # The AniList ids Anime news follows already (news_tab.tracked_ids), for the
    # megaphone a show not airing has when it's followed there. Set with news_follow.
    news_tracked = None

    def __init__(self, parent=None):
        super().__init__(parent)
        # Hold strong refs to running QThreads so Python GC can't delete a
        # live thread's C++ object mid-run (which would crash the app).
        self._threads = []

        # Design A (ui/theme.py): the page on its own ground; the heading, the
        # search bar, then the results under a line saying what they are.
        from ui import theme as t
        t.page_ground(self)
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 4, 28, 20)
        root.setSpacing(0)

        heading = QVBoxLayout()
        heading.setContentsMargins(*t.HEADER_MARGINS)
        heading.setSpacing(t.LEAD_GAP)
        heading.addWidget(t.page_title("Search"))


        root.addLayout(heading)

        # --- Search bar row: shows come from AniList; the download site is found
        # when one is picked (SiteLookupThread). ---
        bar = QHBoxLayout()
        bar.setSpacing(10)
        # Out of the scroll area, the bar reached 14 px further right than every
        # other page's content (their scroll areas keep the scrollbar's gutter):
        # the same gutter here, so all the pages end at one edge.
        bar.setContentsMargins(0, 0, t.SCROLL_GUTTER, 0)
        # The site the shown results' pages are on: set once a show is found on
        # one, or when its own results are listed to pick from.
        self._site_domain = next(iter(SUPPORTED_SITES))
        self._looking = set()             # (AniList link, action) being looked up
        self._query = ""                  # what the shown pages are a search for

        self.txt_query = t.fluent_field(LineEdit())
        self.txt_query.setPlaceholderText("Anime title")
        self.txt_query.returnPressed.connect(self.perform_search)
        self.txt_query.textChanged.connect(self._on_query_edited)
        t.search_glass(self.txt_query)
        bar.addWidget(self.txt_query, 1)

        self.btn_search = t.fluent_button(PrimaryPushButton("Search"), "primary")
        self.btn_search.clicked.connect(self.perform_search)
        bar.addWidget(self.btn_search)

        root.addLayout(bar)
        root.addSpacing(20)

        # Before you type (design B of .taste-skill/search_idle_compare): two
        # seasons before the one airing now, now, two after, and the top anime,
        # from AniList, most watched (or highest rated) first. Loaded the first
        # time the page shows (showEvent), not at start-up.
        import datetime
        from core import anilist_search as al
        today = datetime.date.today()
        self._now_key = al.browse_key(*al.season_of(today))
        self._browse = None                  # the browse page shown, or None
        self._browse_started = False
        self.browse_tabs = t.Segments()
        for season, year in al.seasons_around(today):
            self.browse_tabs.addItem(al.browse_key(season, year), al.season_label(season, year))
        self.browse_tabs.addItem(al.TOP, "Top anime")
        self.browse_tabs.setCurrentItem(self._now_key)
        self.browse_tabs.currentItemChanged.connect(self.show_browse)
        root.addWidget(self.browse_tabs, 0, Qt.AlignmentFlag.AlignLeft)
        self.browse_gap = QWidget()
        self.browse_gap.setFixedHeight(24)
        root.addWidget(self.browse_gap)
        root.addSpacing(8)

        # What the results are ("24 results"), as a heading over the grid; when a
        # site's own results are listed to pick from, the way out beside it:
        # the show may not be among them, and a torrent may have it.
        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, t.SCROLL_GUTTER, 0)
        status_row.setSpacing(12)
        self.lbl_status = t.label("", 18, 700)
        status_row.addWidget(self.lbl_status, 0, Qt.AlignmentFlag.AlignBaseline)
        # What the results are a search for ("for “One Piece”"), beside the count.
        self.lbl_query = t.label("", 14, 500, t.MUTED)
        status_row.addWidget(self.lbl_query, 1, Qt.AlignmentFlag.AlignBaseline)
        self.btn_torrent = t.fluent_button(PushButton(FIF.CLOUD_DOWNLOAD, "Not listed? Get it by torrent"))
        self.btn_torrent.setToolTip("Look for it on torrent sites and download it from there")
        self.btn_torrent.clicked.connect(self._torrent_instead)
        self.btn_torrent.hide()
        status_row.addWidget(self.btn_torrent)
        root.addLayout(status_row)
        root.addSpacing(12)
        self._torrent_for = None          # the AniList show the button would get

        # --- Results area ---
        self.scroll = SmoothScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")

        results_container = QWidget()
        results_container.setStyleSheet("background: transparent;")
        rc = QVBoxLayout(results_container)
        rc.setContentsMargins(0, 0, 0, 0)
        rc.setSpacing(0)

        # Centered placeholder for idle / loading / empty / error states, so the user
        # always sees clear feedback in the middle of the area (not a tiny bottom line).
        self.placeholder = QWidget()
        self.placeholder.setStyleSheet("background: transparent;")
        ph = QVBoxLayout(self.placeholder)
        ph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ph.setSpacing(8)
        self.spinner = IndeterminateProgressRing()
        self.spinner.setFixedSize(48, 48)
        ph.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignCenter)
        from ui import theme as t
        self.ph_icon = t.IconView(px=40)
        ph.addWidget(self.ph_icon, 0, Qt.AlignmentFlag.AlignCenter)
        self.ph_title = t.label("", 18, 600)           # theme.EmptyState's type
        self.ph_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ph.addWidget(self.ph_title)
        self.ph_sub = t.label("", 14, 400, t.MUTED, wrap=True)
        self.ph_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Room for a line: it took the title's width and broke "Type a title and
        # press Enter." before its last word.
        self.ph_sub.setMinimumWidth(320)
        ph.addWidget(self.ph_sub)
        rc.addWidget(self.placeholder, 1)

        self.grid_host = QWidget()
        self.grid_host.setStyleSheet("background: transparent;")
        from qfluentwidgets import FlowLayout
        self.grid = FlowLayout(self.grid_host)
        self.grid.setHorizontalSpacing(18)
        self.grid.setVerticalSpacing(26)
        self.grid.setContentsMargins(0, 0, 0, 0)
        # The grid, then the page buttons right after it (they scroll with the
        # results, not pinned to the window's bottom), then the rest of the
        # height. Stretch 0 beside the placeholder's 1: the placeholder fills the
        # area when it shows, this box when it doesn't.
        results_box = QWidget()
        results_box.setStyleSheet("background: transparent;")
        rb = QVBoxLayout(results_box)
        rb.setContentsMargins(0, 0, 0, 0)
        rb.setSpacing(0)
        rb.addWidget(self.grid_host)
        rc.addWidget(results_box)

        self.scroll.setWidget(results_container)
        root.addWidget(self.scroll, 1)

        # Pagination Navigator
        self.paginator_container = QWidget()
        self.paginator_container.setStyleSheet("background: transparent;")
        pg_layout = QHBoxLayout(self.paginator_container)
        pg_layout.setContentsMargins(0, 30, 0, 8)
        pg_layout.setSpacing(6)
        pg_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.btn_prev_page = t.fluent_button(PushButton(FIF.LEFT_ARROW, "Previous"))
        self.btn_prev_page.clicked.connect(self._on_prev_page)

        self.lbl_page = t.label("Page 1", 14, 600, t.MUTED)
        self.lbl_page.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_page.setFixedWidth(80)

        self.btn_next_page = t.fluent_button(PushButton("Next"))
        self.btn_next_page.clicked.connect(self._on_next_page)

        # Left to right: Previous, page number, Next. The arrows and the order were
        # both reversed ("Previous >" on the right of "< Next"), which read as the
        # buttons doing the opposite of what they do.
        pg_layout.addWidget(self.btn_prev_page)
        pg_layout.addWidget(self.lbl_page)
        pg_layout.addWidget(self.btn_next_page)

        self.paginator_container.hide()
        rb.addWidget(self.paginator_container)
        rb.addStretch(1)
        # A show followed from here gets its heart at once.
        self.follow_signal.connect(self._mark_followed)

        self._current_page = 1

        self._show_state("🔍", "Search for an anime", "Type a title and press Enter.")

    def _search_url_for(self, domain):
        return SUPPORTED_SITES.get(domain, f"https://{domain}/?s={{query}}")

    def _track(self, thread):
        """Keep a strong ref so GC can't delete a running thread's C++ object.

        isRunning() goes False as soon as run() returns, but the OS thread may not
        have finished unwinding. Dropping the last reference then lets Python collect
        the QThread while Qt still considers it alive, and the destructor blocks (or
        aborts) -- on the GUI thread, which is where a freeze would be felt. wait()
        on an already-finished thread returns at once, so joining first costs nothing
        and removes that race.
        """
        kept = []
        for t in self._threads:
            if t.isRunning():
                kept.append(t)
            else:
                try:
                    t.wait(100)
                except Exception:
                    pass
        self._threads = kept
        self._threads.append(thread)

    # ---- search ----
    def search_for(self, query, domain=None):
        """Search for `query`. Used by Anime news to find a season that has
        started airing (`domain`, the site it came from, is no longer needed:
        shows come from AniList and their site page is found when picked)."""
        self.txt_query.setText(query)
        self.perform_search()

    def perform_search(self):
        self._current_page = 1
        self._site_search = None          # (domain, query): a site's own results listed
        self._torrent_for = None
        # The query the pages belong to: Next and Previous page through it even
        # after the box is edited (only Search or Enter starts a new one).
        self._query = " ".join(self.txt_query.text().split())
        if not self._query:
            self.show_browse()            # nothing typed: back to the seasons
            return
        self._set_browsing(None)
        self._execute_search()

    # ---- before you type: the seasons and the top anime ----
    def _set_browsing(self, key):
        self._browse = key
        for w in (self.browse_tabs, self.browse_gap):
            w.setVisible(key is not None)

    def show_browse(self, key=None):
        """Show browse page `key` (a season's, or the top anime), from its first
        page; the tab picked last when `key` is None."""
        key = key or self.browse_tabs.currentRouteKey() or self._now_key
        self._browse_started = True
        if key != self._browse:
            self._current_page = 1
        self._site_search = None
        self._torrent_for = None
        self._query = ""
        self._set_browsing(key)
        self.browse_tabs.setCurrentItem(key)
        self._execute_search()

    def _around(self, key):
        """The other tabs, nearest to `key` first: the ones likely opened next."""
        keys = list(self.browse_tabs.items)
        at = keys.index(key) if key in keys else 0
        return sorted((k for k in keys if k != key), key=lambda k: (abs(keys.index(k) - at), keys.index(k)))

    def warm_browse(self, keys=None):
        """Fetch browse pages and their posters ahead (BrowseWarmThread): the
        season airing now when `keys` is None. Any page shown stops it
        (_interrupt_grid); it takes up again after that page's posters."""
        if os.environ.get("AED_NO_AUTO_BROWSE"):
            return
        th = BrowseWarmThread(keys or [self._now_key])
        self._track(th)
        th.start()

    def showEvent(self, event):
        super().showEvent(event)
        # The first time the page shows: the season airing now. Tests never ask
        # AniList (tests/__init__.py sets AED_NO_AUTO_BROWSE).
        if (not self._browse_started and not self.txt_query.text().strip()
                and not os.environ.get("AED_NO_AUTO_BROWSE")):
            self.show_browse(self._now_key)

    def _on_query_edited(self, text):
        # The box emptied after a search: the seasons again, where it was left.
        if not text.strip() and self._browse is None and self._browse_started:
            self.show_browse()

    def _upcoming(self, result, cover, follow=False):
        """A show not out yet, picked from a coming season: nothing to download,
        so its megaphone (its only button) follows it in Anime news, which says
        when it starts; a click on it says so."""
        title = result["title"]
        when = core_start_words(result.get("media") or {})
        if not follow:
            InfoBar.info(f"{title} isn't out yet",
                         f"It {when}. Press its megaphone to follow it: Anime news tells you when it starts."
                         if when != "coming soon" else
                         "Press its megaphone to follow it: Anime news tells you when it starts.",
                         position=InfoBarPosition.TOP, duration=5000, parent=self.window())
            return
        self._follow_in_news(result, cover)

    def _follow_in_news(self, result, cover):
        """Follow a show not airing in Anime news: it says when the season starts,
        or when the next one is announced."""
        title = result["title"]
        follow_news = self.news_follow
        if follow_news is None:
            return
        entry = follow_news(dict(result.get("media") or {"id": result.get("id"), "title": {"romaji": title}}),
                            cover or None)
        card = getattr(self, "_cards", {}).get(result["link"])
        if card is not None:
            card.set_followed(True)
        if entry:
            InfoBar.success("Following in Anime news",
                            f"{title}. It tells you when the season starts." if result.get("upcoming") else
                            f"{title}. It tells you when a new season is on its way.",
                            position=InfoBarPosition.TOP, duration=4000, parent=self.window())
        else:
            InfoBar.info("Already in Anime news", f"{title} is followed there already.",
                         position=InfoBarPosition.TOP, duration=4000, parent=self.window())

    def _interrupt_grid(self):
        """Stop the work that fills the grid. A follow or Library add looking for
        its site page carries on: it doesn't touch the grid."""
        for t in self._threads:
            if not getattr(t, "background", False):
                t.requestInterruption()

    def _execute_search(self):
        site = getattr(self, "_site_search", None)
        query = site[1] if site else getattr(self, "_query", "")
        browse = None if site else getattr(self, "_browse", None)
        if browse:
            self._run_browse(browse)
            return
        if not query:
            self._show_state("⌨️", "Type an anime title", "Enter a name above, then press Enter.")
            self.txt_query.setFocus()
            self.paginator_container.hide()
            return

        self.btn_search.setEnabled(False)
        self.btn_prev_page.setEnabled(False)
        self.btn_next_page.setEnabled(False)
        self.lbl_status.setText("")
        where = f" on {site_display_name(site[0])}" if site else ""
        self._show_state("", f"Searching{where}…",
                         f"Looking for “{query}” (Page {self._current_page}).", busy=True)

        self._interrupt_grid()

        # Only the newest request may touch the grid. Interruption is only a request
        # -- a worker already past its last check still delivers -- so pressing Enter
        # again (it works while the button is disabled) used to show both queries'
        # results mixed in one grid, whichever finished last appended on top.
        gen = self._next_generation()
        if site:
            th = AnimeSearchThread(query, self._search_url_for(site[0]), page=self._current_page)
            th.finished.connect(lambda r, g=gen: self._is_current(g) and self.on_search_finished(r))
        else:
            th = AniListSearchThread(query, page=self._current_page)
            th.finished.connect(lambda r, more, g=gen: self._is_current(g)
                                and self.on_search_finished(r, more))
        th.error.connect(lambda m, g=gen: self._is_current(g) and self.on_search_error(m))
        th.cover_loaded.connect(
            lambda link, c, g=gen: self._is_current(g) and self.on_cover_loaded(link, c))
        self._track(th)
        th.start()


    def _run_browse(self, key):
        self.btn_prev_page.setEnabled(False)
        self.btn_next_page.setEnabled(False)
        self.lbl_status.setText("")
        title, _sub = browse_heading(key, self._now_key)
        self._show_state("", f"Loading {title.lower() if key == self._now_key else title}…",
                         f"Page {self._current_page}" if self._current_page > 1 else "", busy=True)
        self._interrupt_grid()
        gen = self._next_generation()
        th = BrowseThread(key, page=self._current_page)
        th.posters_done.connect(lambda g=gen, k=key: self._is_current(g) and self.warm_browse(self._around(k)))
        th.finished.connect(lambda r, more, g=gen: self._is_current(g) and self.on_search_finished(r, more))
        th.error.connect(lambda m, g=gen: self._is_current(g) and self.on_search_error(m))
        th.cover_loaded.connect(lambda link, c, g=gen: self._is_current(g) and self.on_cover_loaded(link, c))
        self._track(th)
        th.start()

    def _next_generation(self):
        """Start a new grid owner; anything tagged with an older number is ignored."""
        self._grid_gen = getattr(self, "_grid_gen", 0) + 1
        self._pending_covers = {}
        return self._grid_gen

    def _is_current(self, gen):
        return gen == getattr(self, "_grid_gen", 0)

    def _on_prev_page(self):
        if self._current_page > 1:
            self._current_page -= 1
            self._execute_search()

    def _on_next_page(self):
        self._current_page += 1
        self._execute_search()

    def on_search_finished(self, results, more=None):
        """Show a page of results: AniList's (`more`: whether a next page exists),
        or a download site's own (more is None), listed when a show picked from
        AniList had no certain match there."""
        site = getattr(self, "_site_search", None)
        self.btn_search.setEnabled(True)
        self.btn_prev_page.setEnabled(self._current_page > 1)
        self.lbl_page.setText(f"Page {self._current_page}")

        if not results:
            self.lbl_status.setText("")
            if self._current_page > 1:
                self._show_state("😕", "No more results", "You've reached the end of the results.")
            elif site:
                self._show_state("😕", "No results", f"{site_display_name(site[0])} has nothing for "
                                 f"“{site[1]}”. Search again to go back to all shows.")
            elif getattr(self, "_browse", None):
                title, _sub = browse_heading(self._browse, self._now_key)
                self._show_state("🔍", "Nothing listed yet", f"AniList has no anime for {title} yet.")
            else:
                self._show_state("😕", "No results", "Try another title, or its English name.")
            self.btn_next_page.setEnabled(False)
            self.paginator_container.show()
            self.btn_torrent.setVisible(bool(site) and self._torrent_for is not None)
            return

        if more is None:
            more = len(results) >= (24 if "witanime" in (site[0] if site else "") else 20)
        self.btn_next_page.setEnabled(more)
        self.paginator_container.show()

        # Completely reveal the grid UI
        self.spinner.setVisible(False)
        self.placeholder.hide()
        self.grid_host.show()

        n = len(results)
        if site:
            self._site_domain = site[0]
            self.lbl_status.setText(f"Pick the show on {site_display_name(site[0])}")
            self.lbl_query.setText("")
        elif getattr(self, "_browse", None):
            title, sub = browse_heading(self._browse, self._now_key)
            self.lbl_status.setText(title)
            self.lbl_query.setText(sub)
        else:
            self.lbl_status.setText(f"{n} result{'s' if n != 1 else ''}")
            self.lbl_query.setText(f"for “{self._query}”" if self._query else "")
        self.btn_torrent.setVisible(bool(site) and self._torrent_for is not None)

        # Start from an empty grid, whatever was there. Belt and braces with the
        # generation check: results are only ever appended below.
        pending = getattr(self, "_pending_covers", {})
        self.clear_grid()
        self._pending_covers = pending
        self._cards = {}

        # Add all cards synchronously in one massive layout update.
        # This completely fixes the UI unresponsiveness! FlowLayout recalculates the entire
        # grid position map O(N^2) every time a widget is added. By adding them synchronously
        # during one turn of the event loop, FlowLayout calculates ONCE, rather than calculating
        # 24 separate times spread over 5 seconds across timers!
        from utils.config import get_watchlist
        followed = followed_links(results, get_watchlist())
        in_news = set(self.news_tracked() if self.news_tracked else ())
        self.grid.setEnabled(False)
        for r in results:
            from_anilist = "names" in r
            # Not airing (finished, or not out yet): nothing new for the Watchlist
            # to watch for, so it's followed in Anime news (_follow_in_news).
            news = from_anilist and bool(r.get("status")) and r["status"] != "RELEASING"
            card = AnimeResultCard(clean_title(r["title"]), r["link"], r["cover"], followable=True,
                                   meta=r.get("meta", ""), movie=r.get("movie"),
                                   followed=(r.get("id") in in_news) if news else r["link"] in followed,
                                   news=news, downloadable=not r.get("upcoming"))
            if r.get("english") and r["english"].lower() != r["title"].lower():
                card.setToolTip(f"{r['title']}\n{r['english']}")
            self._cards[r["link"]] = card

            # A cover that arrived before this card was built is waiting for it.
            early = self._pending_covers.pop(r["link"], "")
            if early:
                card.set_cover(early)

            if r.get("upcoming"):
                # Not out yet (a coming season): followed in Anime news instead.
                card.selected.connect(lambda _t, _h, c, r=r: self._upcoming(r, c))
                card.follow.connect(lambda _t, _h, c, r=r: self._upcoming(r, c, follow=True))
            elif from_anilist:
                card.selected.connect(lambda _t, _h, c, r=r: self._pick(r, "download", c))
                if news:
                    card.follow.connect(lambda _t, _h, c, r=r: self._follow_in_news(r, c))
                else:
                    card.follow.connect(lambda _t, _h, c, r=r: self._pick(r, "follow", c))
                card.watch_later.connect(lambda _t, _h, c, r=r: self._pick(r, "later", c))
            else:
                # A site's own results, listed for a show picked from AniList: the
                # one picked here is that show (its id was dropped: no torrent
                # profile took the site, the new profile didn't know its show).
                aid = (self._torrent_for or {}).get("id") if site else None
                card.selected.connect(lambda t, h, c, aid=aid: self.on_result_selected(t, h, c, anilist_id=aid))
                card.follow.connect(self._on_follow)
                card.watch_later.connect(self._on_watch_later)
            self.grid.addWidget(card)
        self.grid.setEnabled(True)

    def on_cover_loaded(self, link, cover):
        """`cover` is a decoded QImage from the worker (or, rarely, a path)."""
        card = getattr(self, "_cards", {}).get(link)
        if card is not None:
            card.set_cover(cover)
        else:
            # Card not rendered yet -- remember it.
            if hasattr(self, "_pending_covers"):
                self._pending_covers[link] = cover

    def on_search_error(self, msg):
        self.btn_search.setEnabled(True)
        self.btn_prev_page.setEnabled(self._current_page > 1)
        self.btn_next_page.setEnabled(False)
        # The failed search has no pages, so leaving the previous one's navigator up
        # (still reading "Page 3") invites paging through results that are not there.
        self.paginator_container.hide()
        self.lbl_status.setText("")
        site = getattr(self, "_site_search", None)
        # AniList's message already says what to do (core/anilist_search._problem).
        text = friendly_browser_error(msg, site[0]) if site else msg
        self._show_state("⚠️", "Search failed", text)

    def _mark_followed(self, _title, url, _domain, _cover, replaces=""):
        """A show was followed from here: fill its card's heart (its card is
        keyed by the AniList page it replaces, or by its own page)."""
        for link in (replaces, url):
            card = getattr(self, "_cards", {}).get(link) if link else None
            if card is not None:
                card.set_followed(True)

    def _on_follow(self, title, href, cover):
        # Hand off to the Watchlist tab (via the main window), with the page's site.
        self.follow_signal.emit(title, href, self._site_domain, cover, "")

    def _on_watch_later(self, title, href, cover):
        self.watch_later_signal.emit(title, href, self._site_domain, cover, "")

    # ---- a show picked from AniList ----
    def _pick(self, result, action, cover):
        """Download ("download"), follow ("follow") or add to the Library
        ("later") a show picked from AniList. The torrents come first: seeded,
        the show is taken from them at once -- its torrent profile, or kept by
        its AniList page -- and its download site is looked up in the background
        as the backup (_attach_site). Not on torrent, its site page is found
        first, as before (_pick_on_sites). Download takes over the grid while it
        looks; the other two keep the results up."""
        names = result.get("names") or [result["title"]]
        key = (result["link"], action)                 # its site lookup (_pick_on_sites)
        asking = (result["link"], action, "torrent first")
        looking = self._looking
        if action != "download" and (key in looking or asking in looking):
            return                          # the heart pressed twice: one lookup is enough
        title = result["title"]
        if action == "download":
            with config_lock:
                existing = profile_for_anilist(sites_data, result.get("id"), names)
            if existing:
                self._open_profile_for(result, existing)
                return
            self.lbl_status.setText("")
            self._show_state("", f"Finding “{title}”…", "Looking for it on the torrent sites…", busy=True)
            self.paginator_container.hide()
            self._interrupt_grid()
            gen = self._next_generation()
            ok = lambda g=gen: self._is_current(g)  # noqa: E731
        else:
            InfoBar.info("Finding it", f"Looking for “{title}” on the torrent sites…",
                         position=InfoBarPosition.TOP, duration=2500, parent=self.window())
            ok = lambda: True  # noqa: E731
        looking.add(asking)
        th = TorrentCheckThread(names)
        th.background = action != "download"
        th.finished.connect(lambda: looking.discard(asking))
        th.answered.connect(lambda seeded, problem: ok() and self._torrent_first(result, action, cover,
                                                                                 seeded, problem))
        self._track(th)
        th.start()

    def download_anilist(self, media):
        """Download the show AniList record `media` is, as Download on its result
        does: its profile opens in the Downloader (the next season of an anime
        just finished, ui/next_season.py)."""
        from core.anilist_search import result
        found = result(media)
        self.txt_query.setText(found["title"])
        self._pick(found, "download", "")

    def _torrent_first(self, result, action, cover, seeded, problem):
        if seeded:
            if action == "download":
                self._take_from_torrents(result)
            else:
                self._keep_by_anilist(result, action, cover)
            return
        # Not on torrent (or nobody answered): its download site, as before.
        self._pick_on_sites(result, action, cover, torrent=(seeded, problem))

    def _open_profile_for(self, result, name):
        """The show already has a profile (made from Search, or downloaded from
        its site before): that one opens, its range widened to what's out."""
        last = int(result.get("last_ep") or 1)
        with config_lock:
            data = sites_data.get(name) or {}
            set_episode_bounds(data, 1, last)
            new_range = extend_to_new_episodes(data, last)
            if result.get("id") and not data.get("anilist_id"):
                data["anilist_id"] = result["id"]
        save_config()
        msg = (f"You already have a profile for this show, so '{name}' was opened."
               + (f" Its range was set to the new episodes: {new_range}." if new_range else ""))
        self._go_to_profile(name, msg, created=False)

    def _take_from_torrents(self, result):
        """Seeded: the show's torrent profile, now; its site in the background."""
        title = result["title"]
        name, created, new_range = open_or_create_torrent_profile(
            title, result.get("names") or [title], result.get("id"), result.get("last_ep"))
        if created:
            msg = (f"'{name}' created with {result.get('last_ep') or 1} episode(s). Its episodes come "
                   f"from torrents; {self._sites()} is the backup once it's found there.")
        else:
            msg = (f"You already have a profile for this show, so '{name}' was opened instead of making "
                   f"a copy. {f'Its range was set to the new episodes: {new_range}.' if new_range else ''}"
                   ).strip()
        self._go_to_profile(name, msg, created=created)
        with config_lock:
            has_site = bool(((sites_data.get(name) or {}).get("url") or "").strip())
        if not has_site:                     # an older profile may have its site already
            self._attach_site(result, profile=name)

    def _keep_by_anilist(self, result, action, cover):
        """Seeded: followed / saved by its AniList page now (checked there and on
        the torrents); it moves to its site page once that's found."""
        from core.anilist_search import DOMAIN
        signal = self.follow_signal if action == "follow" else self.watch_later_signal
        signal.emit(result["title"], result["link"], DOMAIN, cover, "")
        if not kept_on_a_site(result.get("id"), action):
            self._attach_site(result, action=action, cover=cover)

    def _attach_site(self, result, profile=None, action=None, cover=None):
        """Look the show's download site up in the background (SiteBackupThread):
        a torrent profile takes its episode link as the backup; a followed or
        saved show moves to its page, still checked on AniList first."""
        names = result.get("names") or [result["title"]]
        key = (result["link"], action or "download", "site")
        if key in self._looking:
            return
        self._looking.add(key)
        th = SiteBackupThread(names)
        th.background = True                 # not stopped by a new search
        th.finished.connect(lambda: self._looking.discard(key))

        def found(title, link, domain, template, max_ep, first_ep):
            if profile:
                if template:
                    give_site_to_torrent_profile(profile, template, domain, max_ep or None, first_ep)
                return
            signal = self.follow_signal if action == "follow" else self.watch_later_signal
            signal.emit(title, link, domain, cover, result["link"])
        th.found.connect(found)
        self._track(th)
        th.start()

    def _pick_on_sites(self, result, action, cover, torrent=None):
        """Find `result`'s page on a download site, then download, follow or add
        it as before. `torrent`: (seeded, problem) when the torrents were asked
        already, so they aren't asked again when no site has it either."""
        names = result.get("names") or [result["title"]]
        key = (result["link"], action)
        looking = self._looking
        th = SiteLookupThread(names, background=action != "download")
        if action == "download":
            self.lbl_status.setText("")
            self._show_state("", f"Finding “{result['title']}”…",
                             "Looking for it on the download sites…", busy=True)
            self._interrupt_grid()
            gen = self._next_generation()
            ok = lambda g=gen: self._is_current(g)  # noqa: E731
        else:
            InfoBar.info("Finding it", f"Looking for “{result['title']}” on the download sites…",
                         position=InfoBarPosition.TOP, duration=2500, parent=self.window())
            ok = lambda: True  # noqa: E731
        looking.add(key)
        th.finished.connect(lambda: looking.discard(key))
        th.found.connect(lambda title, href, domain: ok() and self._picked(action, title, href, domain, cover,
                                                                                        result))
        th.missing.connect(lambda domain, query, down: ok() and self._not_on_sites(result, action, domain,
                                                                                    query, down, cover, torrent))
        self._track(th)
        th.start()

    def _picked(self, action, title, href, domain, cover, result=None):
        if action == "download":
            # The grid's site from now on: the season cards and the profile use it.
            self._site_domain = domain
            self.on_result_selected(title, href, cover, anilist_id=(result or {}).get("id"))
        elif action == "follow":
            # Its own site, not the grid's: a follow finishing in the background
            # must not switch the site of season cards shown meanwhile.
            self.follow_signal.emit(title, href, domain, cover, (result or {}).get("link", ""))
        else:
            self.watch_later_signal.emit(title, href, domain, cover, (result or {}).get("link", ""))

    @staticmethod
    def _sites():
        return " or ".join(site_display_name(d) for d in SUPPORTED_SITES)

    def _not_on_sites(self, result, action, domain, query, down=False, cover=None, torrent=None):
        """No certain match on any site. A site that returned something lists its
        own results to pick from, with the torrent way beside them; none at all
        (or no site answering, `down`) goes to the torrents. A follow or Library
        add with no site at all is kept by its AniList page, checked and
        downloaded from torrents (_follow_by_torrent). `torrent`: (seeded,
        problem) when the torrents were asked already -- their answer stands."""
        title = result["title"]
        if torrent is not None and not domain:
            seeded, problem = torrent
            if action != "download":
                if not down:
                    self._follow_answer(result, action, cover, seeded, problem)
                    return
            else:
                self._torrent_answer(result, seeded, problem, down)
                return
        if action != "download":
            if domain:
                InfoBar.warning("Pick it first", f"Couldn't tell which show on {site_display_name(domain)} "
                                f"is “{title}”. Press Download to pick it from that site's results.",
                                position=InfoBarPosition.TOP, duration=6000, parent=self.window())
            elif down:
                # It may well be on a site that's down: kept by torrent, it would
                # never be read from that site's page.
                InfoBar.warning("Couldn't reach the download sites",
                                f"Couldn't reach {self._sites()} to find “{title}”. Check your "
                                "connection and try again.",
                                position=InfoBarPosition.TOP, duration=6000, parent=self.window())
            else:
                self._follow_by_torrent(result, action, cover)
            return
        if not domain:
            self._by_torrent(result, down)
            return
        self._torrent_for = result
        self._current_page = 1
        self._site_search = (domain, query)
        self._execute_search()

    # ---- a show no site has: torrents ----
    def _follow_by_torrent(self, result, action, cover):
        """Follow `result` ("follow") or add it to the Library ("later") by its
        AniList page, once a torrent seeds its first episode. In the background,
        like the site lookup before it: the results stay up."""
        key = (result["link"], action, "torrent")
        if key in self._looking:
            return
        self._looking.add(key)
        th = TorrentCheckThread(result.get("names") or [result["title"]])
        th.background = True                 # not stopped by a new search
        th.finished.connect(lambda: self._looking.discard(key))
        th.answered.connect(lambda seeded, problem: self._follow_answer(result, action, cover,
                                                                        seeded, problem))
        self._track(th)
        th.start()

    def _follow_answer(self, result, action, cover, seeded, problem):
        from core.anilist_search import DOMAIN
        title = result["title"]
        what = "followed" if action == "follow" else "added to the Library"
        if problem:
            InfoBar.warning("Couldn't check the torrent sites",
                            f"“{title}” isn't on {self._sites()}, and Nyaa and Torrentio didn't answer, "
                            f"so it wasn't {what}. Try again in a few minutes.",
                            position=InfoBarPosition.TOP, duration=7000, parent=self.window())
            return
        if not seeded:
            InfoBar.warning("Nowhere to download it from",
                            f"“{title}” isn't on {self._sites()}, and no torrent has its first episode, "
                            f"so it wasn't {what}.",
                            position=InfoBarPosition.TOP, duration=7000, parent=self.window())
            return
        signal = self.follow_signal if action == "follow" else self.watch_later_signal
        signal.emit(title, result["link"], DOMAIN, cover, "")

    def _torrent_instead(self):
        if self._torrent_for is not None:
            self._by_torrent(self._torrent_for)

    def _by_torrent(self, result, down=False):
        """Look for `result` on the torrent sites; seeded, it gets a profile that
        downloads from them (open_or_create_torrent_profile)."""
        title = result["title"]
        self.lbl_status.setText("")
        why = (f"Couldn't reach {self._sites()}, so trying torrents." if down else
               f"It isn't on {self._sites()}, so torrents are the way to get it.")
        self._show_state("", f"Looking for “{title}” on torrent sites…", why, busy=True)
        self.paginator_container.hide()
        self._interrupt_grid()
        gen = self._next_generation()
        th = TorrentCheckThread(result.get("names") or [title])
        th.answered.connect(lambda seeded, problem, g=gen: self._is_current(g)
                            and self._torrent_answer(result, seeded, problem, down))
        self._track(th)
        th.start()

    def _torrent_answer(self, result, seeded, problem, down=False):
        title = result["title"]
        if problem:
            self._show_state("⚠️", "Couldn't check the torrent sites",
                             f"Nyaa and Torrentio didn't answer ({problem}). Try again in a few minutes.")
            return
        if not seeded:
            if down:
                text = (f"Couldn't reach {self._sites()}, and no torrent has “{title}”. "
                        "Check your connection and try again.")
            else:
                text = (f"“{title}” isn't on {self._sites()}, and no torrent has its first episode, "
                        "so there's nowhere to download it from yet.")
            self._show_state("⚠️", "Nowhere to download it from", text)
            return
        name, created, new_range = open_or_create_torrent_profile(
            title, result.get("names") or [title], result.get("id"), result.get("last_ep"))
        if created:
            msg = (f"'{name}' created with {result.get('last_ep') or 1} episode(s). It isn't on "
                   f"{self._sites()}, so its episodes come from torrents.")
        else:
            msg = (f"You already have a profile for this show, so '{name}' was opened instead of making "
                   f"a copy. {f'Its range was set to the new episodes: {new_range}.' if new_range else ''}"
                   ).strip()
        self._go_to_profile(name, msg, created=created)

    # ---- handoff ----
    def on_result_selected(self, title, href, cover_path="", anilist_id=None):
        self.lbl_status.setText("")
        # Picked from AniList: the show's torrent profile, if it was got by
        # torrent before turning up on this site, takes the site (single season).
        self._pending_anilist = anilist_id
        self._show_state("", f"Loading “{title}”…", "Detecting episodes and seasons…", busy=True)
        self._pending_title = title
        self._pending_cover = cover_path
        self._pending_href = href     # season cards follow the parent anime page
        # Loading an anime takes over the grid too: a search still running must not
        # drop its cards on top of the season list, nor this load on a new search.
        self._interrupt_grid()
        gen = self._next_generation()
        th = AnimeDetailsThread(href)
        th.finished.connect(lambda e, g=gen: self._is_current(g) and self.on_details_finished(e))
        th.error.connect(lambda m, g=gen: self._is_current(g) and self.on_details_error(m))
        self._track(th)
        th.start()

    def on_details_finished(self, entries):
        title = getattr(self, "_pending_title", "Anime")
        if not entries:
            self.on_details_error("No episodes detected.")
            return
        if len(entries) == 1:
            e = entries[0]
            self._open_or_create_profile(title, e["template"], e.get("max_ep", 1),
                                         e.get("first_ep", 1),
                                         anilist_id=getattr(self, "_pending_anilist", None))
            return
        # Multiple seasons -> show each as its own result card to pick from.
        self._show_season_cards(title, entries)

    def _show_season_cards(self, title, entries):
        self.clear_grid()
        self._show_results()
        self.lbl_status.setText(f"{title}: {len(entries)} seasons")
        self.lbl_query.setText("")
        default_cover = getattr(self, "_pending_cover", "")
        parent_href = getattr(self, "_pending_href", "")
        
        self.grid.setEnabled(False)
        for i, e in enumerate(entries):
            label = e.get("label") or f"Season {i + 1}"
            mx = e.get("max_ep", 1)
            name = f"{title} - {label}"
            cover = e.get("cover") or default_cover   # season's own poster, else the anime's
            card = AnimeResultCard(f"{label} ({mx} eps)", parent_href, cover,
                                   button_text="Load Season", followable=True,
                                   on_load=lambda n=name, tm=e["template"], m=mx, f=e.get("first_ep", 1):
                                       self._load_season(n, tm, m, f))
            # Following a season still follows the parent anime -- that is the page
            # the watcher re-reads each check -- so pass the show's real title/URL.
            card.follow.connect(lambda _t, _h, _c, t=title, h=parent_href, cv=cover:
                                self._on_follow(t, h, cv))
            # One Watch later entry per anime: a season card adds the whole show.
            card.watch_later.connect(lambda _t, _h, _c, t=title, h=parent_href, cv=default_cover:
                                     self._on_watch_later(t, h, cv))
            self.grid.addWidget(card)
        self.grid.setEnabled(True)

    def _load_season(self, name, template, max_ep, first_ep=1):
        self._open_or_create_profile(name, template, max_ep, first_ep)

    def _open_or_create_profile(self, name, template, max_ep, first_ep=1, anilist_id=None):
        """Open the profile that already downloads this anime, or create one. A
        show got by torrent before it was on a site (`anilist_id`): its torrent
        profile takes the site, and its folder and episodes stay where they are."""
        existing, new_range = open_existing_profile(template, max_ep, first_ep)
        if not existing and anilist_id:
            with config_lock:
                held = torrent_profile_for(sites_data, anilist_id)
            if held and give_site_to_torrent_profile(held, template, self._site_domain, max_ep, first_ep):
                with config_lock:
                    new_range = extend_to_new_episodes(sites_data[held], max_ep)
                save_config()
                self._go_to_profile(held, f"'{held}' downloaded it from torrents. It's on "
                                          f"{site_display_name(self._site_domain)} now, so it downloads "
                                          "from there too, into the same folder."
                                          + (f" Its range was set to the new episodes: {new_range}."
                                             if new_range else ""), created=False)
                return held
        if existing:
            if anilist_id:
                with config_lock:
                    data = sites_data.get(existing)
                    if isinstance(data, dict) and not data.get("anilist_id"):
                        data["anilist_id"] = int(anilist_id)
                save_config()
            if new_range:
                note = (f"It now has {max_ep} episodes, so its range was set to the new "
                        f"ones: {new_range}.")
            else:
                note = ""
            self._go_to_profile(existing, f"You already have a profile for this anime, "
                                          f"so '{existing}' was opened instead of making a copy. "
                                          f"{note}".strip(),
                                created=False)
            return existing
        created = self._create_profile(name, template, max_ep, first_ep=first_ep, anilist_id=anilist_id)
        self._go_to_profile(created, f"'{created}' created with {max_ep} episode(s). Head to the Downloader.")
        return created

    def _go_to_profile(self, name, msg, created=True):
        with config_lock:
            app_settings["last_profile"] = name
        save_config()
        # Reset the results area so re-opening Search never shows a stuck spinner.
        self.lbl_status.setText("")
        self._show_state("✅", "Profile created" if created else "Profile already exists",
                         f"'{name}' opened in the Downloader. Search again anytime.")
        if created:
            InfoBar.success("Profile Created", msg,
                            position=InfoBarPosition.TOP, duration=6000, parent=self.window())
        else:
            InfoBar.info("Opened Existing Profile", msg,
                         position=InfoBarPosition.TOP, duration=6000, parent=self.window())
        self.profile_created_signal.emit(name)

    def on_details_error(self, msg):
        friendly = friendly_browser_error(msg, self._site_domain)
        self.lbl_status.setText("")
        self._show_state("⚠️", "Couldn't load this title", friendly)
        InfoBar.error("Detection Failed", friendly,
                      position=InfoBarPosition.TOP, duration=5000, parent=self.window())

    def _create_profile(self, name, url_template, max_ep, domain=None, first_ep=1, anilist_id=None):
        if domain is None:
            domain = self._site_domain
        return create_profile(name, url_template, max_ep, domain, first_ep, anilist_id=anilist_id)

    def _show_state(self, icon, title, subtitle="", busy=False):
        """Show the centered placeholder (idle/loading/empty/error); hide the grid."""
        self.clear_grid()
        if hasattr(self, "lbl_query"):
            self.lbl_query.setText("")
        if hasattr(self, "btn_torrent"):
            self.btn_torrent.hide()
        self.grid_host.hide()
        self.spinner.setVisible(busy)
        # The state's icon, drawn: the callers still name it by its emoji.
        from ui import theme as t
        glyph = {"🔍": FIF.SEARCH, "⚠️": FIF.INFO, "✅": FIF.ACCEPT}.get(icon)
        self.ph_icon.set_icon(t.tinted(glyph) if glyph else None)
        self.ph_icon.setVisible(not busy and glyph is not None)
        self.ph_title.setText(title)
        self.ph_sub.setText(subtitle)
        self.ph_sub.setVisible(bool(subtitle))
        self.placeholder.show()

    def _show_results(self):
        """Reveal the results grid and hide the placeholder/spinner."""
        self.spinner.setVisible(False)
        self.placeholder.hide()
        self.grid_host.show()

    def clear_grid(self):
        # Drop references so late cover_loaded signals from the previous search can't
        # touch cards that are being torn down.
        self._cards = {}
        self._pending_covers = {}
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item is None:
                break
            # FlowLayout returns QWidget directly, QLayout returns QLayoutItem
            w = item if hasattr(item, "deleteLater") else item.widget()
            if w:
                w.deleteLater()
