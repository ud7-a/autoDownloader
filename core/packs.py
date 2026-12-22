"""Season packs on Nyaa, for finished shows (core/torrent.py's third search).

Once a show has ended, the weekly single-episode torrents lose their seeders
and the people move to season packs -- Blu-ray batches named in English or
holding several seasons:

    [Anime Time] Kaguya Sama - Love Is War (S01+S02+S03+OVA+PV) [BD][1080p]...   146 seeders
    [HorribleSubs] Kaguya-sama wa Kokurasetai - 05 [1080p].mkv                      6 seeders

Nyaa's own search can't find these by episode, so each of the show's names
(the profile's and Kitsu's: romaji, English, short names) is searched once,
most seeded first, and every pack that is the show and covers the season has
its .torrent read for its file list. An episode is then the pack's file named
for it, downloaded on its own (aria2c --select-file), like a SeaDex pick.
Everything is kept for the run of the app: the episodes after the first cost
nothing.
"""

import os
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET

from core import torrent

SEARCH_URL = "https://nyaa.si/?page=rss&q={q}&c=1_0&f=0&s=seeders&o=desc"
SOURCE = "pack"
MAX_NAMES = 4          # names searched per show
MAX_TORRENTS = 5       # pack .torrent files read per show (the most seeded)
VIDEO = (".mkv", ".mp4")

_SEASONS = re.compile(
    r"\b(?:S|Season\s*)0*(\d{1,2})"
    r"((?:\s*[+&,]\s*(?:S|Season\s*)?0*\d{1,2}\b)*)"
    r"(?:\s*(?:-|~|to)\s*(?:S|Season\s*)?0*(\d{1,2}))?\b", re.IGNORECASE)
_NTH_SEASON = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)\s+Season\b", re.IGNORECASE)
_RANGE = re.compile(r"(?<![\dxSE.])(\d{1,4})\s*(?:-|~|to)\s*(\d{1,4})(?![\dp])", re.IGNORECASE)
_GROUP = re.compile(r"^\s*\[([^\]]+)\]")
_NOT_EPISODES = re.compile(
    r"^(?:specials?|extras?|bonus|ova|oad|sps?|nc|ncop|nced|creditless|movies?|menus?|scans?|"
    r"cds?|music|ost|fonts?|attachments?|pv|cm|trailers?)$|\b(?:specials?|extras?|bonus|menus?)\b",
    re.IGNORECASE)
_EXTRA_FILE = re.compile(r"\b(NC ?OP|NC ?ED|NCOP\d*|NCED\d*|Menu|Preview|PV\d*|CM\d*|Trailer|Teaser|"
                         r"OVA|OAD|SP\s?\d*|Special|Movie|Recap|Creditless)\b", re.IGNORECASE)
_SXE = re.compile(r"\bS(\d{1,2})[ ._-]?E(\d{1,4})(?:v\d)?\b", re.IGNORECASE)
_DASH_EP = re.compile(r"\s-\s(\d{1,4})(?:v\d)?(?=[\s\[\(._]|$)")
_EP_WORD = re.compile(r"\b(?:E|EP|Episode)[\s._]?(\d{1,4})(?:v\d)?\b", re.IGNORECASE)
_BARE = re.compile(r"(?<![\dx])(\d{1,3})(?:v\d)?(?![\dp]|bit)", re.IGNORECASE)

_SHOWS = {}            # core.right_show.key -> [(pack, files)], for this run of the app


# ------------------------------------------------------------------ pack titles

def seasons_in(text):
    """The seasons a title names: "S01+S02+S03" -> {1, 2, 3}, "Season 1-3",
    "S2", "2nd Season"; empty when it names none."""
    out = set()
    for m in _SEASONS.finditer(text or ""):
        first = int(m.group(1))
        out.add(first)
        out.update(int(n) for n in re.findall(r"\d{1,2}", m.group(2) or ""))
        if m.group(3):
            out.update(range(first, int(m.group(3)) + 1))
    out.update(int(n) for n in _NTH_SEASON.findall(text or ""))
    return {s for s in out if 0 < s < 40}


def name_parts(title):
    """The show names in a pack's title: each "|"-separated part without its
    [group] and anything from the first bracket on. The whole name, never just
    its start: "Princess Principal - Crown Handler" is the films, not the show."""
    out = []
    for part in (title or "").split("|"):
        part = re.sub(r"^\s*(?:\[[^\]]*\]\s*)+", "", part)
        part = re.split(r"[\(\[]", part, maxsplit=1)[0].strip(" -_.")
        if part and part not in out:
            out.append(part)
    return out


def is_pack(title):
    """Not one episode: a batch, or a title that doesn't read as an episode."""
    return bool(re.search(r"\bbatch\b", title or "", re.IGNORECASE)) or torrent.parse_title(title) is None


def number_season(part, names):
    """A season given as a bare number right after the name ("Kaguya-sama wa
    Kokurasetai - Tensai-tachi no Renai Zunousen 3 -Ultra Romantic-" is season
    3), or None."""
    have = torrent.core_name(part)
    for name in names:
        want = torrent.core_name(name)
        if want and have.startswith(want + " "):
            m = re.match(r"(\d)\b", have[len(want) + 1:])
            if m and int(m.group(1)) > 1:
                return int(m.group(1))
    return None


def covers(title, names, season):
    """Is this pack the show, with this season in it? "multi" when it says it
    holds several seasons (its files must then say theirs)."""
    parts = [p for p in name_parts(title) if torrent.same_show(p, names)]
    if not parts:
        return None
    named = seasons_in(title)
    held = named or {number_season(parts[0], names) or torrent.season_of(parts[0])}
    if season not in held:
        return None
    return "multi" if len(named) > 1 else "single"


def holds_show(title, show):
    """covers() for a show whose family is known (core.right_show.Show): a pack
    of exactly it, or of the series with its season in it."""
    parts = name_parts(title)
    whose = [show.whose(p) for p in parts]
    if "own" not in whose and "series" not in whose:
        return None
    if whose[0] == "rival":
        return None
    named = seasons_in(right_season_text(title))
    seasons = {s for s, _e in show.numbered(1)}
    if not named:
        number = number_season(parts[0], show.titles)
        # The plain name of a later season is the first one's, unless it says more.
        if "own" not in whose and show.before and number not in seasons:
            return None
    elif not named & (seasons | ({1} if "own" in whose else set())):
        return None
    return "multi" if len(named) > 1 else "single"


def right_season_text(title):
    """The title without "Part 2" and the like, which isn't a season."""
    from core import right_show
    return right_show._PART.sub(" ", title or "")


def file_of(show, pack, files, ep):
    """episode_file for a show whose family is known: numbered as this episode
    the way any group counts it."""
    from core import right_show
    multi, names = pack["kind"] == "multi", pack.get("names", ())
    for season, number in sorted(show.numbered(ep), key=lambda n: n[0] != show.season):
        hit = episode_file(files, season, number, multi=multi, names=names)
        if hit and right_show.verdict(show, {"filename": hit[1], "pack": pack["title"]}, ep) != right_show.WRONG:
            return hit
    # A pack of only this show, counted from 1 ("... Ultra Romantic - 02").
    if multi or "own" not in [show.whose(p) for p in name_parts(pack["title"])]:
        return None
    hit = episode_file(files, 1, ep, names=names)
    if hit and right_show.verdict(show, {"filename": hit[1], "pack": pack["title"]}, ep) != right_show.WRONG:
        return hit
    return None


def in_range(title, ep):
    """False when the title gives an episode range ("01-12", "01 ~ 13") without
    this episode; True otherwise (no range: the file list decides)."""
    ranges = [(int(a), int(b)) for a, b in _RANGE.findall(title or "") if int(a) < int(b)]
    return not ranges or any(a <= ep <= b for a, b in ranges)


# ------------------------------------------------------------------ files

def torrent_files(data):
    """[(index, [path parts], length)] of a .torrent, in aria2c's --select-file
    order (0-based); [] when it can't be read."""
    from core.seadex import _bdecode
    try:
        meta, _end = _bdecode(data)
        info = meta[b"info"]
    except (ValueError, KeyError, TypeError, IndexError):
        return []

    def text(b):
        return b.decode("utf-8", "replace") if isinstance(b, bytes) else str(b)

    if b"files" not in info:
        return [(0, [text(info.get(b"name.utf-8") or info.get(b"name", b""))], info.get(b"length", 0))]
    out = []
    for i, f in enumerate(info[b"files"]):
        parts = [text(p) for p in (f.get(b"path.utf-8") or f.get(b"path") or [])]
        if parts:
            out.append((i, parts, f.get(b"length", 0)))
    return out


def file_episode(name):
    """(season or None, episode or None) a video file's name gives."""
    stem = os.path.splitext(name)[0]
    m = _SXE.search(stem)
    if m:
        return int(m.group(1)), int(m.group(2))
    named = seasons_in(stem.split(" - ")[0]) if " - " in stem else set()
    season = next(iter(named)) if len(named) == 1 else None
    for pattern in (_DASH_EP, _EP_WORD):
        m = pattern.search(stem)
        if m:
            return season, int(m.group(1))
    bare = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", stem)
    bare = re.sub(r"\b(?:S|Season\s*)\d{1,2}\b|\b\d{1,2}(?:st|nd|rd|th)\s+Season\b", " ", bare,
                  flags=re.IGNORECASE)
    numbers = _BARE.findall(bare)
    return season, (int(numbers[-1]) if numbers else None)


def folder_season(parts, names=()):
    """The season the file's folders name (the innermost that names one), or None.
    A folder that is just the show's name ("[Anime Time] Kaguya Sama - Love Is
    War" beside "... Season 02") holds its first season -- or the one its name
    implies ("... 2nd Season", "... II")."""
    for folder in reversed(parts[:-1]):
        named = seasons_in(folder)
        if len(named) == 1:
            return next(iter(named))
    for folder in reversed(parts[:-1]):
        plain = (name_parts(folder) or [""])[0]
        if names and torrent.same_show(plain, names):
            return number_season(plain, names) or torrent.season_of(plain)
    return None


def episode_file(files, season, ep, multi=False, names=()):
    """(index, name, length) of episode `ep` of `season` among a pack's files,
    or None. Specials, OVAs, creditless songs and menus are never episodes. In a
    pack of several seasons only a file whose name or folder says this season
    counts (`names`: the show's, to know its plain-named folder); in a
    one-season pack a file saying another season loses."""
    best = None
    for i, parts, length in files:
        name = parts[-1]
        if not name.lower().endswith(VIDEO) or _EXTRA_FILE.search(name):
            continue
        if any(_NOT_EPISODES.search(folder) for folder in parts[:-1]):
            continue
        said, number = file_episode(name)
        if number != ep:
            continue
        said = said or folder_season(parts, names if multi else ())
        if said == season:
            return i, name, length
        if said is None and not multi:
            best = best or (i, name, length)
    return best


# ------------------------------------------------------------------ search

def _search(query, get):
    raw = get(SEARCH_URL.format(q=urllib.parse.quote_plus(query)))
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise torrent.TorrentError("Nyaa answered with something unreadable") from e
    out = []
    for item in root.iter("item"):
        title = item.findtext("title") or ""
        if item.findtext("nyaa:categoryId", "1_2", torrent.NS) not in torrent.CATEGORIES:
            continue
        try:
            seeders = int(item.findtext("nyaa:seeders", "0", torrent.NS))
        except ValueError:
            seeders = 0
        out.append({"title": title, "torrent": item.findtext("link") or "",
                    "page": item.findtext("guid") or "", "seeders": seeders,
                    "hash": (item.findtext("nyaa:infoHash", "", torrent.NS) or "").lower(),
                    "cat": item.findtext("nyaa:categoryId", "1_2", torrent.NS)})
    return out


def all_names(names, season, get):
    """The profile's names, then Kitsu's for the season (Kitsu not answering is fine)."""
    out = list(names)
    try:
        from core import torrentio
        out += torrentio.kitsu_names(names, season, get)
    except torrent.TorrentError:
        pass
    seen, unique = set(), []
    for name in out:
        core = torrent.core_name(name)
        if core and core not in seen:
            seen.add(core)
            unique.append(name)
    return unique


def show_packs(names, season, get=torrent._get, gap=1.0):
    """[(pack, files)]: the seeded packs of this show that hold the season, most
    seeded first, with their .torrent's file list. Kept for the run of the app
    once found; a search that fails is asked again next time."""
    from core import right_show
    key, show = right_show.key(names, season), right_show.show_of(names, season, get)
    if key in _SHOWS:
        return _SHOWS[key]
    every = all_names(names, season, get)
    found, failed = {}, 0
    for n, name in enumerate(every[:MAX_NAMES]):
        if n and gap:
            time.sleep(gap)
        try:
            items = _search(torrent.core_name(name), get)
        except torrent.TorrentError:
            failed += 1
            continue
        for item in items:
            if item["seeders"] <= 0 or not is_pack(item["title"]):
                continue
            kind = holds_show(item["title"], show) if show else covers(item["title"], every, season)
            if kind:
                found.setdefault(item["hash"] or item["torrent"], dict(item, kind=kind, names=every))
    packs = []
    for n, pack in enumerate(sorted(found.values(), key=lambda p: -p["seeders"])[:MAX_TORRENTS]):
        if n and gap:
            time.sleep(gap / 2)
        try:
            files = torrent_files(get(pack["torrent"]))
        except torrent.TorrentError:
            failed += 1
            continue
        if files:
            packs.append((pack, files))
    if not failed and get is torrent._get:          # (a test's fake answers are never kept)
        _SHOWS[key] = packs
    return packs


_RES_ANY = re.compile(r"(?<!\d)(4320|2160|1440|1080|720|480)p\b|\b\d{3,4}x(2160|1440|1080|720|480)\b",
                      re.IGNORECASE)


def resolution(text):
    """"1080p" from "BD1080p", "1080p" or "1920x1080"; "" when none is given."""
    m = _RES_ANY.search(text or "")
    return f"{m.group(1) or m.group(2)}p" if m else ""


def _size(length):
    from core.seadex import _size as size
    return size(length)


def releases(names, season, ep, get=torrent._get, gap=1.0):
    """This episode's files in the show's season packs, as core/torrent.py's
    release dicts (plus "pack": the pack's title, and the file to pick)."""
    from core import right_show
    out, show = [], right_show.show_of(names, season, get)
    for pack, files in show_packs(names, season, get, gap):
        if show:
            hit = file_of(show, pack, files, ep)
        elif pack["kind"] == "single" and not in_range(pack["title"], ep):
            continue
        else:
            hit = episode_file(files, season, ep, multi=pack["kind"] == "multi", names=pack.get("names", names))
        if not hit:
            continue
        index, name, length = hit
        info = torrent.parse_title(name) or {}
        both = f"{pack['title']} {name}"
        res = info.get("res") or resolution(both)
        low = both.lower()
        codec = info.get("codec") or ("HEVC" if re.search(r"hevc|x265|h\.?265", low) else
                                      "AVC" if re.search(r"\bavc\b|x264|h\.?264", low) else "")
        group = _GROUP.match(pack["title"]) or _GROUP.match(name)
        out.append({
            "title": name, "group": group.group(1).strip() if group else info.get("group", ""),
            "name": names[0] if names else "", "season": season, "ep": ep,
            "res": res, "codec": codec,
            "multisub": bool(re.search(r"multisub|multiple subtitle|multi[- ]subs?\b", low)),
            "arabic_title": bool(re.search(r"\[ARA\]|\barabic\b", pack["title"], re.IGNORECASE)),
            "cat": pack["cat"], "torrent": pack["torrent"], "page": pack["page"],
            "hash": pack["hash"], "seeders": pack["seeders"], "size": _size(length),
            "filename": name, "file_index": index, "source": SOURCE, "pack": pack["title"]})
    return out
