"""Watch Later: the anime the user plans to watch, is watching, or has finished.

Kept in its own file (APP_DIR/watch_later.json), not in sites_config.json: an entry
exists before any profile does -- adding an anime never creates one. A profile is
linked to an entry's part only when the user starts downloading it.

Entry:
    {"url", "title", "domain", "cover", "status", "added",
     "parts": [{"label", "template", "max_ep", "first_ep", "profile", "watched": [eps],
                "progress": {"<ep>": percent},
                "finished": [eps played to the end in mpv.net],
                "cleaned": [eps deleted after watching (utils/storage.py)]}],
     "history": [{"date", "profile", "episodes", "status", "notes"}],
     "last_played": {"profile", "ep", "ts"},
     "keep_all": true when its episodes are never deleted after watching,
     "next_season_due": when it moved to Completed, until its next season is
                        looked for (next_season_due()); "next_season_retry"}

One entry per anime. A show with several seasons keeps them as parts; a flat show
has a single part.

Status moves on its own only when something happens (a download finishes, an
episode is played, the last episode is watched), never on a recompute -- so a
status the user picked by hand stays put until the next such event.

Pure logic and file I/O only (no Qt), so it is unit-testable.
"""
import json
import os
import re
import threading
import time
from contextlib import contextmanager
from datetime import datetime

from core.run_outcome import corrected
from utils.config import APP_DIR
from utils.naming import safe_folder_name, VIDEO_EXTENSIONS

FILE = os.path.join(APP_DIR, "watch_later.json")

LATER, WATCHING, COMPLETED = "later", "watching", "completed"
STATUSES = (WATCHING, LATER, COMPLETED)
STATUS_LABELS = {WATCHING: "Watching", LATER: "Watch later", COMPLETED: "Completed"}

# An episode counts as watched once playback got this far (credits are skipped).
WATCHED_PERCENT = 90.0

_lock = threading.RLock()
# "Ep<n>" not glued to a letter, so "Sleep2 Ep5" is episode 5, not 2. The app
# names files "<name> Ep<n>.<ext>", so the last match in the name is the one.
_EP_RE = re.compile(r"(?<![A-Za-z])Ep\s*(\d+)(?!\d)", re.IGNORECASE)


def episode_number(filename):
    """The episode in a file name ("Show Ep7.mp4" -> 7), or None."""
    stem = os.path.splitext(os.path.basename(filename or ""))[0]
    found = _EP_RE.findall(stem)
    return int(found[-1]) if found else None


# ------------------------------------------------------------------ storage

def _empty():
    return {"entries": [], "log_offset": 0}


def _read():
    with open(FILE, encoding="utf-8") as f:
        return json.load(f)


def _keep_damaged():
    """A copy of a file that couldn't be read as a Library, before the next save
    writes over it: it read as an empty Library, and the next change saved just
    that change -- every entry gone (2026-12-09)."""
    import shutil
    try:
        shutil.copy2(FILE, f"{FILE}.damaged-{time.strftime('%Y%m%d-%H%M%S')}")
    except OSError:
        pass


def _load():
    for attempt in range(5):
        try:
            data = _read()
            break
        except FileNotFoundError:
            return _empty()
        except PermissionError:
            # Held for a moment (an antivirus scan, the other process saving).
            time.sleep(0.05 * (attempt + 1))
        except (OSError, ValueError):
            _keep_damaged()
            return _empty()
    else:
        # Still locked: read as empty, and never saved over (see _save).
        return dict(_empty(), _unreadable=True)
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        _keep_damaged()
        return _empty()
    data.setdefault("log_offset", 0)
    # A hand-edited or damaged file: drop what isn't an entry, and a status the
    # app doesn't know becomes Watch later (it would otherwise be on no list).
    data["entries"] = [e for e in data["entries"] if isinstance(e, dict)]
    for e in data["entries"]:
        if e.get("status") not in STATUSES:
            e["status"] = LATER
        if not isinstance(e.get("parts"), list):
            e["parts"] = []
        for h in e.get("history") or []:
            # Kept as failed before 2026-12-23, though nothing had.
            if isinstance(h, dict) and h.get("status") == "Failed":
                h["status"], h["notes"] = corrected(h["status"], h.get("notes"))
    return data


def _save(data):
    if data.get("_unreadable"):
        return          # the file couldn't be read: saving would replace it with nothing
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    # A temp file per process and thread: the Play next shortcut (utils/quick_play.py)
    # saves from its own process while the app may be saving too; a shared temp
    # name let one write over the other's half-written file. Swapped in, waiting
    # out the other process reading it (write_whole).
    from utils.config import write_whole
    write_whole(FILE, json.dumps(data, ensure_ascii=False, indent=2))


def _norm_url(url):
    return re.sub(r"^https?://(www\.)?", "", (url or "").strip()).rstrip("/").lower()


def _find(data, url):
    """The entry for `url` -- its own, or one it had before (a folder-only entry
    keeps its local:// address as an alias once its page is found, so a dialog
    or button still holding the old one reaches it)."""
    key = _norm_url(url)
    if not key:
        return None
    for e in data["entries"]:
        if _norm_url(e.get("url")) == key:
            return e
    for e in data["entries"]:
        if any(_norm_url(a) == key for a in e.get("aliases") or []):
            return e
    return None


def entries():
    """A snapshot of every entry (copies, safe to read off the lock)."""
    with _lock:
        return json.loads(json.dumps(_load()["entries"]))


def find(url):
    with _lock:
        e = _find(_load(), url)
        return json.loads(json.dumps(e)) if e else None


def add(title, url, domain, cover="", anilist_id=None):
    """Add an anime. Returns False when it is already on the list: by its page,
    or by the AniList entry it is tied to (`anilist_id`, or its AniList page)."""
    from core.anilist_search import anilist_id_of, anilist_of
    with _lock:
        data = _load()
        if not url or _find(data, url):
            return False
        aid = anilist_id_of(url) or anilist_id
        if aid and any(anilist_of(e) == aid for e in data["entries"]):
            return False
        entry = {
            "url": url, "title": title or "Anime", "domain": domain or "",
            "cover": cover or "", "status": LATER, "added": time.time(),
            "parts": [], "history": [], "last_played": None,
        }
        if anilist_id and not anilist_id_of(url):
            entry["anilist_id"] = int(anilist_id)
        data["entries"].append(entry)
        _save(data)
        return True


def torrent_only(entry):
    """A show no download site has (added from Search by its AniList page, or
    downloaded with a torrent profile): one part with no episode link, its
    episode count from AniList, its episodes from torrents."""
    from core.anilist_search import anilist_id_of
    return anilist_id_of((entry or {}).get("url")) is not None


def _folders_of(entry):
    return {safe_folder_name(p["profile"]).lower()
            for p in entry.get("parts", []) if p.get("profile")}


def add_imported(candidates):
    """Add entries found on disk (utils/library_scan). One already in the Library
    -- same page URL, or a part downloading into the same folder -- is skipped.
    Returns how many were added."""
    added = 0
    with _lock:
        data = _load()
        for cand in candidates or []:
            folders = _folders_of(cand)
            if _find(data, cand.get("url")) or any(
                    folders & _folders_of(e) for e in data["entries"]):
                continue
            data["entries"].append(cand)
            added += 1
        data["imported_from_disk"] = True
        _save(data)
    return added


def imported_from_disk():
    """Whether the one-time import of existing anime folders has run."""
    with _lock:
        return bool(_load().get("imported_from_disk"))


POSTER_RETRY_SECONDS = 24 * 3600      # a failed poster lookup is retried after a day


def needs_poster(entry, now=None):
    cover = entry.get("cover") or ""
    if cover and os.path.exists(cover):
        return False
    tried = entry.get("poster_tried") or 0
    return (now or time.time()) - tried >= POSTER_RETRY_SECONDS


def set_poster(url, cover="", page_url="", domain=""):
    """Record a poster lookup: the poster (if found), and the anime's page when
    the entry was only known as a folder. When another entry already has that
    page, the folder entry is folded into it (one anime, one entry). Returns the
    entry's URL afterwards."""
    with _lock:
        data = _load()
        e = _find(data, url)
        if e is None:
            return url
        e["poster_tried"] = time.time()
        if cover:
            e["cover"] = cover
        if page_url and (e.get("url") or "").startswith("local://"):
            owner = _find(data, page_url)
            if owner is None:
                e.setdefault("aliases", []).append(e["url"])
                e["url"] = page_url
                if domain:
                    e["domain"] = domain
            elif owner is not e:
                matched = [(_counterpart(owner, p), p) for p in e.get("parts", [])]
                _fold(data, owner, e, [(m, t) for m, t in matched if m is not None])
                e = owner
        _save(data)
        return e["url"]


def move_to_site(old_url, new_url, domain):
    """A show kept by its AniList page (no site had it) is on a download site
    now: its entry moves to the site's page -- its old address kept as an alias,
    so a later add by AniList page finds it -- or, saved under the site's page
    already, is folded into that one. Its season, profile and watched episodes
    stay. Returns the entry's address afterwards, or None when nothing moved."""
    with _lock:
        data = _load()
        e = _find(data, old_url)
        if e is None or not torrent_only(e) or _norm_url(old_url) == _norm_url(new_url):
            return None
        from core.anilist_search import anilist_of
        aid = anilist_of(e)                        # it stays tied to its AniList entry
        owner = _find(data, new_url)
        if owner is None:
            e.setdefault("aliases", []).append(e["url"])
            e["url"], e["domain"] = new_url, domain or e.get("domain", "")
            e.pop("parts_checked_at", None)        # its seasons are read from the site next
        elif owner is not e:
            matched = [(_counterpart(owner, p), p) for p in e.get("parts", [])]
            _fold(data, owner, e, [(m, t) for m, t in matched if m is not None])
            e = owner
        if aid and not e.get("anilist_id"):
            e["anilist_id"] = aid
        _save(data)
        return e["url"]


def remove(url):
    """Remove an entry; returns (entry, index) for an undo, or (None, None)."""
    with _lock:
        data = _load()
        e = _find(data, url)
        if e is None:
            return None, None
        index = data["entries"].index(e)
        data["entries"].pop(index)
        _save(data)
        return e, index


def restore(entry, index):
    with _lock:
        data = _load()
        if _find(data, entry.get("url")):
            return False
        data["entries"].insert(max(0, min(index, len(data["entries"]))), entry)
        _save(data)
        return True


def update(url, **fields):
    with _lock:
        data = _load()
        e = _find(data, url)
        if e is None:
            return False
        e.update(fields)
        _save(data)
        return True


def set_status(url, status):
    """The user's own choice: reconcile_statuses() never moves it back."""
    if status not in STATUSES:
        raise ValueError(status)
    with _lock:
        data = _load()
        e = _find(data, url)
        if e is None:
            return False
        e.update(status=status, status_by_user=True)
        e.pop("later_before", None)        # a download that fails won't move it either
        _save(data)
        return True


# -------------------------------------------------------------------- parts

def _part_key(template):
    from ui.search_tab import _template_key
    return _template_key(template) or (template or "").rstrip("/")


PART_ANILIST_KEYS = ("anilist_id", "season", "names")    # a season read from AniList's chain


def _old_part_for(d, i, detected, by_key, linkless, free, anilist_id):
    """The old part that is detected season `d` (the i-th), or None. In order:
    the same episode link; the same AniList season; the show's one season saved
    before seasons came from AniList (no id of its own, the entry's id); a site
    page's one season taking the AniList season the show was picked as; the
    same stated season number; one season either way."""
    from core.schedule import season_number
    if d.get("template"):
        old = by_key.get(_part_key(d["template"]))
        if free(old):
            return old
    if d.get("anilist_id"):
        old = next((p for p in linkless if free(p) and p.get("anilist_id") == d["anilist_id"]), None)
        if old is not None:
            return old
        if anilist_id and d["anilist_id"] == anilist_id:
            legacy = [p for p in linkless if free(p) and not p.get("anilist_id")]
            if len(legacy) == 1:
                return legacy[0]
    if d.get("template") and len(detected) == 1 and anilist_id:
        old = next((p for p in linkless if free(p) and p.get("anilist_id") == anilist_id), None)
        if old is not None:
            return old
    n = d.get("season") or season_number(d.get("label") or "")
    if n:
        old = next((p for p in linkless if free(p) and p.get("season") == n), None)
        if old is not None:
            return old
    if len(linkless) == 1 and len(detected) == 1 and free(linkless[0]):
        return linkless[0]
    return None


def merge_parts(old_parts, detected, anilist_id=None):
    """Detected seasons -> parts, keeping what the user already has on each
    (linked profile, watched episodes, progress), matched by episode template,
    or -- for seasons with no episode link (torrent seasons from AniList, a
    folder found on disk) -- by AniList season or season number (_old_part_for).
    `anilist_id`: the entry's own AniList id (the season it was picked as)."""
    old_parts, detected = old_parts or [], detected or []
    by_key = {}
    for p in old_parts:
        if p.get("template"):
            by_key.setdefault(_part_key(p["template"]), p)
    # Found only as a folder, or a torrent season: no episode link to match on.
    linkless = [p for p in old_parts if not p.get("template")]
    taken = set()

    def free(p):
        return p is not None and id(p) not in taken
    parts = []
    for i, d in enumerate(detected):
        old = _old_part_for(d, i, detected, by_key, linkless, free, anilist_id)
        if old is not None:
            taken.add(id(old))
        old = old or {}
        parts.append({
            "label": d.get("label") or (f"Season {i + 1}" if len(detected) > 1 else ""),
            "template": d.get("template", ""),
            "max_ep": int(d.get("max_ep") or old.get("max_ep") or 0),
            "first_ep": int(d.get("first_ep") or old.get("first_ep") or 1),
            "profile": old.get("profile"),
            "watched": list(old.get("watched", [])),
            "progress": dict(old.get("progress", {})),
            "sources": dict(old.get("sources", {})),
            "finished": list(old.get("finished", [])),
            "cleaned": list(old.get("cleaned", [])),
        })
        if old.get("final_ep"):
            parts[-1]["final_ep"] = old["final_ep"]     # the site's "last episode" mark
        for key in PART_ANILIST_KEYS:
            value = d.get(key) or old.get(key)
            if value:
                parts[-1][key] = value
    # A part the site no longer lists but that has a profile or watch state is kept.
    seen = {_part_key(p["template"]) for p in parts if p.get("template")}
    for p in old_parts:
        if id(p) in taken or (p.get("template") and _part_key(p["template"]) in seen):
            continue
        if _has_state(p):
            parts.append(p)
    return parts


def _has_state(part):
    """The part carries something of the user's: a profile link, watched episodes,
    half-way progress, or where its episodes came from."""
    return bool(part.get("profile") or part.get("watched") or part.get("progress")
                or part.get("sources") or part.get("cleaned"))


def set_parts(url, detected):
    with _lock:
        data = _load()
        e = _find(data, url)
        if e is None:
            return False
        from core.anilist_search import anilist_of
        before = {p.get("anilist_id") for p in e.get("parts") or []}
        e["parts"] = merge_parts(e.get("parts"), detected, anilist_of(e))
        # A season marked as watched in a Watch order, listed here for the first time.
        kept = data.get("seen_elsewhere")
        seen = set(kept if isinstance(kept, list) else ()) - before
        for p in e["parts"]:
            if p.get("anilist_id") in seen and not p.get("watched") and not p.get("progress"):
                _mark_watched(p, _total_eps(p))
        e["parts_checked_at"] = time.time()        # when the episode list was read (airing_due)
        _absorb_duplicates(data, e)
        _save(data)
        return True


_STATUS_RANK = {LATER: 0, WATCHING: 1, COMPLETED: 2}


def _counterpart(e, theirs):
    """The part of `e` that is the same season as `theirs` (another entry's part),
    or None: same episode link, or -- for a part found only as a folder, which
    has no link -- the folder `e`'s part downloads into."""
    if theirs.get("template"):
        key = _part_key(theirs["template"])
        return next((p for p in e.get("parts", [])
                     if p.get("template") and _part_key(p["template"]) == key), None)
    folder = safe_folder_name(theirs.get("profile") or "").lower()
    if not folder:
        return None
    return next((p for p in e.get("parts", [])
                 if safe_folder_name(p.get("profile") or part_profile_name(e, p)).lower() == folder),
                None)


def _fold(data, e, other, matched):
    """Move `other` into `e` and remove it. `matched` pairs each of e's parts with
    the part of `other` that is the same season; those are merged (profile link,
    watched, progress, sources). Every other part of `other` that holds anything
    of the user's is kept as its own season -- a duplicate never costs a season."""
    for mine, theirs in matched:
        mine["profile"] = mine.get("profile") or theirs.get("profile")
        mine["watched"] = sorted(set(mine.get("watched", [])) | set(theirs.get("watched", [])))
        progress = dict(theirs.get("progress") or {})
        progress.update(mine.get("progress") or {})
        mine["progress"] = {k: v for k, v in progress.items()
                            if int(k) not in mine["watched"]}
        sources = dict(theirs.get("sources") or {})
        sources.update(mine.get("sources") or {})
        mine["sources"] = sources
        for key in ("finished", "cleaned"):
            both = set(mine.get(key, [])) | set(theirs.get(key, []))
            if both:
                mine[key] = sorted(both)
        if theirs.get("final_ep") and not mine.get("final_ep"):
            mine["final_ep"] = theirs["final_ep"]
    taken = {id(theirs) for _mine, theirs in matched}
    for p in other.get("parts", []):
        if id(p) not in taken and _has_state(p):
            e.setdefault("parts", []).append(p)
    e["history"] = (e.get("history", []) + other.get("history", []))[:200]
    if _STATUS_RANK.get(other.get("status"), 0) > _STATUS_RANK.get(e.get("status"), 0):
        e["status"] = other["status"]
    e["last_played"] = e.get("last_played") or other.get("last_played")
    if not e.get("cover") and other.get("cover"):
        e["cover"] = other["cover"]
    aliases = e.setdefault("aliases", [])
    for a in [other.get("url"), *(other.get("aliases") or [])]:
        if a and a not in aliases and _norm_url(a) != _norm_url(e.get("url")):
            aliases.append(a)
    data["entries"].remove(other)


def _absorb_duplicates(data, e):
    """Another entry for the same anime (one imported from its download folder,
    say) is folded into `e` when any of its seasons is one of e's."""
    for other in [o for o in data["entries"] if o is not e]:
        matched = [(_counterpart(e, p), p) for p in other.get("parts", [])]
        matched = [(mine, theirs) for mine, theirs in matched if mine is not None]
        if matched:
            _fold(data, e, other, matched)


def part_profile_name(entry, part):
    """The profile a new download of this part should be created as."""
    title = entry.get("title") or "Anime"
    label = part.get("label")
    many = len(entry.get("parts") or []) > 1
    return f"{title} - {label}" if (many and label) else title


def link_profile(url, part_index, profile):
    with _lock:
        data = _load()
        e = _find(data, url)
        if e is None or not (0 <= part_index < len(e.get("parts", []))):
            return False
        e["parts"][part_index]["profile"] = profile
        _save(data)
        return True


def resolve_profiles(profiles):
    """Re-point parts whose profile was renamed or deleted at the profile that now
    downloads the same template. Returns True when anything changed.

    A part whose profile is gone and has no replacement keeps the old name: it
    still names the folder its episodes were downloaded to, so they stay playable
    (Download makes a new profile when it is needed)."""
    from core.anilist_search import anilist_id_of
    from ui.search_tab import find_profile_for_template, torrent_profile_for
    changed = False
    with _lock:
        data = _load()
        for e in data["entries"]:
            aid = anilist_id_of(e.get("url"))
            for p in e.get("parts", []):
                name = p.get("profile")
                if name and name in profiles and not profiles[name].get("_transient"):
                    known = profiles[name].get("anilist_id")
                    if isinstance(known, int) and not (aid or e.get("anilist_id") or p.get("anilist_id")):
                        p["anilist_id"] = known        # added before parts kept their profile's
                        changed = True
                    continue
                # A show no site has: its torrent profile, found by AniList id
                # (renamed in Profile Manager, its season kept the old name).
                found = (torrent_profile_for(profiles, aid) if aid and not p.get("template")
                         else find_profile_for_template(profiles, p.get("template")))
                if found and found != name:
                    p["profile"] = found
                    changed = True
        if changed:
            _save(data)
    return changed


def _locate_profile(data, profile):
    """(entry, part) whose part is linked to `profile`, else (None, None)."""
    if not profile:
        return None, None
    for e in data["entries"]:
        for p in e.get("parts", []):
            if p.get("profile") == profile:
                return e, p
    return None, None


def _locate_folder(data, folder_name):
    """(entry, part) whose profile's download folder is `folder_name`."""
    want = (folder_name or "").strip().lower()
    if not want:
        return None, None
    for e in data["entries"]:
        for p in e.get("parts", []):
            if p.get("profile") and safe_folder_name(p["profile"]).lower() == want:
                return e, p
    return None, None


# ------------------------------------------------------- where episodes came from
#
# Every downloaded episode records the site and page it came from, in two places:
# the Library entry (shown under each episode in its details) and a hidden
# .aed-source.json in the anime's folder. The folder copy outlives the Library
# and the profile, so a later folder scan still knows which site an anime is
# from -- and can download its missing episodes.

SOURCE_FILE = ".aed-source.json"


def _site_of_template(template):
    from urllib.parse import urlsplit
    host = (urlsplit(template or "").hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def episode_source(template, ep, when=None):
    return {"site": _site_of_template(template),
            "page": (template or "").replace("{x}", str(ep)),
            "date": when or time.time()}


def read_folder_source(folder):
    """The note an anime folder keeps about its source: {"template", "site",
    "episodes": {"<ep>": {"site", "page", "date"}}}, or {}."""
    try:
        with open(os.path.join(folder, SOURCE_FILE), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_folder_source(folder, template, episodes, when=None):
    """Add `episodes` to the folder's source note (kept hidden: it's for the app)."""
    if not folder or not os.path.isdir(folder) or not template or not episodes:
        return False
    data = read_folder_source(folder)
    data["template"] = template
    data["site"] = _site_of_template(template)
    eps = data.setdefault("episodes", {})
    for ep in episodes:
        eps[str(ep)] = episode_source(template, ep, when)
    return write_hidden_json(os.path.join(folder, SOURCE_FILE), data)


def write_hidden_json(path, data):
    """Write a note the app keeps beside the episodes (source, skip times) and
    mark it hidden. Written beside and moved over: Windows refuses to overwrite a
    hidden file in place."""
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        return False
    try:
        import ctypes
        ctypes.windll.kernel32.SetFileAttributesW(path, 0x2)     # FILE_ATTRIBUTE_HIDDEN
    except Exception:
        pass
    return True


def part_sources(part, download_dir):
    """{episode: source} for a part: what its entry recorded, plus anything only
    its folder's note knows (episodes downloaded before it was in the Library)."""
    note = read_folder_source(part_folder(part, download_dir)) if download_dir else {}
    merged = dict(note.get("episodes") or {})
    merged.update(part.get("sources") or {})
    out = {}
    for k, v in merged.items():
        try:
            out[int(k)] = v
        except (TypeError, ValueError):
            continue
    return out


def note_downloaded(profile, episodes):
    """Episodes of `profile` downloaded from somewhere other than its site (a
    torrent): the Library's episode count grows, its site notes stay as they are."""
    episodes = sorted({int(e) for e in episodes or []})
    if not episodes:
        return
    with _lock:
        data = _load()
        _e, part = _locate_profile(data, profile)
        if part is None:
            return
        _grow_known(part, episodes)
        _save(data)


def record_sources(profile, episodes, template, folder, final=None):
    """Downloads finished: note each episode's site on its Library entry (when the
    anime is there) and in its folder. Called from the download engine. `final`:
    the episode the site called the last one (its page says so), if downloaded."""
    episodes = sorted({int(e) for e in episodes or []})
    if not episodes or not template:
        return
    when = time.time()
    write_folder_source(folder, template, episodes, when)
    with _lock:
        data = _load()
        e, part = _locate_profile(data, profile)
        if part is None:
            return
        sources = part.setdefault("sources", {})
        for ep in episodes:
            sources[str(ep)] = episode_source(template, ep, when)
        # An airing anime's episode count grows: a downloaded episode exists.
        _grow_known(part, episodes)
        if final:
            part["final_ep"] = int(final)
            _grow_known(part, [int(final)])
        _save(data)


# ------------------------------------------------------------ status events

def _total_eps(part):
    try:
        first, last = int(part.get("first_ep") or 1), int(part.get("max_ep") or 0)
    except (TypeError, ValueError):
        return []
    return list(range(first, last + 1)) if last >= first else []


def _grow_known(part, episodes):
    """An episode that was downloaded or played exists: the season's known episode
    count follows. max_ep is only re-read from the site on "Refresh episodes", so
    an airing anime stayed at the count it had when added ("5 / 1 watched")."""
    top = max((int(e) for e in episodes), default=0)
    if top > int(part.get("max_ep") or 0):
        part["max_ep"] = top


def news_records(shows):
    """anime_news's records, read from its file when not given ({} if it can't be)."""
    if shows is not None:
        return shows if isinstance(shows, dict) else {}
    try:
        from utils import anime_news
        return anime_news.load()["shows"]
    except Exception:
        return {}


def season_news(entry, shows=None):
    """What Anime news knows about this entry's own season:
        ended     True, False, or None when nothing says
        applies   news describes this very season (so next_at, next_ep, when and
                  episodes are about it)
        kind, next_at, next_ep, when, episodes   from that state when it applies

    Anime news knows the state of the anime's NEWEST season on AniList. Which
    season this entry is comes from season numbers, not from the AniList match:
    news matches a title to the anime's first season ("Black Clover 2nd Season" ->
    "Black Clover") and follows the sequels from there. So:
      * the newest season is this one (same AniList entry, or the same season
        number, "2nd Season" = "Season 2" = "II"): its state decides -- airing or
        coming means it hasn't ended;
      * the newest season is a later one: this one ended -- unless the entry also
        holds the newer seasons and the newest is still airing or coming;
      * anything else (on hiatus, cancelled, numbers that don't tell): None.
    `shows`: anime_news's records (read from its file when not given)."""
    out = {"ended": None, "applies": False, "kind": None, "next_at": None, "next_ep": None,
           "when": "", "episodes": None}
    rec = news_records(shows).get(entry.get("url"))
    state = (rec or {}).get("state") or {}
    kind = state.get("kind")
    if not rec or not rec.get("anilist_id") or kind not in ("airing", "coming", "finished", "waiting"):
        return out
    airing = kind in ("airing", "coming")
    if state.get("anilist_id") == rec.get("anilist_id"):
        applies = True
    else:
        from core.schedule import season_number
        mine = season_number(entry.get("title") or "") or 1
        newest = season_number(state.get("season_title") or "") or 1
        if mine < newest:
            out["ended"] = not (airing and len(entry.get("parts") or []) > 1)
            return out
        applies = mine == newest > 1
    if not applies:
        return out
    episodes = state.get("episodes")
    out.update(ended=not airing, applies=True, kind=kind, when=state.get("when") or "",
               next_at=state.get("next_at") if isinstance(state.get("next_at"), (int, float)) else None,
               next_ep=state.get("next_ep"),
               episodes=int(episodes) if isinstance(episodes, int) and episodes > 0 else None)
    return out


def season_ended(entry, shows=None):
    """Has the anime stopped airing? True, False, or None (see season_news)."""
    return season_news(entry, shows)["ended"]


def _known_eps(part):
    """A season's episodes known to exist: the site's count, and up to the one it
    marked as the last."""
    first = int(part.get("first_ep") or 1)
    return set(_total_eps(part)) | set(range(first, int(part.get("final_ep") or 0) + 1))


def all_watched(entry):
    """Every episode known to exist is watched (and at least one is known)."""
    known = [(p, _known_eps(p)) for p in entry.get("parts") or []]
    if not any(eps for _p, eps in known):
        return False
    return all(eps <= set(p.get("watched", [])) for p, eps in known)


def _short_of_anilist(entry, total):
    """The season on AniList has more episodes than the Library knows of: its
    list is stale (a season finished on AniList while the site's list was read
    early -- BLEACH Kashin-tan, "2 of 2 watched" of 13). Counted, not numbered:
    sites number some seasons on from the last (Ep 9 first)."""
    parts = entry.get("parts") or []
    return bool(total and parts and len(_known_eps(parts[-1])) < total)


_ASK = object()


def is_finished(entry, ended=_ASK, total=_ASK):
    """Every episode is watched AND the anime is over.

    "Every known episode watched" alone moved airing anime to Completed: the
    known episodes of an airing season are only the ones out so far. So it also
    takes knowing the season ended -- Anime news says so (season_news), or the
    site marked its last episode (part["final_ep"], from the "(Final)" download)
    -- and not knowing of more episodes than the Library has (AniList's count,
    `total`). Anime news saying it is still airing wins over everything."""
    parts = entry.get("parts") or []
    if not all_watched(entry):
        return False
    if ended is _ASK or total is _ASK:
        news = season_news(entry)
        ended = news["ended"] if ended is _ASK else ended
        total = news["episodes"] if total is _ASK else total
    if _short_of_anilist(entry, total):
        return False
    if ended is not None:
        return ended
    if parts and parts[-1].get("final_ep"):
        return True
    return _over_on_anilist(entry)


def _over_on_anilist(entry):
    """AniList's kept record of the last part's own entry says it's over, and it
    has no more episodes than are known here. Anime news follows a show's newest
    season, so it says nothing of a film: one watched stayed in Watching."""
    from core import next_season, right_show
    aid = next_season.own_id(entry)
    known = right_show.kept_media(aid) if aid else None
    return bool(known and known.get("status") == "FINISHED" and known.get("episodes")
                and not _short_of_anilist(entry, known["episodes"]))


def _on_activity(entry):
    """Downloading or playing: an anime still on "watch later" is now being watched."""
    entry.pop("later_before", None)
    if entry.get("status") == LATER:
        entry["status"] = WATCHING


def _complete(entry):
    """The season is over and every episode is watched: Completed. Moving there
    (not being there) asks the app to look for the next season (ui/next_season.py),
    once; anime already in Completed before never ask."""
    if entry.get("status") != COMPLETED:
        entry["next_season_due"] = time.time()
    entry["status"] = COMPLETED


def _reopened(entry):
    """Back to Watching: there is more of this season, nothing to look for yet."""
    entry["status"] = WATCHING
    entry.pop("next_season_due", None)
    entry.pop("next_season_retry", None)


def _on_watched(entry):
    if is_finished(entry):
        _complete(entry)
        entry.pop("status_by_user", None)
    else:
        _on_activity(entry)


# A finish older than this is no longer news: it isn't asked about any more.
NEXT_SEASON_FOR = 7 * 24 * 3600


def next_season_due(now=None):
    """Library anime just finished whose next season is still to be looked for:
    oldest finish first, none waiting to retry (AniList unreachable last time)."""
    now = time.time() if now is None else now
    out = []
    for e in entries():
        try:
            due = float(e.get("next_season_due") or 0)
            retry = float(e.get("next_season_retry") or 0)
        except (TypeError, ValueError):
            continue
        if due and e.get("status") == COMPLETED and now - due < NEXT_SEASON_FOR and retry <= now:
            out.append((due, e))
    return [e for _due, e in sorted(out, key=lambda d: d[0])]


def next_season_done(url, retry_at=None):
    """The next season was looked for: asked no more -- or, `retry_at`, asked
    again from then (AniList couldn't be reached)."""
    with _lock:
        data = _load()
        e = _find(data, url)
        if e is None:
            return False
        if retry_at:
            e["next_season_retry"] = retry_at
        else:
            e.pop("next_season_due", None)
            e.pop("next_season_retry", None)
        _save(data)
        return True


def reconcile_statuses(shows=None):
    """Statuses the app set, put right with what is known now (the Library calls
    this when it opens): an anime in Completed that is still airing, has
    episodes not watched yet (moved there while its count was stale), or has
    fewer episodes than AniList lists goes back to Watching; one whose every
    episode is watched moves to Completed once it is known to be over. A status
    the user chose is left alone. Returns the urls that moved."""
    shows = news_records(shows)
    moved, grown = [], False
    with _lock:
        data = _load()
        for e in data["entries"]:
            # Counts saved before they grew with each episode ("5 / 1 watched").
            for part in e.get("parts") or []:
                before = int(part.get("max_ep") or 0)
                if before:
                    _grow_known(part, part.get("watched", []))
                    grown |= int(part.get("max_ep") or 0) != before
            if e.get("status_by_user") or e.get("status") == LATER:
                continue
            news = season_news(e, shows)
            finished = is_finished(e, news["ended"], news["episodes"])
            # Completed with nothing known either way and every episode watched:
            # left as it is (it may well be over).
            if e.get("status") == COMPLETED and not finished and (
                    news["ended"] is False or not all_watched(e) or _short_of_anilist(e, news["episodes"])):
                _reopened(e)
                moved.append(e["url"])
            elif e.get("status") == WATCHING and finished:
                _complete(e)                # finished: watched it all, and now it's known to be over
                moved.append(e["url"])
        if moved or grown:
            _save(data)
    return moved


def airing_due(shows=None, now=None):
    """Library anime whose episode list to read again: airing (Anime news, this
    very season), a new episode out since the list was last read (news' next
    episode time has passed), and an anime page to read it from. The list is
    otherwise only read on "Refresh episodes", so an airing anime's unwatched
    new episodes stayed unknown to the Library."""
    shows = news_records(shows)
    now = time.time() if now is None else now
    due = []
    for e in entries():
        url = e.get("url") or ""
        parts = e.get("parts") or []
        if not url.startswith("http") or not parts:
            continue
        news = season_news(e, shows)
        if news["kind"] != "airing" or not news["next_at"]:
            continue
        out = news["next_at"] <= now
        try:
            checked = float(e.get("parts_checked_at") or 0)
        except (TypeError, ValueError):
            checked = 0.0
        if out and checked < news["next_at"]:
            due.append(url)
            continue
        # Read after the episode aired but before the site had it (subtitled
        # releases come hours later): it wasn't looked for again until the NEXT
        # episode aired, a week on -- and not even then once Anime news had moved
        # on to that one. While the list has fewer episodes than have aired, it is
        # read again every READ_AGAIN_EVERY. Counted, not numbered (sites number
        # some seasons on from the last).
        next_ep = news["next_ep"]
        aired = (next_ep if out else next_ep - 1) if isinstance(next_ep, int) else 0
        if aired > 0 and len(_known_eps(parts[-1])) < aired and now - checked >= READ_AGAIN_EVERY:
            due.append(url)
    return due


READ_AGAIN_EVERY = 3 * 3600      # s: an aired episode the site's list still lacks is looked for again


def _locate_template(data, template):
    """(entry, part) whose part downloads the same episodes as `template`."""
    if not template:
        return None, None
    key = _part_key(template)
    for e in data["entries"]:
        for p in e.get("parts", []):
            if p.get("template") and _part_key(p["template"]) == key:
                return e, p
    return None, None


def _profile_snapshot(profile):
    from utils.config import sites_data, config_lock
    with config_lock:
        data = sites_data.get(profile)
        return json.loads(json.dumps(data)) if isinstance(data, dict) else None


def _entry_for_profile(profile, snapshot):
    """A new Library entry for a downloaded profile, built like a folder scan
    builds one (utils/library_scan), or None."""
    try:
        from utils.config import app_settings, config_lock, get_watchlist
        from utils.library_scan import entry_for_profile
        with config_lock:
            download_dir = app_settings.get("download_dir", "")
        return entry_for_profile(profile, snapshot, download_dir, get_watchlist())
    except Exception:
        return None


def _torrent_entry(profile, snapshot):
    """A new Library entry for a torrent profile (made from Search for a show no
    site has), or None for any other profile."""
    from core.anilist_search import DOMAIN, LINK
    snapshot = snapshot or {}
    aid = snapshot.get("anilist_id")
    if not isinstance(aid, int) or aid <= 0 or not snapshot.get("torrent_names"):
        return None
    bounds = snapshot.get("episode_bounds") or [1, 1]
    try:
        first, last = int(bounds[0]), int(bounds[1])
    except (TypeError, ValueError, IndexError):
        first, last = 1, 1
    # Followed: the Watchlist's title and poster, not the folder name
    # ("Kaguya-sama wa Kokurasetai Tensaitachi..." with its "?" and ":" gone).
    followed = {}
    try:
        from utils.config import get_watchlist
        followed = next((w for w in get_watchlist() if w.get("url") == LINK.format(aid)), {})
    except Exception:
        pass
    cover = followed.get("cover") or ""
    return {"url": LINK.format(aid), "title": followed.get("title") or profile or "Anime", "domain": DOMAIN,
            "cover": cover if cover and os.path.exists(cover) else "",
            "status": LATER, "added": time.time(),
            "parts": [{"label": "", "template": "", "max_ep": last, "first_ep": first,
                       "profile": profile, "watched": [], "progress": {}}],
            "history": [], "last_played": None,
            "torrent_names": list(snapshot.get("torrent_names") or [])}


# The profile a run is downloading right now: the Library says so on its row. Kept
# in memory only, so a run the app was closed on isn't "downloading" forever.
_downloading = None


def is_downloading(entry):
    return bool(_downloading) and any(p.get("profile") == _downloading for p in entry.get("parts") or [])


def start_download(profile):
    """A run started for `profile`: its anime is in the Library from now on, being
    watched, not only once every episode is there (hours later, for a season).
    Returns True when the Library has it."""
    global _downloading
    _downloading = profile
    return _with_entry(profile, _started)


def end_download(profile):
    """Its run is over (its history line comes with record_download)."""
    global _downloading
    if _downloading == profile:
        _downloading = None


def _started(entry):
    if entry.get("status") == LATER:
        entry["status"] = WATCHING
        entry["later_before"] = True       # nothing downloaded in the end: back there


def record_download(profile, episodes_str, status, notes):
    """A download finished/failed/was cancelled for `profile`. Adds it to that
    anime's history. Returns True if recorded."""
    from utils.config import app_settings, config_lock
    with config_lock:
        download_dir = app_settings.get("download_dir", "")

    def add(e):
        e.setdefault("history", []).insert(0, {
            "date": datetime.now().strftime("%b %d, %Y • %I:%M %p"),
            "profile": profile, "episodes": str(episodes_str),
            "status": str(status), "notes": str(notes or ""),
        })
        del e["history"][200:]
        if status in ("Success", "Partial"):
            _on_activity(e)
        elif e.pop("later_before", None) and e.get("status") == WATCHING and not any(
                episode_files(part_folder(p, download_dir)) for p in e.get("parts") or []):
            e["status"] = LATER            # stopped with some there: those are ready to watch
    return _with_entry(profile, add)


def _with_entry(profile, change):
    """change(entry) on the Library entry `profile` downloads for, saved. A profile
    no entry is linked to is matched to the entry with the same episode link (and
    linked), else its anime is added to the Library -- the Library is where
    downloads are shown, so none goes unseen. False when there is no entry to be."""
    # Everything that needs config_lock is read before _lock: the GUI thread takes
    # config_lock then _lock (resolve_profiles), so the reverse could deadlock.
    snapshot = _profile_snapshot(profile)
    template = (snapshot or {}).get("url", "")
    candidate = _entry_for_profile(profile, snapshot) if template else None
    torrent = None if template else _torrent_entry(profile, snapshot)
    with _lock:
        data = _load()
        e, _p = _locate_profile(data, profile)
        if e is None:
            e, p = _locate_folder(data, safe_folder_name(profile or ""))
        if e is None and template:
            e, p = _locate_template(data, template)
            if p is not None and not p.get("profile"):
                p["profile"] = profile
        if e is None and torrent is not None:
            # A show no site has: its AniList entry, its unlinked season linked.
            e = _find(data, torrent["url"])
            if e is None:
                e = torrent
                data["entries"].append(e)
            else:
                # Its season, not linked yet, is linked. One already linked to
                # another profile (a Watchlist download, then a Search one) is
                # left alone: a second copy of the same season would be wrong.
                free = [p for p in e.get("parts", []) if not p.get("template") and not p.get("profile")]
                if free:
                    free[0]["profile"] = profile
                elif not e.get("parts"):
                    e["parts"] = torrent["parts"]
        if e is None and candidate is not None:
            e = _find(data, candidate["url"])      # its page is here, its season isn't
            if e is None:
                e = candidate
                data["entries"].append(e)
            else:
                e.setdefault("parts", []).extend(candidate["parts"])
        if e is None:
            return False
        change(e)
        _save(data)
        return True


def edit_watched(part, added=(), removed=()):
    """Tick `added` and untick `removed` on `part`, in place. True when anything
    was newly ticked.

    Unticking says "I haven't seen this yet", so a later episode's half-way
    progress goes too. Otherwise that episode stayed Continue's pick no matter
    what was unticked: an accidental jump to Ep 28 kept every Next on 28, and the
    episode grid had no way to undo it."""
    removed = {int(x) for x in removed}
    before = set(part.get("watched", []))
    after = (before - removed) | {int(x) for x in added}
    progress = part.get("progress") or {}
    if removed:
        first = min(removed)
        for key in [k for k in progress if str(k).isdigit() and int(k) > first]:
            del progress[key]
    part["watched"] = sorted(after)
    for ep in after:
        progress.pop(str(ep), None)
    return bool(after - before)


def clear_history(url):
    """Forget an anime's download history (its episodes and watch state stay)."""
    return update(url, history=[])


def part_ident(part):
    """What identifies a season across reloads: its episode link, or -- found
    only as a folder -- its folder."""
    t = part.get("template")
    return ("t", _part_key(t)) if t else ("f", safe_folder_name(part.get("profile") or "").lower())


def seen_elsewhere():
    """AniList ids of the seasons, films and specials marked as watched in a Watch
    order without being in the Library: watched before the app, or somewhere else."""
    with _lock:
        ids = _load().get("seen_elsewhere")
    return {i for i in ids if isinstance(i, int)} if isinstance(ids, list) else set()


def mark_seen_elsewhere(anilist_id, seen=True):
    with _lock:
        data = _load()
        kept = data.get("seen_elsewhere")
        ids = {i for i in kept if isinstance(i, int)} if isinstance(kept, list) else set()
        data["seen_elsewhere"] = sorted(ids | {int(anilist_id)} if seen else ids - {int(anilist_id)})
        _save(data)


def mark_season(url, part_index, anilist_id, seen=True):
    """A season of this entry was watched before the app, or somewhere else (or
    wasn't after all): every episode ticked, or none. The entry stays on the
    list it is on -- it wasn't watched now. The season is found by its AniList
    id, or by its place when the site's page gave it none."""
    with _lock:
        data = _load()
        e = _find(data, url)
        if e is None:
            return False
        parts = e.get("parts") or []
        part = next((p for p in parts if p.get("anilist_id") == anilist_id), None) or _part_of(e, part_index)
        if part is None:
            return False
        if seen:
            _mark_watched(part, _total_eps(part))
        else:
            part["watched"] = []
        _save(data)
        return True


def _part_of(e, part_index, ident=None):
    """e's part at `part_index`, or -- if the parts moved since it was read --
    the one `ident` (part_ident) names."""
    parts = e.get("parts") or []
    part = parts[part_index] if 0 <= part_index < len(parts) else None
    if ident is not None and (part is None or part_ident(part) != ident):
        part = next((p for p in parts if part_ident(p) == ident), None)
    return part


def mark_cleaned(url, part_index, episodes, ident=None):
    """Record episodes deleted after watching, so they don't count as missing."""
    with _lock:
        data = _load()
        e = _find(data, url)
        part = _part_of(e, part_index, ident) if e is not None else None
        if part is None:
            return False
        part["cleaned"] = sorted(set(part.get("cleaned", [])) | {int(x) for x in episodes})
        _save(data)
        return True


def change_watched(url, part_index, added=(), removed=(), ident=None):
    """Tick `added` and untick `removed`, leaving every other episode as it is
    now -- including ones mpv.net ticked meanwhile and ones the grid didn't show.
    `ident` (part_ident) finds the season if the parts moved since it was read."""
    with _lock:
        data = _load()
        e = _find(data, url)
        part = _part_of(e, part_index, ident) if e is not None else None
        if part is None:
            return False
        if edit_watched(part, added, removed):
            _on_watched(e)
        _save(data)
        return True


# ------------------------------------------------------ mpv.net progress log
#
# assets/mpvnet/scripts/aed-progress.lua appends one JSON line per played file:
#   {"path": "...\\<Profile>\\<Profile> Ep7.mp4", "percent": 93.1, "eof": false}
# Files are matched to an entry by their folder (the profile's download folder)
# and the "Ep<n>" in the name, so anything played in mpv.net counts -- from this
# app, Explorer, or mpv.net's own recent list.

def parse_log_line(line):
    """(folder name, episode, percent, eof) from one log line, or None."""
    try:
        rec = json.loads(line)
    except (TypeError, ValueError):
        return None
    if not isinstance(rec, dict):              # "123", "[1]", "null": not a record
        return None
    path = str(rec.get("path") or "")
    if not path.lower().endswith(VIDEO_EXTENSIONS):
        return None
    ep = episode_number(path.replace("\\", "/"))
    if ep is None:
        return None
    try:
        percent = float(rec.get("percent") or 0)
    except (TypeError, ValueError, OverflowError):
        percent = 0.0
    if percent != percent:                     # NaN
        percent = 0.0
    folder = os.path.basename(os.path.dirname(path.replace("/", "\\")))
    return folder, ep, percent, bool(rec.get("eof"))


def _earlier_episodes(part, ep):
    """The part's episodes before `ep` (from its first episode)."""
    try:
        first = int(part.get("first_ep") or 1)
    except (TypeError, ValueError):
        first = 1
    return set(range(first, ep))


def _mark_watched(part, episodes):
    """Add `episodes` to the part's watched set and drop their half-way progress.
    Returns True when any of them was not watched before."""
    watched = set(part.get("watched", []))
    new = set(episodes) - watched
    progress = part.get("progress") or {}
    for ep in episodes:
        progress.pop(str(ep), None)
    if new:
        part["watched"] = sorted(watched | new)
        _grow_known(part, new)
    return bool(new)


def fill_earlier_watched():
    """One-time catch-up for entries tracked before "playing episode N means the
    earlier ones were seen": fill each part up to its furthest watched or started
    episode. Returns True when anything changed."""
    changed = False
    with _lock:
        data = _load()
        if data.get("filled_earlier"):
            return False
        for e in data["entries"]:
            added = False
            for part in e.get("parts", []):
                reached = [*part.get("watched", []), *(int(k) for k in part.get("progress") or {})]
                if reached:
                    added |= _mark_watched(part, _earlier_episodes(part, max(reached)))
            if added:
                _on_watched(e)
                changed = True
        data["filled_earlier"] = True
        _save(data)
    return changed


def _apply_line(data, line):
    parsed = parse_log_line(line)
    if not parsed:
        return False
    folder, ep, percent, eof = parsed
    e, part = _locate_folder(data, folder)
    if e is None:
        return False
    e["last_played"] = {"profile": part.get("profile"), "ep": ep, "ts": time.time()}
    progress = part.setdefault("progress", {})
    # Playing episode N means 1..N-1 were seen (watched elsewhere, or
    # before tracking existed), even if N itself was only started.
    done = _earlier_episodes(part, ep)
    if eof or percent >= WATCHED_PERCENT:
        done.add(ep)
        # Actually seen, not just implied by a later episode: only these are
        # ever deleted on their own (utils/storage.py).
        finished = set(part.get("finished", []))
        if ep not in finished:
            part["finished"] = sorted(finished | {ep})
    elif ep not in part.get("watched", []):
        progress[str(ep)] = round(max(0.0, min(percent, 100.0)), 1)
    if _mark_watched(part, done):
        _on_watched(e)
    else:
        _on_activity(e)
    return True


def _apply_lines(data, lines):
    changed = False
    for line in lines:
        try:
            changed |= _apply_line(data, line)
        except Exception:
            continue                   # one odd line never costs the others
    return changed


def apply_progress(lines):
    """Fold log lines into the entries. Returns True when anything changed."""
    with _lock:
        data = _load()
        changed = _apply_lines(data, lines)
        if changed:
            _save(data)
    return changed


def ingest_log(log_path):
    """Read what mpv.net appended since last time and apply it. The lines and the
    new read position are saved together, so nothing read is ever skipped.
    Returns True when anything changed."""
    try:
        size = os.path.getsize(log_path)
    except OSError:
        return False
    with _lock:
        data = _load()
        try:
            offset = int(data.get("log_offset") or 0)
        except (TypeError, ValueError):
            offset = 0
        if size < offset:          # the log was cleared or replaced
            offset = 0
        if size == offset:
            return False
        try:
            with open(log_path, "rb") as f:
                f.seek(offset)
                chunk = f.read()
        except OSError:
            return False
        # Only whole lines; a line mpv is still writing is read next time.
        cut = chunk.rfind(b"\n")
        if cut < 0:
            return False
        lines = chunk[:cut].decode("utf-8", errors="replace").splitlines()
        changed = _apply_lines(data, lines)
        data["log_offset"] = offset + cut + 1
        _save(data)
    return changed


# --------------------------------------------------------- files and continue

_listing = threading.local()


@contextmanager
def cached_listing():
    """Within this block each folder is listed once: the Library builds every
    row from summary, next_episode and missing_episodes, which each list the
    same folders. Per thread, and nestable."""
    depth = getattr(_listing, "depth", 0)
    if not depth:
        _listing.cache = {}
    _listing.depth = depth + 1
    try:
        yield
    finally:
        _listing.depth = depth
        if not depth:
            _listing.cache = None


def episode_files(folder):
    """{episode: path} for the videos in a profile's folder ("<name> Ep<n>.<ext>")."""
    cache = getattr(_listing, "cache", None)
    if cache is not None and folder in cache:
        return dict(cache[folder])
    found = {}
    try:
        names = sorted(os.listdir(folder)) if folder else []
    except OSError:
        names = []
    for name in names:
        if not name.lower().endswith(VIDEO_EXTENSIONS):
            continue
        ep = episode_number(name)
        if ep is not None:
            found.setdefault(ep, os.path.join(folder, name))
    if cache is not None:
        cache[folder] = dict(found)
    return found


def part_folder(part, download_dir):
    if not part.get("profile") or not download_dir:
        return ""
    return os.path.join(download_dir, safe_folder_name(part["profile"]))


def episodes_folder(entry, download_dir):
    """The folder "Open folder" shows: the season played last when it has episodes
    on disk, else the newest season that does. "" when nothing is downloaded."""
    last = (entry.get("last_played") or {}).get("profile")
    parts = list(reversed(entry.get("parts") or []))
    for part in sorted(parts, key=lambda p: not (last and p.get("profile") == last)):
        folder = part_folder(part, download_dir)
        if folder and episode_files(folder):
            return folder
    return ""


def next_episode(entry, download_dir):
    """What "Continue" plays: (part index, episode, file or None, percent).

    An episode left part-way through comes first; otherwise the first unwatched
    episode after the last watched one. The season played last is looked at
    first, then the rest in order. None when nothing is left.
    """
    parts = entry.get("parts") or []
    last = (entry.get("last_played") or {}).get("profile")
    # The season played last first. A half-watched episode of an earlier season
    # than one already being watched is left behind: Season 1 Ep 5 stopped at 40%
    # stayed Continue's pick through all of Season 2.
    order = sorted(range(len(parts)), key=lambda i: not (last and parts[i].get("profile") == last))
    for i in order:
        part = parts[i]
        progress = {int(k): v for k, v in (part.get("progress") or {}).items()
                    if str(k).isdigit()}
        moved_on = not (last and part.get("profile") == last) and any(
            p.get("watched") or p.get("progress") for p in parts[i + 1:])
        if progress and not moved_on:
            ep = min(progress)
            files = episode_files(part_folder(part, download_dir))
            try:
                percent = float(progress[ep])
            except (TypeError, ValueError):
                percent = 0.0
            return i, ep, files.get(ep), percent
    for i in order:
        part = parts[i]
        watched = set(part.get("watched", []))
        files = episode_files(part_folder(part, download_dir))
        candidates = set(_total_eps(part)) | set(files)
        start = max(watched) if watched else 0
        later = sorted(ep for ep in candidates if ep > start and ep not in watched)
        if later:
            ep = later[0]
            return i, ep, files.get(ep), 0.0
    return None


def _done_with(part):
    """Episodes of a part that aren't wanted on disk any more: cleaned up by the
    app, or watched (and then deleted some other way, e.g. in Explorer)."""
    done = set()
    for key in ("cleaned", "watched"):
        for ep in part.get(key) or []:
            try:
                done.add(int(ep))
            except (TypeError, ValueError):
                pass
    return done


def missing_episodes(entry, download_dir):
    """(part index, [episodes]) the site lists but that aren't downloaded and
    haven't been watched, for the first part that has any and whose episode
    link is known (or that torrents download: torrent_only); else None."""
    for i, part in enumerate(entry.get("parts") or []):
        if not part.get("template") and not torrent_only(entry):
            continue
        files = episode_files(part_folder(part, download_dir))
        done = _done_with(part)
        missing = [ep for ep in _total_eps(part) if ep not in files and ep not in done]
        if missing:
            return i, missing
    return None


def missing_from(entry, part_index, ep, download_dir):
    """The episodes of one part, from `ep` on, that aren't downloaded -- what a
    "Ep N isn't downloaded" card downloads. At least [ep] when ep isn't on disk."""
    parts = entry.get("parts") or []
    if not 0 <= part_index < len(parts):
        return []
    files = episode_files(part_folder(parts[part_index], download_dir))
    done = _done_with(parts[part_index])
    missing = [e for e in _total_eps(parts[part_index])
               if e >= ep and e not in files and e not in done]
    if ep not in files and ep not in missing:
        missing.insert(0, ep)
    return missing


def playlist_from(entry, part_index, ep, download_dir):
    """The file for `ep` and every downloaded episode after it in that part."""
    part = entry["parts"][part_index]
    files = episode_files(part_folder(part, download_dir))
    return [files[e] for e in sorted(files) if e >= ep]


# Skip-time detection compares each episode with its neighbours and needs three
# in the folder (utils/intro_detect.py), so clean-up never leaves fewer.
MIN_EPISODES_KEPT = 3


def cleanup_candidates(entry, download_dir, keep, finished_only=True):
    """{part index: [(episode, path)]} of watched episodes to delete, keeping the
    last `keep` (utils/storage.py deletes them).

    Per season, everything at or below (furthest episode seen - keep) goes, but
    never:
      * with `finished_only` (the automatic pass), an episode not played to the
        end in mpv.net -- ticked by hand, or implied by playing a later one (a
        jump to Ep 28 by mistake ticks 1-27);
      * an episode unticked, left part-way, or the last one played (it may be
        open in mpv.net right now);
      * anything of an anime marked keep_all;
      * the folder below MIN_EPISODES_KEPT episodes, or the two episodes before
        one still waiting for its skip times (detection needs them).
    """
    if entry.get("keep_all") or keep is None or keep < 0:
        return {}
    from utils.skip_times import SKIP_FILE, is_current, read_skip_file
    last = entry.get("last_played") or {}
    out = {}
    for i, part in enumerate(entry.get("parts") or []):
        folder = part_folder(part, download_dir)
        files = episode_files(folder)
        if len(files) <= MIN_EPISODES_KEPT:
            continue
        watched = set(part.get("watched", []))
        seen = set(part.get("finished", [])) & watched if finished_only else watched
        if not seen:
            continue
        line = max(seen) - keep
        progress = {int(k) for k in (part.get("progress") or {}) if str(k).isdigit()}
        playing = last.get("ep") if last.get("profile") == part.get("profile") else None
        doomed = {ep for ep in files
                  if ep in seen and ep <= line and ep not in progress and ep != playing}
        if not doomed:
            continue
        if os.path.isfile(os.path.join(folder, SKIP_FILE)):
            skips = read_skip_file(folder).get("episodes") or {}
            order = sorted(files)
            for ep in order:
                if ep not in doomed and not is_current(
                        skips.get(os.path.basename(files[ep])), files[ep]):
                    doomed -= set([e for e in order if e < ep][-2:])
        room = len(files) - MIN_EPISODES_KEPT
        picked = sorted(doomed)[:max(0, room)]
        if picked:
            out[i] = [(ep, files[ep]) for ep in picked]
    return out


def summary(entry, download_dir):
    """(watched, total, downloaded) across all parts. total is 0 when unknown.
    The total counts every episode known to exist -- the site's count, plus any
    watched or downloaded since -- so it is never below the watched count."""
    watched = total = downloaded = 0
    for part in entry.get("parts") or []:
        files = episode_files(part_folder(part, download_dir))
        seen = set(part.get("watched", []))
        watched += len(seen)
        total += len(set(_total_eps(part)) | seen | set(files)) if _total_eps(part) else 0
        downloaded += len(files)
    return watched, total, downloaded
