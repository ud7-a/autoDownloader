"""Find an episode's torrent on Nyaa (nyaa.si), for the Downloader's "Torrent"
source (core/torrent_engine.py downloads it). Torrentio (core/torrentio.py) is
the second search: its releases join the picker's list, and it is asked when
Nyaa has nothing.

Nyaa's RSS feed gives each release's title, .torrent link, info hash and
seeders. Release titles follow the groups' own patterns:

    [SubsPlease] Sousou no Frieren S2 - 10 (1080p) [7D35515E].mkv
    [Erai-raws] Sousou no Frieren 2nd Season - 10 [1080p CR WEB-DL AVC AAC][MultiSub][5A357DEE]

Erai-raws' [MultiSub] releases carry every Crunchyroll subtitle track, which
for most simulcasts includes Arabic: the release's Nyaa page lists them
("**Arabic** (CR), ASS"). Such a release is picked first, so the episode plays
with official Arabic subs; anything else gets an Arabic subtitle file
afterwards (utils/arabic_subs.py).
"""

import difflib
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from core import release_names, torrent_speed
from utils.config import APP_VERSION

RSS_URL = "https://nyaa.si/?page=rss&q={q}&c=1_0&f=0"     # Anime, every subcategory
# Kept: English-translated (1_2) and other languages (1_3: French, Arabic...).
# Raws (1_4) carry no subtitles, AMVs (1_1) aren't episodes.
CATEGORIES = ("1_2", "1_3")
NS = {"nyaa": "https://nyaa.si/xmlns/nyaa"}
TIMEOUT = 20
TRUSTED = ("Erai-raws", "SubsPlease")      # reliable weekly releases, in this order
MATCH = 0.85                               # how close a release's name must be
ARABIC_CHECKS = 3                          # Nyaa pages read per episode for subtitle lists
# A SeaDex pick goes first only with this many seeders: below it a big Blu-ray
# file (1-3 GB) can crawl, so it's ranked like any other release.
SEADEX_MIN_SEEDERS = 10
# Thin seeding (weak()): a release this low goes after the well-seeded ones.
THIN_SEEDERS = 5
FEW_SEEDERS = 15
# Bilibili's and iQIYI's streams, and the encodes made from them: about 3 Mbps,
# where Crunchyroll's 1080p is about 10. Their grain turns to blocky mottling
# (Black Clover S2 Ep 11-12, ToonsHub's BILI encode as reposted by Doomdos,
# 2026-12-19), so they go after any other well-seeded release of the episode,
# even the group picked last time.
LOW_BITRATE_STREAM = re.compile(r"(?<![A-Za-z])(?:BILI(?:BILI)?|B-?Global|IQIYI)(?![A-Za-z])",
                                re.IGNORECASE)


class TorrentError(Exception):
    """Nyaa couldn't be reached or answered with something unreadable."""


def _get(url, timeout=TIMEOUT):
    req = urllib.request.Request(url, headers={"User-Agent": f"AutoEpisodesDownloader/{APP_VERSION}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except (urllib.error.URLError, OSError, ValueError) as e:
        host = urllib.parse.urlsplit(url).hostname or ""
        site = next((name for key, name in (("torrentio", "Torrentio"), ("kitsu", "Kitsu"),
                                            ("releases.moe", "SeaDex"), ("animetosho", "AnimeTosho"))
                     if key in host), "Nyaa")
        raise TorrentError(f"{site} couldn't be reached ({type(e).__name__})") from e


# ------------------------------------------------------------------ titles

_RELEASE = re.compile(
    r"^\[(?P<group>[^\]]+)\]\s*(?P<name>.+?)\s+-\s+(?P<ep>\d{1,4})(?:v\d)?(?:\s*\(?END\)?)?"
    r"(?=[\s\[\(.]|$)(?P<rest>.*)$", re.IGNORECASE)
# "Show S02E01 ...", "Show - S02E01", "Show.S02E01.1080p...-GROUP": the scene /
# Western style (Feibanyama, ToonsHub, VARYG, Anime Time, KAF).
_SXE = re.compile(
    r"^(?:\[(?P<group>[^\]]+)\]\s*)?(?P<name>.+?)[\s._-]+S(?P<season>\d{1,2})E(?P<ep>\d{1,4})(?:v\d)?"
    r"(?=[\s._\-\[\(]|$)(?P<rest>.*)$", re.IGNORECASE)
_TAIL_GROUP = re.compile(r"-(\w[\w-]*?)(?:\.mkv|\.mp4)?\s*(?:\(.*)?$")
_RES = re.compile(r"\b(4320|2160|1440|1080|720|480)p\b", re.IGNORECASE)
_S_NUMBER = re.compile(r"\bS(\d{1,2})\b")


def season_of(name):
    """A release name's season: "S2", "2nd Season", "Season 2", "II"; 1 if none."""
    from core.schedule import season_number
    m = _S_NUMBER.search(name or "")
    return int(m.group(1)) if m else (season_number(name or "") or 1)


def core_name(name):
    """A name without its season words, for comparing ("Show S2" = "Show 2nd Season")."""
    from core.schedule import normalize_title
    return normalize_title(_S_NUMBER.sub(" ", name or ""))


def parse_title(title):
    """{"group", "name", "season", "ep", "res", "multisub", "batch"} for a single-
    episode release title, or None (a batch, or a name this doesn't read)."""
    title = (title or "").strip()
    if re.search(r"\bbatch\b", title, re.IGNORECASE):
        return None
    m = _RELEASE.match(title)
    if m:
        group, name, season = m.group("group").strip(), m.group("name").strip(), None
    else:
        m = _SXE.match(title)
        if not m:
            return None
        group = (m.group("group") or "").strip()
        if not group:
            tail = _TAIL_GROUP.search(m.group("rest"))
            group = tail.group(1) if tail else ""
        name = re.sub(r"[._]+", " ", m.group("name")).strip(" -")
        season = int(m.group("season"))
    return dict(_tags(title), group=group, name=name, season=season or season_of(name), ep=int(m.group("ep")))


def _tags(title):
    """What a release title says of its video and subtitles."""
    res = _RES.search(title)
    low = title.lower()
    codec = ("HEVC" if re.search(r"hevc|x265|h[. ]?265", low) else
             "AVC" if re.search(r"\bavc\b|x264|h[. ]?264", low) else "")
    return {"res": f"{res.group(1)}p" if res else "", "codec": codec,
            "multisub": bool(re.search(r"multisub|multiple subtitle|multi[- ]subs?\b", low)),
            # Older Erai-raws titles list the tracks: "[ENG][POR-BR]...[ARA]".
            "arabic_title": bool(re.search(r"\[ARA\]|\barabic\b", title, re.IGNORECASE))}


# ------------------------------------------------------------------ search

def _whole(title):
    """parse_title's fields for a release with no episode number (a film)."""
    lead, tail = re.match(r"\[([^\]]+)\]", title), _TAIL_GROUP.search(title)
    return dict(_tags(title), group=lead.group(1).strip() if lead else tail.group(1) if tail else "",
                name=title, season=1, ep=1)


def search(query, get=_get, whole=False):
    """Nyaa's releases for a search: [{"title", "torrent", "page", "hash", "seeders",
    "size"} + parse_title's fields], single episodes only; every release with
    `whole` (core/film.py)."""
    raw = get(RSS_URL.format(q=urllib.parse.quote_plus(query)))
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise TorrentError("Nyaa answered with something unreadable") from e
    out = []
    for item in root.iter("item"):
        title = item.findtext("title") or ""
        info = _whole(title.strip()) if whole else parse_title(title)
        cat = item.findtext("nyaa:categoryId", "1_2", NS)
        if not info or cat not in CATEGORIES:
            continue
        info["cat"] = cat
        try:
            seeders = int(item.findtext("nyaa:seeders", "0", NS))
        except ValueError:
            seeders = 0
        posted = re.search(r"\b(20\d\d)\b", item.findtext("pubDate") or "")
        out.append(dict(info, title=title, torrent=item.findtext("link") or "",
                        year=int(posted.group(1)) if posted else None,
                        page=item.findtext("guid") or "", hash=item.findtext("nyaa:infoHash", "", NS),
                        seeders=seeders, size=item.findtext("nyaa:size", "", NS)))
    return out


def same_show(release_name, names):
    want = [core_name(n) for n in names if core_name(n)]
    have = core_name(release_name)
    if not have or not want:
        return False
    return max(difflib.SequenceMatcher(None, have, w).ratio() for w in want) >= MATCH


def size_bytes(text):
    """'821.51 MiB' -> bytes (0 when unreadable)."""
    m = re.match(r"([\d.]+)\s*([KMGT])i?B", text or "", re.IGNORECASE)
    if not m:
        return 0
    return int(float(m.group(1)) * 1024 ** " KMGT".index(m.group(2).upper()))


def seadex_tier(r):
    """0: SeaDex's best pick, well seeded; 1: a SeaDex alternative, well seeded
    (first when the best one isn't); 2: anything else, a thinly seeded SeaDex
    pick included."""
    if r.get("seadex") and r.get("seeders", 0) >= SEADEX_MIN_SEEDERS:
        return 0 if r["seadex"] == "best" else 1
    return 2


def weak(r, most):
    """Is this release thinly seeded next to the best-seeded one (`most`)? Under
    THIN_SEEDERS always; under FEW_SEEDERS when another has 4x as many; never a
    SeaDex pick at its own floor (SEADEX_MIN_SEEDERS). Weekly releases never
    are (hundreds of seeders); a finished show's old single episodes are, next
    to its season packs."""
    if seadex_tier(r) < 2:                         # a SeaDex pick with enough seeders already
        return False
    s = r.get("seeders", 0)
    return s < THIN_SEEDERS or (s < FEW_SEEDERS and most >= 4 * s)


def late(r, most):
    """How long a release will take, next to the others: 0 fine, 1 slow on this
    connection as far as is known (core/torrent_speed.expect), 2 thinly seeded (weak())."""
    if weak(r, most):
        return 2
    return int(torrent_speed.expect(r) == torrent_speed.SLOW)


BEST, GOOD, LOWER = "Best quality", "Good quality", "Lower quality"
# An episode's video smaller than this is squeezed hard, whatever it was made from;
# a Blu-ray's under the second one is no better than a stream.
SMALL, BLURAY_FROM = 300 * 1024 ** 2, 700 * 1024 ** 2


def quality(r):
    """BEST: the community's pick (SeaDex) or a full-size Blu-ray, 1080p or more.
    LOWER: under 1080p, squeezed small, or a low-bitrate stream. GOOD: the rest."""
    lines = int((r.get("res") or "1080p").rstrip("p") or 0)
    size = size_bytes(r.get("size")) or 0
    if lines < 1080 or 0 < size < SMALL or low_bitrate_stream(r):
        return LOWER
    if r.get("seadex"):
        return BEST
    source = release_names.source_words(f"{r.get('title') or ''} {r.get('pack') or ''}", r.get("group") or "")
    return BEST if "Blu-ray" in source and not 0 < size < BLURAY_FROM else GOOD


def label(r):
    """'Best quality, slow': what the release list says of a release at a glance."""
    return f"{quality(r)}, {torrent_speed.expect(r)}"


def recommended(releases):
    """The picker's recommendations among the releases shown (list_releases'
    order): Arabic in the file, or a well-seeded SeaDex pick. A thinly seeded
    one with Arabic isn't: a well-seeded release takes its track after the
    download (arabic_donors). With neither, the most seeded."""
    # Not one that may be another show, unless there is nothing else.
    releases = [r for r in releases if r.get("sure") is not False]
    most = max((r.get("seeders", 0) for r in releases), default=0)
    good = [r for r in releases if not late(r, most) and (seadex_tier(r) < 2 or r.get("arabic") is True)]
    if good or not releases:
        return good
    return [next((r for r in releases if not late(r, most) and not low_bitrate_stream(r)),
                 next((r for r in releases if not weak(r, most) and not low_bitrate_stream(r)), releases[0]))]


def low_bitrate_stream(r):
    """Is this a Bilibili or iQIYI stream's video (LOW_BITRATE_STREAM)?"""
    return bool(LOW_BITRATE_STREAM.search(f"{r.get('title') or ''} {r.get('pack') or ''}"))


def candidates(releases, names, season, ep, quality="1080p", prefer=None, unsure=False, avoid=()):
    """The releases of this very episode, best first: the wanted resolution, then
    the release picked before (`prefer`: {"group", "codec"} from the picker), a
    trusted group, then the most seeders. Nothing nobody seeds, and a thinly
    seeded or slow release (late()) only after the others of its resolution.
    avoid: groups (or hashes) that were slow in this run, after those.
    A Bilibili or iQIYI stream (low_bitrate_stream) goes after the other
    well-seeded releases of its resolution, the picked group's included.
    One that may be another show ("sure": False, core/right_show.py) never, but
    with `unsure`, or from the group picked by hand among such ones."""
    prefer = prefer or {}
    # Torrentio's, SeaDex's and the season packs' releases are already this
    # show's (asked by its Kitsu / AniList id, or matched by core/packs.py).
    hits = [r for r in releases if r["ep"] == ep and r["season"] == season and r["seeders"] > 0
            and ("sure" in r or r.get("source") in ("torrentio", "seadex", "pack") or same_show(r["name"], names))
            and (unsure or r.get("sure") is not False
                 or (prefer.get("unsure") and prefer.get("group") and r["group"] == prefer["group"]))]
    most = max((r["seeders"] for r in hits), default=0)
    # Only with a well-seeded release that isn't one at its resolution to take instead.
    fuller = {r["res"] for r in hits if not late(r, most) and not low_bitrate_stream(r)}

    def rank(r):
        trusted = TRUSTED.index(r["group"]) if r["group"] in TRUSTED else len(TRUSTED)
        thin = late(r, most)
        return (r["res"] != quality,
                bool(avoid) and (r["group"] or r.get("hash") or r["title"]) in avoid,
                0 if prefer else thin,                    # a release picked by hand still comes first
                bool(r.get("huge")) and not prefer,       # a film's untouched disc: 20 to 40 GB
                r["res"] in fuller and low_bitrate_stream(r),   # a third of Crunchyroll's bitrate
                bool(prefer.get("group")) and r["group"] != prefer["group"],
                bool(prefer.get("codec")) and r.get("codec") != prefer["codec"],
                r.get("cat", "1_2") != "1_2",             # English subs before other languages
                bool(prefer.get("source")) and r.get("source", "nyaa") != prefer["source"],
                thin,
                seadex_tier(r),                           # the community's pick, if well seeded
                trusted, -r["seeders"])
    return sorted(hits, key=rank)


def page_has_arabic(page_url, get=_get):
    """Does the release's Nyaa page list an Arabic subtitle track?"""
    if not page_url.startswith("https://nyaa.si/view/"):
        return False
    try:
        html = get(page_url).decode("utf-8", "replace")
    except TorrentError:
        return False
    at = html.find("torrent-description")
    text = html[at:at + 20000] if at >= 0 else ""
    return bool(re.search(r"\bArabic\b|\bara\b", text, re.IGNORECASE))


def _queries(core, season, ep, show):
    """Nyaa searches for one name. Two naming styles, two searches: Nyaa matches
    whole words, so "01" never finds "S02E01" (and the other way round). With
    the show known, its own season number, and the count going on from the
    season's first half ("Part 2" Ep 2 is S01E14, or "- 14")."""
    if not show:
        return [f"{core} {ep:02d}", f"{core} S{season:02d}E{ep:02d}"]
    number = show.offset + ep
    return list(dict.fromkeys((f"{core} {ep:02d}", f"{core} S{show.season:02d}E{number:02d}",
                               f"{core} {number:02d}")))


def _episode_releases(names, season, ep, get, gap):
    """Every seeded release of this episode, any resolution (the first name that
    finds some)."""
    from core import right_show
    show = right_show.show_of(names, season, get)
    seen, asked, unsure = set(), 0, {}
    for name in names:
        core = core_name(name)
        if not core:
            continue
        found = {}
        for query in _queries(core, season, ep, show):
            if query in seen:
                continue
            seen.add(query)
            if asked and gap:
                time.sleep(gap)
            asked += 1
            hits = search(query, get)
            if show:
                for r in right_show.judged(show, [r for r in hits if r["seeders"] > 0], ep):
                    found.setdefault(r["hash"] or r["torrent"], dict(r, season=season, ep=ep))
                continue
            for r in hits:
                if (r["ep"] == ep and r["season"] == season and r["seeders"] > 0
                        and same_show(r["name"], names)):
                    found.setdefault(r["hash"] or r["torrent"], r)
        if any(r.get("sure") is not False for r in found.values()):
            return list(found.values()) if show else right_show.weighed(names, season, list(found.values()), ep, get)
        unsure.update(found)
    return list(unsure.values())


def _torrentio_releases(names, season, ep, get):
    from core import right_show, torrentio
    return right_show.weighed(names, season, torrentio.releases(names, season, ep, get), ep, get, by_id=True)


def _seadex_releases(names, season, ep, get):
    from core import right_show, seadex
    found = seadex.releases(names, season, ep, get)           # its file is already the show's (seadex.file_of)
    return right_show.weighed(names, season, found, ep, get) if right_show.unproven(names, season, get) else found


def _pack_releases(names, season, ep, get, gap):
    from core import packs, right_show
    return right_show.weighed(names, season, packs.releases(names, season, ep, get, gap), ep, get)


def _settled(names, season, releases, get):
    """The releases with the unsure ones settled where AnimeTosho knows them."""
    from core import right_show
    if all(r.get("sure") is not False for r in releases):
        return releases
    show = right_show.show_of(names, season, get)
    return right_show.settle(show, releases, get) if show else releases


def _titled(names, season, ep, releases, get):
    """The releases, but those whose file is named after another episode."""
    from core import episode_check
    return episode_check.by_title(names, season, ep, releases, get)


def _all_releases(names, season, ep, get, gap):
    """SeaDex's picks (finished shows), Nyaa's releases, the episode's file in
    the show's season packs on Nyaa (core/packs.py), then Torrentio's -- each
    info hash once, the first source's copy kept. One source failing is fine;
    Nyaa and Torrentio both failing raises, unless SeaDex or a pack found the
    episode (they have nothing for most airing shows, so their silence proves
    nothing)."""
    from core import film
    a_film = film.film_of(names, season, get)
    if a_film:
        found = film.releases(a_film, names, season, get, gap)
        if found or not a_film.alone:                # a series' film is never one of its episodes
            return found
    errors, found = {}, []
    for key, search_ in (("seadex", lambda: _seadex_releases(names, season, ep, get)),
                         ("nyaa", lambda: _episode_releases(names, season, ep, get, gap)),
                         ("pack", lambda: _pack_releases(names, season, ep, get, gap)),
                         ("torrentio", lambda: _torrentio_releases(names, season, ep, get))):
        try:
            found.append(search_())
        except TorrentError as e:
            errors[key] = e
            found.append([])
    if "nyaa" in errors and "torrentio" in errors and not (found[0] or found[2]):
        raise errors["nyaa"]
    out, seen = [], set()
    for r in (r for group in found for r in group):
        h = (r.get("hash") or "").lower()
        if h and h in seen:
            continue
        seen.add(h)
        out.append(r)
    return _settled(names, season, _titled(names, season, ep, out, get), get)


def has_releases(names, season, ep=1, get=_get, gap=1.0):
    """Does any torrent seed episode `ep` of this show? (Search asks, for a show
    no download site has.) The sources of _all_releases one at a time, stopping
    at the first that has it -- all of them took 9-16 s for Gankutsuou or Kaiba.
    Raises TorrentError when neither Nyaa nor Torrentio answers and nothing else
    had it."""
    from core import film, right_show
    if film.film_of(names, season, get):
        return bool(_all_releases(names, season, ep, get, gap))
    errors = {}
    for key, search_ in (("seadex", lambda: _seadex_releases(names, season, ep, get)),
                         ("nyaa", lambda: _episode_releases(names, season, ep, get, gap)),
                         ("pack", lambda: _pack_releases(names, season, ep, get, gap)),
                         ("torrentio", lambda: _torrentio_releases(names, season, ep, get))):
        try:
            found = search_()
            # While AniList can't tell the show, all are unsure: "there is one" still holds.
            if candidates(found, names, season, ep,
                          unsure=bool(found) and right_show.unproven(names, season, get)) or (
                    found and candidates(_settled(names, season, found, get), names, season, ep)):
                return True
        except TorrentError as e:
            errors[key] = e
        except Exception as e:
            # One source's odd answer (a page or JSON laid out differently) is that
            # source failing: it ended the look-up before Nyaa was asked (2026-12-09).
            errors[key] = TorrentError(f"{key}: {type(e).__name__}")
    if "nyaa" in errors and "torrentio" in errors:
        raise errors["nyaa"]
    return False


def list_releases(names, season, ep, get=_get, gap=1.0):
    """The releases to choose from for one episode (the Downloader's picker):
    Nyaa's and Torrentio's, most seeded first, each with "arabic": True / False /
    None (not looked at): named in its title (or Torrentio's language flags), or
    listed on its Nyaa page for the best few MultiSub ones."""
    # Well-seeded SeaDex picks on top (seadex_tier), then by seeders.
    # Those that may be another show last of all.
    out = sorted(_all_releases(names, season, ep, get, gap),
                 key=lambda r: (r.get("sure") is False, seadex_tier(r), -r["seeders"]))
    checks = ARABIC_CHECKS * 2
    for r in out:
        if r["arabic_title"]:
            r["arabic"] = True
        elif r["multisub"] and checks > 0:
            checks -= 1
            r["arabic"] = page_has_arabic(r["page"], get)
        else:
            r["arabic"] = False if not r["multisub"] else None
    return out


def preference(release):
    """What to look for in the next episodes after picking this release."""
    out = {"res": release.get("res") or "", "group": release.get("group") or "",
           "codec": release.get("codec") or ""}
    if release.get("source"):
        out["source"] = release["source"]
    if release.get("sure") is False:
        out["unsure"] = True                 # picked by hand all the same: its group is followed
    return out


def find_release(names, season, ep, quality="1080p", get=_get, gap=1.0, prefer=None, skip=(),
                 avoid=()):
    """The release to download for one episode, with "arabic": True when its page
    lists an Arabic track; None when neither Nyaa nor Torrentio has one. Both
    sites' releases are ranked together (candidates()). `prefer` (preference()
    of a release picked by hand): the same group, resolution and codec first,
    and no switching to another release for Arabic. Raises TorrentError when
    neither site answers. skip: info hashes of releases that already failed.
    avoid: groups that were slow in this run, only when there is nothing else."""
    if prefer and prefer.get("res"):
        quality = prefer["res"]
    skip = {h.lower() for h in skip if h}
    every = candidates(_all_releases(names, season, ep, get, gap), names, season, ep, quality, prefer, avoid=avoid)
    best = [r for r in every if (r.get("hash") or "").lower() not in skip]
    if not best:
        return None

    def without_arabic(r):
        # The episode's other releases go along: one with Arabic lends its
        # track after the download (arabic_donors, core/animetosho.py).
        return dict(r, arabic=False, others=[o for o in every if o is not r])
    if prefer:
        return dict(best[0], arabic=True) if best[0]["arabic_title"] else without_arabic(best[0])
    # At the best resolution, a release with an Arabic track wins: named in its
    # title, or else listed on its Nyaa page (the best few MultiSub ones are read).
    # Not a thinly seeded one over a well-seeded one: that one's Arabic comes
    # after the download (borrowed from another release, SubDL, a translation).
    most = max(r["seeders"] for r in best)
    top = [r for r in best if r["res"] == best[0]["res"] and late(r, most) == late(best[0], most)
           and r["group"] not in avoid]
    for r in top:
        if r["arabic_title"]:
            return dict(r, arabic=True)
    for r in [r for r in top if r["multisub"]][:ARABIC_CHECKS]:
        if page_has_arabic(r["page"], get):
            return dict(r, arabic=True)
    return without_arabic(best[0])


def arabic_donors(release):
    """[(info hash, title)]: the releases beside `release` (find_release's
    "others") likeliest to carry an Arabic track, to borrow it from after the
    download -- named in the title (or shown with Arabic in the release list)
    first, then MultiSub ones (Erai-raws' carry Crunchyroll's Arabic); the most
    seeded first. Its own hash never; none without a hash (AnimeTosho is asked
    by hash)."""
    def tier(r):
        if r.get("arabic_title") or r.get("arabic") is True:
            return 0
        return 1 if r.get("multisub") else 2
    def other_season(r):
        # Torrentio lists some under the wrong season ("Frieren ... S01E01" as
        # season 2's Ep 1): another episode's subtitles, never fitting.
        if "sure" in r:                      # judged by its show, season and episode already
            return r["sure"] is False
        info = parse_title(r.get("title") or "")
        return bool(info) and release.get("season") is not None and info["season"] != release["season"]
    seen = {(release.get("hash") or "").lower()}
    out = []
    for r in sorted(release.get("others") or [], key=lambda r: (tier(r), -(r.get("seeders") or 0))):
        h = (r.get("hash") or "").lower()
        if tier(r) < 2 and h and h not in seen and not other_season(r):
            seen.add(h)
            out.append((h, r.get("title") or ""))
    return out


def episode_out(names, season, ep, get=_get, gap=1.0):
    """Is this episode out as a torrent someone seeds? The best release found
    (Nyaa first, then Torrentio), or None. Raises TorrentError only when
    neither site answers: silence from one of them proves nothing."""
    failed = 0
    for releases in (lambda: _episode_releases(names, season, ep, get, gap),
                     lambda: _torrentio_releases(names, season, ep, get)):
        try:
            found = releases()
            hits = candidates(found, names, season, ep)
            if found and not hits:
                hits = candidates(_settled(names, season, found, get), names, season, ep)
        except TorrentError:
            failed += 1
            continue
        if hits:
            return hits[0]
    if failed == 2:
        raise TorrentError("Nyaa and Torrentio couldn't be reached")
    return None


def newest_on_torrent(names, season, after, get=_get, gap=1.0, most=3):
    """The newest episode out on torrent past `after` (the newest the website
    has): after + 1, + 2... while each is out, `most` at most. `after` when the
    next one isn't out, or the sites can't be reached."""
    ep = after
    while ep - after < most:
        try:
            if not episode_out(names, season, ep + 1, get, gap):
                break
        except TorrentError:
            break
        ep += 1
    return ep


def show_names(profile):
    """([names to search Nyaa for], season) for a Downloader profile: the
    profile's own name (the site's, usually the romaji the groups use too), then
    its Library anime's title; the season from the Library part when there is one.
    The names carry the show's AniList id when the part, the profile or the
    Library entry has it (core.right_show.Names): that decides which releases are its."""
    from core import right_show
    from core.anilist_search import anilist_of
    from utils import watch_later as wl
    from utils.aniskip import season_of as part_season
    from utils.config import sites_data
    names, season = [profile], season_of(profile)
    # A profile made from Search for a show no site has (torrent only) keeps
    # AniList's titles: the romaji as written ("?" and all) and the English one.
    data, aid = sites_data.get(profile), None
    if isinstance(data, dict):
        aid = data.get("anilist_id")
    for name in (data.get("torrent_names") or []) if isinstance(data, dict) else []:
        if name and name not in names:
            names.append(name)
    for e in wl.entries():
        part = next((p for p in e.get("parts") or [] if p.get("profile") == profile), None)
        if part is not None:
            season = part_season(e, part)
            aid = part.get("anilist_id") or aid or (anilist_of(e) if len(e["parts"]) == 1 else None)
            if e.get("title") and e["title"] not in names:
                names.append(e["title"])
            break
    return right_show.with_id(names, aid), season
