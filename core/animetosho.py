"""AnimeTosho (animetosho.xyz): Arabic subtitles borrowed from another release
of the same episode.

AnimeTosho mirrors every Nyaa release and pulls the subtitle tracks out of its
files. A Blu-ray season pack rarely carries Arabic, but another release of the
same episode often does (Erai-raws' MultiSub ones list "[ARA]"), so its Arabic
track is fetched on its own -- a few kilobytes, no video -- and re-timed to our
release (utils/arabic_subs.ensure_arabic: one shift, else alass).

    GET https://feed.animetosho.xyz/json?aid=<AniDB id>            the show's releases
    GET https://feed.animetosho.xyz/json?q=<name>                  (no AniDB id: by name)
    GET https://feed.animetosho.xyz/json?show=torrent&id=<id>      one release's files
    GET https://feed.animetosho.xyz/json?show=torrent&btih=<hash>  (by info hash; 404 when unknown)

A release the release list showed with Arabic, beside the one downloaded (one
picked by hand, say), is asked for by its info hash first (arabic_donors).

Each file lists its "attachments": subtitle tracks with a language code and an
.xz-compressed download.
"""

import json
import lzma
import re
import urllib.parse

from core import torrent

FEEDS = ("https://feed.animetosho.xyz/json", "https://feed.animetosho.org/json")
MAX_RELEASES = 5       # releases whose file lists are read per episode
MAX_TRACKS = 3         # Arabic tracks fetched per episode
VIDEO = (".mkv", ".mp4")
ARABIC = ("ara", "ar")

_SHOWS = {}            # (names, season) -> the season's releases, for this run of the app
_FILES = {}            # release id -> its files


def _feed(query, get):
    """The first feed address that answers, decoded; TorrentError when none does."""
    error = None
    for base in FEEDS:
        try:
            return json.loads(get(f"{base}?{query}").decode("utf-8"))
        except torrent.TorrentError as e:
            error = e
        except (ValueError, UnicodeDecodeError) as e:
            error = torrent.TorrentError("AnimeTosho answered with something unreadable")
            error.__cause__ = e
    raise error


def arabic_first(title):
    """0: says Arabic ("[ARA]"); 1: several subtitle tracks; 2: anything else."""
    if re.search(r"\[ARA\]|\barabic\b", title or "", re.IGNORECASE):
        return 0
    if re.search(r"multisub|multiple subtitle|multi[- ]subs?\b", title or "", re.IGNORECASE):
        return 1
    return 2


def holds(title, ep):
    """Can this release hold episode `ep`? One episode: that one. A pack: its
    range, when it gives one, includes it."""
    from core import packs
    info = torrent.parse_title(title)
    if info and not re.search(r"\bbatch\b", title, re.IGNORECASE):
        return info["ep"] == ep
    return packs.in_range(title, ep)


def episode_video(files, season, ep, single):
    """The file of episode `ep` among a release's files (AnimeTosho's dicts), or None."""
    from core import packs
    videos = [f for f in files or [] if str(f.get("filename") or "").lower().endswith(VIDEO)]
    if single:
        return max(videos, key=lambda f: f.get("size") or 0, default=None)
    listed = [(i, str(f.get("filename") or "").replace("\\", "/").split("/"), f.get("size") or 0)
              for i, f in enumerate(videos)]
    hit = packs.episode_file(listed, season, ep)
    return videos[hit[0]] if hit else None


def arabic_tracks(file):
    """(url, ext) of the Arabic subtitle tracks AnimeTosho pulled out of a file."""
    out = []
    for a in file.get("attachments") or []:
        info = a.get("info") or {}
        if a.get("type") != "subtitle" or str(info.get("language_code") or "").lower() not in ARABIC:
            continue
        fmt = str(info.get("format") or "").upper()
        if fmt in ("ASS", "SSA", "SRT", "UTF-8") and a.get("url"):
            out.append((a["url"], ".srt" if fmt in ("SRT", "UTF-8") else ".ass"))
    return out


def belongs(title, names, season):
    """Is this release (one episode or a pack) of the show's season?"""
    from core import packs
    info = torrent.parse_title(title)
    if info and not re.search(r"\bbatch\b", title, re.IGNORECASE):
        return info["season"] == season and torrent.same_show(info["name"], names)
    return bool(packs.covers(title, names, season))


def show_releases(names, season, get):
    """The season's releases on AnimeTosho: by its AniDB id when Kitsu maps one
    (every release, whatever its name), else searched by the show's names."""
    from core import packs, seadex
    try:
        aid = seadex.anidb_id(names, season, get)
    except torrent.TorrentError:
        aid = None
    if aid:
        found = _feed(f"aid={aid}", get)
        return [r for r in found if isinstance(r, dict)] if isinstance(found, list) else []
    every = packs.all_names(names, season, get)
    out, seen = [], set()
    for name in every[:2]:
        found = _feed("q=" + urllib.parse.quote_plus(torrent.core_name(name)), get)
        for r in found if isinstance(found, list) else []:
            if (isinstance(r, dict) and r.get("id") not in seen
                    and belongs(str(r.get("title") or ""), every, season)):
                seen.add(r.get("id"))
                out.append(r)
    return out


def _tracks(files, title, season, ep, get, out):
    """Add the Arabic tracks of episode `ep`'s file among a release's `files` to
    `out`; True once it holds MAX_TRACKS."""
    from utils.arabic_subs import decode_text
    single = bool(torrent.parse_title(title)) and not re.search(r"\bbatch\b", title, re.IGNORECASE)
    video = episode_video(files, season, ep, single)
    for url, ext in arabic_tracks(video or {}):
        raw = get(url)
        try:
            raw = lzma.decompress(raw)
        except lzma.LZMAError:
            pass                                        # served plain
        text = decode_text(raw)
        if "-->" in text or "Dialogue:" in text:
            out.append((text, ext))
        if len(out) >= MAX_TRACKS:
            return True
    return False


def arabic_subtitles(names, season, ep, get=torrent._get, donors=()):
    """[(text, ext)]: Arabic subtitles of this episode taken from other releases,
    the likeliest first; [] when there are none or AnimeTosho / Kitsu can't be
    reached. Never raises.

    donors: [(info hash, title)] of releases of this episode known to carry
    Arabic (core/torrent.arabic_donors: the ones the release list showed beside
    the one downloaded). Asked for by hash first, so the very release seen with
    Arabic is the one its subtitles come from; then the show's releases."""
    out, read = [], set()
    try:
        keep = get is torrent._get                      # (a test's fake answers are never kept)
        shows, files = (_SHOWS, _FILES) if keep else ({}, {})
        for info_hash, title in list(donors)[:MAX_RELEASES]:
            try:
                key = "btih:" + info_hash.lower()
                if key not in files:
                    detail = _feed(f"show=torrent&btih={info_hash.lower()}", get)
                    detail = detail if isinstance(detail, dict) else {}
                    files[key] = (detail.get("id"), detail.get("files") or [])
                rid, listed = files[key]
                read.add(rid)
                if _tracks(listed, title, season, ep, get, out):
                    return out
            except Exception:                           # not on AnimeTosho (404), or unreadable
                continue
        key = (tuple(names), season)
        if key not in shows:
            shows[key] = show_releases(names, season, get)
        picks = sorted((r for r in shows[key] if holds(str(r.get("title") or ""), ep)),
                       key=lambda r: (arabic_first(r.get("title")), -(r.get("seeders") or 0)))
        picks = [r for r in picks if arabic_first(r.get("title")) < 2 and r.get("id") not in read][:MAX_RELEASES]
        for r in picks:
            rid = r.get("id")
            if rid not in files:
                detail = _feed(f"show=torrent&id={rid}", get)
                files[rid] = (detail.get("files") or []) if isinstance(detail, dict) else []
            if _tracks(files[rid], str(r.get("title") or ""), season, ep, get, out):
                return out
        return out
    except Exception:                                   # a borrowed subtitle is a bonus, never a failure
        return out                                      # what was found before it failed
