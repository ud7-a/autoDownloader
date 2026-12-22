"""What comes after a season the user has just finished.

A Library anime moves to Completed when its last episode is watched and the
season is known to be over (utils/watch_later._complete). Then its next season
is looked up on AniList (resolve):

    out       the next season (or the film or special before it) is out: the
              app offers to start it (ui/next_season.py), which puts it in the
              Downloader
    not_out   no next season, or one announced and not out yet: the anime is
              pinned on Anime news until one is (utils/anime_news.pin)
    have      the next season is out and already in the Downloader or the
              Library: nothing to ask

Which season was finished: the AniList id of its last Library part, or of the
entry itself (Search adds and core/anilist_link keep one). An entry with
neither is placed by its season number in the show's seasons, from the entry
Anime news matched it to.

What comes next is the next step of the story's watch order (core/watch_order.py)
that isn't watched yet: after Demon Slayer season 1, Mugen Train; after it,
season 2. A story told twice offers both, the newer one first.

Pure logic and the AniList calls handed in (`media_of`, `full_media`), so it is
unit-testable.
"""

import time

OUT, NOT_OUT, HAVE = "out", "not_out", "have"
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


def watched(anilist_id, library, elsewhere=()):
    """Is every episode of this one watched: in the Library, or marked so in a
    Watch order (elsewhere: watch_later.seen_elsewhere)?"""
    if anilist_id in elsewhere:
        return True
    from core.anilist_search import anilist_of
    from utils.watch_later import all_watched
    for e in library or ():
        parts = e.get("parts") or []
        for p in parts:
            if _int(p.get("anilist_id")) == anilist_id or len(parts) == 1 and anilist_of(e) == anilist_id:
                return all_watched({"parts": [p]})
    return False


def _story(media_of, gap):
    """core.watch_order's `fetch` over `media_of`, one record at a time."""
    asked = []

    def fetch(ids):
        out = []
        for i in ids:
            if gap and out:
                time.sleep(gap)
            try:
                out.append(media_of(i))
            except Exception:
                if asked:                    # one further on: what is known of it will do
                    continue
                raise
            finally:
                asked.append(i)
        return [m for m in out if m]
    return fetch


def resolve(entry, record=None, profiles=None, library=(), media_of=None, full_media=None,
            gap=REQUEST_GAP, elsewhere=()):
    """{"kind": OUT / NOT_OUT / HAVE, "after": the finished season's id or None,
    "media": what comes next (full_media's record, with its cover) when out,
    "episodes": how many are out (None: some, AniList doesn't say how many),
    "others": [the same story's other versions, older], "before": the entry it
    takes place before, when it is an earlier story, "coming": what is announced
    when that is next}. Raises LookupFailed when AniList couldn't be asked."""
    from utils import anime_news
    from core import anilist_search, watch_order
    full_media = full_media or anilist_search.media
    try:
        after = finished_id(entry, record, media_of or anime_news.media, gap)
        steps = []
        if after:
            found = (watch_order.steps(*watch_order.story(after, _story(media_of, gap))) if media_of
                     else watch_order.order(after))
            steps = watch_order.after(found, after)
        nothing = {"kind": NOT_OUT, "after": after, "media": None, "episodes": 0, "others": [],
                   "before": None, "coming": None}
        for step in steps:
            versions = step["versions"]
            if any(all(watched(m["id"], library, elsewhere) for m in v) for v in versions):
                continue
            if any(already_have(m["id"], profiles, library) for v in versions for m in v):
                return dict(nothing, kind=HAVE)
            out = [v[0] for v in versions if watch_order.is_out(v[0])]
            if not out:
                return dict(nothing, coming=versions[0][0])
            if gap:
                time.sleep(gap)
            full = full_media(out[0]["id"])
            count = episodes_out(full)
            if count == 0:
                return dict(nothing, coming=full)
            return dict(nothing, kind=OUT, media=full, episodes=count, others=out[1:], before=step["before"])
        return nothing
    except Exception as e:
        raise LookupFailed(str(e)) from e
