"""The Search tab's results, from AniList (no key, one request per page).

The tab used to search the download sites themselves (witanime's search page,
animerco's through a hidden browser). AniList answers in a fraction of a second,
with sharp posters and what each show is (series or movie, year, episodes).
The site page an episode downloads from is looked up only when a show is
picked (site_match): its titles -- romaji, English -- are matched
against the site's own search results with the strict rule the rest of the app
uses (core/filler.pick_cross_site_match): same title, same season.
"""

import html
import json
import re
from utils.app_log import get as _get_log

_log = _get_log(__name__)          # app.log (utils/app_log.py)

API_URL = "https://graphql.anilist.co"
PER_PAGE = 24

QUERY = """query ($q: String, $page: Int) {
  Page(page: $page, perPage: %d) {
    pageInfo { hasNextPage }
    media(search: $q, type: ANIME, sort: POPULARITY_DESC, isAdult: false, format_not_in: [MUSIC],
          status_not: NOT_YET_RELEASED) {
      id format status episodes seasonYear
      title { romaji english }
      coverImage { extraLarge large }
      nextAiringEpisode { episode }
    }
  }
}""" % PER_PAGE

# One show by its AniList id: a followed or saved show no download site has
# (its Watchlist / Library address is its AniList page, LINK).
MEDIA_QUERY = """query ($id: Int) {
  Media(id: $id, type: ANIME) {
    id format status episodes seasonYear
    title { romaji english }
    coverImage { extraLarge large }
    nextAiringEpisode { episode airingAt }
  }
}"""

# A show with everything it could be mistaken for (core/right_show.py): the
# entries it is related to, four steps back through the seasons before it, and
# what a search for its name finds.
_FAMILY_NODE = ("id format episodes status startDate { year month day } endDate { year month day } "
                "title { romaji english } synonyms ")


def _with_relations(depth):
    inner = _with_relations(depth - 1) if depth > 1 else ""
    return ("relations { edges { relationType(version: 2) node { type " + _FAMILY_NODE + inner + "} } }")


FAMILY_QUERY = ("query ($id: Int, $q: String) { Media(id: $id, type: ANIME) { duration " + _FAMILY_NODE + _with_relations(4)
                + " } Page(perPage: 25) { media(search: $q, type: ANIME) { " + _FAMILY_NODE + " } } }")

DOMAIN = "anilist.co"
LINK = "https://anilist.co/anime/{}"
_LINK_ID = re.compile(r"anilist\.co/anime/(\d+)", re.IGNORECASE)

_KINDS = {"TV": "Series", "TV_SHORT": "Short series", "MOVIE": "Movie", "OVA": "OVA",
          "ONA": "Web series", "SPECIAL": "Special"}
# Japanese, Chinese or Korean letters: a title the sites never use. Symbols are
# fine ("Sousou no Frieren: ●● no Mahou" is that show's only romaji).
_NATIVE = re.compile("[぀-ヿ㐀-鿿가-힯ｦ-ﾟ]")


class SearchError(Exception):
    """AniList couldn't be reached or answered with something unreadable."""


def _request(url, data=None, headers=None, timeout=15):
    from utils.arabic_subs import _request as request
    return request(url, data=data, headers=headers, timeout=timeout)


def _problem(error):
    """What went wrong, for the Search tab, from utils.arabic_subs.SubsError's
    text ("HTTP 429", "URLError")."""
    text = str(error)
    if "HTTP 429" in text:
        return "AniList has had too many searches in the last minute. Wait a minute and try again."
    if re.search(r"HTTP 5\d\d", text):
        return "AniList is having trouble right now. Try again in a few minutes."
    return "Couldn't reach AniList, where the shows are looked up. Check your connection and try again."


def names_of(media):
    """The show's titles a download site might use: romaji, then English. Never
    the synonyms: they're loose (a Suntory commercial lists "Kimi no Na wa." as
    one, and matched the film's page on witanime)."""
    title = media.get("title") or {}
    out = []
    for name in (title.get("romaji"), title.get("english")):
        name = re.sub(r"\s+", " ", str(name or "")).strip()
        if name and not _NATIVE.search(name) and name.lower() not in (n.lower() for n in out):
            out.append(name)
    return out


WEEK = 7 * 86400


def next_airing(media, now=None):
    """(episode, when it airs) for an airing show's next episode, or None. A
    page kept from earlier may name one that has aired since: the weekly
    schedule is followed on to the next one still to come, never past the
    season's last episode."""
    import time
    now = time.time() if now is None else now
    nxt = media.get("nextAiringEpisode") or {}
    ep, at = nxt.get("episode"), nxt.get("airingAt")
    if not isinstance(ep, int) or not isinstance(at, (int, float)) or at <= 0:
        return None
    if at <= now:
        weeks = int((now - at) // WEEK) + 1
        ep, at = ep + weeks, at + weeks * WEEK
    total = media.get("episodes")
    if isinstance(total, int) and total > 0 and ep > total:
        return None
    return ep, at


def airing_when(at, now=None):
    """When an episode airs, short, in this PC's time: 'today 18:30',
    'tomorrow 18:30', 'Sun 18:30' within the week, 'Sat 7 Nov' after."""
    import datetime
    import time
    now = time.time() if now is None else now
    d = datetime.datetime.fromtimestamp(at)
    days = (d.date() - datetime.datetime.fromtimestamp(now).date()).days
    clock = d.strftime("%H:%M")
    if days <= 0:
        return f"today {clock}"
    if days == 1:
        return f"tomorrow {clock}"
    if days < 7:
        return f"{d.strftime('%a')} {clock}"
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"


def meta_words(media, now=None):
    """What the show is, in words, short enough for a card: 'Series, 2023, 28
    episodes', 'Movie, 2016', 'Ep 11 of 24, Sun 18:30' (airing, when AniList
    says when the next one airs), 'Airing now, 10 of 24 episodes', 'Series,
    coming soon'."""
    kind = _KINDS.get(media.get("format"), "")
    year = media.get("seasonYear")
    status = media.get("status")
    total = media.get("episodes")
    out_now = ((media.get("nextAiringEpisode") or {}).get("episode") or 1) - 1
    if status == "RELEASING":             # this year's, so no kind or year
        coming = next_airing(media, now)
        if coming:
            ep, at = coming
            of = f" of {total}" if isinstance(total, int) and total > 0 else ""
            return f"Ep {ep}{of}, {airing_when(at, now)}"
        if out_now and total:
            return f"Airing now, {out_now} of {total} episodes"
        if out_now:
            return f"Airing now, {out_now} episode{'s' if out_now != 1 else ''} out"
        return "Airing now"
    if status == "NOT_YET_RELEASED":
        tail = start_words(media)
    elif status == "HIATUS":
        tail = "on hiatus"
    elif total and media.get("format") != "MOVIE":
        tail = f"{total} episode{'s' if total != 1 else ''}"
    else:
        tail = ""
    return ", ".join(str(p) for p in (kind, year if status != "NOT_YET_RELEASED" else "", tail) if p)


_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December")


def start_words(media):
    """When a show not out yet starts, as AniList knows it: 'starts 10 Jan',
    'starts April', 'coming soon'."""
    start = media.get("startDate") or {}
    month, day = start.get("month"), start.get("day")
    if isinstance(month, int) and 1 <= month <= 12:
        name = _MONTHS[month - 1]
        return f"starts {day} {name[:3]}" if isinstance(day, int) and day > 0 else f"starts {name}"
    return "coming soon"


def episodes_out(media):
    """The last episode out: the aired ones of an airing show, else all of them
    (1 when AniList doesn't say)."""
    if media.get("status") == "RELEASING":
        return max(1, ((media.get("nextAiringEpisode") or {}).get("episode") or 1) - 1)
    return max(1, media.get("episodes") or 1)


def aired_episodes(media):
    """The episodes out, when AniList knows: the aired ones of an airing show,
    all of a finished one. None when it doesn't say (airing with no schedule,
    on hiatus, no episode count) -- episodes_out's 1 would be a guess."""
    nxt = (media.get("nextAiringEpisode") or {}).get("episode")
    if isinstance(nxt, int) and nxt > 0:
        return nxt - 1
    if media.get("status") in ("FINISHED", "CANCELLED") and isinstance(media.get("episodes"), int):
        return max(0, media["episodes"])
    return None


def rating_words(media):
    """The show's AniList rating out of ten ("9.1"; AniList counts to 100), or ""
    before enough people have rated it."""
    score = media.get("averageScore")
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 < score <= 100:
        return ""
    return f"{score / 10:.1f}"


def result(media):
    """One search result in the shape the Search tab's cards use."""
    names = names_of(media)
    title = media.get("title") or {}
    cover = media.get("coverImage") or {}
    english = (title.get("english") or "").strip()
    return {"id": media.get("id"), "title": names[0] if names else english or "Anime",
            "english": english, "names": names, "last_ep": episodes_out(media),
            "link": LINK.format(media.get("id")),
            "cover_url": cover.get("extraLarge") or cover.get("large") or "", "cover": "",
            "movie": media.get("format") == "MOVIE", "meta": meta_words(media),
            "rating": rating_words(media),
            # AniList's own: whether it airs now (RELEASING), and the record, which
            # Anime news follows a show by.
            "status": media.get("status") or "", "media": media}


def search(query, page=1, request=None):
    """([results], has more pages) for `query` on AniList. Raises SearchError."""
    body = json.dumps({"query": QUERY, "variables": {"q": query, "page": page}}).encode("utf-8")
    try:
        raw = (request or _request)(API_URL, data=body, headers={
            "Content-Type": "application/json", "Accept": "application/json"})
        data = json.loads(raw.decode("utf-8"))["data"]["Page"]
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise SearchError("AniList answered with something the app can't read. "
                          "Try again in a few minutes.") from e
    except Exception as e:                  # utils.arabic_subs.SubsError: unreachable
        raise SearchError(_problem(e)) from e
    # Shows not out yet have nothing to download: AniList leaves them out
    # (status_not), and so does this, should one slip through.
    media = [m for m in (data.get("media") or []) if isinstance(m, dict) and m.get("id")
             and m.get("status") != "NOT_YET_RELEASED"]
    return [result(m) for m in media], bool((data.get("pageInfo") or {}).get("hasNextPage"))


# ---- Browse: what Search shows before you type ----------------------------
# A season's anime (two before the one airing now, two after) or the top anime
# of all time, most watched / highest rated first, a page of PER_PAGE at a time.

SEASONS = ("WINTER", "SPRING", "SUMMER", "FALL")
TOP = "top"
BROWSE_TTL = 12 * 3600                  # a page is asked again after this many seconds
# Raised when _BROWSE_FIELDS changes: a page kept from before lacks the new
# fields, so it's asked again at once (and shown only if AniList can't be reached).
BROWSE_VERSION = 3                      # 2: nextAiringEpisode.airingAt (2026-12-21); 3: averageScore

_BROWSE_FIELDS = """id format status episodes seasonYear averageScore
      title { romaji english }
      coverImage { extraLarge large }
      nextAiringEpisode { episode airingAt }
      startDate { year month day }"""

SEASON_QUERY = """query ($page: Int, $season: MediaSeason, $year: Int) {
  Page(page: $page, perPage: %d) {
    pageInfo { hasNextPage }
    media(season: $season, seasonYear: $year, type: ANIME, sort: POPULARITY_DESC, isAdult: false,
          format_not_in: [MUSIC]) {
      %s
    }
  }
}""" % (PER_PAGE, _BROWSE_FIELDS)

TOP_QUERY = """query ($page: Int) {
  Page(page: $page, perPage: %d) {
    pageInfo { hasNextPage }
    media(type: ANIME, sort: SCORE_DESC, isAdult: false, format_not_in: [MUSIC],
          status_not: NOT_YET_RELEASED) {
      %s
    }
  }
}""" % (PER_PAGE, _BROWSE_FIELDS)


def season_of(day):
    """(season, year) airing on `day` (a date), as the anime seasons go:
    January to March is WINTER, then SPRING, SUMMER, and FALL from October."""
    return SEASONS[(day.month - 1) // 3], day.year


def seasons_around(day, before=2, after=2):
    """[(season, year)] from `before` seasons before the one airing on `day` to
    `after` seasons after it, oldest first."""
    name, year = season_of(day)
    now = year * 4 + SEASONS.index(name)
    return [(SEASONS[i % 4], i // 4) for i in range(now - before, now + after + 1)]


def season_label(season, year):
    """'Fall 2026'."""
    return f"{season.title()} {year}"


def browse_key(season=None, year=None):
    """The key a browse page is asked and cached by: 'FALL-2026', or TOP."""
    return f"{season}-{year}" if season else TOP


def browse(key, page=1, request=None, cache_dir=None, now=None):
    """([results], has more pages) for browse `key` (browse_key's): a season's
    anime, most watched first, or the top anime of all time, highest rated
    first. Each result also carries its AniList record ("media") and whether it
    is out yet ("upcoming"). A page asked within BROWSE_TTL comes from
    `cache_dir`. An older one is asked again, and shown when AniList can't be
    reached: each result then says when it was saved ("saved_at"). Raises
    SearchError when there's no page to show."""
    import os
    import time
    now = time.time() if now is None else now
    path = os.path.join(cache_dir, f"browse-{key}-{int(page)}.json") if cache_dir else None
    data = stale = saved_at = None
    if path and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                kept = json.load(f)
            at = float(kept.get("at", 0))
            if not isinstance(kept["page"], dict):
                raise TypeError("no page")
            if now - at < BROWSE_TTL and kept.get("v") == BROWSE_VERSION:
                data = kept["page"]
            else:
                stale, saved_at = kept["page"], at
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            data = None
    if data is None:
        if key == TOP:
            query, variables = TOP_QUERY, {"page": int(page)}
        else:
            season, _, year = str(key).partition("-")
            if season not in SEASONS or not year.isdigit():
                raise SearchError("That season isn't one AniList knows.")
            query, variables = SEASON_QUERY, {"page": int(page), "season": season, "year": int(year)}
        body = json.dumps({"query": query, "variables": variables}).encode("utf-8")
        try:
            raw = (request or _request)(API_URL, data=body, headers={
                "Content-Type": "application/json", "Accept": "application/json"})
            data = json.loads(raw.decode("utf-8"))["data"]["Page"]
            if not isinstance(data, dict):
                raise TypeError("no page")
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            if stale is None:
                raise SearchError("AniList answered with something the app can't read. "
                                  "Try again in a few minutes.") from e
            data = None
        except Exception as e:              # utils.arabic_subs.SubsError: unreachable
            if stale is None:
                raise SearchError(_problem(e)) from e
            data = None
        if data is None:                    # AniList away: the page saved last time
            _log.warning("AniList: %s page %s not reached, showing the one saved earlier", key, page)
            return _browse_results(stale, saved_at)
        if path:
            try:
                os.makedirs(cache_dir, exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({"at": now, "v": BROWSE_VERSION, "page": data}, f)
            except OSError as e:
                _log.info("Couldn't keep the %s page: %s", key, e)   # asked again next time
    return _browse_results(data)


def _browse_results(data, saved_at=None):
    out = []
    for m in data.get("media") or []:
        if isinstance(m, dict) and m.get("id"):
            found = result(m)
            found["upcoming"] = m.get("status") == "NOT_YET_RELEASED"
            if saved_at is not None:
                found["saved_at"] = saved_at
            out.append(found)
    return out, bool((data.get("pageInfo") or {}).get("hasNextPage"))


def saved_words(at, now=None):
    """When a page shown from disk was saved: "Saved 3 hours ago", "Saved
    yesterday", "Saved 4 days ago"."""
    import time
    now = time.time() if now is None else now
    hours = max(0, now - float(at)) / 3600
    if hours < 1:
        return "Saved less than an hour ago"
    if hours < 24:
        n = int(hours)
        return f"Saved {n} hour{'s' if n != 1 else ''} ago"
    days = int(hours // 24)
    return "Saved yesterday" if days == 1 else f"Saved {days} days ago"


def anilist_id_of(url):
    """The AniList id in a show's AniList page address, or None. A Watchlist or
    Library entry with such an address is a show no download site has: its
    episodes come from torrents."""
    found = _LINK_ID.search(str(url or ""))
    return int(found.group(1)) if found else None


def anilist_of(entry):
    """The AniList id a Watchlist or Library entry is checked by: the one it was
    matched to (its "anilist_id", core/anilist_link.py), or the one in its
    address when it is kept by its AniList page. None when it has neither."""
    entry = entry or {}
    try:
        found = int(entry.get("anilist_id") or 0)
    except (TypeError, ValueError):
        found = 0
    return found or anilist_id_of(entry.get("url"))


def media(anilist_id, request=None):
    """AniList's record of one show (MEDIA_QUERY's fields). Raises SearchError."""
    body = json.dumps({"query": MEDIA_QUERY, "variables": {"id": int(anilist_id)}}).encode("utf-8")
    try:
        raw = (request or _request)(API_URL, data=body, headers={
            "Content-Type": "application/json", "Accept": "application/json"})
        found = json.loads(raw.decode("utf-8"))["data"]["Media"]
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise SearchError("AniList answered with something the app can't read. "
                          "Try again in a few minutes.") from e
    except Exception as e:                  # unreachable, or no such show (HTTP 404)
        raise SearchError(_problem(e)) from e
    if not isinstance(found, dict) or not found.get("id"):
        raise SearchError("AniList doesn't have this show anymore.")
    return found


def family(anilist_id, query, request=None):
    """(the show's record with its relations, [what a search for `query` finds]):
    FAMILY_QUERY, one request. Raises SearchError."""
    body = json.dumps({"query": FAMILY_QUERY, "variables": {"id": int(anilist_id), "q": query}}).encode("utf-8")
    try:
        raw = (request or _request)(API_URL, data=body, headers={
            "Content-Type": "application/json", "Accept": "application/json"})
        data = json.loads(raw.decode("utf-8"))["data"]
        found, others = data["Media"], [m for m in data["Page"]["media"] if isinstance(m, dict)]
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise SearchError("AniList answered with something the app can't read. "
                          "Try again in a few minutes.") from e
    except Exception as e:
        raise SearchError(_problem(e)) from e
    if not isinstance(found, dict) or not found.get("id"):
        raise SearchError("AniList doesn't have this show anymore.")
    return found, others


def release_day(media_):
    """The weekday the next episode airs, as the Watchlist's day key
    (core/schedule.DAY_ORDER), in this PC's time; "" when none is coming."""
    import time
    from core.schedule import DAY_ORDER
    at = (media_.get("nextAiringEpisode") or {}).get("airingAt")
    if not isinstance(at, (int, float)) or at <= 0:
        return ""
    # DAY_ORDER starts on Saturday; Python's weekday has Monday as 0.
    return DAY_ORDER[(time.localtime(at).tm_wday + 2) % 7]


def season_over(media_):
    """True when AniList says the season has ended (finished or cancelled) and
    no episode is coming: it has no airing day any more, and that is not the
    same as not knowing it (Tensei Shitara Ken Deshita II after its Ep 12,
    2026-12-17, sat under "Day not known yet")."""
    return (media_.get("status") in ("FINISHED", "CANCELLED")
            and not (media_.get("nextAiringEpisode") or {}).get("airingAt"))


def site_queries(names):
    """What to type in a site's search, best first: each title, then each one cut
    at its subtitle -- witanime finds nothing for "Kaguya-sama wa Kokurasetai:
    Tensaitachi no Renai Zunousen", and everything for "Kaguya-sama wa Kokurasetai"."""
    out = list(names)
    for name in names:
        short = re.split(r":|\s[-–]\s", name)[0].strip()
        if len(short) >= 4 and short not in out:
            out.append(short)
    return out


# What the sites and AniList write differently for the same show: spaces and
# word joins ("Tensai-tachi", "Tensaitachi"; "86: Eighty Six", "86 EIGHTY-SIX"),
# brackets ("[Oshi no Ko]"), "!". Everything else is kept: a "?", "'", "°" or
# "." is often what makes it another show -- "Kaguya-sama wa Kokurasetai?" is
# season 2, "Gintama'" and "Gintama." are later series than "Gintama".
_LOOSE = re.compile(r"[\s\-–—:;,!~_/\[\]()&]+")


def _same(a):
    """A title compared letter for letter, the differences above aside, a long
    vowel spelled once or twice ("Shippuuden", "Shippuden")."""
    text = html.unescape(a or "").casefold().replace("×", "x").replace("’", "'")
    return re.sub(r"([aeiou])\1+", r"\1", _LOOSE.sub("", text))


def _exact(title):
    """A title as written, case and spacing aside, HTML entities decoded (the
    sites' pages carry "Gintama&#039;")."""
    return " ".join(html.unescape(title or "").casefold().split())


def site_match(names, candidates):
    """The site search result that is certainly this show, or None.

    First a title written the same way. Then one equal letter for letter
    (_same) and of the same season, but only when a single result is: two that
    differ only in how they're written are a guess."""
    from core.schedule import season_number
    candidates = [c for c in candidates or () if c.get("title")]
    for name in names:
        exact = [c for c in candidates if _exact(c["title"]) == _exact(name)]
        if len(exact) == 1:
            return exact[0]
    for name in names:
        want = _same(name)
        if not want:
            continue
        same = [c for c in candidates if _same(c["title"]) == want
                and season_number(html.unescape(c["title"])) == season_number(name)]
        if len(same) == 1:
            return same[0]
    return None
