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
                                            ("releases.moe", "SeaDex")) if key in host), "Nyaa")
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
    res = _RES.search(title)
    low = title.lower()
    codec = ("HEVC" if re.search(r"hevc|x265|h\.?265", low) else
             "AVC" if re.search(r"\bavc\b|x264|h\.?264", low) else "")
    return {"group": group, "name": name,
            "season": season or season_of(name), "ep": int(m.group("ep")),
            "res": f"{res.group(1)}p" if res else "", "codec": codec,
            "multisub": bool(re.search(r"multisub|multiple subtitle|multi[- ]subs?\b", low)),
            # Older Erai-raws titles list the tracks: "[ENG][POR-BR]...[ARA]".
            "arabic_title": bool(re.search(r"\[ARA\]|\barabic\b", title, re.IGNORECASE))}


# ------------------------------------------------------------------ search

def search(query, get=_get):
    """Nyaa's releases for a search: [{"title", "torrent", "page", "hash", "seeders",
    "size"} + parse_title's fields], single episodes only."""
    raw = get(RSS_URL.format(q=urllib.parse.quote_plus(query)))
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise TorrentError("Nyaa answered with something unreadable") from e
    out = []
    for item in root.iter("item"):
        title = item.findtext("title") or ""
        info = parse_title(title)
        cat = item.findtext("nyaa:categoryId", "1_2", NS)
        if not info or cat not in CATEGORIES:
            continue
        info["cat"] = cat
        try:
            seeders = int(item.findtext("nyaa:seeders", "0", NS))
        except ValueError:
            seeders = 0
        out.append(dict(info, title=title, torrent=item.findtext("link") or "",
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


def candidates(releases, names, season, ep, quality="1080p", prefer=None):
    """The releases of this very episode, best first: the wanted resolution, then
    the release picked before (`prefer`: {"group", "codec"} from the picker), a
    trusted group, then the most seeders. Nothing nobody seeds."""
    prefer = prefer or {}
    # Torrentio's and SeaDex's releases are already this show's (asked by its
    # Kitsu / AniList id).
    hits = [r for r in releases if r["ep"] == ep and r["season"] == season and r["seeders"] > 0
            and (r.get("source") in ("torrentio", "seadex") or same_show(r["name"], names))]

    def rank(r):
        trusted = TRUSTED.index(r["group"]) if r["group"] in TRUSTED else len(TRUSTED)
        return (r["res"] != quality,
                bool(prefer.get("group")) and r["group"] != prefer["group"],
                bool(prefer.get("codec")) and r.get("codec") != prefer["codec"],
                r.get("cat", "1_2") != "1_2",             # English subs before other languages
                bool(prefer.get("source")) and r.get("source", "nyaa") != prefer["source"],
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


def _episode_releases(names, season, ep, get, gap):
    """Every seeded release of this episode, any resolution (the first name that
    finds some)."""
    seen, asked = set(), 0
    for name in names:
        core = core_name(name)
        if not core:
            continue
        # Two naming styles, two searches: Nyaa matches whole words, so "01"
        # never finds "S02E01" (and the other way round).
        found = {}
        for query in (f"{core} {ep:02d}", f"{core} S{season:02d}E{ep:02d}"):
            if query in seen:
                continue
            seen.add(query)
            if asked and gap:
                time.sleep(gap)
            asked += 1
            for r in search(query, get):
                if (r["ep"] == ep and r["season"] == season and r["seeders"] > 0
                        and same_show(r["name"], names)):
                    found.setdefault(r["hash"] or r["torrent"], r)
        if found:
            return list(found.values())
    return []


def _torrentio_releases(names, season, ep, get):
    from core import torrentio
    return torrentio.releases(names, season, ep, get)


def _seadex_releases(names, season, ep, get):
    from core import seadex
    return seadex.releases(names, season, ep, get)


def _all_releases(names, season, ep, get, gap):
    """SeaDex's picks (finished shows), Nyaa's releases, then Torrentio's -- each
    info hash once, the first source's copy kept. One source failing is fine;
    Nyaa and Torrentio both failing raises, unless SeaDex found the episode
    (it has nothing for most airing shows, so its silence proves nothing)."""
    errors, found = {}, []
    for key, search_ in (("seadex", lambda: _seadex_releases(names, season, ep, get)),
                         ("nyaa", lambda: _episode_releases(names, season, ep, get, gap)),
                         ("torrentio", lambda: _torrentio_releases(names, season, ep, get))):
        try:
            found.append(search_())
        except TorrentError as e:
            errors[key] = e
            found.append([])
    if "nyaa" in errors and "torrentio" in errors and not found[0]:
        raise errors["nyaa"]
    out, seen = [], set()
    for r in (r for group in found for r in group):
        h = (r.get("hash") or "").lower()
        if h and h in seen:
            continue
        seen.add(h)
        out.append(r)
    return out


def list_releases(names, season, ep, get=_get, gap=1.0):
    """The releases to choose from for one episode (the Downloader's picker):
    Nyaa's and Torrentio's, most seeded first, each with "arabic": True / False /
    None (not looked at): named in its title (or Torrentio's language flags), or
    listed on its Nyaa page for the best few MultiSub ones."""
    # Well-seeded SeaDex picks on top (seadex_tier), then by seeders.
    out = sorted(_all_releases(names, season, ep, get, gap), key=lambda r: (seadex_tier(r), -r["seeders"]))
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
    return out


def find_release(names, season, ep, quality="1080p", get=_get, gap=1.0, prefer=None, skip=()):
    """The release to download for one episode, with "arabic": True when its page
    lists an Arabic track; None when neither Nyaa nor Torrentio has one. Both
    sites' releases are ranked together (candidates()). `prefer` (preference()
    of a release picked by hand): the same group, resolution and codec first,
    and no switching to another release for Arabic. Raises TorrentError when
    neither site answers. skip: info hashes of releases that already failed."""
    if prefer and prefer.get("res"):
        quality = prefer["res"]
    skip = {h.lower() for h in skip if h}
    best = [r for r in candidates(_all_releases(names, season, ep, get, gap), names, season, ep,
                                  quality, prefer)
            if (r.get("hash") or "").lower() not in skip]
    if not best:
        return None
    if prefer:
        return dict(best[0], arabic=best[0]["arabic_title"])
    # At the best resolution, a release with an Arabic track wins: named in its
    # title, or else listed on its Nyaa page (the best few MultiSub ones are read).
    top = [r for r in best if r["res"] == best[0]["res"]]
    for r in top:
        if r["arabic_title"]:
            return dict(r, arabic=True)
    for r in [r for r in top if r["multisub"]][:ARABIC_CHECKS]:
        if page_has_arabic(r["page"], get):
            return dict(r, arabic=True)
    return dict(best[0], arabic=False)


def show_names(profile):
    """([names to search Nyaa for], season) for a Downloader profile: the
    profile's own name (the site's, usually the romaji the groups use too), then
    its Library anime's title; the season from the Library part when there is one."""
    from utils import watch_later as wl
    from utils.aniskip import season_of as part_season
    names, season = [profile], season_of(profile)
    for e in wl.entries():
        part = next((p for p in e.get("parts") or [] if p.get("profile") == profile), None)
        if part is not None:
            season = part_season(e, part)
            if e.get("title") and e["title"] not in names:
                names.append(e["title"])
            break
    return names, season
