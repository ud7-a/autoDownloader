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
import time
import urllib.parse

from core import torrent

FEEDS = ("https://feed.animetosho.xyz/json", "https://feed.animetosho.org/json")
MAX_RELEASES = 5       # releases whose file lists are read per episode
MAX_TRACKS = 3         # Arabic tracks fetched per episode
VIDEO = (".mkv", ".mp4")
ARABIC = ("ara", "ar")

FRESH_SECONDS = 3600   # how long an answer is reused

_SHOWS = {}            # core.right_show.key -> (when, the season's releases)
_FILES = {}            # release id or "btih:<hash>" -> (when, (id, its files))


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


def holds(title, ep, show=None):
    """Can this release hold episode `ep`? One episode: that one, however the
    group counts (`show`, core.right_show.Show). A pack: its range, when it
    gives one, includes it."""
    from core import packs, right_show
    if show:
        return (right_show.verdict(show, {"title": title}, ep, by_id=True) != right_show.WRONG
                and any(packs.in_range(title, n) for n in {ep, show.offset + ep, show.absolute(ep) or ep}))
    info = torrent.parse_title(title)
    if info and not re.search(r"\bbatch\b", title, re.IGNORECASE):
        return info["ep"] == ep
    return packs.in_range(title, ep)


def episode_video(files, season, ep, single, show=None):
    """The file of episode `ep` among a release's files (AnimeTosho's dicts), or None."""
    from core import packs
    videos = [f for f in files or [] if str(f.get("filename") or "").lower().endswith(VIDEO)]
    if single:
        return max(videos, key=lambda f: f.get("size") or 0, default=None)
    listed = [(i, str(f.get("filename") or "").replace("\\", "/").split("/"), f.get("size") or 0)
              for i, f in enumerate(videos)]
    if show:
        for s, n in sorted(show.numbered(ep), key=lambda n: n[0] != show.season):
            hit = packs.episode_file(listed, s, n)
            if hit:
                return videos[hit[0]]
        if show.offset:             # Ep 2 of a second half: a file "02" is the first half's
            return None
        if show.before:             # a pack of its own may count from season 1
            season = 1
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


def film_video(files, title, film):
    """The film's file among a release's files, or None."""
    videos = [f for f in files or [] if str(f.get("filename") or "").lower().endswith(VIDEO)]
    if len(videos) > 1 or not film.is_its(title):       # a batch: the file has to say so itself
        videos = [f for f in videos if film.is_its(title, re.split(r"[\\/]", str(f.get("filename")))[-1])]
    return max(videos, key=lambda f: f.get("size") or 0, default=None)


def _tracks(files, title, season, ep, get, out, show=None, film=None):
    """Add the Arabic tracks of episode `ep`'s file among a release's `files` (the
    film's, for core.film.Film `film`) to `out`; True once it holds MAX_TRACKS."""
    from utils.arabic_subs import decode_text
    single = bool(torrent.parse_title(title)) and not re.search(r"\bbatch\b", title, re.IGNORECASE)
    video = film_video(files, title, film) if film else episode_video(files, season, ep, single, show)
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


def _cached(cache, key, make, keep_if=lambda value: True, now=None):
    """cache[key] when fresh (FRESH_SECONDS), else make() -- kept when keep_if
    says so. Episodes waiting for Arabic (utils/awaiting_subs) are checked
    again in the same run: a release posted, or its subtitles pulled out, since
    the last look must be seen."""
    now = time.time() if now is None else now
    hit = cache.get(key)
    if hit is not None and now - hit[0] < FRESH_SECONDS:
        return hit[1]
    value = make()
    if keep_if(value):
        cache[key] = (now, value)
    return value


def _release_files(query, get):
    """(AnimeTosho id, files) of one release: query "id=<id>" or "btih=<hash>".

    A release of one file has its tracks listed on the release now, not on the
    file (seen 2026-12-19: Erai-raws' Black Clover S2 12 listed CR_Arabic only
    there, so no release had Arabic and Gemini translated). They are put on its
    file, the "primary" one, else the only video; a pack's stay on each file."""
    detail = _feed(f"show=torrent&{query}", get)
    detail = detail if isinstance(detail, dict) else {}
    files = [f for f in detail.get("files") or [] if isinstance(f, dict)]
    shared = [a for a in detail.get("attachments") or [] if isinstance(a, dict)]
    if shared and not any(f.get("attachments") for f in files):
        videos = [f for f in files if str(f.get("filename") or "").lower().endswith(VIDEO)]
        owner = (next((f for f in files if f.get("id") is not None
                       and f.get("id") == detail.get("primary_file_id")), None)
                 or (videos[0] if len(videos) == 1 else None))
        if owner is not None:
            files = [dict(f, attachments=shared) if f is owner else f for f in files]
    return detail.get("id"), files


def _extracted(files):
    """Has AnimeTosho pulled the tracks out yet? A release just posted lists its
    files without attachments for a while: not kept, so the next look sees them."""
    return any(f.get("attachments") for f in files or [])


def arabic_subtitles(names, season, ep, get=torrent._get, donors=()):
    """[(text, ext)]: Arabic subtitles of this episode taken from other releases,
    the likeliest first; [] when there are none or AnimeTosho / Kitsu can't be
    reached. Never raises.

    donors: [(info hash, title)] of releases of this episode known to carry
    Arabic (core/torrent.arabic_donors: the ones the release list showed beside
    the one downloaded). Asked for by hash first, so the very release seen with
    Arabic is the one its subtitles come from; then the show's releases."""
    from core import film as films, right_show
    out, read = [], set()
    try:
        show = right_show.show_of(names, season, get)
        film = films.film_of(names, season, get)
        keep = get is torrent._get                      # (a test's fake answers are never kept)
        shows, files = (_SHOWS, _FILES) if keep else ({}, {})
        for info_hash, title in list(donors)[:MAX_RELEASES]:
            try:
                h = info_hash.lower()
                rid, listed = _cached(files, "btih:" + h, lambda: _release_files(f"btih={h}", get),
                                      keep_if=lambda v: _extracted(v[1]))
                read.add(rid)
                if _tracks(listed, title, season, ep, get, out, show, film):
                    return out
            except Exception:                           # not on AnimeTosho (404), or unreadable
                continue
        releases = _cached(shows, right_show.key(names, season), lambda: show_releases(names, season, get))
        fits = film.is_its if film else (lambda title: holds(title, ep, show))
        picks = sorted((r for r in releases if fits(str(r.get("title") or ""))),
                       key=lambda r: (arabic_first(r.get("title")), -(r.get("seeders") or 0)))
        picks = [r for r in picks if arabic_first(r.get("title")) < 2 and r.get("id") not in read][:MAX_RELEASES]
        for r in picks:
            rid = r.get("id")
            _id, listed = _cached(files, rid, lambda: _release_files(f"id={rid}", get),
                                  keep_if=lambda v: _extracted(v[1]))
            if _tracks(listed, str(r.get("title") or ""), season, ep, get, out, show, film):
                return out
        return out
    except Exception:                                   # a borrowed subtitle is a bonus, never a failure
        return out                                      # what was found before it failed
