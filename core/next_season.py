"""What comes after a season the user has just finished.

A Library anime moves to Completed when its last episode is watched and the
season is known to be over (utils/watch_later._complete). Then its next season
is looked up on AniList (resolve):

    out       the next season has episodes out: the app offers to start it
              (ui/next_season.py), which puts it in the Downloader
    not_out   no next season, or one announced and not out yet: the anime is
              pinned on Anime news until one is (utils/anime_news.pin)
    have      the next season is out and already in the Downloader or the
              Library: nothing to ask

Which season was finished: the AniList id of its last Library part, or of the
entry itself (Search adds and core/anilist_link keep one). An entry with
neither is placed by its season number in the show's seasons, from the entry
Anime news matched it to.

The next season is the earliest series that is a SEQUEL; a film or special
between two seasons (season 1 -> film -> season 2) is stepped over.

Pure logic and the AniList calls handed in (`media_of`, `full_media`), so it is
unit-testable.
"""

import time

OUT, NOT_OUT, HAVE = "out", "not_out", "have"
MAX_HOPS = 4                 # films and specials stepped over, at most
REQUEST_GAP = 0.7            # seconds between AniList requests


class LookupFailed(Exception):
    """AniList couldn't be asked: try again later."""


def _int(value):
    try:
        return int(value or 0) or None
    except (TypeError, ValueError):
        return None


def own_id(entry):
    """The AniList id of the season this Library entry ends with, or None."""
    from core.anilist_search import anilist_of
    for part in reversed((entry or {}).get("parts") or []):
        found = _int(part.get("anilist_id"))
        if found:
            return found
    return anilist_of(entry)


def _start(node):
    return tuple((node.get("startDate") or {}).get(k) or 9999 for k in ("year", "month", "day"))


def sequels(media):
    """`media`'s anime sequels, earliest first (any format)."""
    out = [(e.get("node") or {}) for e in ((media or {}).get("relations") or {}).get("edges") or []
           if e.get("relationType") == "SEQUEL"]
    return sorted((n for n in out if n.get("type", "ANIME") == "ANIME" and n.get("id")), key=_start)


def next_after(anilist_id, media_of, gap=REQUEST_GAP):
    """The series that follows season `anilist_id` (an AniList relation node:
    id, format, status, title...), or None when AniList lists none. Films and
    specials in between are followed through, up to MAX_HOPS."""
    from utils.anime_news import SERIES_FORMATS
    current, seen = media_of(anilist_id), {anilist_id}
    if not current:
        return None
    for _ in range(MAX_HOPS):
        after = [n for n in sequels(current) if n["id"] not in seen]
        series = [n for n in after if n.get("format") in SERIES_FORMATS]
        if series:
            return series[0]
        if not after:
            return None
        seen.add(after[0]["id"])
        if gap:
            time.sleep(gap)
        current = media_of(after[0]["id"])
        if not current:
            return None
    return None


def finished_id(entry, record, media_of, gap=REQUEST_GAP):
    """The AniList id of the season `entry` just finished, or None. `record`:
    the entry's Anime news record, for an entry with no id of its own."""
    found = own_id(entry)
    if found:
        return found
    matched = _int((record or {}).get("anilist_id"))
    if not matched:
        return None
    from core.anilist_link import season_chain
    from core.schedule import season_number
    chain = season_chain(matched, media_of=media_of, gap=gap)
    n = season_number((entry or {}).get("title") or "") or 1
    return chain[n - 1]["id"] if 0 < n <= len(chain) and chain[n - 1].get("id") else None


def episodes_out(media):
    """Episodes of `media` out now: a count, or None when AniList doesn't say
    but some are (airing with no schedule, on hiatus part-way). 0: none yet."""
    from core.anilist_search import aired_episodes
    if (media or {}).get("status") == "NOT_YET_RELEASED":
        return 0
    count = aired_episodes(media or {})
    if count is None and (media or {}).get("status") in ("RELEASING", "HIATUS"):
        return None
    return count or 0


def already_have(anilist_id, profiles, library):
    """Is this season in the Downloader (a profile picked as it) or the Library
    (an entry or a season part of one)?"""
    if any(isinstance(d, dict) and not d.get("_transient") and _int(d.get("anilist_id")) == anilist_id
           for d in (profiles or {}).values()):
        return True
    from core.anilist_search import anilist_of
    return any(anilist_of(e) == anilist_id
               or any(_int(p.get("anilist_id")) == anilist_id for p in e.get("parts") or [])
               for e in library or ())


def resolve(entry, record=None, profiles=None, library=(), media_of=None, full_media=None,
            gap=REQUEST_GAP):
    """{"kind": OUT / NOT_OUT / HAVE, "after": the finished season's id or None,
    "media": the next season (full_media's record, with its cover) when out,
    "episodes": how many are out (None: some, AniList doesn't say how many),
    "coming": the announced season's node when there is one}.
    Raises LookupFailed when AniList couldn't be asked."""
    from utils import anime_news
    from core import anilist_search
    media_of = media_of or anime_news.media
    full_media = full_media or anilist_search.media
    try:
        after = finished_id(entry, record, media_of, gap)
        node = next_after(after, media_of, gap) if after else None
        if node is None or node.get("status") == "NOT_YET_RELEASED":
            return {"kind": NOT_OUT, "after": after, "media": None, "episodes": 0, "coming": node}
        if gap:
            time.sleep(gap)
        full = full_media(node["id"])
    except Exception as e:
        raise LookupFailed(str(e)) from e
    count = episodes_out(full)
    if count == 0:
        return {"kind": NOT_OUT, "after": after, "media": None, "episodes": 0, "coming": full}
    kind = HAVE if already_have(full.get("id"), profiles, library) else OUT
    return {"kind": kind, "after": after, "media": full, "episodes": count, "coming": None}
