import os
import time
import json
import shutil
import ctypes
import re
import collections
import random
import tempfile
import subprocess
import threading
import urllib.request
from subprocess import CREATE_NO_WINDOW

from core.signals import signals
from utils.config import PROFILE_DIR, ARIA2C_PATH, UNRAR_PATH, APP_DIR, sites_data, app_settings, config_lock, progress_lock, migrate_witanime_url
from utils.naming import safe_folder_name, VIDEO_EXTENSIONS as _VIDEO_EXTENSIONS
from core.run_outcome import UNEXPECTED, outcome
from utils.database import log_history
from utils.app_log import get as _get_log

_log = _get_log(__name__)          # app.log (utils/app_log.py)

# --- GLOBAL THREAD EVENTS ---
CURRENT_TASK_ID = 0
finish_event = threading.Event()
cancel_event = threading.Event()
pause_event = threading.Event()
ep_pause_events = {}
ep_cancel_events = {}
ep_aria2_processes = {}
active_engine_threads = []

manual_driver = None
active_aria2_processes = []

# --- Changing settings while a download is paused ---
# The paused screen reads RUN_STATE (via run_snapshot) to show what can still change,
# and request_adjustments() records the user's choices. Concurrency takes effect at
# once -- the throttle re-reads the controller every second. A browser mode change
# and skipped episodes are applied by the engine itself between episodes, where no
# browser tab is mid-use and no skipped episode has begun.
_run_lock = threading.Lock()
RUN_STATE = {}
_PENDING_ADJUST = {}


def run_snapshot():
    """What the paused screen needs: the episodes not yet begun, and current modes.

    Values the engine has not picked up yet are reported as they WILL be, so
    pausing again before the next episode shows what the user chose last time
    rather than snapping back to the old state.
    """
    with _run_lock:
        if not RUN_STATE:
            return {}
        controller = RUN_STATE.get("controller")
        started = RUN_STATE.get("started", set())
        return {
            "task_id": RUN_STATE.get("task_id"),
            "not_started": [e for e in RUN_STATE.get("episodes", []) if e not in started],
            "pending_skip": sorted(_PENDING_ADJUST.get("skip", ())),
            "total": len(RUN_STATE.get("episodes", [])),
            "headless": _PENDING_ADJUST.get("headless", RUN_STATE.get("headless", True)),
            "limit": controller.limit if controller else None,
            "auto": controller.enabled if controller else None,
        }


def request_adjustments(task_id, *, limit=None, auto=None, headless=None, skip=()):
    """Record changes made on the paused screen. False if that run is over.

    `skip` is the full set the user wants skipped (the screen lists every episode
    not started yet, including ones already pending a skip), so it replaces any
    earlier request -- re-ticking an episode un-skips it.
    """
    with _run_lock:
        if not RUN_STATE or RUN_STATE.get("task_id") != task_id:
            return False
        controller = RUN_STATE.get("controller")
        if controller is not None and (limit is not None or auto is not None):
            controller.set_mode(controller.enabled if auto is None else auto, limit)
            signals.concurrency_changed.emit(controller.describe())
        if headless is not None:
            if bool(headless) != RUN_STATE.get("headless"):
                _PENDING_ADJUST["headless"] = bool(headless)
            else:
                _PENDING_ADJUST.pop("headless", None)
        started = RUN_STATE.get("started", set())
        wanted = {e for e in skip if e not in started}
        if wanted:
            _PENDING_ADJUST["skip"] = wanted
        else:
            _PENDING_ADJUST.pop("skip", None)
    return True


def compact_spec(nums):
    """'1-5, 8' -- a 1000-episode skip list must not become a 4000-character status."""
    nums = sorted(set(nums))
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
        i = j + 1
    return ", ".join(out)


def apply_skips(episodes_list, requested):
    """Remove the requested episodes from the run, in place; return those removed.

    Refuses to empty the run -- skipping every remaining episode is what Cancel is
    for, and an empty run would end reported as a failure of zero episodes.
    """
    skipped = [e for e in dict.fromkeys(requested or ()) if e in episodes_list]
    if not skipped or len(skipped) >= len(episodes_list):
        return []
    with _run_lock:
        for e in skipped:
            episodes_list.remove(e)
    return skipped


def _take_adjustments():
    with _run_lock:
        adj = dict(_PENDING_ADJUST)
        _PENDING_ADJUST.clear()
        return adj


def _drop_from_session(episodes):
    """Skipped episodes must not come back as an "unfinished session" after a crash."""
    from utils.config import save_config
    with config_lock:
        session = app_settings.get("unfinished_session")
        if session and "episodes" in session:
            session["episodes"] = [e for e in session["episodes"] if e not in episodes]
            if not session["episodes"]:
                app_settings.pop("unfinished_session", None)
            save_config()

# Per-host download throttle: never run more than PER_HOST_MAX aria2c downloads
# against the same host at once, so a single host isn't hammered into a rate-limit.
host_active = {}
host_lock = threading.Lock()
PER_HOST_MAX = 3

def _host_of(u):
    from urllib.parse import urlparse
    try:
        return (urlparse(u).hostname or "").lower()
    except Exception:
        return ""


def _debug_log(label, **fields):
    """Diagnostic trace for a download that goes somewhere unexpected.

    Only active when AED_DEBUG_LOG names a file, so it costs nothing normally. Exists
    because an ad interstitial hijacking the download click has proved impossible to
    reproduce on the developer's machine, and guessing at it from the outside has not
    worked -- this records what the click actually did on the machine where it fails.
    """
    path = os.environ.get("AED_DEBUG_LOG")
    if not path:
        return
    try:
        line = f"{time.strftime('%H:%M:%S')}  {label}"
        for key, value in fields.items():
            line += f"\n    {key}: {value}"
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


ERROR_LOG_MAX_BYTES = 1_000_000


def rotate_error_log(path, max_bytes=ERROR_LOG_MAX_BYTES):
    """Stop the aria2c error log growing without bound.

    Every failed download appends its full aria2c output here, so on a flaky
    connection the file grows steadily and nothing ever trims it. Once it passes the
    ceiling the current file becomes `.1`, replacing any previous `.1`, so at most two
    files exist and the newest failures are always the ones kept.

    Best effort by design: a logging problem must never interrupt a download.
    Returns True if a rotation happened.
    """
    try:
        if os.path.getsize(path) < max_bytes:
            return False
    except OSError:
        return False          # no file yet, or unreadable -- nothing to rotate
    try:
        os.replace(path, path + ".1")   # atomic, and overwrites an existing .1
        return True
    except Exception:
        return False


def _nav_info(driver):
    """Referrer and redirect count for the active tab, for the diagnostic trace."""
    try:
        return driver.execute_script(
            "const n = performance.getEntriesByType('navigation')[0] || {};"
            "return {referrer: document.referrer || '(none)',"
            " redirects: n.redirectCount, type: n.type || '(unknown)',"
            " title: (document.title || '').slice(0, 80)};")
    except Exception:
        return {}

def get_download_cookies(driver, dl_url):
    """Collect the download host's cookies to hand to aria2c.

    The download is intercepted from the chrome://downloads tab, where
    driver.get_cookies() returns nothing (chrome:// pages have no cookies), so
    session-gated hosts (e.g. workupload's `token` cookie) would otherwise be
    lost and the server returns a small HTML block page instead of the file.
    Pull every cookie via CDP and keep those valid for the download URL's host,
    including parent-domain cookies (e.g. a .workupload.com cookie for
    f54.workupload.com).
    """
    from urllib.parse import urlparse
    host = (urlparse(dl_url).hostname or "").lower()
    try:
        all_cookies = driver.execute_cdp_cmd("Network.getAllCookies", {}).get("cookies", [])
    except Exception:
        all_cookies = driver.get_cookies()
    matched = []
    for c in all_cookies:
        cdom = (c.get("domain") or "").lstrip(".").lower()
        if cdom and (host == cdom or host.endswith("." + cdom)):
            matched.append(c)
    # Fall back to the old behaviour if nothing matched (harmless for hosts that
    # don't gate downloads on cookies).
    return matched or driver.get_cookies()

def is_block_page(path):
    """True if the downloaded file is too small to be a real video -- i.e. a block/
    error/rate-limit page saved in place of the file. Episodes are always > 1 MB."""
    try:
        return os.path.exists(path) and os.path.getsize(path) < 1_000_000
    except Exception:
        return False

def is_page_not_found(driver):
    """True if the current page is a 404 / not-found page (covers Arabic sites)."""
    try:
        t = driver.title or ""
        low = t.lower()
        return ("غير موجود" in t) or ("404" in low) or ("not found" in low)
    except Exception:
        return False

# Trailing "final episode" URL suffixes used by some Arabic sites (e.g. animerco:
# ...الحلقة-12-والاخيرة/). Tried when the plain episode URL 404s.
FINALE_SUFFIXES = ("-والاخيرة", "-والأخيرة", "-الاخيرة", "-الأخيرة")

def episode_url_variants(url):
    """Alternate episode URLs to try when the primary one is a not-found page.

    Handles sites that split a single series across two URL slug patterns -- e.g.
    animerco serves Bleach eps 1-62 as /episodes/انمي-bleach-الحلقة-N/ and eps
    63-366 as /episodes/bleach-الحلقة-N/ -- by toggling the Arabic 'anime' (انمي-)
    prefix, and sites that give the finale a special suffix, by appending it.
    """
    variants = []
    
    # Handle Witanime's major layout redesign (witanime.life -> witanime.site)
    # Old: /episode/one-piece-الحلقة-1178/
    # New: /watch/one-piece/1178
    from urllib.parse import unquote
    unq_url = unquote(url)
    if "witanime" in unq_url and "/episode/" in unq_url:
        m_wit = re.search(r'/episode/(.*?)(?:-الحلقة-)(\d+)', unq_url)
        if m_wit:
            slug = m_wit.group(1)
            ep = m_wit.group(2)
            # Find the domain prefix
            m_dom = re.search(r'^(https?://[^/]+)', url)
            if m_dom:
                # Always force the new domain just in case they have an old witanime.life template
                domain = m_dom.group(1).replace("witanime.life", "witanime.site")
                new_wit = f"{domain}/watch/{slug}/{ep}"
                variants.append(new_wit)

    prefix_toggled = None
    m = re.search(r"^(.*/episodes/)(.+?)(/?)$", url)
    if m:
        head, slug, tail = m.group(1), m.group(2), m.group(3)
        if slug.startswith("انمي-"):
            prefix_toggled = head + slug[len("انمي-"):] + tail
        else:
            prefix_toggled = head + "انمي-" + slug + tail

    # Prefix toggle first: it fixes a whole range of episodes (e.g. Bleach 1-62),
    # whereas a finale suffix only fixes the single last episode.
    if prefix_toggled and prefix_toggled != url:
        variants.append(prefix_toggled)
    for base in [url, prefix_toggled]:
        if not base:
            continue
        stripped = base.rstrip("/")
        for suf in FINALE_SUFFIXES:
            variants.append(stripped + suf + "/")

    seen, out = set(), []
    for u in variants:
        if u != url and u not in seen:
            seen.add(u)
            out.append(u)
    return out

# Precompiled patterns + helper for parsing aria2c's progress output. These run on
# every stdout line of every active download, so they are hoisted out of the loop.
_ARIA_PROGRESS_RE = re.compile(r"([^ ]+)/([^ ]+)\((\d+)%\).*?DL:([^ \]]+)")
_ARIA_ETA_RE = re.compile(r"ETA:([^ \]]+)")
_ARIA_CONN_RE = re.compile(r"CN:(\d+)\s+DL:([^ \]]+)")
_ARIA_UNIT_RE = re.compile(r"([\d\.]+)(K|M|G)iB")


_ARIA_UNIT_BYTES = {"K": 1024, "M": 1024 ** 2, "G": 1024 ** 3}


def _aria_to_bytes(val_str):
    """aria2c's "12.4MiB" -> raw bytes, for the concurrency controller's maths."""
    m = _ARIA_UNIT_RE.match(val_str or "")
    if not m:
        return 0.0
    return float(m.group(1)) * _ARIA_UNIT_BYTES.get(m.group(2), 1)


def _aria_convert_unit(val_str):
    """Turn aria2c's KiB/MiB/GiB figure into a friendly KB/MB/GB string."""
    m = _ARIA_UNIT_RE.match(val_str)
    if not m:
        return val_str
    val, unit = float(m.group(1)), m.group(2)
    if unit == 'K': return f"{val * 1.024:.1f} KB"
    if unit == 'M': return f"{val * 1.048576:.2f} MB"
    return f"{val * 1.07374:.2f} GB"


_ARIA_ETA_PARTS_RE = re.compile(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$")


def _format_eta(raw):
    """Render aria2c's ETA ("1m5s", "45s", "1h2m3s") as MM:SS.

    Minutes are never rolled up into hours, so an hour-plus wait reads 65:30 rather
    than 1:05:30. Returns the raw value unchanged if it doesn't parse.
    """
    m = _ARIA_ETA_PARTS_RE.match((raw or "").strip())
    if not m or not any(m.groups()):
        return raw
    hours, mins, secs = (int(g) if g else 0 for g in m.groups())
    total_minutes = hours * 60 + mins
    return f"{total_minutes:02d}:{secs:02d}"


def rewrite_gdrive_to_direct_download(driver, download_dir):
    """If the active tab is a Google Drive file-preview page (…/file/d/<ID>/view),
    navigate it to the direct-download URL so a large video shows the "Download
    anyway" virus-scan confirm and can be intercepted. No-op for any other page.

    animerco's download links redirect here (unlike witanime's, which land on the
    download page directly), so this bridges the gap. The redirect can take a moment
    to settle, so we poll briefly for the Drive file URL.
    """
    try:
        for _ in range(12):
            url = driver.current_url or ""
            m = re.search(r"drive\.google\.com/file/d/([A-Za-z0-9_-]+)", url)
            if m:
                driver.get(f"https://drive.google.com/uc?export=download&id={m.group(1)}")
                try:
                    driver.execute_cdp_cmd("Page.setDownloadBehavior",
                                           {"behavior": "allow", "downloadPath": download_dir})
                except Exception:
                    pass
                return
            # Already settled on a non-preview Drive/host page -> nothing to rewrite.
            if "drive.google.com" in url and "/file/d/" not in url:
                return
            time.sleep(0.5)
    except Exception:
        pass


# Hosts each download path is allowed to end up on. The download buttons on these
# sites are wrapped in ad redirects, so a click sometimes lands on an interstitial
# instead of the file -- fast.io's "Google Drive alternatives" page is a common one.
# Landing there silently burns the path: the next step's button never appears, the
# 35s interception window expires, and the episode is reported as failed even though
# other mirrors on the page would have worked. Checking where the click actually went
# lets the engine abandon that path immediately and try the next one.
PATH_HOSTS = {
    "google drive": ("drive.google.com", "drive.usercontent.google.com",
                     "docs.google.com", "googleusercontent.com"),
    # witanime's path is "FHD - Google" since its template changed; same hosts.
    "google": ("drive.google.com", "drive.usercontent.google.com",
               "docs.google.com", "googleusercontent.com"),
    "mediafire": ("mediafire.com",),
    "workupload": ("workupload.com",),
    "mega": ("mega.nz", "mega.io"),
    "4shared": ("4shared.com",),
    "yourupload": ("yourupload.com",),
    "wahmi": ("wahmi.org",),
}


# Exact domains a script step's link may come from, by the host word in the path
# name. Separate from PATH_HOSTS (the click-path check) so that one keeps its
# exact-name lookups. Matching a host *name* alone let look-alikes through:
# "mp4upload" also matched cdn.mp4upload.xyz.
SCRIPT_HOSTS = {**PATH_HOSTS, "mp4upload": ("mp4upload.com",), "wahmi": ("wahmi.org",)}

# Optimal initial connection counts per host to avoid server-side rate limits / 403 Forbidden
# while maximizing bandwidth:
# - wahmi.org: does not support HTTP Range requests (RFC 7233), starts at 1 connection
# - mp4upload.com: limits single streams to ~8MB/s and blocks >=8 connections with 403;
#   sweet spot is 4 connections (achieving 25-35+ MB/s without triggering 403 blocks)
HOST_INITIAL_CONNS = {
    "wahmi.org": 1,
    "mp4upload.com": 4,
}

SINGLE_CONN_HOSTS = {
    "wahmi.org", "www.wahmi.org",
}


def script_url_allowed(url, path_name):
    """May a script step hand this URL to the downloader?

    A script returns whatever URL it computes, and the engine would download it
    with the page's cookies and save it as the episode -- so the URL must be http(s)
    on a listed domain of the host this path is named after: "FHD - mp4upload" ->
    mp4upload.com and its subdomains, a "Mediafire" path -> mediafire.com. The tab
    the script ran on is no proof (it can be an ad), nor is a domain that merely
    contains the host's name. A path naming no listed host gets nothing.
    """
    from urllib.parse import urlparse
    try:
        scheme = urlparse(url).scheme.lower()
    except Exception:
        return False
    host = _host_of(url)
    if scheme not in ("http", "https") or not host:
        return False
    name = (path_name or "").lower()
    for key, domains in SCRIPT_HOSTS.items():
        if re.search(rf"(?<![a-z0-9]){re.escape(key)}(?![a-z0-9])", name) and \
                any(host == d or host.endswith("." + d) for d in domains):
            return True
    return False


def tab_matches_path(url, path_name):
    """True when `url` is somewhere this download path is supposed to end up.

    Unknown path names pass: profiles are user-editable and can legitimately point at
    a host this table has never heard of, so an unrecognised name must not block them.
    A blank host also passes -- the tab is probably still on about:blank, which the
    normal waits already handle.
    """
    name = (path_name or "").strip().lower()
    hosts = PATH_HOSTS.get(name)
    if not hosts:
        for k, v in PATH_HOSTS.items():
            if k in name:
                hosts = v
                break
    if not hosts:
        return True
    host = _host_of(url)
    if not host:
        return True
    return any(host == h or host.endswith("." + h) for h in hosts)


# ---- Which download paths does this episode actually offer? ----
#
# A path whose host is not on the page used to cost ~20 s before the next one was
# tried: each step waits up to 10 s per xpath variant, and there are two variants.
# Both sites put every mirror's button in the page at load time -- witanime's host
# buttons sit hidden inside the FHD dropdown before it is clicked, animerco's are
# rows of the download table -- so one instant look can tell which paths are real.

def path_probes(step_paths):
    """{path name: xpath that tells this path apart from the others, or None}.

    The probe is the path's first step whose xpath differs from the step at the same
    position in every other path. On witanime every path starts with the same FHD
    button, so the probe is step 2 (the host button); on animerco it is step 1 (the
    host's table row). Worked out from the profile, not from per-site rules, so an
    edited or new profile gets the same treatment. None means "can't tell" -- that
    path is always kept.
    """
    names = [n for n, steps in step_paths.items() if steps]
    probes = {}
    for name in names:
        steps = step_paths[name]
        probe = None
        for i, step in enumerate(steps):
            xp = (step.get("xpath") or "").strip()
            if not xp:
                continue
            others = [(step_paths[o][i].get("xpath") or "").strip()
                      for o in names if o != name and len(step_paths[o]) > i]
            if others and xp not in others:
                probe = xp
                break
            if not others and len(names) > 1:
                probe = xp          # longer than every other path: this step is its own
                break
        probes[name] = probe
    return probes


def choose_paths(order, found, fallback_only=()):
    """Paths to try, best first, given which probes were found on the page.

    `order` is the profile's priority order; `found` maps name -> True (link is
    there), False (it is not) or None (no probe for this path). Paths shown absent
    are skipped. If no probe matched at all, the look was inconclusive -- the layout
    may have changed or the page not finished -- and every path is tried as before,
    so this can never make a download fail that would have worked. `fallback_only`
    paths (the generated HD twins) are left out of that blind run: they only make
    sense where the page shows an HD group, and each one tried blind costs ~20 s.
    """
    if not any(found.get(n) is True for n in order):
        return [n for n in order if n not in fallback_only]
    return [n for n in order if found.get(n) is not False]


_PROBE_JS = """
var out = {};
var probes = arguments[0];
for (var name in probes) {
    var xps = probes[name], hit = false;
    for (var i = 0; i < xps.length && !hit; i++) {
        try {
            hit = document.evaluate(xps[i], document, null,
                XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue !== null;
        } catch (e) {}
    }
    out[name] = hit;
}
return out;
"""


def available_paths(driver, step_paths, timeout=4.0, fallback_only=()):
    """Look at the loaded episode page once and return (paths to try, found map).

    Polls briefly because a page can still be rendering its download section; stops
    as soon as any probe matches. Never raises -- on any error every path except
    the `fallback_only` ones is tried (see choose_paths).
    """
    order = [n for n, steps in step_paths.items() if steps]
    probes = path_probes(step_paths)
    js_probes = {}
    for name, raw in probes.items():
        if raw:
            xp = parse_smart_xpath(raw)
            js_probes[name] = [xp, xp.replace("text()", "@value")]
    if not js_probes:
        return [n for n in order if n not in fallback_only], {n: None for n in order}

    found = {}
    deadline = time.time() + timeout
    while True:
        try:
            hits = driver.execute_script(_PROBE_JS, js_probes) or {}
        except Exception:
            hits = {}
        found = {n: (bool(hits.get(n)) if n in js_probes else None) for n in order}
        if any(v is True for v in found.values()) or time.time() >= deadline:
            break
        time.sleep(0.5)
    return choose_paths(order, found, fallback_only), found


def return_to_episode(driver, episode_handle, episode_url, keep_handles):
    """Put the browser back on the episode page before the next download path.

    A path that fails part-way leaves the browser wherever it stopped: on the host's
    tab (a removed MediaFire file has no #downloadButton), on an ad, or on
    chrome://downloads. The next path then looked for the episode page's buttons in
    that tab and failed without ever reaching its own host -- One Piece 612: the
    MediaFire file was removed and Google Drive was "tried" inside MediaFire.

    Closes every tab opened since the episode loaded (anything not in `keep_handles`),
    switches to the episode tab, and reloads the episode if a same-tab path (gofile)
    navigated it to another site. False when the episode tab itself is gone.
    """
    for handle in list(driver.window_handles):
        if handle == episode_handle or handle in keep_handles:
            continue
        try:
            driver.execute_cdp_cmd("Target.closeTarget", {"targetId": handle})
        except Exception:
            try:
                driver.switch_to.window(handle)
                driver.close()
            except Exception:
                pass
    try:
        driver.switch_to.window(episode_handle)
    except Exception:
        return False
    if _host_of(driver.current_url) != _host_of(episode_url):
        driver.get(episode_url)
        time.sleep(3)
    return True


# ---- The final episode ----
#
# witanime titles the last episode "الحلقة 19 والأخيرة" ("episode 19, the last") in
# both the page <title> and its heading (checked on Re:Zero 4th season ep 19). The
# phrase is matched next to "الحلقة <n>" on purpose: a bare "final" would also hit
# every "Final Season" title.
_FINAL_EP_RE = re.compile(r"الحلقة\s*\d+\s*و?\s*ال[أا]خير[ةه]")


def is_final_text(text):
    return bool(_FINAL_EP_RE.search(text or ""))


def is_final_episode_page(driver):
    """True when the loaded episode page says this is the anime's last episode."""
    try:
        text = driver.execute_script(
            "return document.title + '\\n' + Array.from(document.querySelectorAll('h1,h2'))"
            ".slice(0, 4).map(h => h.innerText).join('\\n');")
    except Exception:
        return False
    return is_final_text(text)


# witanime's "this page stayed open too long and the session expired. Reload the
# page to keep watching" screen. The text is always in the page source (a hidden
# template), so only the rendered text counts.
_SESSION_EXPIRED_RE = re.compile(r"انتهت\s*صلاحية\s*الجلسة")


def is_session_expired_text(text):
    return bool(_SESSION_EXPIRED_RE.search(text or ""))


def is_session_expired_page(driver):
    """True when the episode page shows the expired-session screen instead of the
    player and the download section."""
    try:
        text = driver.execute_script("return document.body ? document.body.innerText : '';")
    except Exception:
        return False
    return is_session_expired_text(text)


def episode_filename(profile, ep, ext, final=False, copy=0):
    """'<profile> Ep<n>[ (Final)][ (copy)]<ext>'. The "Ep<n>" stays first, so
    finding an episode's file by its number keeps working. The profile's name is
    made safe here: the torrent engine passed it raw, and "Re:Zero Ep1.mkv" is an
    NTFS stream of a file called "Re" (2026-12-09)."""
    name = f"{safe_folder_name(profile)} Ep{ep}"
    if final:
        name += " (Final)"
    if copy:
        name += f" ({copy})"
    return name + ext


def next_episode(retry_q, work, downloads_running, set_aside=None, now=time.time):
    """The download loop's next move: ("ep", n) to fetch episode n, ("wait", None)
    while downloads that could still fail are running or an episode is set aside,
    or ("done", None).

    `set_aside`: [(time, episode)] to come back to -- an episode whose FHD isn't
    out yet (core/hd_choice.py); one that is due comes first. Then episodes sent
    back after a failed download, so a retry isn't stuck behind the rest of a long
    run. The queue is checked again after the threads, because a thread re-queues
    its episode right before it ends.
    """
    if set_aside:
        due = min(set_aside)
        if due[0] <= now():
            set_aside.remove(due)
            return "ep", due[1]
    if retry_q:
        return "ep", retry_q.popleft()
    if work:
        return "ep", work.popleft()
    if downloads_running() or set_aside:
        return "wait", None
    if retry_q:
        return "ep", retry_q.popleft()
    return "done", None


# ---- HD fallback ----
#
# witanime groups its mirrors by quality -- FHD, HD, SD, each a button that opens
# its own list of hosts -- and the profiles only target FHD. An episode without an
# FHD group used to fail outright: every path starts by clicking FHD. The HD twin of
# each FHD path is the same steps with the quality button swapped. Plain
# contains(., 'HD') would also match "FHD", hence the not(): checked on a live page
# (Black Clover 2nd Season ep 1), where it selects exactly the HD group.

_FHD_TEST = re.compile(r"""contains\(\s*\.\s*,\s*(['"])FHD\1\s*\)""")
_HD_TEST = "(contains(., 'HD') and not(contains(., 'FHD')))"


def _hd_name(name, taken):
    hd = re.sub(r"\bFHD\b", "HD", name) if re.search(r"\bFHD\b", name) else f"{name} (HD)"
    while hd in taken:
        hd += " (HD)"
    return hd


def with_hd_fallback(step_paths):
    """step_paths plus an HD twin of every path that targets the FHD group,
    appended after all the originals (so FHD is always tried first). Paths with no
    FHD xpath (animerco, custom profiles) are left as they are."""
    out = dict(step_paths)
    for name, steps in step_paths.items():
        if not steps or not any(_FHD_TEST.search(s.get("xpath") or "") for s in steps):
            continue
        twin = []
        for step in steps:
            step = dict(step)
            if step.get("xpath"):
                step["xpath"] = _FHD_TEST.sub(_HD_TEST, step["xpath"])
            twin.append(step)
        out[_hd_name(name, out)] = twin
    return out


def parse_smart_xpath(raw_input):
    raw_input = raw_input.strip()
    if not raw_input: return ""
    if raw_input.startswith("/") or raw_input.startswith("("): return raw_input
        
    if "#" in raw_input:
        parts = raw_input.split("#", 1) 
        text_part = parts[0].strip().lower()
        index_part = parts[1].strip().lower()
        base_xpath = f"//*[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), '{text_part}')]"
        if index_part == "last": return f"({base_xpath})[last()]"
        else: return f"({base_xpath})[{index_part}]"
    else:
        text_part = raw_input.lower()
        return f"//*[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), '{text_part}')]"

# Browsers in use by the app's own look-ups (Search, Watchlist checks): a queued
# download can start in the background while one is working, and the sweep below
# closed it mid-search. The sweep waits for one being opened, so it never meets a
# browser that isn't listed yet.
_LOOKUP_DRIVERS = []
_lookup = threading.Condition()
_lookups_opening = 0


def open_lookup_browser(open_it):
    """open_it() -> a webdriver the sweep leaves alone while its driver runs."""
    global _lookups_opening
    with _lookup:
        _lookups_opening += 1            # several may open at once (Watchlist checks)
    driver = None
    try:
        driver = open_it()
        return driver
    finally:
        with _lookup:
            _lookups_opening -= 1
            _LOOKUP_DRIVERS[:] = [p for p in _LOOKUP_DRIVERS if p.poll() is None]
            process = getattr(getattr(driver, "service", None), "process", None)
            if process is not None:
                _LOOKUP_DRIVERS.append(process)
            _lookup.notify_all()


def _lookup_pids():
    """The process ids of those browsers: each chromedriver and its children."""
    import psutil
    pids = set()
    for process in list(_LOOKUP_DRIVERS):
        try:
            if process.poll() is None:
                pids.add(process.pid)
                pids.update(c.pid for c in psutil.Process(process.pid).children(recursive=True))
        except Exception:
            continue
    return pids


# {episode: what its last server did wrong}, set by aria2c_downloader, for the
# reason kept in the history (core/run_outcome.py). Cleared with every run.
link_failures = {}


def page_problem(error):
    """Why an episode's page couldn't be used, in words, from what the browser raised."""
    text = str(error).lower()
    if "err_name_not_resolved" in text or "err_internet_disconnected" in text:
        return "the website's address wasn't found (no internet, or it moved)"
    if "err_connection" in text or "err_timed_out" in text or "err_network" in text or "err_ssl" in text:
        return "the website didn't answer"
    if "timeout" in text or "timed out" in text:
        return "its page took too long to load"
    if "invalid session" in text or "disconnected" in text or "no such window" in text \
            or "target window already closed" in text:
        return "the app's browser closed"
    return "its page couldn't be used"


def cancelled_episodes(episodes):
    """Those the user cancelled one by one (the X on their line)."""
    return [ep for ep in episodes if ep_cancel_events.get(ep) and ep_cancel_events[ep].is_set()]


def kill_stuck_chrome_processes(started_before=None):
    """Kill browsers this app owns: its SeleniumProfile, anything headless, chromedriver.

    The user's own Chrome must never be touched. The previous version enumerated with
    wmic and, when that failed, fell back to `taskkill /F /IM chrome.exe` -- which
    closes every tab the user has open. wmic is deprecated and already gone from newer
    Windows builds, so that fallback was one update away from firing on a machine with
    dozens of real tabs. psutil is bundled, so enumerate with that and have no
    kill-everything path at all.

    `started_before` limits the sweep to processes older than that timestamp. Startup
    cleanup passes this app's own start time so it clears leftovers from a crashed
    session and can never kill a browser this run just launched.
    """
    with _lookup:
        _lookup.wait_for(lambda: not _lookups_opening, timeout=20)
        _sweep_browsers(started_before, _lookup_pids())
    time.sleep(1)
    if not os.path.exists(PROFILE_DIR): return
    for lock in ["SingletonLock", "SingletonCookie", "SingletonSocket"]:
        try: os.remove(os.path.join(PROFILE_DIR, lock))
        except: pass


def _sweep_browsers(started_before, spare):
    import psutil
    for proc in psutil.process_iter(["pid", "name", "cmdline", "create_time"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if "chrome" not in name:          # covers chrome.exe and chromedriver.exe
                continue
            if proc.info["pid"] in spare:     # a search or check going on now
                continue
            if started_before is not None and (proc.info.get("create_time") or 0) >= started_before:
                continue
            cmdline = " ".join(proc.info.get("cmdline") or [])
            if ("chromedriver" in name
                    or "SeleniumProfile" in cmdline
                    or "--headless" in cmdline):
                proc.kill()
        except Exception:
            continue                          # vanished, or not ours to touch

def launch_visible_browser():
    global manual_driver
    signals.update_buttons.emit(False, False, False)
    try:
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service

        signals.update_status.emit("Status: Preparing profile browser...", "#f39c12")
        kill_stuck_chrome_processes()
            
        options = webdriver.ChromeOptions()
        options.add_argument(f"--user-data-dir={PROFILE_DIR}")
        # "enable-logging" is excluded so Chrome does not open its own console window
        # alongside the browser -- that black log window is alarming and useless to users.
        options.add_experimental_option("excludeSwitches", ["enable-automation", "enable-logging"])
        options.add_experimental_option("prefs", {"profile.exit_type": "Normal", "profile.exited_cleanly": True})
        options.add_argument("--start-maximized")
        options.add_argument("--force-dark-mode")
        options.add_argument("--enable-features=WebContentsForceDark")
        options.add_argument("--log-level=3")   # fatal only
        from utils.browser_flags import apply_dns_flags
        apply_dns_flags(options)   # resolve via Google Public DNS, not the machine's

        # chromedriver's own log still goes to a file for diagnostics, but
        # --enable-chrome-logs is NOT used: it is what spawned the console window.
        log_path = os.path.join(APP_DIR, "chromedriver.log")
        service = Service(log_output=log_path)
        service.creation_flags = CREATE_NO_WINDOW
        manual_driver = webdriver.Chrome(options=options, service=service)
        from core import adblock
        adblock.apply(manual_driver)
        manual_driver.get("chrome://extensions/")
        signals.update_status.emit("Status: Profile browser open. Manage your sessions/logins, then close to continue.", "#f39c12")
    except Exception as e:
        signals.update_status.emit(f"Status: ❌ Error opening browser: {e}", "#e74c3c")
    finally:
        signals.update_buttons.emit(True, False, True)

def create_browser(download_dir, headless=True):
    from selenium import webdriver
    from selenium.webdriver.chrome.service import Service

    options = webdriver.ChromeOptions()
    options.add_argument(f"--user-data-dir={PROFILE_DIR}")
    # "enable-logging" excluded: it makes Chrome open a separate console window.
    options.add_experimental_option("excludeSwitches", ["enable-automation", "enable-logging"])
    options.add_argument("--log-level=3")
    from utils.browser_flags import apply_dns_flags
    apply_dns_flags(options)   # resolve via Google Public DNS, not the machine's
    os.makedirs(download_dir, exist_ok=True)
    prefs = {
        "profile.exit_type": "Normal", "profile.exited_cleanly": True,
        "download.default_directory": download_dir, "download.prompt_for_download": False,
        "download.directory_upgrade": True, "safebrowsing.enabled": False, "profile.default_content_settings.popups": 0
    }
    options.add_experimental_option("prefs", prefs)

    options.add_argument("--force-dark-mode")
    options.add_argument("--enable-features=WebContentsForceDark,ParallelDownloading")

    if headless: 
        # Off-screen positioned window + Windows SW_HIDE trick:
        # Sites with anti-bot/Cloudflare detection (like witanime.site) specifically
        # detect `--headless=new` and block the page with "session expired" or "access forbidden".
        # Running the full browser positioned off-screen at (-10000, -10000) and hidden via Windows API
        # serves 100% authentic browser signatures to the site, while remaining 100% invisible
        # to the user (no window on screen, no taskbar button, no focus disruption).
        options.add_argument("--window-position=-10000,-10000")
        options.add_argument("--window-size=1920,1080")
    else: 
        options.add_argument("--start-maximized") 

    # Aggressive Performance & Memory Tweaks (Keep Images Enabled)
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-features=Translate,MediaRouter,BackForwardCache,SharedArrayBuffer")
    options.add_argument("--disable-background-networking")
    options.add_argument("--disable-background-timer-throttling")
    options.add_argument("--disable-backgrounding-occluded-windows")
    options.add_argument("--disable-breakpad")
    options.add_argument("--disable-client-side-phishing-detection")
    options.add_argument("--disable-component-update")
    options.add_argument("--disable-default-apps")
    options.add_argument("--disable-domain-reliability")
    options.add_argument("--disable-hang-monitor")
    options.add_argument("--disable-ipc-flooding-protection")
    options.add_argument("--disable-popup-blocking")
    options.add_argument("--disable-prompt-on-repost")
    options.add_argument("--disable-renderer-backgrounding")
    options.add_argument("--disable-sync")
    options.add_argument("--metrics-recording-only")
    options.add_argument("--no-first-run")
    options.add_argument("--no-default-browser-check")
    options.add_argument("--mute-audio")

    from core.window_guard import WindowGuard
    guard = WindowGuard(headless=headless, profile_dir=PROFILE_DIR)
    if headless:
        guard.start_prelaunch()

    service = Service()
    service.creation_flags = CREATE_NO_WINDOW
    driver = webdriver.Chrome(options=options, service=service)
    
    if headless:
        guard.attach_driver(driver)
        
    driver.set_page_load_timeout(45)
    # The two blockers do different jobs, so both are applied rather than one being
    # a fallback for the other. The extension hides leftover ad slots and disarms
    # popunders, which a URL blocklist cannot; the blocklist refuses the request at
    # the network layer, including a navigation to a known interstitial, which the
    # extension's filter lists do not cover because such pages are not ad servers.
    # Running the blocklist only when the extension failed left the users who had a
    # working extension with no protection against exactly that redirect.
    #
    # Neither of them can cancel the navigation itself, so core.nav_block is a third
    # layer: it pauses a Document request to a known interstitial via the CDP Fetch
    # domain and fails it outright, so fast.io never loads in any tab. That is the
    # one that fixes the reported "the ad intercepts the Google Drive click".
    #
    # AED_ADBLOCK selects which of them run, for isolating a page whose own download
    # link stops resolving when its scripts are refused:
    #   (unset)/both  -- extension + blocklist + navigation blocking (normal)
    #   extension     -- extension only, no request blocking
    #   blocklist     -- request blocking + navigation blocking, no extension
    #   off           -- neither
    from core import extensions, adblock, nav_block
    mode = (os.environ.get("AED_ADBLOCK") or "both").strip().lower()
    loaded = False
    if mode in ("both", "extension"):
        loaded = extensions.load_into(driver)
    blocker = None
    if mode in ("both", "blocklist"):
        adblock.apply(driver)
        blocker = nav_block.apply(driver)
        # Held on the driver so it lives as long as the browser does, and so the
        # caller can see what was cancelled.
        driver._aed_nav_blocker = blocker
    _debug_log("BROWSER READY", adblock_mode=mode, extension_loaded=loaded,
               nav_blocking=blocker is not None)
    if mode != "both":
        signals.update_status.emit(f"Status: ⚙️ Ad blocking mode: {mode}.", "#f39c12")
    elif loaded:
        signals.update_status.emit("Status: 🛡️ Ad blocker active.", "#2ecc71")
    return driver

def solve_captcha_if_present(driver, url):
    """
    Detects and solves hCaptcha, reCAPTCHA, and Cloudflare Turnstile using 2Captcha or Anti-Captcha API.
    """
    provider = app_settings.get("captcha_provider", "Disabled")
    api_key = app_settings.get("captcha_api_key", "").strip()
    
    if provider == "Disabled" or not api_key:
        return
        
    import urllib.request
    import urllib.parse
    import time
    
    # 1. Detection of Captcha Elements & Sitekeys
    sitekey = None
    captcha_type = None # "recaptcha", "hcaptcha", "turnstile"
    
    # Check reCAPTCHA v2
    try:
        elements = driver.find_elements("xpath", "//*[contains(@class, 'g-recaptcha')] | //iframe[contains(@src, 'recaptcha/api2')]")
        for el in elements:
            sk = el.get_attribute("data-sitekey")
            if sk:
                sitekey = sk
                captcha_type = "recaptcha"
                break
            src = el.get_attribute("src")
            if src and "k=" in src:
                parsed = urllib.parse.urlparse(src)
                params = urllib.parse.parse_qs(parsed.query)
                if 'k' in params:
                    sitekey = params['k'][0]
                    captcha_type = "recaptcha"
                    break
    except Exception:
        pass
        
    # Check hCaptcha
    if not sitekey:
        try:
            elements = driver.find_elements("xpath", "//*[contains(@class, 'h-captcha')] | //iframe[contains(@src, 'hcaptcha.com')]")
            for el in elements:
                sk = el.get_attribute("data-sitekey")
                if sk:
                    sitekey = sk
                    captcha_type = "hcaptcha"
                    break
                src = el.get_attribute("src")
                if src and "sitekey=" in src:
                    parsed = urllib.parse.urlparse(src)
                    params = urllib.parse.parse_qs(parsed.query)
                    if 'sitekey' in params:
                        sitekey = params['sitekey'][0]
                        captcha_type = "hcaptcha"
                        break
        except Exception:
            pass
            
    # Check Cloudflare Turnstile
    if not sitekey:
        try:
            elements = driver.find_elements("xpath", "//*[contains(@class, 'cf-turnstile')] | //iframe[contains(@src, 'challenges.cloudflare.com')]")
            for el in elements:
                sk = el.get_attribute("data-sitekey")
                if sk:
                    sitekey = sk
                    captcha_type = "turnstile"
                    break
                src = el.get_attribute("src")
                if src and "sitekey=" in src:
                    parsed = urllib.parse.urlparse(src)
                    params = urllib.parse.parse_qs(parsed.query)
                    if 'sitekey' in params:
                        sitekey = params['sitekey'][0]
                        captcha_type = "turnstile"
                        break
        except Exception:
            pass

    if not sitekey or not captcha_type:
        return # No captcha found
        
    signals.update_status.emit(f"Status: 🛡️ Captcha Detected ({captcha_type.upper()}). Solving via {provider}...", "#ffa500")
    
    # 2. Submit Task to API
    try:
        task_id = None
        if provider == "2Captcha":
            submit_url = "https://2captcha.com/in.php"
            payload = {
                "key": api_key,
                "method": "userrecaptcha" if captcha_type == "recaptcha" else ("hcaptcha" if captcha_type == "hcaptcha" else "turnstile"),
                "sitekey": sitekey,
                "pageurl": url,
                "json": 1
            }
            req_data = urllib.parse.urlencode(payload).encode('utf-8')
            req = urllib.request.Request(submit_url, data=req_data, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=10) as response:
                res = json.loads(response.read().decode('utf-8'))
                if res.get("status") == 1:
                    task_id = res.get("request")
                else:
                    raise Exception(res.get("request"))
        
        elif provider == "Anti-Captcha":
            submit_url = "https://api.anti-captcha.com/createTask"
            task_type = "NoCaptchaTaskProxyless" if captcha_type == "recaptcha" else ("HCaptchaTaskProxyless" if captcha_type == "hcaptcha" else "TurnstileTaskProxyless")
            payload = {
                "clientKey": api_key,
                "task": {
                    "type": task_type,
                    "websiteURL": url,
                    "websiteKey": sitekey
                }
            }
            req_data = json.dumps(payload).encode('utf-8')
            req = urllib.request.Request(submit_url, data=req_data, headers={'Content-Type': 'application/json', 'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=10) as response:
                res = json.loads(response.read().decode('utf-8'))
                if res.get("errorId") == 0:
                    task_id = res.get("taskId")
                else:
                    raise Exception(res.get("errorDescription"))

        if not task_id:
            signals.update_status.emit("Status: ❌ Captcha Submission Failed.", "#ff4c4c")
            return
            
        # 3. Poll for Solution
        solution_token = None
        poll_count = 0
        max_polls = 40 # 2 minutes
        
        while poll_count < max_polls:
            time.sleep(3.0)
            poll_count += 1
            signals.update_status.emit(f"Status: 🛡️ Captcha Solving... ({poll_count * 3}s)", "#ffa500")
            
            try:
                if provider == "2Captcha":
                    res_url = f"https://2captcha.com/res.php?key={api_key}&action=get&id={task_id}&json=1"
                    req = urllib.request.Request(res_url, headers={'User-Agent': 'Mozilla/5.0'})
                    with urllib.request.urlopen(req, timeout=10) as response:
                        res = json.loads(response.read().decode('utf-8'))
                        if res.get("status") == 1:
                            solution_token = res.get("request")
                            break
                        elif res.get("request") == "CAPCHA_NOT_READY":
                            continue
                        else:
                            raise Exception(res.get("request"))
                
                elif provider == "Anti-Captcha":
                    res_url = "https://api.anti-captcha.com/getTaskResult"
                    payload = {"clientKey": api_key, "taskId": task_id}
                    req_data = json.dumps(payload).encode('utf-8')
                    req = urllib.request.Request(res_url, data=req_data, headers={'Content-Type': 'application/json', 'User-Agent': 'Mozilla/5.0'})
                    with urllib.request.urlopen(req, timeout=10) as response:
                        res = json.loads(response.read().decode('utf-8'))
                        if res.get("errorId") != 0:
                            raise Exception(res.get("errorDescription"))
                        status = res.get("status")
                        if status == "ready":
                            solution = res.get("solution", {})
                            solution_token = solution.get("gRecaptchaResponse") or solution.get("token") or solution.get("text")
                            break
                        elif status == "processing":
                            continue
            except Exception as e:
                _log.warning("Captcha: asking for the answer failed: %s", e)
                
        if not solution_token:
            signals.update_status.emit("Status: ❌ Captcha Solve Timeout.", "#ff4c4c")
            return
            
        # 4. Inject Solution Token
        signals.update_status.emit("Status: 🛡️ Captcha Solved! Injecting token...", "#00e676")
        
        js_inject = f"""
        let token = "{solution_token}";
        let googleRes = document.getElementById("g-recaptcha-response");
        if (googleRes) googleRes.innerHTML = token;
        
        let hcapRes = document.querySelector("[name='h-captcha-response']");
        if (hcapRes) hcapRes.innerHTML = token;
        
        let cfRes = document.querySelector("[name='cf-turnstile-response']");
        if (cfRes) cfRes.innerHTML = token;
        
        try {{
            if (typeof recaptchaCallback === 'function') recaptchaCallback(token);
        }} catch(e) {{}}
        try {{
            if (typeof onSubmit === 'function') onSubmit(token);
        }} catch(e) {{}}
        
        try {{
            let event = new Event('change', {{ bubbles: true }});
            if (googleRes) googleRes.dispatchEvent(event);
            if (hcapRes) hcapRes.dispatchEvent(event);
            if (cfRes) cfRes.dispatchEvent(event);
        }} catch(e) {{}}
        """
        driver.execute_script(js_inject)
        
        try:
            submit_btn = driver.find_elements("xpath", "//button[@type='submit'] | //input[@type='submit'] | //*[contains(@class, 'captcha-submit')]")
            if submit_btn:
                submit_btn[0].click()
            else:
                driver.execute_script("if (document.forms.length > 0) document.forms[0].submit();")
        except Exception:
            pass
            
        time.sleep(2.0)
        signals.update_status.emit("Status: 🛡️ Captcha solved successfully!", "#00e676")
        
    except Exception as e:
        signals.update_status.emit(f"Status: ❌ Captcha error: {e}", "#ff4c4c")

def aria2c_downloader(ep, url, final_name, cookies, ua, temp_dir, cancel_event, on_episode_completed, process_callback=None, my_task_id=0, controller=None, referer=None, on_failed=None):
    """Download one episode with aria2c.

    Exactly one callback fires at the end: on_episode_completed after a success or a
    cancel, or on_failed(ep) when this link could not be downloaded -- the engine
    then tries the episode's next server. (A failure used to call
    on_episode_completed too, so a dead link counted as downloaded and the run
    ended "successfully".) Without on_failed, a failure still completes, as before.
    """
    if not os.path.exists(ARIA2C_PATH):
        from utils.tools_manager import ensure_aria2c
        signals.update_active_download.emit(ep, "⚡ Bootstrapping downloader...")
        ensure_aria2c()
        if not os.path.exists(ARIA2C_PATH):
            signals.update_active_download.emit(ep, "❌ Downloader core missing! Please restart the app.")
            link_failures[ep] = "the downloader (aria2c.exe) is missing"
            # Not downloaded: it counted as completed, and the run as a success.
            (on_episode_completed if on_failed is None else lambda: on_failed(ep))()
            return

    cookie_str = "; ".join([f"{c['name']}={c['value']}" for c in cookies])
    final_name = final_name if final_name else f"episode_{ep}.mp4"

    if ep not in ep_pause_events: ep_pause_events[ep] = threading.Event()
    if ep not in ep_cancel_events: ep_cancel_events[ep] = threading.Event()

    # Some hosts (e.g. workupload) limit or reject multi-connection splitting
    # ("Invalid range header", errorCode=8). On failure we step down the connection
    # Some hosts (e.g. workupload) limit multi-connection splitting; hosts without
    # Range support (e.g. wahmi.org) reject it entirely ("Invalid range header", errorCode=8).
    conn_levels = [16, 8, 4, 2, 1]
    url_host = _host_of(url)
    start_conns = 16
    for h, max_c in HOST_INITIAL_CONNS.items():
        if url_host == h or url_host.endswith("." + h):
            start_conns = max_c
            break
    if start_conns in conn_levels:
        conn_idx = conn_levels.index(start_conns)
    elif any(url_host == h or url_host.endswith("." + h) for h in SINGLE_CONN_HOSTS):
        conn_idx = len(conn_levels) - 1
    else:
        conn_idx = 0
    attempts = 0
    max_attempts = 6       # cap retries so a dead/blocking host isn't hammered forever
    # A link that has not sent one byte after this many attempts is dead (timeouts,
    # refused): give up early so the engine moves on to the episode's next server.
    max_attempts_without_data = 3
    got_data = False
    succeeded = False
    process_finished_normally = False
    verify_cert = True     # try with TLS verification first; drop it only on a cert error

    while True:
        if (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id) or ep_cancel_events[ep].is_set(): break

        attempts += 1
        if attempts > max_attempts:
            signals.update_active_download.emit(ep, "❌ Download failed after several attempts.")
            link_failures[ep] = "it kept breaking off"
            break
        if not got_data and attempts > max_attempts_without_data:
            signals.update_active_download.emit(ep, "❌ This server sent no data.")
            link_failures[ep] = "it sent no data"
            break

        is_multi_conn_rejected = False
        conns = str(conn_levels[conn_idx])
        # Fail fast on multi-connection probes so unknown Range-rejecting hosts recover immediately
        max_tries = "2" if conn_levels[conn_idx] > 1 else "5"
        retry_wait = "1" if conn_levels[conn_idx] > 1 else "2"
        cmd = [
            ARIA2C_PATH, "-c", "--auto-file-renaming=false",
            "-x", conns, "-s", conns, "-j", conns,
            "-k", "1M", "--min-split-size=1M", "--disk-cache=128M",
            "--socket-recv-buffer-size=4M", "--enable-mmap=true",
            "--optimize-concurrent-downloads=true", "--disable-ipv6=true",
            "--file-allocation=none", "--summary-interval=1", "--auto-save-interval=1",
            "--connect-timeout=15", "--timeout=25", f"--max-tries={max_tries}", f"--retry-wait={retry_wait}",
        ]
        # TLS: verify by default; fall back to no verification only after a cert error.
        cmd.append("--check-certificate=true" if verify_cert else "--check-certificate=false")
        if ua: cmd.append(f"--user-agent={ua}")
        else: cmd.append("--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64)")
        
        cmd.extend(["--header=Accept: text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
                    "--header=Accept-Language: en-US,en;q=0.5", "--header=Sec-Fetch-Dest: document",
                    "--header=Sec-Fetch-Mode: navigate"])
        if cookie_str: cmd.append(f"--header=Cookie: {cookie_str}")
        if referer: cmd.append(f"--header=Referer: {referer}")
        cmd.extend([f"--dir={temp_dir}", f"--out={final_name}", url])

        # Phantom File Cleanup with lock bypass
        target_file = os.path.join(temp_dir, final_name)
        aria2_file = target_file + ".aria2"
        if os.path.exists(target_file) and not os.path.exists(aria2_file):
            for _ in range(10):
                try: 
                    os.remove(target_file)
                    break
                except Exception: 
                    time.sleep(0.5)

        process_finished_normally = False

        try:
            process = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, 
                text=True, encoding='utf-8', errors='replace', creationflags=CREATE_NO_WINDOW
            )
            active_aria2_processes.append(process)
            ep_aria2_processes[ep] = process
            # Bounded ring buffer: appending drops the oldest line for free, instead of
            # re-slicing a list on every single line of output.
            recent_lines = collections.deque(maxlen=30)

            for line in process.stdout:
                recent_lines.append(line.rstrip())
                if (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id) or ep_cancel_events[ep].is_set() or pause_event.is_set() or ep_pause_events[ep].is_set():
                    break
                    
                if "%" in line and "DL:" in line:
                    try:
                        match = _ARIA_PROGRESS_RE.search(line)
                        if match:
                            pct = int(match.group(3))
                            if pct > 0 or _aria_to_bytes(match.group(1)) or _aria_to_bytes(match.group(4)):
                                got_data = True
                            speed = _aria_convert_unit(match.group(4)) + "/s"
                            total_size = _aria_convert_unit(match.group(2))   # full episode size

                            # Feed the auto-concurrency controller: size / speed is
                            # this episode's projected total time.
                            if controller is not None:
                                controller.record_progress(ep,
                                                           _aria_to_bytes(match.group(2)),
                                                           _aria_to_bytes(match.group(4)))

                            # Time remaining, straight from aria2c's ETA field.
                            eta_str = ""
                            eta_match = _ARIA_ETA_RE.search(line)
                            if eta_match:
                                eta_str = f"   •   Remaining: {_format_eta(eta_match.group(1))}"

                            signals.update_active_bar.emit(ep, pct)
                            signals.update_active_download.emit(ep, f"⚡ {speed}   •   {pct}% of {total_size}{eta_str}")
                    except Exception: pass
                elif "CN:" in line:
                    try:
                        match_init = _ARIA_CONN_RE.search(line)
                        if match_init:
                            active_conns = match_init.group(1)
                            speed = _aria_convert_unit(match_init.group(2)) + "/s"
                            signals.update_active_download.emit(ep, f"🔌 Connecting... (Conns: {active_conns}, Speed: {speed})")
                    except Exception: pass
            
            process.wait()
            if process in active_aria2_processes: active_aria2_processes.remove(process)
            if ep in ep_aria2_processes: del ep_aria2_processes[ep]
            if process.returncode == 0:
                process_finished_normally = True
            elif not (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id or ep_cancel_events[ep].is_set() or pause_event.is_set() or ep_pause_events[ep].is_set()):
                # Detect server rejecting Range headers (errorCode=8 / Invalid range header)
                # or rejecting multi-connection requests (403 Forbidden / status=403 / errorCode=22).
                # When multi-connection is rejected, jumping straight to single connection
                # saves ~60-90s of useless retries and avoids hammering the host.
                is_multi_conn_rejected = any(
                    ("invalid range header" in l.lower() or "errorcode=8" in l.lower()
                     or (conn_levels[conn_idx] > 1 and ("status=403" in l.lower() or "forbidden" in l.lower() or "errorcode=22" in l.lower())))
                    for l in recent_lines
                )
                if is_multi_conn_rejected:
                    if url_host:
                        SINGLE_CONN_HOSTS.add(url_host)
                        root_host = ".".join(url_host.split(".")[-2:])
                        if root_host:
                            SINGLE_CONN_HOSTS.add(root_host)
                    conn_idx = len(conn_levels) - 1
                    signals.update_active_download.emit(ep, "⚙ Server rejects multi-connection — switching to single connection...")
                    for _f in (target_file, aria2_file):
                        try: os.remove(_f)
                        except Exception: pass
                else:
                    # A genuine failure often means the host is pushing back, so ease off
                    # the number of parallel downloads rather than hammering it harder.
                    if controller is not None:
                        controller.record_failure(f"download error (rc={process.returncode})")
                    if conn_idx < len(conn_levels) - 1:
                        conn_idx += 1
                        signals.update_active_download.emit(ep, f"⚙ Retrying with {conn_levels[conn_idx]} connection(s)...")
                        # Split count changed -> clear the partial + control file for a clean retry.
                        for _f in (target_file, aria2_file):
                            try: os.remove(_f)
                            except Exception: pass
                # A TLS/certificate failure -> retry once without verification.
                if verify_cert and any(w in l.lower() for l in recent_lines for w in ("ssl", "certificate", "handshake")):
                    verify_cert = False
                    signals.update_active_download.emit(ep, "⚙ Certificate error — retrying without verification...")
                # Genuine aria2c failure -- log the real output so the cause is visible.
                try:
                    _log_path = os.path.join(APP_DIR, "aria2c_error.log")
                    rotate_error_log(_log_path)
                    with open(_log_path, "a", encoding="utf-8") as _lf:
                        _lf.write(f"\n=== Ep {ep}  rc={process.returncode}  {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
                        _lf.write(f"URL: {url}\n")
                        _lf.write(f"Cookies sent: {'yes' if cookie_str else 'NONE'} (len={len(cookie_str)})\n")
                        _lf.write("aria2c output:\n" + "\n".join(recent_lines) + "\n")
                except Exception:
                    pass
            
        except Exception as e:
            if process in active_aria2_processes: active_aria2_processes.remove(process)
            if ep in ep_aria2_processes: del ep_aria2_processes[ep]
            if not pause_event.is_set() and not ep_pause_events[ep].is_set() and not (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id) and not ep_cancel_events[ep].is_set():
                signals.update_active_download.emit(ep, f"Download Error: {e}")
                link_failures[ep] = f"the download couldn't run ({e})"
                break
                
        if (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id) or ep_cancel_events[ep].is_set(): break
            
        if pause_event.is_set() or ep_pause_events[ep].is_set():
            signals.update_active_download.emit(ep, "⏸ Paused")
            while (pause_event.is_set() or ep_pause_events[ep].is_set()) and not (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id) and not ep_cancel_events[ep].is_set():
                time.sleep(1)
            if (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id) or ep_cancel_events[ep].is_set(): break
            # A pause stopped this run, the server didn't fail it: don't count it, or
            # a few pauses before the first byte would mark a working server dead.
            attempts -= 1
            continue
            
        # A tiny "completed" file is a block/error page, not the video -> treat as failed.
        if process_finished_normally and is_block_page(target_file):
            process_finished_normally = False
            # The clearest rate-limit signal there is: back the concurrency off hard.
            if controller is not None:
                controller.record_failure("block page from the host")
            signals.update_active_download.emit(ep, "❌ Received a block/error page, not the video. Retrying...")

        if process_finished_normally:
            signals.update_active_bar.emit(ep, 100)
            signals.update_active_download.emit(ep, "Extraction & Cleanup...")
            if process_callback and process_callback(ep, temp_dir) is False:
                # A damaged archive, or no video in it: the next server's turn. It
                # counted as downloaded, with no episode in the folder.
                signals.update_active_download.emit(ep, "❌ The file was damaged or had no video in it.")
                link_failures[ep] = "its file was damaged or had no video in it"
                break
            
            # Smart Session Recovery: remove completed episode
            from utils.config import save_config
            with config_lock:
                session = app_settings.get("unfinished_session")
                if session and "episodes" in session:
                    if ep in session["episodes"]:
                        session["episodes"].remove(ep)
                    if not session["episodes"]:
                        app_settings.pop("unfinished_session", None)
                    save_config()

            time.sleep(1)
            signals.remove_active_download.emit(ep)
            succeeded = True
            break
        elif not pause_event.is_set() and not ep_pause_events[ep].is_set() and not (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id) and not ep_cancel_events[ep].is_set():
            if not is_multi_conn_rejected:
                signals.update_active_download.emit(ep, "❌ Download Failed. Retrying...")
                time.sleep(min(3 * attempts, 30))   # backoff -- don't hammer the host
            
    if ep_cancel_events[ep].is_set() and not process_finished_normally:
        signals.remove_active_download.emit(ep)

    # Release this host's throttle slot (incremented before the thread was started).
    with host_lock:
        h = _host_of(url)
        if host_active.get(h):
            host_active[h] = max(0, host_active[h] - 1)

    stopped = (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id
               or ep_cancel_events[ep].is_set())
    if succeeded or stopped or on_failed is None:
        on_episode_completed()
    else:
        on_failed(ep)

def run_selenium_task(site_key, episodes_list, download_dir, headless, webhook_url, selected_sound, volume , concurrency, step_paths_override=None, ask_hd=False):
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC

    driver = None
    global CURRENT_TASK_ID
    CURRENT_TASK_ID += 1
    my_task_id = CURRENT_TASK_ID
    # Owned copy: episodes skipped while paused are removed from it, and every total
    # below (progress, history, the final status) then counts only what is kept.
    episodes_list = list(episodes_list)

    cancel_event.clear()
    pause_event.clear()
    ep_pause_events.clear()
    ep_cancel_events.clear()
    ep_aria2_processes.clear()
    link_failures.clear()
    failed_eps = []
    reasons = {}           # why each failed one did, for the history (core/run_outcome.py)
    landed = set()         # episodes whose video is in the folder
    task_started = False
    episode_temp_dirs = {} 
    
    # Auto mode tunes the number of parallel downloads from measured speed; manual
    # mode pins it to the user's value. Either way the throttle reads controller.limit.
    from core.concurrency import ConcurrencyController
    with config_lock:
        auto_concurrency = bool(app_settings.get("concurrency_auto", True))
    controller = ConcurrencyController(start=concurrency, enabled=auto_concurrency)
    signals.concurrency_changed.emit(controller.describe())
    with _run_lock:
        RUN_STATE.clear()
        RUN_STATE.update(task_id=my_task_id, episodes=episodes_list, started=set(),
                         headless=bool(headless), controller=controller)
        _PENDING_ADJUST.clear()
    active_engine_threads = []
    episodes_completed_count = 0

    def on_episode_completed():
        if (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id): return 
        
        nonlocal episodes_completed_count
        with progress_lock:
            episodes_completed_count += 1
            signals.update_progress.emit(episodes_completed_count, len(episodes_list))

    try:
        if site_key not in sites_data:
            signals.update_status.emit("Status: ❌ Invalid Profile.", "#e74c3c")
            # Every episode failed: the finish below then ends the run as failed.
            # It showed the success screen with nothing downloaded (2026-12-09).
            failed_eps = list(episodes_list)
            return
            
        task_started = True

        with config_lock:
            config = sites_data.get(site_key, {})
            
        # Also migrated here, not only at config load: a download can arrive with a
        # URL that load_config never saw -- a Discord command queued in the cloud
        # before the witanime move, or a temporary Watchlist profile.
        url_template = migrate_witanime_url(config.get("url", ""))
        # A caller can pin the click-flow for this run. Watchlist downloads use it to
        # force the built-in flow for supported sites, so a same-named profile with
        # hand-edited steps can't change how the episode is fetched. The profile in
        # sites_data is left untouched -- it belongs to the user.
        step_paths = step_paths_override or config.get("step_paths", {"Path 1": config.get("steps", [])})
        # FHD paths get HD twins, tried after every FHD path: an episode with no FHD
        # group, or whose FHD mirrors all fail, still downloads in HD.
        profile_path_names = set(step_paths)
        step_paths = with_hd_fallback(step_paths)
        hd_twins = {n for n in step_paths if n not in profile_path_names}
        # An episode only out in HD so far: Watchlist and Discord downloads (ask_hd)
        # ask whether to take it or wait for FHD; the rest take HD as above.
        from core import hd_choice
        with config_lock:
            hd_setting = hd_choice.saved(app_settings)
        run_choice = hd_choice.RunChoice(ask_hd, hd_setting, ask_user=signals.hd_choice_needed.emit)
        safe_site_name = safe_folder_name(site_key)

        profile_folder_path = os.path.join(download_dir, safe_site_name)
        os.makedirs(profile_folder_path, exist_ok=True)
        VIDEO_EXTENSIONS = _VIDEO_EXTENSIONS
        final_eps = set()      # episodes whose page says they are the last one

        def process_downloaded_episode(x, temp_dir):
            """Put the episode's video in the anime folder. False when there was none."""
            if not os.path.exists(temp_dir): return False
            import py7zr
            import rarfile
            # Point rarfile at the bundled unrar.exe (it is not on the system PATH).
            if os.path.exists(UNRAR_PATH):
                rarfile.UNRAR_TOOL = UNRAR_PATH
            try:
                current_timestamp = time.time()

                def place_video(src, ext):
                    """Move the episode's video into the anime folder under its final name."""
                    copy = 0
                    while True:
                        dst = os.path.join(profile_folder_path, episode_filename(
                            safe_site_name, x, ext, final=x in final_eps, copy=copy))
                        if not os.path.exists(dst):
                            break
                        copy += 1
                    shutil.move(src, dst)
                    landed.add(x)
                    try: os.utime(dst, (current_timestamp, current_timestamp))
                    except Exception as e: print(f"Error setting timestamp for Ep {x}: {e}")

                for item in os.listdir(temp_dir):
                    src_item = os.path.join(temp_dir, item)
                    
                    if os.path.isfile(src_item) and src_item.lower().endswith(('.zip', '.tar', '.gz', '.bz2', '.rar', '.7z')):
                        extract_temp = os.path.join(temp_dir, "extracted_junk")
                        os.makedirs(extract_temp, exist_ok=True)
                        try:
                            extract_success = False
                            for attempt in range(4):
                                try:
                                    if src_item.lower().endswith('.rar'):
                                        with rarfile.RarFile(src_item) as rf:
                                            rf.extractall(path=extract_temp)
                                    elif src_item.lower().endswith('.7z'):
                                        with py7zr.SevenZipFile(src_item, mode='r') as z:
                                            z.extractall(path=extract_temp)
                                    else:
                                        shutil.unpack_archive(src_item, extract_temp)
                                    extract_success = True
                                    break 
                                except Exception as zip_err:
                                    _log.info("Ep %s: the archive is locked, trying again in 2 s: %s", x, zip_err)
                                    time.sleep(2)
                                    
                            if not extract_success:
                                raise Exception("Episode File is corrupted or incomplete.")
                            
                            found_videos = []
                            for root, _, files in os.walk(extract_temp):
                                for f in files:
                                    if f.lower().endswith(VIDEO_EXTENSIONS):
                                        found_videos.append(os.path.join(root, f))
                            
                            if found_videos:
                                found_videos.sort(key=os.path.getsize, reverse=True)
                                main_video = found_videos[0]
                                place_video(main_video, os.path.splitext(main_video)[1])
                        except Exception as e:
                            _log.warning("Ep %s: unpacking the download failed: %s", x, e)
                            
                    elif os.path.isdir(src_item):
                        found_videos = []
                        for root, _, files in os.walk(src_item):
                            for f in files:
                                if f.lower().endswith(VIDEO_EXTENSIONS):
                                    found_videos.append(os.path.join(root, f))
                        if found_videos:
                            found_videos.sort(key=os.path.getsize, reverse=True)
                            main_video = found_videos[0]
                            place_video(main_video, os.path.splitext(main_video)[1])

                    elif os.path.isfile(src_item) and src_item.lower().endswith(VIDEO_EXTENSIONS):
                        place_video(src_item, os.path.splitext(item)[1])
                        
                shutil.rmtree(temp_dir)
            except Exception as e:
                _log.warning("Ep %s: placing the downloaded file failed: %s", x, e)
            return x in landed

        signals.update_status.emit("Status: Cleaning up...", "#f39c12")
        kill_stuck_chrome_processes()

        # Ads are suppressed by blocking their requests (see core.adblock) rather than
        # by installing an extension, which current Chrome no longer permits an app to
        # do unattended. Nothing to set up here, so downloads start straight away.
        driver = create_browser(download_dir, headless)
        wait = WebDriverWait(driver, 10)

        def apply_pending_adjustments():
            """Pick up skips and a browser-mode change from the paused screen.

            Only called where no browser tab is in use: before an episode's page
            is opened, and while waiting for a free download slot (the episode's
            tab is already closed then). The second spot matters -- on a long run
            the engine spends most of its time there, and a mode change used to
            wait for a slot to free up.
            """
            adj = _take_adjustments()
            skipped = apply_skips(episodes_list, adj.get("skip", ()))
            if skipped:
                _drop_from_session(skipped)
                signals.update_progress.emit(episodes_completed_count, len(episodes_list))
                signals.update_status.emit(
                    f"Status: Skipping episode{'s' if len(skipped) > 1 else ''} "
                    f"{compact_spec(skipped)}.", "#f39c12")
            if "headless" in adj and adj["headless"] != headless:
                signals.update_status.emit(
                    f"Status: Restarting the browser ({'hidden' if adj['headless'] else 'visible'})...",
                    "#f39c12")
                restart_browser(adj["headless"])

        def restart_browser(new_headless):
            nonlocal driver, wait, headless
            headless = new_headless
            with _run_lock:
                RUN_STATE["headless"] = headless
            try:
                driver.quit()
            except Exception:
                pass
            driver = create_browser(download_dir, headless)
            wait = WebDriverWait(driver, 10)

        total_episodes = len(episodes_list)
        signals.update_progress.emit(0, total_episodes)
        signals.run_source.emit({"source": "website"})

        # Work queue: every episode once, plus episodes whose download failed, which
        # come back to try their next server (aria2c_downloader's on_failed). A dead
        # link used to end the episode even when the page offered other servers.
        work = collections.deque(episodes_list)
        retry_q = collections.deque()      # appended from download threads
        exclude_paths = {}                 # ep -> paths whose download already failed
        set_aside = []                     # (when, ep): FHD not out yet, back to it then
        awaiting_answer = set()            # set aside until the FHD/HD question is answered
        waiting_shown = False

        while True:
            action, x = next_episode(retry_q, work,
                                     lambda: any(t.is_alive() for t in active_engine_threads),
                                     set_aside)
            if action == "done":
                break
            if action == "wait":
                # Nothing left to fetch, but a running download may still fail and
                # send its episode back here, or an episode waits for its FHD.
                if (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id): break
                if not waiting_shown and not set_aside:
                    signals.update_status.emit(
                        "Status: All downloads triggered! Waiting for files to finish...", "#f39c12")
                    waiting_shown = True
                time.sleep(1)
                continue
            waiting_shown = False
            if (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id): break
            if x in awaiting_answer:
                # Set aside until "HD now or wait for FHD?" is answered: while it
                # isn't, the episode needs the answer, not another load of its page.
                if run_choice.pending():
                    set_aside.append((time.time() + hd_choice.QUESTION_RECHECK_SECONDS, x))
                    continue
                awaiting_answer.discard(x)

            while pause_event.is_set() and not (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id):
                time.sleep(1)

            if (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id): break

            # Apply what was changed on the paused screen, between episodes.
            apply_pending_adjustments()
            if x not in episodes_list:
                continue                     # skipped while paused
            with _run_lock:
                RUN_STATE["started"].add(x)

            if len([t for t in active_engine_threads if t.is_alive()]) > 0:
                time.sleep(random.uniform(2.0, 4.0))

            path_success = False
            no_server_left = False
            was_set_aside = False
            why = ""                         # the last attempt's problem
            ep_temp_dir = os.path.join(tempfile.gettempdir(), f"AnimeDL_{safe_site_name}_Ep_{x}")
            os.makedirs(ep_temp_dir, exist_ok=True)
            episode_temp_dirs[x] = ep_temp_dir
            if exclude_paths.get(x):
                # Second try at this episode: drop the failed server's partial file,
                # or it would be picked up as the finished video.
                for leftover in os.listdir(ep_temp_dir):
                    try:
                        os.remove(os.path.join(ep_temp_dir, leftover))
                    except OSError:
                        pass
                signals.update_status.emit(
                    f"Status: Ep {x}: {', '.join(sorted(exclude_paths[x]))} failed — "
                    f"trying another server...", "#f39c12")
            
            url = url_template.replace("{x}", str(x))
            _log.info("Ep %s: opening %s", x, url)
            
            for attempt in range(3):
                if (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id) or path_success: break
                try:
                    signals.update_status.emit(f"Status: Loading {site_key} - Ep {x} (Attempt {attempt+1}/3)...", "#ffffff")
                    
                    driver.execute_script("window.open('');")
                    driver.switch_to.window(driver.window_handles[-1])
                    driver.execute_cdp_cmd("Page.setDownloadBehavior", {"behavior": "allow", "downloadPath": ep_temp_dir})
                    
                    try:
                        driver.get(url)
                    except Exception as nav_e:
                        msg = str(nav_e).lower()
                        if any(k in msg for k in ("err_connection_reset", "err_connection_closed", "err_timed_out", "err_network_changed")):
                            time.sleep(1)
                            driver.get(url)
                        else:
                            raise
                    time.sleep(3)

                    # A site may serve this episode under a different URL slug (an
                    # انمي- prefix, or a "final episode" suffix). If the primary URL
                    # is a not-found page, retry the known alternate forms.
                    if is_page_not_found(driver):
                        for alt_url in episode_url_variants(url):
                            driver.get(alt_url)
                            time.sleep(2)
                            if not is_page_not_found(driver):
                                break
                        else:
                            why = "the website has no page for it"

                    # Dynamic Captcha Solver Integration
                    try:
                        solve_captcha_if_present(driver, driver.current_url)
                    except Exception as captcha_err:
                        _log.warning("Captcha solving failed: %s", captcha_err)

                    # witanime answers the hidden browser with its "session expired,
                    # reload the page" screen and leaves out the player and the
                    # download section, so every server then failed blind. Carry on
                    # in a visible browser, which it serves normally.
                    if is_session_expired_page(driver):
                        if headless:
                            signals.update_status.emit(
                                f"Status: {site_key} doesn't show downloads to the hidden "
                                "browser. Continuing with a visible one...", "#f39c12")
                            restart_browser(False)
                            why = "the website didn't show its downloads"
                            continue          # next attempt opens the episode afresh
                        driver.refresh()
                        time.sleep(3)

                    # Only try the mirrors this episode actually has, in the profile's
                    # priority order. A missing one used to cost ~20 s of waiting for
                    # a button that was never going to appear.
                    to_try, found = available_paths(driver, step_paths, fallback_only=hd_twins)
                    to_try, found, retry_at = hd_choice.settle(
                        run_choice, site_key, x, to_try, found, hd_twins,
                        stop=lambda: cancel_event.is_set() or CURRENT_TASK_ID != my_task_id,
                        status=lambda text, color: signals.update_status.emit(f"Status: {text}", color))
                    if retry_at is not None:
                        # FHD not out yet (or the question is open): back to this
                        # episode later; the others carry on meanwhile.
                        set_aside.append((retry_at, x))
                        if run_choice.pending():
                            awaiting_answer.add(x)
                        was_set_aside = True
                        break
                    if is_final_episode_page(driver):
                        final_eps.add(x)
                    tried = exclude_paths.get(x)
                    if tried:
                        to_try = [p for p in to_try if p not in tried]
                        if not to_try:
                            no_server_left = True
                            break
                    skipped = [n for n, v in found.items() if v is False and n not in to_try]
                    if skipped:
                        signals.update_status.emit(
                            f"Status: Ep {x} offers {', '.join(to_try)} "
                            f"(skipping {', '.join(skipped)})", "#ffffff")
                    if os.environ.get("AED_DEBUG_LOG"):
                        _debug_log("PATHS", episode=x, found=found, trying=to_try)

                    # Where every path starts from; see return_to_episode.
                    episode_handle = driver.current_window_handle
                    episode_url = driver.current_url
                    keep_handles = set(driver.window_handles) - {episode_handle}

                    for path_idx, path_name in enumerate(to_try):
                        steps = step_paths.get(path_name) or []
                        if (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id) or path_success: break
                        if not steps: continue
                        if path_idx and not return_to_episode(driver, episode_handle,
                                                              episode_url, keep_handles):
                            break             # episode tab lost: the next attempt reopens it

                        signals.update_status.emit(f"Status: [{path_name}] Executing...", "#ffffff")
                        path_failed = False
                        found_data = None

                        for step_idx, step in enumerate(steps):
                            if (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id): break

                            while pause_event.is_set() and not (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id):
                                time.sleep(1)
                            if (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id): break

                            raw_xpath = step.get("xpath", "").strip()
                            js_script = step.get("script", "").strip()
                            delay = float(step.get("delay", 0.0))
                            
                            if js_script:
                                signals.update_status.emit(f"Status: [{path_name}] Executing Script Step {step_idx + 1}...", "#ffffff")
                                try:
                                    res = driver.execute_script(js_script)
                                    if res and isinstance(res, str) and res.startswith("http"):
                                        page_url = driver.current_url
                                        if script_url_allowed(res, path_name):
                                            found_data = json.dumps({"url": res, "filename": f"Episode_{x}.mp4", "referer": page_url})
                                            break
                                        signals.update_status.emit(
                                            f"Status: [{path_name}] Ignored a script link to "
                                            f"{_host_of(res) or 'an unknown site'} -- not this path's host.",
                                            "#e74c3c")
                                except Exception:
                                    pass
                                
                                slept = 0
                                while slept < delay:
                                    while pause_event.is_set() and not (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id): 
                                        time.sleep(1)
                                    if (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id): break
                                    time.sleep(0.5)
                                    slept += 0.5
                                continue

                            if not raw_xpath: continue
                            
                            xpath = parse_smart_xpath(raw_xpath)
                            signals.update_status.emit(f"Status: [{path_name}] Clicking Step {step_idx + 1}...", "#ffffff")
                            
                            xpaths_to_try = [xpath, xpath.replace("text()", "@value")]
                            if step_idx == 0 and "#" in raw_xpath:
                                # Same button, matched on the anchor's whole string value
                                # instead of a bare text node, for layouts that wrap the
                                # label in an extra element. The previous fallback here
                                # matched *any* anchor in the download list, so when the
                                # real button was slow to appear it happily opened a
                                # different host than the one this path is for.
                                label = raw_xpath.split("#", 1)[0].strip().lower().replace("'", "")
                                if label:
                                    xpaths_to_try.append(
                                        "//a[contains(@class,'download-link')]"
                                        "[contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ',"
                                        f" 'abcdefghijklmnopqrstuvwxyz'), '{label}')]")

                            btn = None
                            for xp in xpaths_to_try:
                                try: 
                                    btn = wait.until(EC.presence_of_element_located((By.XPATH, xp)))
                                    break
                                except Exception: pass
                            
                            if not btn: 
                                path_failed = True
                                why = why or f"{path_name}'s button wasn't on its page"
                                signals.update_status.emit(f"Status: ❌ Could not find button for Step {step_idx + 1}", "#e74c3c")
                                break 

                            # Recorded per click so the tabs this click opened can be
                            # told apart individually, not just counted.
                            before_handles = list(driver.window_handles)

                            if os.environ.get("AED_DEBUG_LOG"):
                                try:
                                    info = driver.execute_script(
                                        "const e = arguments[0], a = e.closest('a');"
                                        "return {tag: e.tagName, text: (e.textContent||'').trim().slice(0,60),"
                                        " anchorClass: a ? (a.className||'').toString() : '(no anchor)',"
                                        " href: a ? (a.getAttribute('href')||'') : '',"
                                        " onclick: a ? (a.getAttribute('onclick')||'') : '',"
                                        " dataIndex: a ? (a.getAttribute('data-index')||'') : ''};", btn)
                                except Exception:
                                    info = {}
                                _debug_log("CLICK", path=path_name, step=step_idx + 1,
                                           episode=x, xpath=xpath[:160], element=info,
                                           page=driver.current_url[:160])

                            try:
                                driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", btn)
                                time.sleep(0.5)
                                # ALWAYS use JS click first to bypass invisible ad overlays!
                                driver.execute_script("arguments[0].click();", btn)
                            except Exception:
                                try:
                                    driver.execute_script("arguments[0].click();", btn)
                                except Exception:
                                    path_failed = True
                                    why = why or f"{path_name}'s button didn't work"
                                    signals.update_status.emit(f"Status: ❌ Failed to click Step {step_idx + 1}", "#e74c3c")
                                    break
                            
                            slept = 0
                            while slept < delay:
                                while pause_event.is_set() and not (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id): 
                                    time.sleep(1)
                                if (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id): break
                                if len(driver.window_handles) > len(before_handles):
                                    break
                                time.sleep(0.5)
                                slept += 0.5

                            new_handles = [h for h in driver.window_handles
                                           if h not in before_handles]
                            if new_handles:
                                # One click can open more than one tab: the file, plus
                                # whatever popunder or interstitial the page threw up.
                                # Every new tab is examined and the one belonging to this
                                # path is kept. Judging only the newest tab meant an ad
                                # arriving last condemned the whole path, throwing away a
                                # perfectly good download tab that opened beside it.
                                #
                                # Explicit host matches win. A tab still on about:blank
                                # is mid-redirect and matches everything, so it is only
                                # accepted when nothing resolved -- otherwise a blank ad
                                # tab could be preferred over the real file.
                                if os.environ.get("AED_DEBUG_LOG"):
                                    # Logged before selection so every tab the click
                                    # opened is recorded, not just the one kept.
                                    for idx, handle in enumerate(new_handles):
                                        try:
                                            driver.switch_to.window(handle)
                                            _debug_log(f"NEW TAB {idx + 1}/{len(new_handles)}",
                                                       path=path_name, episode=x,
                                                       url=driver.current_url[:200],
                                                       matches=tab_matches_path(driver.current_url, path_name),
                                                       nav=_nav_info(driver))
                                        except Exception:
                                            pass

                                keeper = None
                                for handle in new_handles:
                                    try:
                                        driver.switch_to.window(handle)
                                    except Exception:
                                        continue
                                    # Not `url`: that is the episode page, which a later
                                    # attempt reloads -- overwriting it sent attempts 2
                                    # and 3 to the host/ad tab instead.
                                    tab_url = driver.current_url
                                    if _host_of(tab_url) and tab_matches_path(tab_url, path_name):
                                        keeper = handle
                                        break

                                if keeper is None:
                                    for handle in reversed(new_handles):
                                        try:
                                            driver.switch_to.window(handle)
                                        except Exception:
                                            continue
                                        if not _host_of(driver.current_url):
                                            keeper = handle
                                            break

                                if keeper is None:
                                    landed = ""
                                    try:
                                        driver.switch_to.window(new_handles[-1])
                                        landed = _host_of(driver.current_url)
                                    except Exception:
                                        pass
                                    signals.update_status.emit(
                                        f"Status: ⚠️ [{path_name}] led to {landed or 'an unknown page'}, "
                                        f"not the file. Trying another mirror...", "#f39c12")

                                # Close every other tab this click opened, so an ad can
                                # neither be downloaded from nor pile up across episodes.
                                for handle in new_handles:
                                    if handle == keeper:
                                        continue
                                    try:
                                        driver.execute_cdp_cmd("Target.closeTarget", {"targetId": handle})
                                    except Exception:
                                        try:
                                            driver.switch_to.window(handle)
                                            driver.close()
                                        except Exception:
                                            pass

                                try:
                                    driver.switch_to.window(keeper or driver.window_handles[0])
                                except Exception:
                                    pass

                                if keeper is None:
                                    path_failed = True
                                    break

                                driver.execute_cdp_cmd("Page.setDownloadBehavior",
                                                       {"behavior": "allow", "downloadPath": ep_temp_dir})

                                # A new tab that lands on a Google Drive file-preview
                                # page (e.g. animerco's /links redirect) can't be
                                # downloaded from /view -- rewrite it to the direct
                                # download URL so the large-file "Download anyway"
                                # confirm shows and the file can be intercepted.
                                rewrite_gdrive_to_direct_download(driver, ep_temp_dir)

                                # Dynamic Captcha Solver Integration for tab switch
                                try:
                                    solve_captcha_if_present(driver, driver.current_url)
                                except Exception as captcha_err:
                                    _log.warning("Captcha solving failed on a new tab: %s", captcha_err)
                        
                        if not path_failed and not found_data:
                            signals.update_status.emit(f"Status: Intercepting Ep {x} (Waiting up to 35s)...", "#f39c12")
                            
                            driver.execute_script("window.open('');")
                            driver.switch_to.window(driver.window_handles[-1])
                            driver.get('chrome://downloads')
                            
                            wait_timer = 0
                            
                            while wait_timer < 35 and not (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id):
                                while pause_event.is_set() and not (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id): 
                                    time.sleep(1)
                                if (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id): break

                                js_intercept = """
                                    const manager = document.querySelector('downloads-manager');
                                    if (!manager) return null;

                                    let targetData = null;
                                    let cancelBtn = null;

                                    try {
                                        const list = manager.shadowRoot.querySelector('#downloadsList');
                                        if (list) {
                                            const items = list.querySelectorAll('downloads-item');
                                            for (let item of items) {
                                                const shadow = item.shadowRoot;
                                                if (shadow) {
                                                    const btn = shadow.querySelector('#cancel');
                                                    if (btn && !btn.hidden && item.data) {
                                                        targetData = item.data;
                                                        cancelBtn = btn;
                                                        break;
                                                    }
                                                }
                                            }
                                        }
                                    } catch(e) {}

                                    if (!targetData && manager.items) {
                                        for (let item of manager.items) {
                                            if (item.state === 'IN_PROGRESS') {
                                                targetData = item;
                                                break;
                                            }
                                        }
                                    }

                                    if (targetData) {
                                        let dl_url = targetData.url || targetData.finalUrl || targetData.originalUrl;
                                        if (!dl_url) return null; 
                                        if (dl_url.startsWith('blob:')) return "BLOB";
                                        
                                        let fname = targetData.fileName || targetData.filePath || 'episode.mp4';
                                        fname = fname.split('\\\\').pop().split('/').pop();
                                        
                                        try {
                                            if (cancelBtn) {
                                                cancelBtn.click(); 
                                            } else if (manager.shadowRoot) {
                                                manager.shadowRoot.querySelector('#downloadsList').cancelDownload(targetData.id);
                                            }
                                        } catch(e) {}
                                        
                                        return JSON.stringify({url: dl_url, filename: fname});
                                    }
                                    return null;
                                """

                                dl_buttons = driver.find_elements(By.XPATH, "//*[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'download')]")
                                for btn in dl_buttons:
                                    try:
                                        if btn.is_displayed():
                                            driver.execute_script("arguments[0].click();", btn)
                                            time.sleep(1)
                                    except: pass

                                res = driver.execute_script(js_intercept)
                                if res:
                                    found_data = res
                                    break
                                time.sleep(1)
                                wait_timer += 1
                            
                        if found_data and found_data != "BLOB":
                            signals.update_status.emit(f"Status: ✅ Locked onto Ep {x}! Pre-fetched download details.", "#2ecc71")                                
                            signals.add_active_download.emit(x)
                            data_obj = json.loads(found_data)
                            dl_url = data_obj['url']
                            dl_fname = data_obj['filename']
                            dl_referer = data_obj.get('referer')
                            cookies = get_download_cookies(driver, dl_url)
                            ua = driver.execute_script("return navigator.userAgent;")
                            
                            # Close the successfully intercepted tab immediately to free up system memory
                            if len(driver.window_handles) > 1:
                                try:
                                    driver.close()
                                    driver.switch_to.window(driver.window_handles[0])
                                except: pass
                            
                            # Throttle: wait until an overall slot is free AND the
                            # download's host is under its per-host cap.
                            dl_host = _host_of(dl_url)
                            while not (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id):
                                previous_limit = controller.limit
                                limit = controller.evaluate()   # acts once per window
                                if limit != previous_limit:
                                    signals.concurrency_changed.emit(controller.describe())
                                alive = len([t for t in active_engine_threads if t.is_alive()])
                                with host_lock:
                                    host_n = host_active.get(dl_host, 0)
                                if alive < limit and host_n < PER_HOST_MAX:
                                    break
                                signals.update_active_download.emit(
                                    x, f"⏳ Queued ({alive}/{limit} downloading)...")
                                if not pause_event.is_set():
                                    apply_pending_adjustments()
                                time.sleep(1)

                            if (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id):
                                break

                            with host_lock:
                                host_active[dl_host] = host_active.get(dl_host, 0) + 1

                            signals.update_status.emit(f"Status: ▶ Starting download for Ep {x}...", "#2ecc71")

                            def requeue(ep, failed_path=path_name):
                                # Runs on the download thread; deque appends are atomic.
                                exclude_paths.setdefault(ep, set()).add(failed_path)
                                retry_q.append(ep)

                            t = threading.Thread(target=aria2c_downloader,
                                                 args=(x, dl_url, dl_fname, cookies, ua, ep_temp_dir, cancel_event, on_episode_completed, process_downloaded_episode, my_task_id, controller, dl_referer, requeue))
                            t.start()
                            active_engine_threads.append(t)
                            path_success = True
                            break
                        elif found_data == "BLOB":
                            path_failed = True
                            why = why or "the website only plays it, with no file to download"
                            signals.update_status.emit("Status: ❌ Video is streaming, not a direct file.", "#e74c3c")
                            break
                        else:
                            # A step that already failed has reported its own reason
                            # (missing button, ad redirect); don't overwrite it.
                            if not path_failed:
                                signals.update_status.emit("Status: ❌ Download never started on the webpage.", "#e74c3c")
                                why = why or "the download never started on the website"
                            path_failed = True
                                
                    if not path_success: raise Exception("Interception failed")
                    
                except Exception as attempt_error:
                    if str(attempt_error) != "Interception failed":
                        why = page_problem(attempt_error)
                        _log.warning("Ep %s, attempt %d: %s", x, attempt + 1,
                                     str(attempt_error).split("\n")[0] or type(attempt_error).__name__)
                    signals.update_status.emit("Status: ⚠️ Attempt failed, retrying...", "#e74c3c")
                    if len(driver.window_handles) > 1:
                        driver.close()
                        driver.switch_to.window(driver.window_handles[0])
                    time.sleep(2)

            if not path_success and not was_set_aside:
                failed_eps.append(x)
                if no_server_left:
                    why = f"every server failed ({', '.join(sorted(exclude_paths.get(x, ())))})"
                    if link_failures.get(x):
                        why += f", the last one because {link_failures[x]}"
                reasons[x] = why or "the website offered no download that works"
                _log.warning("%s Ep %s failed: %s", site_key, x, reasons[x])
                # A retried episode still has the card from its failed download;
                # without this it stayed in Active Tasks as if still running.
                signals.remove_active_download.emit(x)
                if no_server_left:
                    signals.update_status.emit(
                        f"Status: ❌ Ep {x}: every server on its page failed "
                        f"({', '.join(sorted(exclude_paths.get(x, ())))}).", "#e74c3c")
                else:
                    signals.update_status.emit(f"Status: ❌ Failed to grab Episode {x} after 3 retries.", "#e74c3c")

            # Close every tab this episode opened (episode page, ad/redirect tabs,
            # chrome://downloads) and keep only the base tab, so Chrome tabs don't
            # accumulate across episodes. aria2c downloads run independently of these.
            try:
                handles = driver.window_handles
                base = handles[0]
                for h in handles[1:]:
                    try:
                        driver.execute_cdp_cmd("Target.closeTarget", {"targetId": h})
                    except Exception:
                        try:
                            driver.switch_to.window(h)
                            driver.close()
                        except Exception:
                            pass
                driver.switch_to.window(base)
            except Exception:
                pass

        if not (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id):
            signals.update_status.emit("Status: All downloads triggered! Waiting for files to finish...", "#f39c12")
            signals.update_buttons.emit(False, True, False)
            
            while len([t for t in active_engine_threads if t.is_alive()]) > 0 and not (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id):
                time.sleep(1)
                
            if not (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id):
                cancelled_count = sum(1 for ep in episodes_list if ep_cancel_events.get(ep) and ep_cancel_events[ep].is_set())
                
                if len(failed_eps) + cancelled_count == len(episodes_list):
                    signals.update_status.emit("Status: ❌ All episodes failed or were cancelled.", "#e74c3c")
                else:
                    signals.update_status.emit("Status: 🎉 All files downloaded and extracted successfully!", "#2ecc71")
                    
                    def send_webhook_alert():
                        if webhook_url:
                            msg_text = f"🎉Successfully finished downloading episodes for {site_key}🎉"
                            if len(failed_eps) > 1: msg_text += f"\n⚠️ Note: {len(failed_eps)} episodes failed to download."
                            elif len(failed_eps) == 1: msg_text += f"\n⚠️ Note: {len(failed_eps)} episode failed to download."
                            data = {"content": msg_text}
                            headers = {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"}
                            req = urllib.request.Request(webhook_url, data=json.dumps(data).encode(), headers=headers)
                            try: urllib.request.urlopen(req, timeout=5)
                            except Exception: pass
                    
                    threading.Thread(target=send_webhook_alert, daemon=True).start()
                    
                    try:
                        if selected_sound and os.path.exists(selected_sound):
                            vol = volume * 10 
                            mci_path = selected_sound.replace("\\", "/")
                            ctypes.windll.winmm.mciSendStringW('close custom_audio', None, 0, None)
                            # Always open via mpegvideo so "setaudio volume" works;
                            # the waveaudio device rejects it, ignoring the volume for .wav.
                            ctypes.windll.winmm.mciSendStringW(f'open "{mci_path}" type mpegvideo alias custom_audio', None, 0, None)
                            ctypes.windll.winmm.mciSendStringW(f'setaudio custom_audio volume to {vol}', None, 0, None)
                            ctypes.windll.winmm.mciSendStringW('play custom_audio', None, 0, None)
                    except Exception: pass
            
    except Exception as run_error:
        signals.update_status.emit("Status: ❌ The download stopped on an unexpected error. What happened is in app.log (Settings > Help).", "#e74c3c")
        _log.exception("The download run stopped on an unexpected error")
        # What isn't in the folder failed. It counted as downloaded: a browser that
        # couldn't start was kept as "Completed successfully" (2026-12-23).
        from_browser = type(run_error).__module__.startswith("selenium")
        for ep in episodes_list:
            if ep not in landed and ep not in failed_eps and ep not in cancelled_episodes(episodes_list):
                failed_eps.append(ep)
                reasons[ep] = (UNEXPECTED if not from_browser else "the app's browser couldn't start"
                               if driver is None else page_problem(run_error))
                signals.remove_active_download.emit(ep)

    finally:
        if driver:
            try: driver.quit()
            except: pass
        with _run_lock:
            if RUN_STATE.get("task_id") == my_task_id:
                RUN_STATE.clear()
                _PENDING_ADJUST.clear()

        if task_started:
            status, notes = outcome(episodes_list, failed_eps, cancelled_episodes(episodes_list), reasons,
                                    stopped=cancel_event.is_set() or CURRENT_TASK_ID != my_task_id)
            # Compact the episode list back into a spec ("1-5, 8-12") so History is
            # accurate and Re-download reproduces gapped selections exactly.
            def _compact_spec(nums):
                nums = sorted(set(nums))
                out, i = [], 0
                while i < len(nums):
                    j = i
                    while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
                        j += 1
                    out.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
                    i = j + 1
                return ", ".join(out)
            eps_str = _compact_spec(episodes_list) if episodes_list else ""
            log_history(site_key, eps_str, status, notes)
            if status in ("Success", "Partial"):
                # Note which site each finished episode came from (Library details
                # and a hidden note in the anime's folder).
                try:
                    from utils.watch_later import record_sources
                    done = [ep for ep in episodes_list if ep not in failed_eps
                            and not (ep_cancel_events.get(ep) and ep_cancel_events[ep].is_set())]
                    # The site's "last episode" mark (the "(Final)" file): the
                    # Library knows the season is over (wl.is_finished).
                    finals = [ep for ep in done if ep in locals().get("final_eps", set())]
                    record_sources(site_key, done, locals().get("url_template", ""),
                                   os.path.join(download_dir, safe_folder_name(site_key)),
                                   final=max(finals) if finals else None)
                except Exception:
                    _log.exception("Couldn't record where the episodes came from")
                # The website can have the wrong video up too: looked at in the
                # background (core/episode_check.py), after the torrents' turn.
                try:
                    from core import episode_check
                    episode_check.wait_for_site(site_key, done, os.path.join(download_dir, safe_folder_name(site_key)))
                except Exception:
                    _log.exception("Couldn't queue the episodes for the picture check")
                # New episodes: find their openings/endings in the background.
                try:
                    from utils.skip_times import queue_folder
                    queue_folder(os.path.join(download_dir, safe_folder_name(site_key)))
                except Exception:
                    _log.exception("Couldn't queue the folder for opening and ending times")

        # A run another one has replaced says nothing more: the page is that one's.
        if CURRENT_TASK_ID == my_task_id:
            if cancel_event.is_set():
                signals.update_status.emit("Status: ❌ Download Cancelled.", "#e74c3c")
            signals.update_buttons.emit(True, False, True)
            finish_event.clear()
        
        # Only emit task_finished (which triggers the Success Screen) if at least one episode actually succeeded!
        cancelled_count = sum(1 for ep in episodes_list if ep_cancel_events.get(ep) and ep_cancel_events[ep].is_set())
        if task_started and not (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id):
            # episodes_list already excludes episodes skipped while paused.
            signals.run_report.emit({"profile": site_key, "episodes": list(episodes_list),
                                     "failed": sorted(set(failed_eps)),
                                     "cancelled": cancelled_episodes(episodes_list)})
        if not (cancel_event.is_set() or CURRENT_TASK_ID != my_task_id) and (len(failed_eps) + cancelled_count < len(episodes_list)):
            signals.task_finished.emit(failed_eps)
        else:
            # If all were cancelled or failed, wait 2 seconds so the user can read the error/cancellation message,
            # then auto-hide the tab safely (only if this task wasn't interrupted by a new one).
            time.sleep(2)
            if CURRENT_TASK_ID == my_task_id:
                signals.task_cancelled.emit()