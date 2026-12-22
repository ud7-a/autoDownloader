"""Torrentio (torrentio.strem.fun), the Torrent source's second search after
Nyaa (core/torrent.py).

Torrentio is the Stremio add-on Harbor uses. It gathers releases from Nyaa,
nekoBT, The Pirate Bay and other trackers, so it finds what Nyaa's own search
misses (4K re-encodes, scene releases, season packs). It answers per anime and
episode, by Kitsu id:

    GET https://torrentio.strem.fun/stream/series/kitsu:50024:1.json

Each stream has the torrent's name, size, seeders and tracker on its "title"
lines, the subtitle languages as flags (🇸🇦 = Arabic), an info hash, and the
episode's file in the torrent ("fileIdx", 0-based): no .torrent file, so it
downloads from a magnet link.
"""

import json
import re
import urllib.parse

from core import torrent

STREAM_URL = "https://torrentio.strem.fun/stream/series/kitsu:{id}:{ep}.json"
KITSU_URL = "https://kitsu.io/api/edge/anime?filter[text]={q}&page[limit]=10"
MAPPED_URL = ("https://kitsu.io/api/edge/mappings?filter[externalSite]=anilist/anime"
              "&filter[externalId]={id}&include=item")
KINDS = ("TV", "ONA", "OVA")              # Kitsu subtypes that have episodes
SOURCE = "torrentio"

ARABIC_FLAG = "\U0001F1F8\U0001F1E6"      # 🇸🇦
ENGLISH_FLAG = "\U0001F1EC\U0001F1E7"     # 🇬🇧
_SEEDERS = re.compile("\U0001F464\\s*(\\d+)")                      # 👤 12
_SIZE = re.compile("\U0001F4BE\\s*([\\d.]+\\s*[KMGT]i?B)", re.IGNORECASE)   # 💾 1.68 GB
_TRACKER = re.compile("⚙️?\\s*([^\n]+?)\\s*$")           # ⚙️ NyaaSi
_HASH = re.compile(r"^[0-9a-f]{40}$", re.IGNORECASE)
_NAME_RES = {"4k": "2160p", "8k": "4320p"}

_IDS = {}       # core.right_show.key -> Kitsu id or None, for this run of the app
_MAPPED = {}    # AniList id -> Kitsu id or None
_TITLES = {}    # Kitsu id -> its Latin-script titles (romaji, English, short names)
_ENDED = {}     # Kitsu id -> the year it ended (none while it airs)
_LATIN = re.compile(r"^[\x20-\x7eÀ-ɏ‘-”]+$")


def _json(raw, what):
    try:
        return json.loads(raw)
    except (ValueError, UnicodeDecodeError) as e:
        raise torrent.TorrentError(f"{what} answered with something unreadable") from e


def _titles_of(attributes):
    titles = [attributes.get("canonicalTitle"), *(attributes.get("titles") or {}).values(),
              *(attributes.get("abbreviatedTitles") or [])]
    return [t for t in titles if isinstance(t, str) and t.strip()]


def kitsu_of(anilist_id, get=torrent._get):
    """The Kitsu id of the very show an AniList id is, or None when Kitsu has no
    link between the two."""
    if anilist_id not in _MAPPED:
        data = _json(get(MAPPED_URL.format(id=int(anilist_id))), "Kitsu")
        item = next((i for i in data.get("included") or [] if i.get("type") == "anime" and i.get("id")), None)
        if item:
            _TITLES[str(item["id"])] = _latin(_titles_of(item.get("attributes") or {}))
        _MAPPED[anilist_id] = str(item["id"]) if item else None
    return _MAPPED[anilist_id]


def kitsu_id(names, season, get=torrent._get):
    """The Kitsu id of this season of the show, or None: the one linked to the
    AniList id the names carry (core.right_show.Names). By name when there is
    no such id or link: the search hit (TV / ONA / OVA) called exactly that,
    else the first with a title that is the show and says this season."""
    from core import right_show, seadex
    key = right_show.key(names, season)
    if key in _IDS:
        return _IDS[key]
    aid = right_show.id_of(names)
    if aid and kitsu_of(aid, get):
        _IDS[key] = kitsu_of(aid, get)
        return _IDS[key]
    found = _by_name(names, season, get)
    # The name found an entry linked to another AniList show (a remake): not it.
    if found and aid and seadex.anilist_of_kitsu(found, get) not in (None, aid):
        found = None
    _IDS[key] = found
    return found


def _by_name(names, season, get):
    found, near, alike = None, [], []
    exact = {torrent.core_name(n) for n in names} - {""}
    for name in names:
        if found or not (name or "").strip():
            continue
        data = _json(get(KITSU_URL.format(q=urllib.parse.quote(name))), "Kitsu")
        for item in data.get("data") or []:
            a = item.get("attributes") or {}
            if a.get("subtype") not in KINDS:
                continue
            titles = _titles_of(a)
            ended = str(a.get("endDate") or "")[:4]
            if ended.isdigit():
                _ENDED[str(item.get("id"))] = int(ended)
            if any(torrent.core_name(t) in exact and torrent.season_of(t) == season for t in titles):
                found = str(item.get("id"))
                _TITLES[found] = _latin(titles)
                break
            if any(torrent.same_show(t, names) and torrent.season_of(t) == season for t in titles):
                alike.append((str(item.get("id")), titles))
                continue
            if any(_starts_with(t, names) and torrent.season_of(t) == season for t in titles):
                near.append((str(a.get("startDate") or "9999"), str(item.get("id")), titles))
    if not found and alike:
        found, titles = alike[0]
        _TITLES[found] = _latin(titles)
    if not found and near:
        # Only a longer title starts with the name ("Kaguya-sama wa Kokurasetai:
        # Tensai-tachi no Renai Zunousen" for "Kaguya-sama wa Kokurasetai"): the
        # earliest such season, as later ones add their own subtitle instead of
        # a number ("...: Ultra Romantic" is season 3).
        _date, found, titles = min(near)
        _TITLES[found] = _latin(titles)
    return found


def _latin(titles):
    return [t for t in dict.fromkeys(titles) if _LATIN.match(t)]


def _starts_with(title, names):
    """Does `title` begin with one of the names, as whole words (10+ letters)?"""
    have = torrent.core_name(title)
    for name in names:
        want = torrent.core_name(name)
        if len(want) >= 10 and have != want and have.startswith(want + " "):
            return True
    return False


def kitsu_names(names, season, get=torrent._get):
    """Every Latin-script name Kitsu knows this season by (romaji, English, short
    names: "Kaguya-sama: Love Is War" for "Kaguya-sama wa Kokurasetai"), or []."""
    kid = kitsu_id(names, season, get)
    return list(_TITLES.get(kid, [])) if kid else []


def magnet(info_hash, name, sources=()):
    trackers = [s[len("tracker:"):] for s in sources or () if s.startswith("tracker:")]
    return (f"magnet:?xt=urn:btih:{info_hash}&dn={urllib.parse.quote(name)}"
            + "".join(f"&tr={urllib.parse.quote(t, safe='')}" for t in trackers))


_EP_WORD = re.compile(r"\b(?:cap(?:itulo)?|ep(?:isode)?)\.?\s*(\d{1,4})\b|\bE(\d{2,4})\b", re.IGNORECASE)


def episode_in(text):
    """The episode number a file or torrent name gives, or None."""
    info = torrent.parse_title(text)
    if info:
        return info["ep"]
    m = _EP_WORD.search(text or "")
    return int(m.group(1) or m.group(2)) if m else None


def parse_stream(stream, season, ep, any_number=False):
    """A Torrentio stream as a release dict like core.torrent.search's, or None
    (no hash, nobody seeds it, or its name says another episode: Torrentio's
    Kitsu mapping is sometimes off, e.g. "[Cap.207]" listed as season 2's Ep 7).
    any_number: the caller checks the number itself (core/right_show.py knows
    that S01E14 can be this season's Ep 2)."""
    info_hash = (stream.get("infoHash") or "").lower()
    lines = [line.strip() for line in (stream.get("title") or "").split("\n")]
    stats = next((i for i, line in enumerate(lines) if "\U0001F464" in line or "\U0001F4BE" in line), None)
    if not _HASH.match(info_hash) or stats is None:
        return None
    seeders = _SEEDERS.search(lines[stats])
    seeders = int(seeders.group(1)) if seeders else 0
    if seeders <= 0:
        return None
    size = _SIZE.search(lines[stats])
    tracker = _TRACKER.search(lines[stats]) if "⚙" in lines[stats] else None
    langs = " ".join(lines[stats + 1:])
    title = lines[0]
    hints = stream.get("behaviorHints") or {}
    filename = hints.get("filename") or ""
    # The file's name first: a season pack's title names no episode.
    named = next((n for n in (episode_in(filename), episode_in(title)) if n is not None), None)
    if named is not None and named != ep and not any_number:
        return None
    info = torrent.parse_title(title) or torrent.parse_title(filename) or {}
    group = info.get("group") or ""
    if not group:
        binge = (hints.get("bingeGroup") or "").split("|")
        group = binge[2] if len(binge) > 2 and not _HASH.match(binge[2]) else ""
    res = info.get("res") or ""
    if not res:
        label = (stream.get("name") or "").split("\n")[-1].split()[0:1]
        label = label[0].lower() if label else ""
        res = _NAME_RES.get(label, label if re.fullmatch(r"\d{3,4}p", label) else "")
    low = title.lower()
    codec = info.get("codec") or ("HEVC" if re.search(r"hevc|x265|h\.?265", low) else
                                  "AVC" if re.search(r"\bavc\b|x264|h\.?264", low) else "")
    english = ENGLISH_FLAG in langs or "Multi Subs" in langs or not langs
    file_index = stream.get("fileIdx")
    return {"group": group, "name": info.get("name") or title, "season": season, "ep": ep,
            "res": res, "codec": codec,
            "multisub": bool(info.get("multisub")) or "Multi Subs" in langs,
            "arabic_title": bool(info.get("arabic_title")) or ARABIC_FLAG in langs,
            "cat": "1_2" if english else "1_3",
            "title": title, "torrent": "", "page": "", "hash": info_hash,
            "magnet": magnet(info_hash, filename or title, stream.get("sources")),
            "file_index": file_index if isinstance(file_index, int) and file_index >= 0 else None,
            "filename": filename, "seeders": seeders, "size": size.group(1) if size else "",
            "source": SOURCE, "tracker": tracker.group(1) if tracker else ""}


# "Monster.2026.S01E01", "Monster (2017) S01": the year right after the name.
_NAME_YEAR = re.compile(r"^(?:\[[^\]]*\]\s*)?[^\[(]*?[\s._(]((?:19|20)\d\d)(?![\dp])")


def other_show(r, names, ended=None):
    """Is this plainly another show? Torrentio matches by words: for "Monster"
    (2004-2005) it also lists Re:Monster, Netflix's "Monster.2026" and a 2017
    Norwegian series, and Re:Monster's Arabic had it recommended (2026-12-22).
    Only on evidence -- a year after the show ended, or a name that merely ends
    with the show's. A name that isn't recognized is kept: it is mostly the show
    in another language ("L'attacco dei giganti")."""
    texts = [t for t in (r.get("title"), r.get("filename")) if t]
    years = [int(m.group(1)) for m in map(_NAME_YEAR.match, texts) if m]
    if ended and years and min(years) > ended + 1:
        return True
    known = [k for k in map(torrent.core_name, names) if k]
    longer = False
    for text in texts:
        info = torrent.parse_title(text)
        # "Monster (2004) | Naoki Urasawa's Monster", "Блич / Bleach": each name alone.
        parts = [info["name"]] if info else re.split(r"[|/]|\s-\s", re.sub(r"^\s*(?:\[[^\]]*\]\s*)+", "", text))
        for part in parts:
            name = torrent.core_name(re.split(r"[\[(]", part)[0])
            if any(name == k or name.startswith(k + " ") for k in known) or torrent.same_show(name, names):
                return False
            longer = longer or any(name.endswith(" " + k) for k in known)
    return longer


def releases(names, season, ep, get=torrent._get):
    """Torrentio's seeded releases of this episode ([] when Kitsu doesn't know
    the show), other shows' left out. Raises core.torrent.TorrentError."""
    from core import right_show
    kid = kitsu_id(names, season, get)
    if not kid:
        return []
    data = _json(get(STREAM_URL.format(id=kid, ep=ep)), "Torrentio")
    out, seen = [], set()
    known = [*names, *_TITLES.get(kid, [])]
    show = right_show.show_of(names, season, get)
    for stream in data.get("streams") or []:
        r = parse_stream(stream, season, ep, any_number=bool(show))
        # With the show known, core/torrent.py judges each release by it.
        if r and r["hash"] not in seen and (show or not other_show(r, known, _ENDED.get(kid))):
            seen.add(r["hash"])
            out.append(r)
    return out
