"""SeaDex (releases.moe): the community's pick of the best release of each
finished anime -- Blu-ray encodes, fixed subtitles -- for the Downloader's
Torrent source. Weekly episodes of an airing show aren't on it.

    GET https://releases.moe/api/collections/entries/records?filter=alID=<AniList id>&expand=trs

An entry is found by its AniList id, which comes from the season's Kitsu id
(the one Torrentio already looks up, core/torrentio.py) through Kitsu's
mappings. Its releases are usually one torrent for the whole season: each
episode is a file in it, downloaded on its own (aria2c --select-file, the file
found in the .torrent by name). Only the Nyaa ones are used; the others are on
private trackers.
"""

import json
import os
import re

from core import torrent

ENTRY_URL = "https://releases.moe/api/collections/entries/records?filter=alID={id}&expand=trs"
MAPPINGS_URL = "https://kitsu.io/api/edge/anime/{id}/mappings?page[limit]=20"
NYAA_VIEW = re.compile(r"^https://nyaa\.si/view/(\d+)")
SOURCE = "seadex"
VIDEO = (".mkv", ".mp4")
EXTRAS = re.compile(r"\b(NC ?OP|NC ?ED|NCOP|NCED|Menu|Preview|PV|CM|Trailer|Teaser)\b", re.IGNORECASE)
_ABSOLUTE = re.compile(r"\((\d{3,4})\)")           # One Piece S10E01 (0337)
_SEEDERS = re.compile(r"Seeders:\s*</div>\s*<div[^>]*>\s*<span[^>]*>\s*(\d+)", re.IGNORECASE)

_ANILIST = {}   # Kitsu id -> AniList id or None, for this run of the app
_ANIDB = {}     # Kitsu id -> AniDB id or None
_ENTRIES = {}   # AniList id -> SeaDex entry or None
_SEEDS = {}     # Nyaa page -> seeders


def _json(raw):
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise torrent.TorrentError("SeaDex answered with something unreadable") from e


def _mapped(kid, site, cache, get):
    """A Kitsu entry's id on `site` ("anilist/anime", "anidb"), from its
    mappings; None if unknown."""
    if not kid:
        return None
    if kid not in cache:
        data = _json(get(MAPPINGS_URL.format(id=kid))).get("data") or []
        cache[kid] = next((int(m["attributes"]["externalId"]) for m in data
                           if isinstance(m, dict) and (m.get("attributes") or {}).get("externalSite")
                           == site and str(m["attributes"].get("externalId", "")).isdigit()),
                          None)
    return cache[kid]


def anilist_id(names, season, get=torrent._get):
    """The season's AniList id: the one the names carry (core.right_show.Names),
    else from its Kitsu id's mappings; None if unknown."""
    from core import right_show, torrentio
    return right_show.id_of(names) or anilist_of_kitsu(torrentio.kitsu_id(names, season, get), get)


def anilist_of_kitsu(kid, get=torrent._get):
    return _mapped(kid, "anilist/anime", _ANILIST, get)


def anidb_of(anilist_id, get=torrent._get):
    """The AniDB id of the show an AniList id is; None if Kitsu doesn't link them."""
    from core import torrentio
    return _mapped(torrentio.kitsu_of(anilist_id, get), "anidb", _ANIDB, get)


def anidb_id(names, season, get=torrent._get):
    """The season's AniDB id (AnimeTosho files releases by it); None if unknown."""
    from core import torrentio
    return _mapped(torrentio.kitsu_id(names, season, get), "anidb", _ANIDB, get)


def entry(aid, get=torrent._get):
    """SeaDex's entry for an AniList id ({"notes", "trs": [...]}), or None."""
    if aid not in _ENTRIES:
        items = _json(get(ENTRY_URL.format(id=aid))).get("items") or []
        first = items[0] if items and isinstance(items[0], dict) else None
        _ENTRIES[aid] = ({"notes": first.get("notes") or "", "incomplete": bool(first.get("incomplete")),
                          "trs": (first.get("expand") or {}).get("trs") or []} if first else None)
    return _ENTRIES[aid]


def episode_file(files, season, ep):
    """(index in SeaDex's list, file) of episode `ep` among a release's files, or
    None. A file named for another season (S03E02 in a pack) loses to one named
    for this season; extras (NCOP, menus) are never episodes."""
    best = None
    for i, f in enumerate(files or []):
        name = os.path.basename(str((f or {}).get("name") or "").replace("\\", "/"))
        if not name.lower().endswith(VIDEO) or EXTRAS.search(name):
            continue
        info = torrent.parse_title(name)
        numbers = []
        if info:
            numbers.append(info["ep"])
        numbers += [int(n) for n in _ABSOLUTE.findall(name)]
        if ep not in numbers:
            continue
        sxe = re.search(r"S(\d{1,2})E\d", name, re.IGNORECASE)
        exact = not sxe or int(sxe.group(1)) == season
        if exact:
            return i, dict(f, name=name)
        best = best or (i, dict(f, name=name))
    return best


def file_of(show, files, ep):
    """episode_file for a show whose family is known (core.right_show.Show): the
    file numbered as this episode the way any group counts it, never the same
    number of another season (One Piece's S08E02 is Ep 230, not Ep 2)."""
    from core import right_show
    loose = None
    for i, f in enumerate(files or []):
        name = os.path.basename(str((f or {}).get("name") or "").replace("\\", "/"))
        if not name.lower().endswith(VIDEO) or EXTRAS.search(name):
            continue
        season, number, part, _head = right_show._read(name)
        running = [int(n) for n in _ABSOLUTE.findall(name) if not 1960 <= int(n) < 2050]     # not "(2011)"
        if not show.before and ep in running:
            return i, dict(f, name=name)
        if number is None or (running and not show.before and season != 1):
            continue
        if (season, number) in show.numbered(ep):
            return i, dict(f, name=name)
        # Counted from 1: not in the second half of a season, whose first half
        # is usually in the same torrent.
        if loose is None and show.fits(season, number, ep, "series" if show.offset else "own", part):
            loose = i, dict(f, name=name)
    return loose


def seeders(page, get=torrent._get):
    """Seeders on the release's Nyaa page (0 when it can't be read)."""
    if page not in _SEEDS:
        try:
            m = _SEEDERS.search(get(page).decode("utf-8", "replace"))
        except torrent.TorrentError:
            return 0
        _SEEDS[page] = int(m.group(1)) if m else 0
    return _SEEDS[page]


def _size(length):
    try:
        n = float(length)
    except (TypeError, ValueError):
        return ""
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.2f} {unit}"
        n /= 1024
    return ""


def releases(names, season, ep, get=torrent._get):
    """This episode's SeaDex releases on Nyaa, in the shape core/torrent.py uses
    (plus "seadex": "best" / "alt" and the file to pick), best first."""
    from core import right_show
    aid = anilist_id(names, season, get)
    found = entry(aid, get) if aid else None
    if not found:
        return []
    out, show = [], right_show.show_of(names, season, get)
    for tr in found["trs"]:
        if not isinstance(tr, dict) or tr.get("tracker") != "Nyaa":
            continue
        page = str(tr.get("url") or "")
        m = NYAA_VIEW.match(page)
        hit = None
        if m:
            hit = file_of(show, tr.get("files"), ep) if show else episode_file(tr.get("files"), season, ep)
        if not hit:
            continue
        _i, f = hit
        info = torrent.parse_title(f["name"]) or {}
        found_res = torrent._RES.search(f["name"])
        res = info.get("res") or (f"{found_res.group(1)}p" if found_res else "")
        low = f["name"].lower()
        codec = info.get("codec") or ("HEVC" if re.search(r"hevc|x265", low) else
                                      "AVC" if re.search(r"avc|x264", low) else "")
        out.append({
            "title": f["name"], "group": tr.get("releaseGroup") or info.get("group") or "",
            "name": names[0] if names else "", "season": season, "ep": ep,
            "res": res, "codec": codec,
            "multisub": False, "arabic_title": False, "cat": "1_2",
            "torrent": f"https://nyaa.si/download/{m.group(1)}.torrent", "page": page,
            "hash": str(tr.get("infoHash") or "").lower(), "seeders": seeders(page, get),
            "size": _size(f.get("length")), "filename": f["name"], "file_index": None,
            "source": SOURCE, "seadex": "best" if tr.get("isBest") else "alt",
            "notes": found["notes"]})
    out.sort(key=lambda r: (r["seadex"] != "best", -r["seeders"]))
    return out


# ------------------------------------------------------------------ .torrent files

def _bdecode(data, i=0):
    """(value, next index) of the bencoded value at `i`."""
    c = data[i:i + 1]
    if c == b"i":
        end = data.index(b"e", i)
        return int(data[i + 1:end]), end + 1
    if c == b"l":
        out, i = [], i + 1
        while data[i:i + 1] != b"e":
            v, i = _bdecode(data, i)
            out.append(v)
        return out, i + 1
    if c == b"d":
        out, i = {}, i + 1
        while data[i:i + 1] != b"e":
            k, i = _bdecode(data, i)
            v, i = _bdecode(data, i)
            out[k] = v
        return out, i + 1
    if c.isdigit():
        colon = data.index(b":", i)
        n = int(data[i:colon])
        return data[colon + 1:colon + 1 + n], colon + 1 + n
    raise ValueError("not bencode")


def file_index(torrent_data, filename):
    """The 0-based position of `filename` among a .torrent's files (the order
    aria2c's --select-file counts), or None."""
    try:
        meta, _end = _bdecode(torrent_data)
        info = meta[b"info"]
    except (ValueError, KeyError, TypeError, IndexError):
        return None
    files = info.get(b"files")
    if files is None:                                  # a one-file torrent
        name = info.get(b"name", b"").decode("utf-8", "replace")
        return 0 if os.path.basename(name) == filename else None
    for n, f in enumerate(files):
        parts = f.get(b"path.utf-8") or f.get(b"path") or []
        if parts and parts[-1].decode("utf-8", "replace") == filename:
            return n
    return None
