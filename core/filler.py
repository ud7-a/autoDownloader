"""Which episodes are filler, and how to leave them out.

First by the anime itself, from animefillerlist.com (fillerlist_filler), whatever
it is downloaded from. The download sites below are the fallback for a show that
list hasn't got.

Both sites say so in the episode list, in different shapes:

    witanime   <span ...>الحلقة 57</span> <span class="... bg-amber-500 ...">فيلر</span>
    animerco   <li data-number="33"><a ...><span>الحلقة 33 - فلر</span>

so rather than matching either layout, this finds each marker word and takes the
episode number written just before it. Layout changes (classes, tags, spacing) do
not break that; only renaming the word would.

How complete the data is differs a lot, which the UI has to be honest about:
Bleach is marked on witanime as 163 filler episodes (33, 50, 64-108, 128-137,
168-189, 228-266, 311-341, 355 ...), matching the known filler arcs, while
animerco marks only 33 and 50 of the same 366 episodes.
"""

import re

# Distinct words, not substrings of one another: فيلر has a ي that فلر does not.
_MARKERS = ("فيلر", "فلر")
_EPISODE_NUMBER = re.compile(r"الحلقة\s*[:\-]?\s*(\d{1,4})")

# How far back from the marker the episode number may sit. The gap is one closing
# tag plus an opening tag on witanime, and a few characters on animerco; a short
# window keeps the word "filler" in a synopsis from stealing a nearby number.
_LOOKBACK = 220


def parse_filler_episodes(html):
    """Episode numbers the page marks as filler, as a sorted list.

    Never raises: a page that has no markers (or is not an episode list at all)
    simply yields nothing, which the caller reports as "none found".
    """
    found = set()
    if not html:
        return []
    for marker in _MARKERS:
        start = 0
        while True:
            at = html.find(marker, start)
            if at == -1:
                break
            start = at + len(marker)
            # The number immediately before the marker -- the last one in the window.
            window = html[max(0, at - _LOOKBACK):at]
            last = None
            for last in _EPISODE_NUMBER.finditer(window):
                pass
            if last is not None:
                found.add(int(last.group(1)))
    return sorted(found)


# --------------------------------------------------------- animefillerlist.com
# The filler list by the anime, not by a download site (2026-12-09: "skip filler
# episodes still depends on the site" -- a show from torrents or AniList had no
# site to read). Its Bleach page marks the same 163 episodes witanime does.
# MyAnimeList's flags (Jikan) were the other candidate; api.jikan.moe doesn't
# answer from here (20 s timeouts), animefillerlist does in about a second.

FILLER_LIST = "https://www.animefillerlist.com"
_SHOW_LINK = re.compile(r'<a href="(/shows/[^"#?]+)"[^>]*>([^<]+)</a>')
_EPISODE_ROW = re.compile(r'<tr class="([^"]*)"[^>]*id="eps-(\d{1,5})"')


def parse_fillerlist_shows(html):
    """[{"title", "link", "main"}] from the site's show index. A show written
    "Blue Exorcist (Ao no Exorcist)" comes twice: by its main name ("main" True),
    and by the one in brackets."""
    import html as htmllib
    out, seen = [], set()
    for path, text in _SHOW_LINK.findall(html or ""):
        name = htmllib.unescape(text).strip()
        link = FILLER_LIST + path
        whole = re.match(r"^(.*?)\s*\(([^()]+)\)\s*$", name)
        titles = ((whole.group(1), True), (whole.group(2), False)) if whole else ((name, True),)
        for title, main in titles:
            title = title.strip()
            if title and (title, link) not in seen:
                seen.add((title, link))
                out.append({"title": title, "link": link, "main": main})
    return out


def parse_fillerlist_episodes(html):
    """The episodes a show's page marks as filler, sorted. "Mixed canon/filler"
    episodes are kept: part of them is the story."""
    return sorted({int(n) for cls, n in _EPISODE_ROW.findall(html or "")
                   if cls.split()[:1] == ["filler"]})


def _get(url, timeout=15):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "AutoEpisodesDownloader",
                                               "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def fillerlist_filler(names, get=_get):
    """(filler episodes, the show's page) from animefillerlist.com for the anime
    called any of `names`, or None when the list hasn't got it. The match is
    Search's strict one (core/anilist_search.site_match): skipping episodes the
    user wanted is worse than skipping none. Raises when the site can't be reached."""
    from core.anilist_search import site_match
    names = [n for n in dict.fromkeys(names or ()) if n]
    if not names:
        return None
    shows = parse_fillerlist_shows(get(FILLER_LIST + "/shows"))
    # Main names first: "One Pace (One Piece)" names One Piece in brackets, and
    # with it the real "One Piece" was two answers, so none.
    hit = site_match(names, [s for s in shows if s["main"]]) or site_match(names, shows)
    if not hit:
        return None
    return parse_fillerlist_episodes(get(hit["link"])), hit["link"]


def strip_filler(episodes, filler):
    """`episodes` minus anything in `filler`, order preserved."""
    skip = set(filler or ())
    return [n for n in (episodes or []) if n not in skip]


def wants_other_site(url, found):
    """Should the other site be asked as well, given what this one returned?

    Not simply "when this site found nothing": animerco marks 2 of Bleach's 366
    episodes where witanime marks 163, so a non-empty animerco answer is still
    nearly useless. An animerco profile therefore always asks witanime -- one fetch,
    about a second, much better data -- while a witanime profile only asks when it
    found nothing at all, because querying animerco needs a browser (~5 s) and
    rarely adds anything.
    """
    return (not found) or ("witanime" not in (url or ""))


def pick_cross_site_match(title, candidates):
    """The candidate that is certainly the same show, or None.

    Filler numbering belongs to the anime, not to the site, so when one site marks
    nothing (animerco flags 2 of Bleach's 366 episodes where witanime flags 163) the
    other site's list is still correct. Finding the show elsewhere is a title match,
    and it uses the same rule as the schedule's cross-site day lookup: the normalized
    titles must be equal -- no containment -- and the season number must match,
    stated on neither or the same on both.

    The strictness is deliberate. Skipping episodes the user wanted is worse than
    skipping nothing: a wrong match could delete Bleach's filler numbers from a
    different show's download and the user would only notice the gaps afterwards.
    """
    from core.schedule import season_number
    target = _comparable(title)
    if not target:
        return None
    season = season_number(title)
    for candidate in candidates or ():
        other = candidate.get("title") if isinstance(candidate, dict) else candidate
        if _comparable(other) == target and season_number(other) == season:
            return candidate
    return None


def _comparable(title):
    """normalize_title(), plus long romanized vowels collapsed.

    The sites romanize the same name differently -- animerco writes "Naruto:
    Shippuuden" where witanime writes "Naruto Shippuden" -- and a doubled vowel is
    the usual way a long Japanese vowel is spelled out, so "uu" and "u" are the same
    show. Only identical doubled vowels are collapsed; "ou" is left alone, since it
    is a real distinction in names often enough to be worth keeping. This lives here
    rather than in normalize_title() so the schedule's matching is unchanged.
    """
    from core.schedule import normalize_title
    return re.sub(r"([aeiou])\1+", r"\1", normalize_title(title))
