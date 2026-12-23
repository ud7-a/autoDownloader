import os
import json
import sys
import threading
import time
from utils import secret_store
from utils.app_log import get as _get_log

_log = _get_log(__name__)          # app.log (utils/app_log.py)

# --- GLOBAL CONSTANTS ---
# Everything the app persists lives under APP_DIR. Setting AED_APP_DIR before import
# redirects ALL of it (config, history DB, browser profile, tools) somewhere else --
# tests point it at a temp folder so they can never read or overwrite real user data.
DEFAULT_APP_DIR = r"C:\Auto Episodes Downloader"
APP_DIR = os.environ.get("AED_APP_DIR") or DEFAULT_APP_DIR
IS_ISOLATED = APP_DIR != DEFAULT_APP_DIR
CONFIG_FILE = os.path.join(APP_DIR, "sites_config.json")
PROFILE_DIR = os.path.join(APP_DIR, "SeleniumProfile")
DB_FILE = os.path.join(APP_DIR, "download_history.db")
UNRAR_PATH = os.path.join(APP_DIR, "unrar.exe")
ARIA2C_PATH = os.path.join(APP_DIR, "aria2c.exe")
ALASS_PATH = os.path.join(APP_DIR, "alass-cli.exe")
APP_VERSION = "6.0.1"
DEFAULT_CLOUD_SERVICE_URL = "https://aed-notification-service.onrender.com"

# --- GLOBAL LOCKS ---
config_lock = threading.RLock()
progress_lock = threading.RLock()

# --- GLOBAL STATE ---
sites_data = {}
app_settings = {
    "download_dir": os.path.join(os.environ.get('USERPROFILE', ''), "Downloads"),
    "headless": True,
    "discord_webhook": "",
    "last_profile": "",
    "custom_sounds": [],    
    "selected_sound": "",   
    "volume": 100,
    "window_width": 1100,
    "window_height": 800,
    "window_x": -1,
    "window_y": -1,
    "window_maximized": False,
    "unfinished_session": None,
    "captcha_provider": "Disabled",
    "captcha_api_key": "",
    # Auto-tune how many episodes download at once from measured speed; the
    # "concurrency" value above stays as the manual setting and the starting point.
    "concurrency_auto": True,
    "concurrency": 3,
    # Ids of one-time profile migrations already applied (see _PROFILE_MIGRATIONS).
    "migrations_done": [],
    # Websites (core/site_health.site_key) whose servers were changed on the Website
    # downloads page: a new show there gets that list instead of the app's own.
    "changed_sites": [],
    # Windows notifications for finished downloads and new episodes (ui/notifier.py).
    "windows_notifications": True,
    # Anime news: notify when a season is announced, dated or starts (ui/news_tab.py).
    # Every setting must be listed here: load_config reads back only these keys.
    "news_notify": True,
    # The version whose "What's new" was last shown (ui/whats_new.py); "" until then.
    "whats_new_seen": "",
    # The version the user chose not to update to (core/updater.py); "" for none.
    "skipped_update": "",
    # The version that didn't open on this PC: offered only when asked (core/updater.py).
    "failed_update": "",
    # Settings > Appearance: the page background ("#rrggbb"); "" is the default.
    "background_color": "",
    # Settings > Appearance: the accent ("#rrggbb"); "" is the default pink.
    "accent_color": "",
    # A Watchlist or Discord download whose episode is only out in HD so far:
    # "ask", "hd" (download HD now) or "wait" (for FHD). See core/hd_choice.py.
    "hd_fallback_choice": "ask",
    # Where episodes come from -- one choice (Settings > Downloads), kept in both
    # keys: "torrent" (Nyaa / Torrentio / SeaDex first, core/torrent.py, the site
    # for any episode no torrent has) or "site". Torrent episodes without an
    # Arabic track get a subtitle from SubDL, or machine-translated
    # (utils/arabic_subs.py).
    "download_source": "torrent",
    # "choose" (pick the release from a list on Start) or a resolution ("1080p").
    "torrent_quality": "choose",
    # The release picked last ({"res", "group", "codec"}): what Watchlist downloads
    # and the next episodes look for while torrent_quality is "choose".
    "torrent_pick": None,
    # Bytes per second of the last finished torrents (core/torrent_engine.note_speed):
    # the release picker's "About 25 min".
    "torrent_speeds": [],
    # The same per internet connection, and how each release did there
    # (core/torrent_speed.py): {connection: {"speeds": [...], "seen": [...]}}.
    "torrent_networks": {},
    # Watchlist and Discord downloads: "torrent" (Nyaa first, the site for any
    # episode it doesn't have) or "site".
    "watchlist_source": "torrent",
    # Two or three pictures of each new episode are looked up on trace.moe, to be
    # sure it's the right one (core/episode_check.py).
    "picture_check": True,
    "subdl_api_key": "",
    "deepl_api_key": "",
    # Google AI Studio key (free): Gemini translates an episode's English
    # subtitles when SubDL has no Arabic yet; without it, the episode waits.
    "gemini_api_key": "",
    # When SubDL has no Arabic subtitles yet: "auto" (translate the English ones
    # with Gemini, when its key is set) or "off" (wait for SubDL). "google",
    # from before Google Translate was removed, counts as "auto".
    "machine_translation": "auto",
    # Followed anime for the new-episode watcher. Each entry:
    # {"title", "url", "domain", "seen_max", "latest_template", "latest_max", "checked"}
    "watchlist": [],
    # Cloud notification service (notifies via Discord when PC is off)
    "cloud_notify_enabled": False,
    "cloud_service_url": DEFAULT_CLOUD_SERVICE_URL,
    "cloud_subscriber_id": "",
    "cloud_token": "",
    # The Library / Continue watching keyboard shortcuts (utils/shortcut.py): the
    # keys, and what each Start-menu shortcut launches. Without these listed, the
    # start-up check (shortcut.health) found no launch target on every start and
    # wrote both shortcuts again, and the keys did nothing while Windows took them up.
    "library_hotkey": "",
    "library_hotkey_target": "",
    "play_next_hotkey": "",
    "play_next_hotkey_target": "",
    # Library > Free up space (utils/storage.py): how many watched episodes to keep
    # (0: off), and whether the others skip the Recycle Bin.
    "cleanup_keep": 0,
    "cleanup_permanent": False,
    # Episodes open in mpv.net (utils/mpvnet.py), and when its update was last looked for.
    "play_in_mpvnet": True,
    "mpvnet_update_checked": 0,
    # Downloads with episodes that failed, until seen on Active Tasks: the PC may
    # be shut down when the queue ends (ui/when_done.py).
    "failed_downloads": [],
    # Downloads waiting behind the running one (ui/download_queue.py), kept so a
    # close or crash doesn't lose them: the resume prompt offers them again.
    "download_queue": [],
    # Windows Defender scans the app's folder: nothing left to undo (utils/defender.py).
    "defender_scans_folder": False,
}

# The keys (secret_store.SETTINGS) are encrypted on disk and cleartext in memory.
_sealed = {}        # {key: (cleartext, as saved)}, so a save encrypts only what changed
_unreadable = {}    # {key: as saved} encrypted by another Windows account or PC


def _open_secrets(saved):
    """Put the saved keys in app_settings as cleartext. True when one isn't
    encrypted on disk yet."""
    old = False
    _sealed.clear()
    _unreadable.clear()
    for key in secret_store.SETTINGS:
        stored = saved.get(key)
        if not stored or not isinstance(stored, str):
            continue
        try:
            app_settings[key] = secret_store.open_setting(key, stored)
        except secret_store.Unreadable as e:
            # Left as it is on disk: it still opens for whoever saved it.
            _log.warning("The saved %s belongs to another Windows account or PC: enter it again (%s)", key, e)
            app_settings[key], _unreadable[key] = "", stored
            continue
        if secret_store.is_sealed(stored):
            _sealed[key] = (app_settings[key], stored)
        else:
            old = True
    return old


def _seal_secrets(settings):
    for key in secret_store.SETTINGS:
        text = settings.get(key)
        if not text:
            if key in _unreadable:
                settings[key] = _unreadable[key]
            continue
        if _sealed.get(key, ("",))[0] != text:
            _sealed[key] = (text, secret_store.seal(text))
        settings[key] = _sealed[key][1]

def migrate_witanime_url(url):
    """Rewrite a pre-move witanime URL to the current site.

    witanime moved from witanime.life/.net to witanime.site and changed its episode
    URLs at the same time:
        old  https://witanime.life/episode/<slug>-الحلقة-<n or {x}>/
        new  https://witanime.site/watch/<slug>/<n or {x}>
    Swapping the host alone is not enough: the old /episode/ path does not exist on
    the new site, and the old host now fails its TLS handshake, so the engine never
    even sees a "not found" page that would trigger its URL fallbacks. Profiles,
    Watchlist templates and cloud commands saved before the move all carry the old
    form. Anything else (movies, /anime/ pages) gets the host swap only.
    """
    import re
    from urllib.parse import unquote
    if not url or "witanime" not in url.lower():
        return url
    m = re.match(r"^https?://(?:www\.)?witanime\.[a-z]+/episode/(.+?)-الحلقة-(\{x\}|\d+)/?$",
                 unquote(url).strip(), re.I)
    if m:
        return f"https://witanime.site/watch/{m.group(1)}/{m.group(2)}"
    return re.sub(r"(https?://)(?:www\.)?witanime\.(?!site\b)[a-z]+", r"\1witanime.site",
                  url, flags=re.I)


def _add_witanime_mp4upload():
    """Give existing witanime profiles the built-in "FHD - mp4upload" path."""
    import copy
    from core.site_flows import DEFAULT_SITE_FLOWS
    flow = DEFAULT_SITE_FLOWS.get("witanime.site", {}).get("step_paths", {}).get("FHD - mp4upload")
    if not flow:
        return
    for site_config in sites_data.values():
        paths = site_config.get("step_paths") if isinstance(site_config, dict) else None
        # A profile without its own path list uses the built-in flow already.
        if (isinstance(paths, dict) and "witanime.site" in site_config.get("url", "")
                and "FHD - mp4upload" not in paths):
            paths["FHD - mp4upload"] = copy.deepcopy(flow)   # same copy Search uses


def _add_witanime_wahmi():
    """Give existing witanime profiles the built-in "FHD - wahmi" path."""
    import copy
    from core.site_flows import DEFAULT_SITE_FLOWS
    flow = DEFAULT_SITE_FLOWS.get("witanime.site", {}).get("step_paths", {}).get("FHD - wahmi")
    if not flow:
        return
    for site_config in sites_data.values():
        paths = site_config.get("step_paths") if isinstance(site_config, dict) else None
        if (isinstance(paths, dict) and "witanime.site" in site_config.get("url", "")
                and "FHD - wahmi" not in paths):
            paths["FHD - wahmi"] = copy.deepcopy(flow)


def update_profile_flow(site_config, domain):
    """Move a profile to the current built-in flow of `domain` if it still holds a
    flow the app shipped before (core/site_flows.RETIRED_FLOWS), or the current one
    with stray spaces -- i.e. its user never edited it. Compared ignoring spaces
    around xpaths, scripts and names (a trailing space typed into an xpath field)
    and 2 vs 2.0; path order counts, since a reordering is the user's choice of
    fallback order. In a changed list, the servers the user never edited are still
    updated, each in its place (RETIRED_SERVERS). Returns True if changed."""
    import copy
    from core.site_flows import DEFAULT_SITE_FLOWS, RETIRED_FLOWS, RETIRED_SERVERS, flow_fingerprint
    flow = DEFAULT_SITE_FLOWS.get(domain)
    paths = site_config.get("step_paths") if isinstance(site_config, dict) else None
    if not flow or not isinstance(paths, dict) or not paths:
        return False
    try:
        mine = flow_fingerprint(paths)
    except (TypeError, ValueError):
        return False
    current = flow_fingerprint(flow["step_paths"])
    if mine not in RETIRED_FLOWS.get(domain, ()) and mine != current:
        # Changed by its user: their order and their edited servers stay; a server
        # they never touched still moves to the app's current steps.
        changed = False
        for name, steps in list(paths.items()):
            now = flow["step_paths"].get(str(name).strip())
            if now is not None and flow_fingerprint({name: steps}) in RETIRED_SERVERS.get(domain, ()):
                paths[name] = copy.deepcopy(now)
                changed = True
        return changed
    changed = list(paths.items()) != list(flow["step_paths"].items())
    if changed:
        site_config["step_paths"] = copy.deepcopy(flow["step_paths"])
    nxt = site_config.get("next_btn_xpath")
    if isinstance(nxt, str) and nxt != flow["next_btn_xpath"] and nxt.strip() == flow["next_btn_xpath"]:
        site_config["next_btn_xpath"] = flow["next_btn_xpath"]
        changed = True
    return changed


def _update_witanime_template():
    """Existing witanime profiles still on an earlier shipped flow get the current
    one: Google Drive first, its path named "FHD - Google".

    Only here, in a one-time migration: profiles are compared and replaced on the
    first launch after an update, never after. A profile imported later (Profile
    Manager > Import) keeps exactly what its file holds until the next update that
    ships a new migration."""
    for site_config in sites_data.values():
        if isinstance(site_config, dict) and "witanime.site" in str(site_config.get("url", "")):
            update_profile_flow(site_config, "witanime.site")


# Profile migrations that run ONCE per install, recorded in
# app_settings["migrations_done"]. Running them on every load re-added a path the
# user had deliberately deleted. In order: the template update comes after the
# migrations that appended paths, so a profile they completed still matches.
_PROFILE_MIGRATIONS = (
    ("witanime_mp4upload_v1", _add_witanime_mp4upload),
    ("witanime_wahmi_v1", _add_witanime_wahmi),
    ("witanime_template_v2", _update_witanime_template),
)


def _run_profile_migrations(done):
    """Run the migrations not in `done`; return the ids that ran."""
    ran = []
    for mig_id, fn in _PROFILE_MIGRATIONS:
        if mig_id not in done:
            try:
                fn()
            except Exception:
                continue          # leave it unrecorded so it is retried next launch
            ran.append(mig_id)
    return ran


def load_config():
    if not os.path.exists(APP_DIR):
        os.makedirs(APP_DIR, exist_ok=True)
        
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            # Closed before anything below saves: on Windows a file still open can't be
            # replaced, and save_config swaps a new file in (2026-12-09).
            sites_data.update(data.get("sites", {}))

            needs_save = False
            import re
            for k in list(sites_data.keys()):
                if "witanime" in k.lower() and "witanime.site" not in k.lower():
                    new_k = re.sub(r'witanime\.[a-z]+', 'witanime.site', k, flags=re.I)
                    sites_data[new_k] = sites_data.pop(k)
                    needs_save = True

            for _, site_config in sites_data.items():
                old_url = site_config.get("url", "")
                new_url = migrate_witanime_url(old_url)
                if new_url != old_url:
                    site_config["url"] = new_url
                    needs_save = True
                if "steps" in site_config and "step_paths" not in site_config:
                    site_config["step_paths"] = {"Path 1": site_config["steps"]}
                    del site_config["steps"]
                    needs_save = True
                
            saved_settings = data.get("settings", {})
            done = set(saved_settings.get("migrations_done") or [])
            ran = _run_profile_migrations(done)
            if ran:
                needs_save = True

            for k in app_settings.keys():
                if k in saved_settings:
                    app_settings[k] = saved_settings[k]
            if ran:
                app_settings["migrations_done"] = sorted(done | set(ran))
                    
            for w in app_settings.get("watchlist", []):
                # url AND latest_template: the template is what a Watchlist or
                # Discord download actually opens, and migrating only the url
                # left it on the dead host until the anime was re-checked.
                for field in ("url", "latest_template"):
                    old = w.get(field) or ""
                    new = migrate_witanime_url(old)
                    if new != old:
                        w[field] = new
                        needs_save = True
                if "witanime" in (w.get("url") or "").lower() and w.get("domain") != "witanime.site":
                    w["domain"] = "witanime.site"
                    needs_save = True

            if _open_secrets(saved_settings):
                needs_save = True

            if "custom_sound_path" in saved_settings and saved_settings["custom_sound_path"]:
                old_path = saved_settings["custom_sound_path"]
                if old_path not in app_settings["custom_sounds"]:
                    app_settings["custom_sounds"].append(old_path)
                if not app_settings.get("selected_sound"):
                    app_settings["selected_sound"] = old_path

            # Save LAST -- after settings are copied in AND the secrets are
            # decrypted. save_config() writes whatever is in memory, encrypting the
            # webhook and token on the way out, so saving any earlier writes a
            # broken file:
            #   * before the settings loop, it wrote factory defaults over the
            #     user's watchlist, cloud credentials and download folder;
            #   * before the keys were opened, it encrypted values that were still
            #     encrypted -- the next launch opened them once, got garbage, and
            #     cloud auth plus the webhook stayed broken, because the migration
            #     that triggered the save never fires again.
            # Both happened here. One save, at the end, cannot do either.
            if needs_save:
                save_config()

        except Exception as e:
            _log.warning("Couldn't read the settings file: %s", e)
            # The app goes on with its defaults, and its next save writes them
            # over this file: a copy keeps the profiles and Watchlist it had.
            try:
                import shutil
                import time as _time
                shutil.copy2(CONFIG_FILE, f"{CONFIG_FILE}.damaged-{_time.strftime('%Y%m%d-%H%M%S')}")
            except OSError:
                pass
    else:
        # Fresh install: profiles made from now on already get the current built-in
        # flows, so every migration counts as applied. Leaving the list empty let a
        # later launch run one -- re-adding a path the user had since deleted.
        app_settings["migrations_done"] = [mig_id for mig_id, _fn in _PROFILE_MIGRATIONS]
        # Nothing is new to someone who has just installed it.
        app_settings["whats_new_seen"] = APP_VERSION
        app_settings["defender_scans_folder"] = True      # its installer asked for no exception
        save_config()

# --- Watchlist helpers (followed anime for the new-episode watcher) ---
def get_watchlist():
    with config_lock:
        return list(app_settings.get("watchlist", []))

def add_watch(entry):
    """Add a followed anime (keyed by url). Returns False if already followed."""
    with config_lock:
        wl = app_settings.setdefault("watchlist", [])
        if any(w.get("url") == entry.get("url") for w in wl):
            return False
        wl.append(entry)
    save_config()
    _trigger_bg_cloud_sync()
    return True

def restore_watch(entry, index):
    """Put a just-removed entry back where it was (the Undo after "Stop following").

    Keeps everything the entry had -- seen episode, release day, cover -- which is
    exactly what re-following from Search would lose. Returns False if the anime is
    already back in the list.
    """
    with config_lock:
        wl = app_settings.setdefault("watchlist", [])
        if any(w.get("url") == entry.get("url") for w in wl):
            return False
        wl.insert(max(0, min(int(index), len(wl))), entry)
    save_config()
    _trigger_bg_cloud_sync()
    return True

def remove_watch(url):
    with config_lock:
        wl = app_settings.get("watchlist", [])
        app_settings["watchlist"] = [w for w in wl if w.get("url") != url]
    save_config()
    _trigger_bg_cloud_sync()

def update_watch(url, **fields):
    with config_lock:
        for w in app_settings.get("watchlist", []):
            if w.get("url") == url:
                w.update(fields)
                break
    save_config()


def move_watch(old_url, new_url, domain):
    """A show followed by its AniList page (no site had it) is on a download
    site now: its entry moves to the site's page, keeping what was seen and
    announced, so it isn't followed twice (two rows, two notifications).
    Followed under the site's page already, the two become that one. Returns
    True when an entry moved."""
    from core.anilist_search import anilist_of

    def same(a, b):
        return (a or "").rstrip("/") == (b or "").rstrip("/")
    with config_lock:
        wl = app_settings.setdefault("watchlist", [])
        old = next((w for w in wl if same(w.get("url"), old_url)), None)
        if old is None or same(old_url, new_url):
            return False
        new = next((w for w in wl if same(w.get("url"), new_url)), None)
        # The AniList entry stays with the show: it is still checked there first,
        # the site being its fallback (core/anilist_link.py).
        aid = anilist_of(old)
        if new is None:
            old.update(url=new_url, domain=domain, latest_template="", new_count=0)
            if aid:
                old["anilist_id"] = aid
            # What the site has is learned by its first check; until then the
            # torrent count stands (the check counts torrents ahead of the site).
            old.pop("site_max", None)
            if not aid:
                old.pop("release_day", None)   # from the site's schedule from now on
        else:
            for key in ("seen_max", "notified_max", "latest_max"):
                values = [int(w[key]) for w in (old, new) if w.get(key) is not None]
                if values:
                    new[key] = max(values)
            if not new.get("cover") and old.get("cover"):
                new["cover"] = old["cover"]
            if aid and not new.get("anilist_id"):
                new["anilist_id"] = aid
            wl.remove(old)
    save_config()
    _trigger_bg_cloud_sync()
    return True


# --- Cloud Notification Client ---
def _trigger_bg_cloud_sync():
    with config_lock:
        if not app_settings.get("cloud_notify_enabled") or not app_settings.get("cloud_subscriber_id"):
            return
    threading.Thread(target=cloud_sync_watchlist, daemon=True).start()

def cloud_register_and_sync(service_url: str = None, webhook_url: str = None) -> tuple[bool, str]:
    """Registers subscriber on the cloud backend and syncs current watchlist."""
    import urllib.request
    import urllib.error

    with config_lock:
        s_url = (service_url or app_settings.get("cloud_service_url") or "").rstrip("/")
        wh_url = webhook_url or app_settings.get("discord_webhook") or ""

    if not s_url:
        return False, "Cloud service URL is required"
    if not wh_url:
        return False, "Discord Webhook URL is required"

    # 1. Register subscriber
    reg_endpoint = f"{s_url}/v1/subscribers"
    payload = json.dumps({"webhook": wh_url}).encode("utf-8")
    req = urllib.request.Request(reg_endpoint, data=payload, headers={"Content-Type": "application/json"}, method="POST")

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            sub_id = data.get("id")
            token = data.get("token")
    except Exception as e:
        return False, f"Failed to register on cloud service: {e}"

    if not sub_id or not token:
        return False, "Invalid response from cloud service"

    with config_lock:
        app_settings["cloud_service_url"] = s_url
        app_settings["cloud_subscriber_id"] = sub_id
        app_settings["cloud_token"] = token
        app_settings["cloud_notify_enabled"] = True
    save_config()

    # 2. Sync watchlist immediately. Recovery is disabled for this call: we have just
    #    registered, so a 401 here is not something re-registering again would fix.
    ok, msg = cloud_sync_watchlist(_allow_recovery=False)
    if not ok:
        return True, f"Registered on cloud, but initial sync had an issue: {msg}"
    synced = sum(1 for w in get_watchlist() if not _app_checks_only(w.get("url")))
    return True, f"Successfully registered and synced {synced} anime with cloud service!"


def _app_checks_only(url):
    """A followed show no site has (its address is its AniList page): checked
    by the app alone, never sent to the cloud service, which reads the sites'
    pages."""
    return "anilist.co/anime/" in str(url or "").lower()


_cloud_log_seen = {}
_CLOUD_LOG_REPEAT_AFTER = 300.0


def _cloud_log(message: str) -> None:
    """Record a cloud-sync problem somewhere a person can actually find it.

    These calls used to fail completely silently: cloud_fetch_commands caught every
    exception and returned [], so a rotated token looked exactly like "no commands
    waiting". A remote download would simply never arrive, with no clue anywhere on
    the machine -- which is precisely how a stale in-memory token went unnoticed.

    Repeats are collapsed per message, not just against the previous one. The poller
    heartbeats and fetches every 20 seconds, so during an outage two different
    messages alternate -- tracking only the last one suppressed nothing and still
    wrote thousands of lines a day.

    Best effort throughout: a logging failure must never break a download.
    """
    now = time.time()
    if now - _cloud_log_seen.get(message, 0.0) < _CLOUD_LOG_REPEAT_AFTER:
        return
    _cloud_log_seen[message] = now
    if len(_cloud_log_seen) > 200:
        # Unbounded only if every failure is unique; drop what is no longer suppressing.
        for key, seen_at in list(_cloud_log_seen.items()):
            if now - seen_at >= _CLOUD_LOG_REPEAT_AFTER:
                del _cloud_log_seen[key]
    try:
        path = os.path.join(APP_DIR, "cloud.log")
        # Keep at most two files so a long outage cannot fill the disk.
        try:
            if os.path.getsize(path) > 512_000:
                os.replace(path, path + ".1")
        except OSError:
            pass
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}\n")
    except Exception:
        pass


def cloud_recover_identity() -> bool:
    """Re-register after the service has forgotten us, returning whether it worked.

    The service can lose its database. Recovery is a plain re-registration: subscriber
    ids are derived from the webhook, so registering again with the same webhook
    returns the same identity and a fresh token. Possession of the webhook is the
    proof -- the server must never simply believe an id it is handed.
    """
    with config_lock:
        s_url = (app_settings.get("cloud_service_url") or "").rstrip("/")
        wh_url = app_settings.get("discord_webhook") or ""
    if not s_url or not wh_url:
        return False
    ok, _msg = cloud_register_and_sync(s_url, wh_url)
    return bool(ok)


def cloud_request_with_recovery(do_request):
    """Run a service call; on 401, re-register once and try again.

    `do_request` takes (subscriber_id, token) and raises urllib.error.HTTPError on a
    non-2xx response. A 401 means the service no longer knows us -- almost always
    because it lost its database -- so we prove who we are and retry exactly once.
    There is no second retry: if re-registration succeeded and the call is still
    rejected, the problem is not identity, and looping would hide it.
    """
    import urllib.error

    with config_lock:
        sid = app_settings.get("cloud_subscriber_id") or ""
        token = app_settings.get("cloud_token") or ""
    try:
        return do_request(sid, token)
    except urllib.error.HTTPError as e:
        if e.code != 401:
            raise
    if not cloud_recover_identity():
        raise RuntimeError("cloud service rejected our credentials and re-registration failed")
    with config_lock:
        sid = app_settings.get("cloud_subscriber_id") or ""
        token = app_settings.get("cloud_token") or ""
    return do_request(sid, token)


def cloud_sync_watchlist(_allow_recovery: bool = True) -> tuple[bool, str]:
    """Pushes the current watchlist to the registered cloud service.

    `_allow_recovery` exists to break a cycle: a 401 here triggers re-registration,
    and registration finishes by syncing the watchlist. Without the guard a service
    that keeps answering 401 would drive sync -> register -> sync -> register with no
    limit. cloud_register_and_sync passes False for exactly that reason.
    """
    import urllib.request
    import urllib.error

    with config_lock:
        s_url = (app_settings.get("cloud_service_url") or "").rstrip("/")
        sub_id = app_settings.get("cloud_subscriber_id")
        token = app_settings.get("cloud_token")
        watchlist = list(app_settings.get("watchlist", []))

    if not s_url or not sub_id or not token:
        return False, "Cloud sync is not registered or configured"

    items = [{
        "url": w.get("url", ""),
        "title": w.get("title", ""),
        "release_day": w.get("release_day", ""),
        # Followed from its first episode on: what was out already isn't news.
        "seen_max": max(int(w.get("seen_max") or 0), int(w.get("notified_max") or 0) if w.get("from_start") else 0)
    } for w in watchlist if w.get("url") and not _app_checks_only(w["url"])]
    sync_endpoint = f"{s_url}/v1/subscribers/{sub_id}/watchlist"
    payload = json.dumps({"items": items}).encode("utf-8")
    req = urllib.request.Request(
        sync_endpoint,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}"
        },
        method="PUT"
    )

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            count = data.get("following", len(items))
            return True, f"Synced {count} anime to cloud service"
    except urllib.error.HTTPError as he:
        if he.code in (401, 404) and _allow_recovery:
            # The service no longer knows us -- almost always because it lost its
            # database. Prove who we are by re-registering with the webhook; that
            # call syncs the watchlist itself, so there is nothing to retry here.
            if cloud_recover_identity():
                return True, "Re-registered with the cloud service and synced"
            return False, "Cloud rejected our credentials and re-registration failed"
        return False, f"Cloud sync failed: HTTP {he.code}"
    except Exception as e:
        return False, f"Cloud sync failed: {e}"

def cloud_unsubscribe() -> tuple[bool, str]:
    """Deletes subscriber registration from the cloud backend."""
    import urllib.request
    import urllib.error

    with config_lock:
        s_url = (app_settings.get("cloud_service_url") or "").rstrip("/")
        sub_id = app_settings.get("cloud_subscriber_id")
        token = app_settings.get("cloud_token")

    if s_url and sub_id and token:
        del_endpoint = f"{s_url}/v1/subscribers/{sub_id}"
        req = urllib.request.Request(
            del_endpoint,
            headers={"Authorization": f"Bearer {token}"},
            method="DELETE"
        )
        try:
            with urllib.request.urlopen(req, timeout=10):
                pass
        except Exception:
            pass  # Ignore network errors during deletion

    with config_lock:
        app_settings["cloud_notify_enabled"] = False
        app_settings["cloud_subscriber_id"] = ""
        app_settings["cloud_token"] = ""
    save_config()
    return True, "Cloud notifications disabled and removed from server"


def set_windows_autostart(enabled: bool) -> bool:
    """Registers or unregisters the lightweight watcher in Windows HKCU Run key."""
    if sys.platform != "win32":
        return False
    import winreg
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_ALL_ACCESS) as key:
            if enabled:
                if getattr(sys, "frozen", False):
                    cmd = f'"{sys.executable}" --watcher'
                else:
                    watcher_pyw = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "aed_watcher.pyw"))
                    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
                    if not os.path.exists(pythonw):
                        pythonw = sys.executable
                    cmd = f'"{pythonw}" "{watcher_pyw}"'
                winreg.SetValueEx(key, "AutoEpisodesDownloader", 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, "AutoEpisodesDownloader")
                except FileNotFoundError:
                    pass
        return True
    except Exception as e:
        _log.warning("Couldn't set the app to start with Windows: %s", e)
        return False


def start_background_watcher() -> bool:
    """Make sure the background watcher runs now AND after every login.

    The watcher is what keeps this PC "online" to the cloud while the app is closed,
    and what opens the app when Discord's download button is pressed. Two things
    used to leave it missing on a PC that was on:

      * the Windows startup entry was written once, when cloud notifications were
        first enabled, and never again -- a later install, a move, or enabling it
        from the source version left it pointing somewhere stale, so after a reboot
        no watcher started and every notification read "Offline" until the app was
        opened by hand;
      * enabling cloud notifications registered the startup entry but did not start
        a watcher, so nothing reacted to a click until the next launch or login.

    So this rewrites the startup entry to point at whatever is running right now,
    and starts a watcher (which exits at once if one is already running).
    Returns True if a watcher was launched. Never raises.
    """
    if not app_settings.get("cloud_notify_enabled"):
        return False
    set_windows_autostart(True)
    try:
        import subprocess
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--watcher"]
            cwd = os.path.dirname(sys.executable)
        else:
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            watcher_pyw = os.path.join(root, "aed_watcher.pyw")
            if not os.path.exists(watcher_pyw):
                return False
            pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
            if not os.path.exists(pythonw):
                pythonw = sys.executable
            cmd = [pythonw, watcher_pyw]
            cwd = root
        # No console window, and no inherited stdio: a child whose stdout is None
        # raises on its first print.
        subprocess.Popen(cmd, cwd=cwd,
                         creationflags=(0x08000000 if sys.platform == "win32" else 0),
                         stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def cloud_fetch_commands() -> list[dict]:
    """Fetches any pending remote download commands from the cloud queue."""
    import urllib.request
    with config_lock:
        s_url = (app_settings.get("cloud_service_url") or "").rstrip("/")
    if not s_url:
        return []

    def _fetch(sub_id, token):
        if not (sub_id and token):
            raise RuntimeError("not registered with the cloud service")
        req = urllib.request.Request(
            f"{s_url}/v1/subscribers/{sub_id}/commands",
            headers={"Authorization": f"Bearer {token}"}
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("commands", [])

    try:
        return cloud_request_with_recovery(_fetch)
    except Exception as e:
        # This is the one that hid a stale token: an empty list is indistinguishable
        # from "no commands waiting", so a broken remote download looked like nothing
        # had been queued at all.
        _cloud_log(f"fetch commands failed: {type(e).__name__}: {e}")
        return []


def cloud_ack_command(command_id: int) -> bool:
    """Acknowledges execution of a remote download command to the cloud."""
    import urllib.request
    with config_lock:
        s_url = (app_settings.get("cloud_service_url") or "").rstrip("/")
    if not s_url:
        return False

    def _ack(sub_id, token):
        if not (sub_id and token):
            raise RuntimeError("not registered with the cloud service")
        req = urllib.request.Request(
            f"{s_url}/v1/subscribers/{sub_id}/commands/{command_id}/ack",
            data=b"{}",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=5):
            return True

    try:
        return cloud_request_with_recovery(_ack)
    except Exception as e:
        # A failed ack means the command stays pending and will be executed again on
        # the next poll, so it is worth seeing rather than guessing at duplicates.
        _cloud_log(f"ack command {command_id} failed: {type(e).__name__}: {e}")
        return False


def write_whole(path, text):
    """Write `text` to `path` whole: to a temp file, then swapped in, so a crash
    or a full disk never leaves half a file. Another process reading the file
    (the watcher, the Play next shortcut) can hold the swap off for a moment;
    still held after a few tries, it is written in place as before -- a save is
    never lost to it."""
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05 * (attempt + 1))
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def save_config():
    try:
        os.makedirs(APP_DIR, exist_ok=True)
        with config_lock:
            settings_to_save = dict(app_settings)
            _seal_secrets(settings_to_save)

            # Transient profiles (e.g. one-off Watchlist downloads) live in memory
            # only -- never persist them to disk.
            sites_to_save = {k: v for k, v in sites_data.items() if not v.get("_transient")}

            # Written whole to a temp file, then swapped in. Opened with "w" the
            # file was emptied first: a value json can't write, a full disk or a
            # crash mid-write left half a file, and the next launch read none of
            # it -- profiles, Watchlist and webhook gone (2026-12-09).
            write_whole(CONFIG_FILE, json.dumps({"settings": settings_to_save, "sites": sites_to_save},
                                                indent=4, ensure_ascii=False))
    except Exception as e:
        # A disk/permission failure must never crash a UI slot that called save.
        _log.warning("Couldn't save the settings: %s", e)