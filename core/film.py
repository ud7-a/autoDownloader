"""A film's torrent: it has no episode number, and its series has the same name.

Asked for as "episode 1", Mugen Train was Demon Slayer S02E01, Violet Evergarden:
The Movie was the series' Ep 14, and Jujutsu Kaisen 0 wasn't found (2026-12-23).
So a film (AniList's format MOVIE) is looked for on its own: Torrentio's films,
by its Kitsu id, and Nyaa by name. A release is the film's when it

  * has the words only the film's title has ("Mugen Train", "Reze", "0"), beside
    the series' name;
  * says it is a film, or its year, when a series has those words too (Demon
    Slayer's Mugen Train is a film and seven episodes), or when the title has no
    words of its own ("Violet Evergarden: The Movie");
  * names no episode, season or other year, and no other film of the series.

Anything else is left out: a film is one big file, and a wrong one is a long wait.
"""

import re
import time

from core import torrent

FORMAT = "MOVIE"
HUGE = 12 * 1024 ** 3              # bytes: a disc's untouched video, after any smaller release
MOVIE_URL = "https://torrentio.strem.fun/stream/movie/kitsu:{id}.json"

_FILM = re.compile(r"\b(?:the )?(?:movies?|films?|gekijou?ban|eiga)\b|劇場版|剧场版|фильм", re.IGNORECASE)
_EPISODE = re.compile(r"\bS\d{1,2}[\s._-]*EP?\d|\bS\d{1,2}\b|\bSeasons?\b|\bE(?:P|pisode)?\s?\d{2}\b|\b\d{1,2}x\d{2}\b"
                      r"|\s-\s(?!0*1\b)\d{1,3}(?:v\d)?(?=\s|[\[(]|$)|\b\d{1,2}\s*[~-]\s*\d{1,2}\b|\(TV\)|\bOVAs?\b"
                      r"|\bNC ?(?:OP|ED)\b|\bCreditless\b|\bMenu\b|\bTrailers?\b|\bTeasers?\b|\bPV\d*\b"
                      r"|\bPreview\b|\bStage|\bGreetings?\b|\bTalk\b|\bEvent\b|\bExtras?\b|\bRecap\b|\bMaking\b|\bInterview", re.IGNORECASE)
_FIRST = re.compile(r"\s-\s0*1(?:v\d)?(?=\s|[\[(]|$)")
_PACK = re.compile(r"\bBatch\b|\bComplete\b(?!.*\b(?:UHD|Blu-?ray)\b)|\bCollection\b|\s\+\s|\w\+\w|\bSpecials\b|\bFull Series\b", re.IGNORECASE)
_SOUND = re.compile(r"\b(?:DDP?|AAC|DTS|TrueHD|FLAC|Opus|E?AC-?3|H|x)[\s.]?\d(?:[\s.]\d)?\b|\b\d\.\d\b", re.IGNORECASE)
_FILLER = {"the", "a", "an", "of", "and", "movie", "movies", "film", "films", "gekijouban", "gekijoban",
           "eiga", "ova", "oad", "special", "specials", "part", "season", "tv", "arc", "hen"}


def _plain(text):
    from core.right_show import _core, _spaced
    return _core(_SOUND.sub(" ", _spaced(text)).replace("-", " "))


def _words(text):
    return set(_plain(text).split()) - _FILLER


def _titles(node, synonyms=False):
    t = node.get("title") or {}
    more = (node.get("synonyms") or []) if synonyms else []
    return [x for x in (t.get("romaji"), t.get("english"), *more) if isinstance(x, str) and x.strip()]


class Film:
    """What tells a film's releases from its series' and its other films'."""

    def __init__(self, show):
        """show: core.right_show.Show of the film."""
        self.year = show.start
        self.minutes = show.minutes
        series = [n for n, _s, _o in (*show.before, *show.after)] + show.parents
        self.alone = not series
        self.series = set().union(*(_words(t) for n in series for t in _titles(n)), set())
        self.titles = [t for t in show.titles if _LATIN.search(t)]
        # What each of its titles adds to the series' name.
        self.own = []
        for t in self.titles:
            extra = frozenset(_words(t) - self.series)
            if extra and (extra, _plain(t)) not in self.own:
                self.own.append((extra, _plain(t)))
        named = [frozenset(_words(t) - self.series) for t in _titles(show.media)]
        self.bare = any(not w for w in named)            # "Violet Evergarden: The Movie"
        mine = set().union(*(w for w, _t in self.own), set())
        self.others, self.twin = [], False
        for n in show.near:
            for t in _titles(n):
                words = frozenset(_words(t) - self.series)
                if n.get("format") in ("TV", "TV_SHORT", "ONA") and words and any(w <= words for w, _t in self.own):
                    self.twin = True
                elif len(words - mine) and not any(w and w <= words for w, _t in self.own):
                    self.others.append(words)

    def is_its(self, title, filename=""):
        """Is this release (its file, in a pack) the film?"""
        text = filename or title
        if not text or _EPISODE.search(_spaced(text)) or (not filename and _PACK.search(text)):
            return False
        words, plain = _words(text), _plain(text)
        years = [int(y) for y in re.findall(r"(?<!\d)((?:19[6-9]|20[0-4])\d)(?![\dpx])", text)]
        if years and self.year and all(abs(y - self.year) > 1 for y in years):
            return False
        own = _FILM.search(_spaced(text))
        said = bool(own or _FILM.search(_spaced(title)) and not _PACK.search(title) and not _EPISODE.search(title))
        if not own and _FIRST.search(_spaced(text)):         # "- 01": some groups number a film, most an episode
            return False
        dated = bool(years and self.year in years)
        hit = next((w for w, t in self.own if w <= words
                    and (any(len(x) > 2 for x in w) or f" {t} " in f" {plain} ")), None)
        if hit is None:
            if not (self.bare and (said or dated) and (not self.series or words & self.series)):
                return False
            if years and not dated:                      # "...: Recollections (2021) (Movie)"
                return False
        elif self.twin and not said and not dated:
            return False
        return not any(o <= words and not o <= (hit or frozenset()) for o in self.others)


_LATIN = re.compile(r"[A-Za-z]")


def _spaced(text):
    from core.right_show import _spaced as spaced
    return spaced(text)


def film_of(names, season, get):
    """The Film these names are of, or None: a series, or a show nobody can tell."""
    from core import right_show
    show = right_show.show_of(names, season, get)
    return Film(show) if show and show.format == FORMAT else None


def is_one(names):
    """Do these names carry a film's AniList id? Never raises, and never asks
    anyone about names without an id."""
    from core import right_show
    if not right_show.id_of(names):
        return False
    try:
        show = right_show.show_of(names)
        return bool(show and show.format == FORMAT)
    except Exception:
        return False


def length(profile):
    """How many minutes the film a Downloader profile is for lasts (0: not known),
    or None when it isn't for one film. Reads what is kept, asks nobody: the
    Downloader asks this as it is drawn."""
    from utils import config, watch_later
    data = config.sites_data.get(profile)
    data = data if isinstance(data, dict) else {}
    aid = data.get("anilist_id") or next(
        (p.get("anilist_id") for e in watch_later.entries() for p in e.get("parts") or []
         if p.get("profile") == profile), None)
    return _kept_length(aid, data)


def _kept_length(aid, profile):
    from core import right_show
    kept = right_show.kept_media(aid) if aid else None
    if kept:
        return (kept.get("duration") or 0) if is_single(kept) else None
    return profile.get("film")


def length_of(entry):
    """length() of a Library entry: one part, and that part a film."""
    from core import next_season
    from utils import config
    parts = (entry or {}).get("parts") or []
    if len(parts) != 1:
        return None
    data = config.sites_data.get(parts[0].get("profile"))
    data = data if isinstance(data, dict) else {}
    return _kept_length(next_season.own_id(entry) or data.get("anilist_id"), data)


def words(minutes):
    """"Film, 2 h 20 min", or "Film" when nobody knows how long."""
    from core.watch_order import kind_words
    return kind_words({"format": FORMAT, "episodes": 1, "duration": minutes})


def is_single(media):
    """Is this AniList record one film (not a run of them under one entry)?"""
    return media.get("format") == FORMAT and (media.get("episodes") or 1) == 1


def _on_torrentio(names, get):
    from core import right_show, torrentio
    aid = right_show.id_of(names)
    kid = torrentio.kitsu_of(aid, get) if aid else None
    if not kid:
        return []
    data = torrentio._json(get(MOVIE_URL.format(id=kid)), "Torrentio")
    found = (torrentio.parse_stream(s, 1, 1, any_number=True) for s in data.get("streams") or [])
    return [r for r in found if r]


def _on_nyaa(film, get, gap):
    out, asked = [], set()
    for title in film.titles[:2]:
        query = re.sub(r"\s+", " ", re.sub(r"[^\w\s]|\b(?:the movie|movie|gekijou?ban)\b", " ", title,
                                           flags=re.IGNORECASE)).strip()
        if not query or query.lower() in asked:
            continue
        if asked and gap:
            time.sleep(gap)
        asked.add(query.lower())
        out += torrent.search(query, get, whole=True)
    return out


def releases(film, names, season, get, gap=1.0):
    """The film's releases as core.torrent._all_releases': "episode 1", all of
    them surely the film. Raises TorrentError when neither site answers."""
    found, errors = [], []
    for ask in (lambda: _on_nyaa(film, get, gap), lambda: _on_torrentio(names, get)):
        try:
            found += ask()
        except torrent.TorrentError as e:
            errors.append(e)
    if len(errors) == 2:
        raise errors[0]
    out, seen = [], set()
    for r in found:
        h = (r.get("hash") or "").lower()
        if r["seeders"] > 0 and h not in seen and film.is_its(r["title"], r.get("filename") or ""):
            seen.add(h)
            out.append(dict(r, season=season, ep=1, sure=True, huge=torrent.size_bytes(r.get("size")) > HUGE))
    return out
