"""Openings and endings from AniSkip (api.aniskip.com), when there are too few
episodes in a folder to find them from the audio.

utils/intro_detect.py needs three episodes (two neighbours must agree on where
the opening is), so a fresh season's first two episodes had no "Skip opening".
AniSkip is a crowd-sourced database of skip times, keyed by MyAnimeList id and
episode. This fills those episodes from it, into the same hidden .aed-skip.json
(utils/skip_times.py) with "source": "aniskip"; once the folder has three
episodes, the audio detection takes over and replaces them.

Only times submitted for an episode of the same length (within LENGTH_TOLERANCE
seconds) are used: a release with a logo cut in front, or a different cut, would
have every time shifted, and skipping part of the episode is worse than not
skipping (the rule intro_detect.py follows).

Which MyAnimeList entry: the anime's AniList match from Anime news (or a fresh
AniList search for the Library title), then the sequels followed to this
folder's season number ("2nd Season", "Season 2", "II"), as utils/watch_later.
season_news reads seasons. AniList gives each entry's MyAnimeList id.

Only folders that belong to a Library anime are looked up.
"""

import json
import os
import time
import urllib.error
import urllib.request

from utils.config import APP_VERSION

API_URL = "https://api.aniskip.com/v2/skip-times"
TIMEOUT = 15                 # seconds per request
REQUEST_GAP = 0.5            # seconds between requests
LENGTH_TOLERANCE = 3.0       # s: submitted episode length vs. this file's
MIN_LENGTH, MAX_LENGTH = 20.0, 180.0   # s: a plausible opening / ending
RETRY_SECONDS = 24 * 3600    # an episode AniSkip had no opening for is asked again ...
GIVE_UP_SECONDS = 14 * 24 * 3600       # ... daily, for two weeks after it was first asked
MAL_FOUND_SECONDS = 30 * 24 * 3600     # how long a found MyAnimeList id is kept
MAL_MISSING_SECONDS = 7 * 24 * 3600    # ... and how long "no match" is
SOURCE = "aniskip"


class AniSkipError(Exception):
    """AniSkip couldn't be reached or answered with an error (not "none found")."""


# ------------------------------------------------------------------ network

def get(mal_id, episode):
    """AniSkip's answer for one episode: its JSON, or {"found": False} when it has
    nothing (it answers 404 then)."""
    url = (f"{API_URL}/{int(mal_id)}/{int(episode)}"
           "?types[]=op&types[]=ed&episodeLength=0")
    req = urllib.request.Request(url, headers={
        "Accept": "application/json", "User-Agent": f"AutoEpisodesDownloader/{APP_VERSION}"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {"found": False, "results": []}
        raise AniSkipError(f"AniSkip answered HTTP {e.code}") from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise AniSkipError(f"AniSkip couldn't be reached ({type(e).__name__})") from e


def pick_times(answer, length):
    """{"op": [start, end] | None, "ed": ...} from AniSkip's answer, for a file
    `length` seconds long: only times submitted for an episode of that length,
    the closest one per kind, and only a plausible segment inside the file."""
    out = {"op": None, "ed": None}
    if not length or not isinstance(answer, dict) or not answer.get("found"):
        return out
    best = {}
    for r in answer.get("results") or []:
        if not isinstance(r, dict) or r.get("skipType") not in out:
            continue
        try:
            start = float(r["interval"]["startTime"])
            end = float(r["interval"]["endTime"])
            off = abs(float(r.get("episodeLength") or 0) - length)
        except (KeyError, TypeError, ValueError):
            continue
        if off > LENGTH_TOLERANCE or not (MIN_LENGTH <= end - start <= MAX_LENGTH):
            continue
        if start < 0 or end > length + 1:
            continue
        kind = r["skipType"]
        if kind not in best or off < best[kind][0]:
            best[kind] = (off, [round(start, 2), round(min(end, length), 2)])
    for kind, (_off, seg) in best.items():
        out[kind] = seg
    return out


# ------------------------------------------------------------------ which anime

def library_part(folder):
    """(entry, part) of the Library anime whose season downloads into `folder`,
    or (None, None)."""
    from utils import watch_later as wl
    key = os.path.normcase(os.path.abspath(folder or ""))
    download_dir = os.path.dirname(os.path.abspath(folder or ""))
    for e in wl.entries():
        for p in e.get("parts") or []:
            f = wl.part_folder(p, download_dir)
            if f and os.path.normcase(os.path.abspath(f)) == key:
                return e, p
    return None, None


def season_of(entry, part):
    """This part's season number: from its label, its profile (the site's name for
    the season), or the entry's title; 1 when none says."""
    from core.schedule import season_number
    for text in (part.get("label"), part.get("profile"), entry.get("title")):
        n = season_number(text or "")
        if n:
            return n
    return 1


def find_mal_id(entry, part, fetch=None, gap=REQUEST_GAP, shows=None):
    """(MyAnimeList id, episode count) of this part's season, or (None, None) when
    AniList has no match; the count is None while AniList doesn't know it.
    Raises anime_news.NewsError when AniList can't be reached."""
    from core.schedule import season_number
    from utils import anime_news as news
    from utils import watch_later as wl
    fetch = fetch or news.post
    title = entry.get("title") or ""
    start = (wl.news_records(shows).get(entry.get("url")) or {}).get("anilist_id")
    if not start:
        m = news.best_match(title, news.search(news.search_text(title), fetch))
        start = m and m.get("id")
        if not start:
            return None, None
        if gap:
            time.sleep(gap)
    m = news.media(start, fetch)
    if not m:
        return None, None
    want = season_of(entry, part)
    have = season_number(news.site_name(m)) or season_number(news.display_title(m)) or 1
    if want < have:
        return None, None           # matched to a later season than this one
    for _ in range(want - have):
        sequels = news._sequels(m)
        if not sequels:
            return None, None
        if gap:
            time.sleep(gap)
        m = news.media(sequels[0]["id"], fetch) or sequels[0]
    mal, count = m.get("idMal"), m.get("episodes")
    if not (isinstance(mal, int) and mal > 0):
        return None, None
    return mal, (count if isinstance(count, int) and count > 0 else None)


def season_episode(ep, part, episodes=None):
    """The episode's number within its season, as AniSkip counts. The site's own
    number, unless the season can't have it: a site that keeps counting across
    seasons lists season 2 of a 12-episode season 1 from Ep 13 -- then counted from
    the part's first episode. None when that doesn't fit either."""
    if not episodes or ep <= episodes:
        return ep
    first = int(part.get("first_ep") or 1)
    n = ep - first + 1
    return n if first > 1 and 1 <= n <= episodes else None


# ------------------------------------------------------------------ a folder

def _due(entry, path, now, force):
    """Does this episode need asking AniSkip?"""
    from utils.skip_times import is_current
    if not is_current(entry, path):
        return True
    if entry.get("source", "audio") != SOURCE:
        return False                # found from the audio: better than AniSkip
    if entry.get("op"):
        return False
    if force:
        return True
    first = entry.get("first_checked") or entry.get("checked_at") or 0
    return (now - (entry.get("checked_at") or 0) >= RETRY_SECONDS
            and now - first < GIVE_UP_SECONDS)


def fill_folder(folder, force=False, should_stop=lambda: False, answer=get, find=find_mal_id,
                duration=None, now=time.time, gap=REQUEST_GAP):
    """Ask AniSkip for the openings/endings of the episodes in `folder` that have
    none from the audio, and save what it has. Returns how many episodes were
    asked (0 when nothing was due, the folder isn't a Library anime's, or AniList
    has no match), or -1 when AniList or AniSkip couldn't be reached."""
    from utils import anime_news as news
    from utils.skip_times import SKIP_FILE, read_skip_file, stamp
    from utils.watch_later import episode_files, write_hidden_json
    if duration is None:
        from utils.library_scan import video_duration as duration
    t = now()
    files = sorted(episode_files(folder).items()) if folder else []
    data = read_skip_file(folder) if files else {}
    eps = dict(data.get("episodes") or {})
    todo = [(n, p) for n, p in files if _due(eps.get(os.path.basename(p)), p, t, force)]
    if not todo:
        return 0
    entry, part = library_part(folder)
    if entry is None:
        return 0
    cache = data.get(SOURCE) if isinstance(data.get(SOURCE), dict) else {}
    keep = MAL_FOUND_SECONDS if cache.get("mal_id") else MAL_MISSING_SECONDS
    if cache and not force and t - (cache.get("checked_at") or 0) < keep:
        mal, count = cache.get("mal_id"), cache.get("episodes")
    else:
        try:
            mal, count = find(entry, part)
        except news.NewsError:
            return -1               # not saved: asked again on the next visit
        cache = {"mal_id": mal, "episodes": count, "checked_at": t}
    data[SOURCE] = cache
    asked = 0
    status = 0
    if mal:
        for n, p in todo:
            if should_stop():
                break
            length = duration(p) or 0.0
            number = season_episode(n, part, count)
            if not length or number is None:
                continue
            if asked and gap:
                time.sleep(gap)
            try:
                times = pick_times(answer(mal, number), length)
            except AniSkipError:
                status = -1
                break               # offline: the rest are asked next time
            try:
                saved = stamp(p)
            except OSError:
                continue
            old = eps.get(os.path.basename(p)) or {}
            same = old.get("source") == SOURCE and old.get("size") == saved["size"]
            first = old.get("first_checked") if same else None
            saved.update({"op": times["op"], "ed": times["ed"], "source": SOURCE,
                          "checked_at": t, "first_checked": first or t})
            eps[os.path.basename(p)] = saved
            asked += 1
    names = {os.path.basename(p) for _n, p in files}
    data["episodes"] = {k: v for k, v in eps.items() if k in names}
    data.setdefault("version", 1)
    write_hidden_json(os.path.join(folder, SKIP_FILE), data)
    return status or asked
