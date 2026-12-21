"""Every followed and saved show tied to its AniList entry.

AniList and the torrent sites are where the app looks first: when a new episode
airs (AniList), whether a release group has it (Nyaa, Torrentio), which names
the groups use. A download site is the fallback. Shows followed or saved before
that were kept by their site's page alone; this finds each one's AniList entry
by the site's title, once, and keeps it on the entry ("anilist_id") and on its
Downloader profile (its AniList names join the torrent search).

Matching is strict, as Search's (core/anilist_search.site_match) the other way
round: a title written the same way, or the same letter for letter and the same
season, and only when a single AniList entry is. A show nothing certain is found
for stays on its site, checked as before, and is asked about again after
RETRY_DAYS.
"""

import time
from utils.app_log import get as _get_log

_log = _get_log(__name__)          # app.log (utils/app_log.py)

RETRY_DAYS = 7


def _names(result):
    return [n for n in (result.get("names") or [result.get("title")]) if n]


def match(title, results):
    """The AniList result (core/anilist_search.result's shape) that is certainly
    the show a site calls `title`, or None."""
    import html
    from core.anilist_search import _exact, _same
    from core.schedule import normalize_title, season_number
    title = html.unescape(title or "").strip()
    if not title:
        return None
    results = [r for r in results or () if r.get("id")]
    series = [r for r in results if not r.get("movie")]
    want_season = season_number(title)

    def unique(found):
        found = list({r["id"]: r for r in found}.values())
        return found[0] if len(found) == 1 else None

    # 1. Written the same way.
    found = unique(r for r in results if any(_exact(n) == _exact(title) for n in _names(r)))
    if found:
        return found
    # 2. The same letter for letter, of the same season.
    want = _same(title)
    found = unique(r for r in series for n in _names(r)
                   if _same(n) == want and season_number(n) == want_season)
    if found:
        return found
    # 3. The same name once season words are set aside, and the same season
    # stated ("Tensei Shitara Ken Deshita II" = "... Deshita 2nd Season"). Both
    # must state it: a title with none could be any season.
    core = normalize_title(title)
    if want_season and core:
        found = unique(r for r in series for n in _names(r)
                       if normalize_title(n) == core and season_number(n) == want_season)
        if found:
            return found
    return None


def find(title, search=None):
    """(AniList id, its names) for the show a site calls `title`, or (None, [])
    when nothing certain is found. Raises what `search` raises when AniList
    can't be reached (the caller tries again later)."""
    from core import anilist_search as al
    from core.schedule import normalize_title, season_number
    ask = search or (lambda q: al.search(q)[0])
    queries = al.site_queries([title])
    if season_number(title):
        # AniList's search finds nothing for "Tensei Shitara Ken Deshita II";
        # without the season words it lists "... Deshita 2nd Season".
        queries.append(normalize_title(title))
    seen = set()
    for query in queries:
        if not query:
            continue
        if query.lower() in seen:
            continue
        seen.add(query.lower())
        found = match(title, ask(query))
        if found:
            return int(found["id"]), _names(found)
    return None, []


def due(entry, now=None):
    """Not tied to AniList yet, and not asked about in RETRY_DAYS."""
    from core.anilist_search import anilist_of
    if anilist_of(entry) is not None:
        return False
    url = (entry or {}).get("url") or ""
    if not url.startswith("http"):
        return False                    # a folder found on disk: no site title to go by
    now = time.time() if now is None else now
    return now - float(entry.get("anilist_tried") or 0) >= RETRY_DAYS * 86400


def _profile_id(profiles, names):
    """The AniList id a Downloader profile already has (one made from Search
    for a show no site had), from any of `names`."""
    for name in names:
        data = profiles.get(name) if name else None
        if isinstance(data, dict) and data.get("anilist_id"):
            try:
                return int(data["anilist_id"])
            except (TypeError, ValueError):
                continue
    return None


def give_profiles(profiles, names, anilist_id, torrent_names):
    """Note the AniList entry on each profile in `names` (the dict is changed;
    the caller saves). Returns whether any changed."""
    changed = False
    for name in names:
        data = profiles.get(name) if name else None
        if not isinstance(data, dict):
            continue
        if not data.get("anilist_id"):
            data["anilist_id"] = anilist_id
            changed = True
        known = list(data.get("torrent_names") or [])
        extra = [n for n in torrent_names if n not in known]
        if extra:
            data["torrent_names"] = known + extra
            changed = True
    return changed


def link_all(search=None, now=None, stop=lambda: False, gap=0.7):
    """Tie every followed (Watchlist) and saved (Library) show still kept by its
    site alone to its AniList entry. Returns the urls tied, Watchlist's and
    Library's: ([...], [...])."""
    from utils import watch_later as wl
    from utils.config import (config_lock, get_watchlist, save_config, sites_data,
                              update_watch)
    from ui.week_board import profile_for
    now = time.time() if now is None else now
    linked_watch, linked_library = [], []
    known = {}                         # site title -> (id, names): one question per show

    def answer(title, profile_names):
        with config_lock:
            from_profile = _profile_id(sites_data, profile_names)
        if from_profile:
            return from_profile, []
        key = (title or "").casefold()
        if key not in known:
            known[key] = find(title, search)
            if gap:
                time.sleep(gap)
        return known[key]

    def note_profiles(profile_names, aid, names):
        with config_lock:
            changed = give_profiles(sites_data, profile_names, aid, names)
        if changed:
            save_config()

    for w in get_watchlist():
        if stop():
            break
        if not due(w, now):
            continue
        with config_lock:
            profile = profile_for(w, dict(sites_data))
        try:
            aid, names = answer(w.get("title") or "", [profile] if profile else [])
        except Exception as e:
            _log.info("AniList: %s not linked this time: %s", w.get("title"), e)
            continue                    # AniList unreachable: asked again next time
        if aid is None:
            update_watch(w["url"], anilist_tried=now)
            continue
        fields = {"anilist_id": aid}
        if names:
            fields["torrent_names"] = names
        update_watch(w["url"], **fields)
        note_profiles([profile] if profile else [], aid, names)
        linked_watch.append(w["url"])

    for e in wl.entries():
        if stop():
            break
        if not due(e, now):
            continue
        profiles = [p.get("profile") for p in e.get("parts") or [] if p.get("profile")]
        try:
            aid, names = answer(e.get("title") or "", profiles)
        except Exception as err:
            _log.info("AniList: %s not linked this time: %s", e.get("title"), err)
            continue
        if aid is None:
            wl.update(e["url"], anilist_tried=now)
            continue
        fields = {"anilist_id": aid}
        if names:
            fields["torrent_names"] = names
        wl.update(e["url"], **fields)
        # Only a one-season show's profile: which of several seasons this AniList
        # entry is, the title alone can't say.
        note_profiles(profiles if len(profiles) == 1 else [], aid, names)
        linked_library.append(e["url"])
    return linked_watch, linked_library


# ------------------------------------------------------------------ seasons

MAX_SEASONS = 12             # AniList requests one chain may make, at most


def _start(m):
    return tuple((m.get("startDate") or {}).get(k) or 9999 for k in ("year", "month", "day"))


def _related(m, kind):
    """`m`'s series of relation `kind` ("PREQUEL" / "SEQUEL"), earliest first."""
    from utils.anime_news import SERIES_FORMATS
    out = [(e.get("node") or {}) for e in ((m.get("relations") or {}).get("edges") or [])
           if e.get("relationType") == kind]
    return sorted((n for n in out if n.get("type", "ANIME") == "ANIME" and n.get("format") in SERIES_FORMATS
                   and n.get("id")), key=_start)


def season_chain(anilist_id, media_of=None, gap=0.7):
    """The show's seasons, first to last, as AniList records them: from
    `anilist_id` back through its prequels to the first series, then forward
    through the sequels. Films and specials are left out, and so are seasons not
    out yet (nothing to download). A film or special picked on its own is its
    own one "season". [media dict]; raises what `media_of` raises for the first."""
    from utils import anime_news
    media_of = media_of or anime_news.media
    fetched = {}

    def get(aid):
        """AniList's record of `aid` (asked once), or None past MAX_SEASONS."""
        if aid not in fetched:
            if len(fetched) >= MAX_SEASONS:
                return None
            if fetched and gap:
                time.sleep(gap)
            fetched[aid] = media_of(aid)
        return fetched[aid]

    def step(m, kind, seen):
        """The next season `kind` of `m`, or None (none, unreachable, too far)."""
        for node in (reversed(_related(m, kind)) if kind == "PREQUEL" else _related(m, kind)):
            if node["id"] in seen:
                continue
            if node.get("status") == "NOT_YET_RELEASED":
                return None                              # announced: nothing after it either
            try:
                found = get(node["id"])
            except Exception:
                return None
            return found if found and found.get("id") else None
        return None
    first = get(anilist_id)
    if not first:
        return []
    if first.get("format") not in anime_news.SERIES_FORMATS:
        return [first]
    current, seen = first, {first["id"]}
    while True:                                          # back to the first series
        prev = step(current, "PREQUEL", seen)
        if prev is None:
            break
        current = prev
        seen.add(current["id"])
    chain, seen = [current], {current["id"]}
    while True:                                          # then forward
        nxt = step(chain[-1], "SEQUEL", seen)
        if nxt is None:
            break
        chain.append(nxt)
        seen.add(nxt["id"])
    return [m for m in chain if m.get("status") != "NOT_YET_RELEASED"]


def season_parts(chain):
    """season_chain's seasons as Library parts: no episode link (torrents, then
    the site once it's found), each with its AniList id, season number and the
    names torrents are searched by."""
    from core import anilist_search as al
    many = len(chain) > 1
    return [{"label": f"Season {i}" if many else "", "template": "", "max_ep": al.episodes_out(m),
             "first_ep": 1, "names": al.names_of(m), "anilist_id": m["id"], "season": i}
            for i, m in enumerate(chain, 1)]
