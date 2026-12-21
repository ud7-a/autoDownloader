"""Anime news: what's next for each anime in the Library, from AniList.

For every Library entry the anime is matched to an AniList entry once (by title, or
by the user's own pick), then its sequels are followed to the newest season, and
that season's state becomes one of:

    airing    the newest season is airing now (with the next episode's date)
    coming    a new season is announced (with its start date when there is one)
    waiting   the anime has finished but its source (manga, novel...) hasn't, so
              another season may come -- there's simply no news yet
    finished  the anime and its source have both finished, or it is an original
    paused    on hiatus or cancelled
    unknown   no AniList entry could be matched with confidence

Anime that aren't in the Library can be followed too (follow()): the user picks
them on AniList, so they need no matching, and they are kept in the same file
under an "anilist:<id>" key, checked like the rest.

AniList's public GraphQL API needs no key. Results are kept in
APP_DIR/anime_news.json and refreshed at most once a day (MAX_AGE), so a Library
of 30 anime costs about 60 requests a day, far inside the API's limit.

"finished" can't promise the whole story was animated: AniList has no such flag,
only that both the anime and its source have ended.

Pure logic, HTTP and file I/O only (no Qt), so it is unit-testable; `post` is the
one network call, and tests hand in a fake.
"""
import datetime
import difflib
import http.client
import json
import os
import threading
import time
import urllib.error
import urllib.request

from utils.config import APP_DIR, APP_VERSION
from utils.app_log import get as _get_log

_log = _get_log(__name__)          # app.log (utils/app_log.py)

API_URL = "https://graphql.anilist.co"
FILE = os.path.join(APP_DIR, "anime_news.json")
MAX_AGE = 24 * 3600          # seconds before a show is checked again
TIMEOUT = 15                 # seconds per request
REQUEST_GAP = 0.7            # seconds between requests: about 85 a minute at most
MAX_HOPS = 10                # sequels followed before giving up (and loops)
MATCH_THRESHOLD = 0.6        # how close a title must be to match on its own
FOLLOW_PREFIX = "anilist:"   # key of an anime followed from the tab, not the Library

AIRING, COMING, WAITING, FINISHED, PAUSED, UNKNOWN = (
    "airing", "coming", "waiting", "finished", "paused", "unknown")
KINDS = (AIRING, COMING, WAITING, FINISHED, PAUSED, UNKNOWN)
KIND_LABELS = {AIRING: "Airing now", COMING: "New season coming", WAITING: "Waiting for news",
               FINISHED: "Finished", PAUSED: "On hold", UNKNOWN: "No match found on AniList"}

# Seasons proper. Films and specials are left out: "a new season" means a series.
SERIES_FORMATS = ("TV", "TV_SHORT", "ONA")

_MEDIA_FIELDS = """
  id idMal siteUrl format status source episodes synonyms
  title { romaji english }
  startDate { year month day }
  endDate { year month day }
  nextAiringEpisode { episode airingAt }
"""
_SEARCH_QUERY = """
query ($search: String, $perPage: Int, $page: Int) {
  Page(perPage: $perPage, page: $page) {
    pageInfo { hasNextPage }
    media(search: $search, type: ANIME, sort: SEARCH_MATCH) {""" + _MEDIA_FIELDS + """
      title { native } coverImage { medium } }
  }
}"""
_MEDIA_QUERY = """
query ($id: Int) {
  Media(id: $id, type: ANIME) {""" + _MEDIA_FIELDS + """
    relations { edges { relationType node { type""" + _MEDIA_FIELDS + """} } }
  }
}"""

_lock = threading.Lock()


class NewsError(Exception):
    """AniList couldn't be reached or answered with an error."""


# ------------------------------------------------------------------ network

def post(query, variables, timeout=TIMEOUT):
    """One GraphQL request. Waits once and retries when AniList says to slow down."""
    body = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    for attempt in range(2):
        req = urllib.request.Request(API_URL, data=body, method="POST", headers={
            "Content-Type": "application/json", "Accept": "application/json",
            "User-Agent": f"AutoEpisodesDownloader/{APP_VERSION}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt == 0:
                time.sleep(_retry_after(e.headers))
                continue
            raise NewsError(f"AniList answered HTTP {e.code}") from e
        # http.client's errors aren't OSError (a reply cut off mid-way: IncompleteRead):
        # one escaped and ended the whole check, every show after it unchecked.
        except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as e:
            raise NewsError(f"AniList couldn't be reached ({type(e).__name__})") from e
        if data.get("errors") and not data.get("data"):
            raise NewsError(str(data["errors"][0].get("message", "AniList error")))
        return data.get("data") or {}
    raise NewsError("AniList is busy; try again in a minute")


def _retry_after(headers):
    """Seconds AniList asks to wait (at most 60). Retry-After may be a date, not a
    number: int() of it raised out of post() and stopped the check."""
    try:
        return max(1, min(60, int((headers or {}).get("Retry-After") or 30)))
    except (TypeError, ValueError):
        return 30


MATCH_RESULTS = 10           # entries a title is matched against
PICK_RESULTS = 50            # entries the pick list shows: AniList's most per request


def search(query, fetch=post, per_page=MATCH_RESULTS):
    """AniList entries for a title, best first: [media dict]."""
    return search_page(query, 1, fetch, per_page)[0]


def search_page(query, page, fetch=post, per_page=PICK_RESULTS):
    """One page of AniList's answer for a title: ([media dict], whether there is a
    next page). AniList gives at most 50 a page."""
    data = fetch(_SEARCH_QUERY, {"search": query, "perPage": per_page, "page": int(page)})
    p = data.get("Page") or {}
    return p.get("media") or [], bool((p.get("pageInfo") or {}).get("hasNextPage"))


def media(anilist_id, fetch=post):
    return fetch(_MEDIA_QUERY, {"id": int(anilist_id)}).get("Media")


_COVER_QUERY = ("query ($id: Int) { Media(id: $id, type: ANIME) "
                "{ coverImage { extraLarge large medium } } }")


def cover_url(anilist_id, fetch=post):
    """The address of an AniList entry's biggest cover ("" when it has none):
    extraLarge is about 460 px wide, enough for a 128-px poster on a 200% screen.
    "medium" (100 px) is what the pick list shows, and blurry on the shelf."""
    cover = (fetch(_COVER_QUERY, {"id": int(anilist_id)}).get("Media") or {}).get("coverImage") or {}
    return cover.get("extraLarge") or cover.get("large") or cover.get("medium") or ""


# ------------------------------------------------------------------ matching

def _norm(title):
    from core.schedule import normalize_title
    return normalize_title(title)


def search_text(title):
    """What to ask AniList for a Library title: no season words, and run-together
    names split ("FateZero" -> "fate zero"), which AniList's search can't find."""
    import re
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", title or "")
    return _norm(spaced) or (title or "").strip()


def display_title(m):
    t = (m or {}).get("title") or {}
    return t.get("english") or t.get("romaji") or t.get("native") or "?"


def site_name(m):
    """The name the anime sites list it under: romaji, as the Library's titles are
    ("Sousou no Frieren", not "Frieren: Beyond Journey's End")."""
    t = (m or {}).get("title") or {}
    return t.get("romaji") or display_title(m)


def _names(m):
    """Every name AniList knows the entry by, and each one's short form before a
    subtitle: the sites often say "Frieren" for "Frieren: Beyond Journey's End"."""
    t = m.get("title") or {}
    names = [n for n in [t.get("english"), t.get("romaji"), *(m.get("synonyms") or [])] if n]
    short = [n.split(":")[0].split(" - ")[0] for n in names]
    return names + [s for s in short if s not in names]


def similarity(title, m):
    """0..1: how closely the Library title names this AniList entry."""
    want = _norm(title)
    if not want:
        return 0.0

    def ratio(a, b):
        # Spaces ignored too: "fatezero" and "fate zero" (Fate/Zero) are one name.
        return max(difflib.SequenceMatcher(None, a, b).ratio(),
                   difflib.SequenceMatcher(None, a.replace(" ", ""), b.replace(" ", "")).ratio())
    return max((ratio(want, _norm(n)) for n in _names(m)), default=0.0)


def best_match(title, candidates):
    """The candidate this Library title most likely is, or None when nothing is
    close enough. Series beat films and specials, and between equally close
    entries the earliest wins: following sequels from season 1 finds the newest."""
    scored = []
    for m in candidates:
        if m.get("format") not in SERIES_FORMATS:
            continue
        score = similarity(title, m)
        if score >= MATCH_THRESHOLD:
            start = m.get("startDate") or {}
            scored.append((-round(score, 2), start.get("year") or 9999, start.get("month") or 99, m))
    if not scored:
        return None
    scored.sort(key=lambda s: s[:3])
    return scored[0][3]


STATUS_WORDS = {"FINISHED": "Finished", "RELEASING": "Airing", "NOT_YET_RELEASED": "Not out yet",
                "HIATUS": "On hiatus", "CANCELLED": "Cancelled"}


def candidate_line(m):
    """'TV, 2011, 13 episodes, Finished' for a pick list."""
    year = (m.get("startDate") or {}).get("year")
    fmt = {"TV_SHORT": "TV short", "MOVIE": "Film", "SPECIAL": "Special"}.get(
        m.get("format"), m.get("format") or "")
    eps = m.get("episodes")
    eps = f"{eps} episode{'s' if eps != 1 else ''}" if eps else ""
    return ", ".join(str(p) for p in (fmt, year, eps, STATUS_WORDS.get(m.get("status"), "")) if p)


def other_title(m):
    """The entry's second name, shown under the first: romaji under English, or
    native under romaji. '' when there is none."""
    t = m.get("title") or {}
    first = display_title(m)
    for name in (t.get("romaji"), t.get("native")):
        if name and name != first:
            return name
    return ""


# ------------------------------------------------------------------ the newest season

def _sequels(m):
    out = []
    for edge in ((m.get("relations") or {}).get("edges") or []):
        node = edge.get("node") or {}
        if (edge.get("relationType") == "SEQUEL" and node.get("type") == "ANIME"
                and node.get("format") in SERIES_FORMATS):
            out.append(node)
    start = lambda n: tuple((n.get("startDate") or {}).get(k) or 9999 for k in ("year", "month", "day"))
    return sorted(out, key=start)


def _source_status(m):
    """'FINISHED' / 'RELEASING' / ... of what the anime adapts, 'ORIGINAL', or None."""
    if (m.get("source") or "").upper() == "ORIGINAL":
        return "ORIGINAL"
    for edge in ((m.get("relations") or {}).get("edges") or []):
        node = edge.get("node") or {}
        if edge.get("relationType") == "SOURCE" or (
                edge.get("relationType") == "ADAPTATION" and node.get("type") == "MANGA"):
            return node.get("status")
    return None


def newest_season(anilist_id, fetch=post, gap=REQUEST_GAP):
    """(newest series entry, source status) following sequels from `anilist_id`.
    An announced season ends the walk without another request: it has no sequel."""
    current = media(anilist_id, fetch)
    if not current:
        raise NewsError("AniList has no entry with that id")
    seen = {current["id"]}
    source = _source_status(current)
    for _ in range(MAX_HOPS):
        nxt = next((s for s in _sequels(current) if s.get("id") not in seen), None)
        if nxt is None:
            break
        seen.add(nxt["id"])
        if nxt.get("status") == "NOT_YET_RELEASED":
            return nxt, source
        if gap:
            time.sleep(gap)
        current = media(nxt["id"], fetch) or nxt
        source = _source_status(current) or source
    return current, source


# ------------------------------------------------------------------ wording

def _date_text(d):
    """'3 April 2027', 'April 2027', '2027' or '' from AniList's partial date."""
    d = d or {}
    year, month, day = d.get("year"), d.get("month"), d.get("day")
    if not year:
        return ""
    # A date AniList holds wrongly (30 February, month 13) falls back to what of it
    # is valid, instead of failing the whole check.
    try:
        if month and day:
            return datetime.date(year, month, day).strftime("%d %B %Y").lstrip("0")
    except (TypeError, ValueError):
        pass
    try:
        if month:
            return datetime.date(year, month, 1).strftime("%B %Y")
    except (TypeError, ValueError):
        pass
    return str(year)


def _date_parts(d):
    """[year, month, day] of AniList's partial date for the tab's order, with None
    for a part it lacks or holds wrongly; None with no year."""
    d = d or {}
    year, month, day = d.get("year"), d.get("month"), d.get("day")
    if not isinstance(year, int) or not year:
        return None
    if not (isinstance(month, int) and 1 <= month <= 12):
        return [year, None, None]
    try:
        datetime.date(year, month, day)
        return [year, month, day]
    except (TypeError, ValueError):
        return [year, month, None]


def _when_epoch(ts):
    """'Sat 7 Nov' for a time a week or so away."""
    d = datetime.datetime.fromtimestamp(int(ts))
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"


def describe(newest, source):
    """The state of the newest season, in words: a dict with kind, headline, detail,
    when (a short date for the row), key (what a change notice compares) and the
    AniList link."""
    name = display_title(newest)
    status = newest.get("status")
    # episodes: the season's length on AniList (None while unknown), for the
    # Library's "Completed" (utils/watch_later.is_finished).
    base = {"season_title": name, "anilist_id": newest.get("id"),
            "episodes": newest.get("episodes") or None,
            "site_url": newest.get("siteUrl") or f"https://anilist.co/anime/{newest.get('id')}"}
    if status == "RELEASING":
        nxt = newest.get("nextAiringEpisode") or {}
        started = _date_text(newest.get("startDate"))
        if nxt.get("airingAt"):
            headline = f"{name} is airing. Episode {nxt['episode']} comes out next."
            when = _when_epoch(nxt["airingAt"])
        else:
            headline, when = f"{name} is airing.", ""
        # next_at / next_ep: when the next episode airs and which it is, for the
        # tab's order (soonest first) and the Library's "Airing" line.
        return {**base, "kind": AIRING, "headline": headline, "when": when,
                "next_at": int(nxt["airingAt"]) if nxt.get("airingAt") else None,
                "next_ep": nxt.get("episode"),
                "detail": f"Started {started}" if started else "Airing now",
                "key": f"{AIRING}|{newest.get('id')}"}
    if status == "NOT_YET_RELEASED":
        date = _date_text(newest.get("startDate"))
        on = "on" if len(date.split()) == 3 else "in"     # on 2 October 2027, in October 2027
        # start: the date as [year, month, day] for the tab's order (soonest first).
        return {**base, "kind": COMING, "when": date or "No date yet",
                "start": _date_parts(newest.get("startDate")),
                "headline": f"{name} is coming {on} {date}." if date else f"{name} is coming.",
                "detail": "Announced" if date else "Announced, with no release date yet",
                "key": f"{COMING}|{newest.get('id')}|{date}"}
    if status in ("HIATUS", "CANCELLED"):
        word = "on hiatus" if status == "HIATUS" else "cancelled"
        return {**base, "kind": PAUSED, "headline": f"{name} is {word}.", "when": "",
                "detail": "AniList lists it as " + word, "key": f"{PAUSED}|{newest.get('id')}"}
    ended = _date_text(newest.get("endDate"))
    # ended: [year, month, day], for the tab's order (most recently ended first).
    base["ended"] = _date_parts(newest.get("endDate"))
    if source in ("FINISHED", "ORIGINAL"):
        detail = ("An original anime" if source == "ORIGINAL" else "The story it adapts has ended too")
        return {**base, "kind": FINISHED, "headline": "Finished series.", "when": "",
                "detail": f"{name} ended {ended}. {detail}." if ended else f"{detail}.",
                "key": f"{FINISHED}|{newest.get('id')}"}
    still = {"RELEASING": "The story it adapts is still going, so another season is possible.",
             "HIATUS": "The story it adapts is on hiatus."}.get(source, "")
    return {**base, "kind": WAITING, "headline": "No news about another season yet.", "when": "",
            "detail": " ".join(p for p in (f"{name} ended {ended}." if ended else f"{name} has ended.",
                                           still) if p),
            "key": f"{WAITING}|{newest.get('id')}"}


def change_message(title, old, new):
    """The notice for a show whose state changed, or None when it isn't news:
    a season announced, given a date, or starting to air."""
    if not old or not new or old.get("key") == new.get("key"):
        return None
    if old.get("kind") == UNKNOWN:
        return None           # found on AniList at last: nothing about it changed
    kind = new.get("kind")
    if kind == COMING:
        if old.get("kind") == COMING and old.get("anilist_id") == new.get("anilist_id"):
            when, before = new.get("when"), old.get("when")
            if not when or when == "No date yet":
                return None           # a date taken back isn't news
            # "October 2027" -> "2 October 2027" is the same date made exact;
            # anything else is the date changing.
            if before and before != "No date yet" and before not in when:
                return f"{title}: {new['season_title']} moved to {when}."
            return f"{title}: {new['season_title']} now has a date, {when}."
        return f"{title}: {new['season_title']} has been announced" + (
            f" for {new['when']}." if new.get("when") and new["when"] != "No date yet" else ".")
    # A later season airing after the one last seen airing (the app not opened
    # while it was announced) is news too: it only counted coming from another kind.
    if kind == AIRING and (old.get("kind") != AIRING or old.get("anilist_id") != new.get("anilist_id")):
        return f"{title}: {new['season_title']} has started airing."
    return None


# ------------------------------------------------------------------ store

def _read():
    with open(FILE, encoding="utf-8") as f:
        return json.load(f)


def _keep_damaged():
    """A copy of a file that couldn't be read, before the next save writes over
    it: it read as empty, and the next follow or check saved over every followed
    show and every match picked by hand (2026-12-09)."""
    import shutil
    try:
        shutil.copy2(FILE, f"{FILE}.damaged-{time.strftime('%Y%m%d-%H%M%S')}")
    except OSError:
        pass


def _load():
    data = None
    for attempt in range(5):
        try:
            data = _read()
            break
        except FileNotFoundError:
            break
        except PermissionError:
            time.sleep(0.05 * (attempt + 1))      # held for a moment: an antivirus scan
        except (OSError, ValueError):
            _keep_damaged()
            break
    else:
        # Still locked: read as empty, and never saved over (see _save).
        return {"shows": {}, "checked_at": 0, "followed": [], "_unreadable": True}
    try:
        if data is not None and not (isinstance(data, dict) and isinstance(data.get("shows"), dict)):
            _keep_damaged()
        if isinstance(data, dict) and isinstance(data.get("shows"), dict):
            # A damaged record is dropped (checked again), never trusted.
            shows = {}
            for url, rec in data["shows"].items():
                if isinstance(rec, dict):
                    if not isinstance(rec.get("state"), dict):
                        rec = dict(rec, state=None, checked_at=0)
                    try:
                        rec["checked_at"] = float(rec.get("checked_at") or 0)
                    except (TypeError, ValueError):
                        rec["checked_at"] = 0.0
                    shows[url] = rec
            data["shows"] = shows
            followed = data.get("followed")
            data["followed"] = [e for e in (followed if isinstance(followed, list) else [])
                                if isinstance(e, dict) and str(e.get("url") or "").startswith(FOLLOW_PREFIX)
                                and e.get("title")]
            return data
    except (AttributeError, TypeError, ValueError):
        _keep_damaged()
    return {"shows": {}, "checked_at": 0, "followed": []}


def _save(data):
    if data.get("_unreadable"):
        return          # the file couldn't be read: saving would replace it with nothing
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    from utils.config import write_whole
    write_whole(FILE, json.dumps(data, ensure_ascii=False, indent=1))


def _writable(data):
    """A change the user asked for can't be kept while the file is locked: say
    so. Following or picking said "Following" and then nothing was saved."""
    if data.get("_unreadable"):
        raise NewsError("The news file is in use by another program. Try again in a moment.")


def load():
    """{'shows': {library url or "anilist:<id>": record}, 'checked_at': time of the
    last full check, 'followed': [followed entries]}."""
    with _lock:
        return _load()


def followed():
    """The anime followed from the tab's search, not in the Library: entries shaped
    like the Library's ({"url": "anilist:<id>", "title", "cover", "added"}), plus
    "site_name", what Find in Search asks the anime sites for."""
    return load()["followed"]


def is_followed(url):
    return str(url or "").startswith(FOLLOW_PREFIX)


def follow(m, cover=""):
    """Follow AniList entry `m` (a search result). Returns the new entry, or None
    when it is followed already. Its news is worked out by the next check."""
    url = f"{FOLLOW_PREFIX}{int(m['id'])}"
    with _lock:
        data = _load()
        _writable(data)
        if any(e["url"] == url for e in data["followed"]):
            return None
        entry = {"url": url, "title": display_title(m), "site_name": site_name(m),
                 "cover": cover or "", "added": time.time()}
        data["followed"].append(entry)
        data["shows"][url] = {"anilist_id": int(m["id"]), "manual": True,
                              "match_title": display_title(m), "state": None, "checked_at": 0}
        _save(data)
        return entry


def needs_cover(entry):
    """A followed anime with no cover on disk: picked before its cover had loaded
    in the pick list (Blue Exorcist, 2026-12-09), or its file gone."""
    cover = (entry or {}).get("cover") or ""
    return is_followed((entry or {}).get("url")) and not (cover and os.path.isfile(cover))


def cover_season(entry, record):
    """The AniList id whose cover a followed anime shows: the season its news is
    about (a coming sequel, the newest season), else the one it was followed as."""
    state = (record or {}).get("state") or {}
    for i in (state.get("anilist_id"), (record or {}).get("anilist_id"),
              str((entry or {}).get("url") or "")[len(FOLLOW_PREFIX):]):
        try:
            return int(i)
        except (TypeError, ValueError):
            continue
    return None


def set_cover(url, path, anilist_id=None):
    """Give a followed anime its cover. `anilist_id`: whose full-size AniList
    cover it is (cover_id), so it isn't fetched again until the season it shows
    changes. False when the anime isn't followed (any more)."""
    with _lock:
        data = _load()
        entry = next((e for e in data["followed"] if e["url"] == url), None)
        if entry is None:
            return False
        entry["cover"] = path
        if anilist_id is not None:
            entry["cover_id"] = int(anilist_id)
        else:
            entry.pop("cover_id", None)
        _save(data)
        return True


def unfollow(url):
    """Stop following: the entry and its news go. Returns the entry, or None."""
    with _lock:
        data = _load()
        gone = next((e for e in data["followed"] if e["url"] == url), None)
        if gone is None:
            return None
        data["followed"] = [e for e in data["followed"] if e["url"] != url]
        data["shows"].pop(url, None)
        _save(data)
        return gone


def set_match(url, anilist_id, match_title):
    """The user's own pick for a Library show; never replaced by a title match.
    Its state is cleared, so the next check works it out for the new entry."""
    with _lock:
        data = _load()
        _writable(data)
        data["shows"][url] = {"anilist_id": int(anilist_id), "manual": True,
                              "match_title": match_title, "state": None, "checked_at": 0}
        _save(data)


def move_show(old_url, new_url):
    """A Library show moved to a new address (its AniList page, then the site's
    page it turned up on): its news, and the AniList entry it was matched to, go
    with it. Left alone when the new address has news already."""
    with _lock:
        data = _load()
        if old_url not in data["shows"] or new_url in data["shows"]:
            return False
        data["shows"][new_url] = data["shows"].pop(old_url)
        pins = data.get("pinned") or {}
        if old_url in pins and new_url not in pins:
            pins[new_url] = pins.pop(old_url)
        _save(data)
        return True


# ------------------------------------------------------------------ pinned
# A Library anime finished with no next season out yet (ui/next_season.py) is
# pinned: it sits under "Waiting for next season" (above "Waiting for news") until a later
# season is out. {"pinned": {library url: {"since": time, "after": AniList id of
# the season finished, or None}}}

def pinned():
    """{library url: pin} of the anime waiting for their next season."""
    pins = load().get("pinned")
    return {u: p for u, p in pins.items() if isinstance(p, dict)} if isinstance(pins, dict) else {}


def pin(url, after=None):
    """Pin a Library anime until its next season is out. Raises NewsError when
    the file can't be written. The news it had then is kept ("key"): only news
    since can end the wait."""
    with _lock:
        data = _load()
        _writable(data)
        pins = data.get("pinned") if isinstance(data.get("pinned"), dict) else {}
        state = ((data["shows"].get(url) or {}).get("state") or {})
        pins[url] = {"since": time.time(), "after": int(after) if after else None,
                     "key": state.get("key") or ""}
        data["pinned"] = pins
        _save(data)


def unpin(*urls):
    """Unpin these; True when any was pinned."""
    with _lock:
        data = _load()
        pins = data.get("pinned") if isinstance(data.get("pinned"), dict) else {}
        gone = [u for u in urls if pins.pop(u, None) is not None]
        if gone:
            data["pinned"] = pins
            _save(data)
        return bool(gone)


def pin_settled(pin_, record):
    """Is the wait over: news since the pin says a season after the one finished
    is out (airing, or already ended)? Announced, not checked yet, or the news
    it had when pinned: still waiting -- a match that already pointed past the
    season finished (a sequel AniList doesn't link) never ends it on its own. A
    pin that doesn't know which season was finished ends when a season airs."""
    pin_ = pin_ or {}
    state = (record or {}).get("state") or {}
    kind = state.get("kind")
    if kind not in (AIRING, FINISHED, WAITING, PAUSED) or state.get("key") == pin_.get("key"):
        return False
    after = pin_.get("after")
    if after:
        return bool(state.get("anilist_id")) and state.get("anilist_id") != after
    return kind == AIRING


def check_show(title, record, fetch=post, gap=REQUEST_GAP):
    """A fresh record for one Library show: matched (unless it already is) and its
    newest season described."""
    record = dict(record or {})
    if not record.get("anilist_id"):
        found = best_match(title, search(search_text(title), fetch))
        if found is None:
            record.update(anilist_id=None, match_title="", checked_at=time.time(),
                          state={"kind": UNKNOWN, "key": UNKNOWN, "when": "", "season_title": "",
                                 "headline": "Not found on AniList.", "site_url": "",
                                 "detail": "Use “Not the right anime?” to pick it yourself."})
            return record
        record.update(anilist_id=found["id"], match_title=display_title(found), manual=False)
        if gap:
            time.sleep(gap)
    newest, source = newest_season(record["anilist_id"], fetch, gap)
    record.update(state=describe(newest, source), checked_at=time.time())
    return record


def check(entries, force=False, fetch=post, gap=REQUEST_GAP, now=None, progress=None,
          stop=lambda: False):
    """Bring the news for Library `entries` up to date.

    Only shows not checked in MAX_AGE are fetched, unless `force`. Returns
    (records by url, [(title, change notice)], [(title, error)]). A show that
    fails keeps its last state; one failure doesn't stop the rest. `stop()`
    returning True ends the run between shows (the app closing).
    """
    now = time.time() if now is None else now
    with _lock:
        data = _load()
    shows = data["shows"]
    changes, errors = [], []
    told = set()          # one notice per season, however many Library seasons lead to it
    def is_due(url):
        last = float((shows.get(url) or {}).get("checked_at") or 0)
        # Checked "in the future" (the clock was set ahead once): due now. It
        # wasn't checked again until that date came.
        return force or not last or last > now or now - last >= MAX_AGE
    due = [e for e in entries if e.get("url") and is_due(e["url"])]
    for i, entry in enumerate(due):
        if stop():
            break
        url, title = entry["url"], entry.get("title") or "Anime"
        old = shows.get(url) or {}
        try:
            new = check_show(title, old, fetch, gap)
        except NewsError as e:
            errors.append((title, str(e)))
            continue
        except Exception as e:
            # Odd data in AniList's answer for one show (a date out of range, a
            # field missing): that show fails, the rest are still checked.
            _log.exception("Anime news: checking %s failed", title)
            errors.append((title, f"{type(e).__name__}: {e}"))
            continue
        new["checked_at"] = now
        msg = change_message(title, old.get("state"), new.get("state"))
        if msg and is_followed(url) and (new.get("state") or {}).get("kind") == AIRING:
            # Not in the Library: say how to get its episodes.
            msg += " Find it in Search to download it."
        if msg:
            season = ((new.get("state") or {}).get("anilist_id"), new["state"].get("key"))
            if season not in told:
                told.add(season)
                changes.append((title, msg))
            new["changed_at"] = now
        elif old.get("changed_at"):
            new["changed_at"] = old["changed_at"]
        with _lock:
            data = _load()                       # a pick made meanwhile wins
            now_rec = data["shows"].get(url) or {}
            # Picked meanwhile: a pick made by hand for another entry than the one
            # this check started from. Only a first pick counted: a second one,
            # made during the check, was overwritten by the old pick's news.
            if now_rec.get("manual") and now_rec.get("anilist_id") != old.get("anilist_id"):
                continue
            if is_followed(url) and not any(e["url"] == url for e in data["followed"]):
                continue                         # unfollowed meanwhile
            data["shows"][url] = new
            if i == len(due) - 1 and not errors:
                data["checked_at"] = now
            _save(data)
        shows[url] = new
        if progress:
            progress(i + 1, len(due))
        if gap and i < len(due) - 1:
            time.sleep(gap)
    return shows, changes, errors


def is_fresh(record, now=None, window=7 * 24 * 3600):
    """True for a few days after a show's news changed: the row says so."""
    now = time.time() if now is None else now
    try:
        changed = float((record or {}).get("changed_at") or 0)
    except (TypeError, ValueError):
        return False
    return bool(changed) and 0 <= now - changed < window
