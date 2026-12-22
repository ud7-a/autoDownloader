"""Is a release really the anime, season and episode the user chose?

Release names are loose: "Hunter x Hunter" is a 1999 show and a 2011 one,
"Dragon Ball Z" is 0.92 alike "Dragon Ball", "S02E02" of SPY x FAMILY is not
"SPY x FAMILY Part 2" Ep 2 (that one is S01E14). So a show is known by its
AniList id, and AniList tells its whole family in one request (Show): its
titles, the seasons before it with their episode counts, and the shows it could
be mistaken for -- remakes, sequels, spin-offs and look-alike names.

verdict() reads a release's title and file name against that:

    SURE     its name, year and episode number are this show's
    UNSURE   nothing says it is another show, and nothing proves it is this one
             (a name in another language, a remake's name without its year)
    WRONG    another show, another season, another episode, or a fan's re-cut

AnimeTosho files every Nyaa release under its show's AniDB id, so its list
(one request a show) settles the unsure ones it knows (settle). What stays
unsure is shown last in the release list, marked, and never downloaded by itself.
"""

import difflib
import json
import os
import re
import time

from core import torrent
from utils.app_log import get as _get_log
from utils.config import APP_DIR

_log = _get_log(__name__)          # app.log (utils/app_log.py)

SURE, UNSURE, WRONG = "sure", "unsure", "wrong"

SERIES = ("TV", "TV_SHORT", "ONA")         # formats that count as a season
SHORT = 9                                  # fewer episodes: groups may not count it as a season
LONG = 30                                  # more episodes than this: groups split it into seasons of their own
NEAR = 0.88                                # how alike an unlisted spelling must be ("Suberu o" / "Suberu wo")

# Not the episodes as they aired: fans' shortened or re-cut versions.
_RECUT = re.compile(r"\b(?:kai|kaï|recut|hensh[uū]|one pace|abridged|fan[- ]?edit|ocean cut|movie cut)\b",
                    re.IGNORECASE)
_LEAD = re.compile(r"^\s*(?:(?:\[[^\]]*\]|【[^】]*】|\([^)]*\))\s*)+")
_YEAR_AT = re.compile(r"(?:^|[\s._(\[{-])((?:19[6-9]|20[0-4])\d)(?:\s*[-–]\s*((?:19[6-9]|20[0-4])\d))?(?![\dpx])")
_PART = re.compile(r"\b(?:part|cour)[\s._]*(\d|two|ii)\b|\b(\d)(?:nd|rd|th)[\s._]+(?:cour|part)\b", re.IGNORECASE)
_SXE = re.compile(r"\bS(\d{1,2})[\s._-]*EP?(\d{1,4})(?:v\d)?\b", re.IGNORECASE)
_NXN = re.compile(r"\b(\d{1,2})x(\d{2,3})\b")
_ORDINAL = {"second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6}
_NTH_WORD = re.compile(r"\b(second|third|fourth|fifth|sixth)\s+season\b", re.IGNORECASE)
_FINAL = re.compile(r"\b(?:the\s+)?final\s+season\b", re.IGNORECASE)
_RANGE = re.compile(r"(?:^|[\s\[(])0*(\d{1,3})\s?[-&+]\s?0*(\d{1,3})(?=[\s\])]|$)")
_NUMBER = re.compile(r"\s-\s*#?0*(\d{1,4})(?:v\d)?(?=[\s\[(\]-]|$)|\b(?:E|EP|Ep|Episode|Folge|Cap)\.?\s?0*(\d{1,4})(?:v\d)?\b"
                     r"|第\s*0*(\d{1,4})\s*[话話集]|#0*(\d{1,4})\b|\[0*(\d{2,4})(?:v\d)?\]"
                     r"|\b0*(\d{1,3})\s+of\s+\d+\b|^0*(\d{1,4})\s*[.\-]?\s+(?=[^\W\d])", re.IGNORECASE)
_BARE = re.compile(r"(?<=\s)0*(\d{1,4})(?:v\d)?(?=[\s\[(\]]|$)")
# In a file's own name: not an episode of the series.
_EXTRA = re.compile(r"\b(NC ?OP|NC ?ED|Menu|Preview|PV\d*|Trailer|Teaser|OVAs?|OADs?|Specials?|Movies?|Recap|"
                    r"Creditless|Relight|M\d)\b", re.IGNORECASE)
_SPLIT = re.compile(r"\s*[|/／｜]\s*|\s+-\s+|[\[\](){}【】]")

FOLDER = os.path.join(APP_DIR, "shows")     # AniList's last answer about each show, for when it's down
RETRY = 60                                  # seconds before a show AniList couldn't tell is asked again

_SHOWS = {}         # AniList id -> Show, for this run of the app
_FAILED = {}        # AniList id -> when it couldn't be told (time.monotonic)
_LISTED = {}        # AniDB id -> {info hashes} AnimeTosho files under it


class Names(list):
    """The names to search for, carrying the AniList id of the show they are of.
    Equal to a plain list of the same names; list(names) and names + [...] lose
    the id, names += [...] keeps it (with_id puts it back)."""
    anilist_id = None


def with_id(names, anilist_id):
    out = Names(names)
    try:
        out.anilist_id = int(anilist_id) if anilist_id else None
    except (TypeError, ValueError):
        out.anilist_id = None
    return out


def id_of(names):
    return getattr(names, "anilist_id", None)


def key(names, season):
    """What a look-up's answer is kept under: two shows may share their names."""
    return id_of(names), tuple(names), season


# ------------------------------------------------------------------ the show

def _titles(node):
    t = node.get("title") or {}
    return [x for x in (t.get("romaji"), t.get("english"), *(node.get("synonyms") or []))
            if isinstance(x, str) and x.strip()]


def _core(name):
    """A name for comparing: no season words, year or punctuation."""
    text = re.sub(r"[(\[]?\b(?:19|20)\d\d\b[)\]]?", " ", name or "")
    text = re.sub(r"[×✕]", " x ", text).replace("½", " 1 2").replace("⅓", " 1 3")
    text = _PART.sub(" ", text)
    text = _FINAL.sub(" ", _NTH_WORD.sub(" ", text))
    core = torrent.core_name(re.sub(r"['’`´]", "", text))
    return re.sub(r"\s+", " ", re.sub(r"\b(?:tv|bd|the animation)$", " ", core)).strip()


def _year(node, which="startDate"):
    y = (node.get(which) or {}).get("year")
    return y if isinstance(y, int) else None


def _part(title):
    m = _PART.search(title or "")
    if not m:
        return None
    n = (m.group(1) or m.group(2)).lower()
    return 2 if n in ("two", "ii") else int(n)


def _stated(title):
    """The season a title states ("2nd Season", "S2", "III"); None for "Part 2",
    which is the second half of a season."""
    from core.schedule import season_number
    text = _PART.sub(" ", title or "")
    m = re.search(r"\bS0*(\d{1,2})\b", text)
    word = _NTH_WORD.search(text)
    return int(m.group(1)) if m else _ORDINAL[word.group(1).lower()] if word else season_number(text)


def _edges(node, *kinds):
    for e in (node.get("relations") or {}).get("edges") or []:
        n = (e or {}).get("node") or {}
        if n.get("type", "ANIME") == "ANIME" and n.get("id") and (not kinds or e.get("relationType") in kinds):
            yield e.get("relationType"), n


def _season_of(node, before):
    """(season number, episodes of that season that came before) of an entry,
    from the entry before it: (its node, number, offset) or None."""
    title = (node.get("title") or {}).get("romaji") or (node.get("title") or {}).get("english") or ""
    stated = _stated(title)
    if before is None:
        return stated or 1, 0
    prev, number, offset = before
    # The second half of a season ends in "Part 2"; "JoJo Part 4: Diamond is
    # Unbreakable" is a series of its own.
    m = _PART.search(title)
    if m and (_part(title) or 1) > 1 and not title[m.end():].strip(" .!") and stated in (None, number):
        return number, offset + (prev.get("episodes") or 0)
    # A bare number ending the title: "Boku no Hero Academia 7", "Oshi no Ko 2".
    tail = re.search(r"\s(\d)$", title)
    return stated or (int(tail.group(1)) if tail and int(tail.group(1)) > 1 else number + 1), 0


class Show:
    """What tells one anime's releases from every other's."""

    def __init__(self, media, others=(), names=(), more=None):
        """media, others: core.anilist_search.family's answer. more(id): the
        relations of an earlier season AniList left out of it (it goes only two
        steps back), or None."""
        self.id = media.get("id")
        self.episodes = media.get("episodes") or None
        self.minutes = media.get("duration") or None
        self.format, self.media = media.get("format"), media
        self.parents = [n for _k, n in _edges(media, "PARENT") if n.get("format") in SERIES]
        self.airing = media.get("status") == "RELEASING"
        self.start = _year(media)
        self.end = _year(media, "endDate")
        # The seasons before it, first one first. A film or OVA between two of
        # them is passed through but isn't a season.
        chain, node, seen = [], media, {media.get("id")}
        while node:
            if more and node is not media and not (node.get("relations") or {}).get("edges"):
                node = dict(node, relations=(more(node["id"]) or {}).get("relations"))
            before = [n for _k, n in _edges(node, "PREQUEL") if n["id"] not in seen
                      and (_year(n) or 0) <= (_year(node) or 9999)]
            node = next((n for n in before if n.get("format") in SERIES), before[0] if before else None)
            if node:
                seen.add(node["id"])
                if node.get("format") in SERIES and node.get("episodes") != 1:   # a one-off isn't a season
                    chain.insert(0, node)
        at, self.before = None, []          # [(node, season number, episodes of it before)]
        for n in chain:
            number, offset = _season_of(n, at)
            at = (n, number, offset)
            self.before.append(at)
        self.season, self.offset = _season_of(media, at)
        self.count = len(chain) + 1
        # The number is only counted, over a season so short that groups may
        # count otherwise (Demon Slayer's Mugen Train arc, 7 episodes): then it
        # proves nothing by itself.
        stated = [_stated(t) for t in _titles(dict(media, synonyms=()))]
        self.guessed = not any(stated) and any((n.get("episodes") or SHORT) < SHORT for n in chain)
        self.final = None
        self.root = _year(chain[0]) if chain else self.start
        # The seasons after it, one after the other, and every entry reached by
        # going back and forth: all one series, never a namesake.
        self.after, at, node, passed = [], (media, self.season, self.offset), media, {self.id}
        while node:
            later = [n for _k, n in _edges(node, "SEQUEL") if n["id"] not in passed]
            node = next((n for n in later if n.get("format") in SERIES), later[0] if later else None)
            if node:
                passed.add(node["id"])
                if node.get("format") in SERIES and node.get("episodes") != 1:
                    at = (node, *_season_of(node, at))
                    self.after.append(at)
        for n, number, _o in (*self.before, (media, self.season, self.offset), *self.after):
            if self.final is None and any(_FINAL.search(t) for t in _titles(dict(n, synonyms=()))):
                self.final = number
        self.part = next((_part(t) for t in _titles(dict(media, synonyms=())) if _part(t)), None)
        self.total = sum(n.get("episodes") or 0 for n in chain)     # episodes before this season
        self.counted = all(n.get("episodes") for n in chain)
        family, stack = seen | passed, [media, *chain]
        while stack:
            for _k, n in _edges(stack.pop(), "PREQUEL", "SEQUEL"):
                if n["id"] not in family or n.get("relations"):
                    family.add(n["id"])
                    stack.append(n)
        # Names: this one's, the seasons' before it, and everybody else's.
        self.titles = list(dict.fromkeys(t for t in (*names, *_titles(media)) if t))
        self.own = {_core(t) for t in self.titles} - {""}
        self.plain = {_core(t) for t in (*names, *_titles(dict(media, synonyms=())))} - {""}
        self.earlier = {_core(t) for n in chain for t in _titles(n)} - {""}
        # Only this entry's, or first this entry's: "Kimetsu no Yaiba: Yuukaku-hen",
        # not "Kimetsu no Yaiba".
        self.distinct = self.own - self.earlier
        # Its number among the seasons of its own name ("Unlimited Blade Works" S01
        # is the third Fate/stay night series), and the episodes of that name before it.
        same = [(n, number) for n, number, _o in self.before
                if {_core(t) for t in _titles(dict(n, synonyms=()))} & self.plain]
        self.local = len({number for _n, number in same} | {self.season})
        self.local_total = sum(n.get("episodes") or 0 for n, _number in same)
        self.family = family
        self.rivals = {}                    # name -> [the shows called that]
        near, stack = {}, [media, *others]
        while stack:
            n = stack.pop()
            for _k, m in _edges(n):
                stack.append(m)
            if n.get("id") and n["id"] != self.id and n["id"] not in {c["id"] for c in chain}:
                near[n["id"]] = n
        self.near = list(near.values())
        for n in near.values():
            for t in _titles(dict(n, synonyms=())):
                core = _core(t)
                if len(core) > 2 and (n["id"] not in family or core not in self.own | self.earlier):
                    self.rivals.setdefault(core, []).append(n)
        for n in near.values():             # synonyms are loose: only where nobody else has the name
            for t in n.get("synonyms") or []:
                core = _core(t)
                if len(core) > 3 and core not in self.own | self.earlier:
                    self.rivals.setdefault(core, [n])
        # Other shows with this very name (a remake).
        self.twins = list({n["id"]: n for core in self.plain for n in self.rivals.get(core, ())
                           if n["id"] not in family and n.get("format") in SERIES
                           and not any((_stated(t) or 1) > 1 or _part(t) or _FINAL.search(t)
                                       for t in _titles(dict(n, synonyms=())))}.values())
        # Remakes with a longer name ("Spice and Wolf: Merchant Meets the Wise Wolf").
        self.remakes = [n for _k, n in _edges(media, "ALTERNATIVE") if n.get("format") in SERIES]

    def years(self):
        """The years a release may carry: when the series or this season began."""
        first, last = self.root or self.start, self.start or self.root
        return (first - 1, last + 1) if first and last else None

    # -------------------------------------------------- names

    def whose(self, name):
        """"own", "series" (the name of a season before it), "rival" or None (a
        name nobody known has) for a show name."""
        have = _core(name)
        if not have:
            return None
        kinds = (("own", self.distinct), ("series", self.own | self.earlier), ("rival", self.rivals))
        for kind, known in kinds:
            if have in known:
                return kind if kind != "rival" else self._by_year(name, have)
        # The longest known name it begins with, whole words: "Fate stay night
        # Unlimited Blade Works 00" is that show's before "Fate stay night"'s.
        best, who = "", None
        for kind, known in kinds:
            for k in known:
                if len(k) > len(best) and len(k) >= 4 and have.startswith(k + " "):
                    best, who = k, kind
        # ... unless a spelling of the whole name is closer than that.
        ratio, near = NEAR, None
        for kind, known in kinds:
            for k in known:
                if re.findall(r"\d+", k) != re.findall(r"\d+", have):
                    continue
                r = difflib.SequenceMatcher(None, have.replace(" ", ""), k.replace(" ", "")).ratio()
                if r > ratio:
                    ratio, near, best = r, kind, k
        who = near or who or self._short(have)
        return self._by_year(name, best) if who == "rival" and best else who

    def _short(self, have):
        """Whose name `have` is the start of: "Demon Slayer" for "Demon Slayer:
        Kimetsu no Yaiba". None when another show's begins with it too."""
        if len(have) < 5:
            return None
        starts = lambda known: [k for k in known if k.startswith(have + " ")]  # noqa: E731
        mine, before = starts(self.own), starts(self.earlier)
        if not (mine or before):
            return "rival" if starts(self.rivals) else None
        for k in starts(self.rivals):
            # Another series of its own: not a film, nor "Mushoku Tensei III".
            if any(n["id"] not in self.family and n.get("format") in SERIES and n.get("episodes") != 1
                   and not any((_stated(t) or 1) > 1 for t in _titles(dict(n, synonyms=())))
                   for n in self.rivals[k]) and not any(
                    k.startswith(m) for m in (*mine, *before)):
                return None
        return "series" if before else "own"

    def _by_year(self, name, core):
        """A rival's name with this show's year is this show: "Spice and Wolf
        (2024)", "Fullmetal Alchemist 2009"."""
        m = _YEAR_AT.search(" " + (name or ""))
        if m and self.start and any(o.startswith(core + " ") or o == core for o in self.own):
            year = int(m.group(1))
            if abs(year - self.start) <= 1 and all(abs((_year(n) or 0) - year) > 1 for n in self.rivals[core]):
                return "own"
        return "rival"

    # -------------------------------------------------- episode numbers

    def numbered(self, ep):
        """{(season, episode)} an SxxEyy name gives this episode, whoever counts:
        its own season's, or going on from the season before (S01E14)."""
        out = {(self.season, self.offset + ep)}
        carried = self.offset
        for node, number, offset in reversed(self.before):
            if not node.get("episodes"):
                break
            if number != self.season:
                carried += node["episodes"]
                out.add((number, offset + carried + ep))
        if self.before and self.absolute(ep):         # "Season 2 - 30": the season and the running count
            out.add((self.season, self.total + ep))
        return out

    def absolute(self, ep):
        """The episode's number counted from the series' first, or None when it
        isn't known or could be this show's own (Shippuuden's Ep 222 is not
        its Ep 2 after Naruto's 220)."""
        number = self.total + ep
        return number if self.counted and self.before and self.episodes and number > self.episodes else None

    def fits(self, season, number, ep, whose, part=None):
        """Does (season or None, episode number) name episode `ep`? None: it
        may, but the season's number is only a guess (self.guessed)."""
        if part and part > 1 and part != self.part:
            return False
        if part and part > 1 and number == ep:
            return True
        if self.guessed and season and whose != "own":
            return None if self.season - 1 <= season <= self.season else False
        if season is None:
            running = self.total + ep if self.counted and whose != "own" else self.absolute(ep)
            good = {self.offset + ep, running}
            if whose == "own":
                good.add(ep)
            elif not self.offset and self.before:
                good.discard(ep)                      # "Show - 02" is the first season's
            if self.local_total:
                good.add(self.local_total + ep)
            return number in good
        if (season, number) in self.numbered(ep):
            return True
        beyond = season > self.count + len(self.after) + 3
        if whose != "own":
            # TVDB files a long show's sequel under a number of its own ("Bleach S17E02").
            return ((season, number) == (self.local, self.offset + ep) and self.local > 1
                    or number == self.offset + ep and beyond and bool(self.before)
                    and max(n.get("episodes") or LONG + 1 for n, _s, _o in self.before) > LONG)
        if number != self.offset + ep:
            return False
        if (self.episodes or LONG + 1) > LONG:        # its own split seasons: only the first counts from 1
            return season == 1
        return season == self.local or beyond

    def __repr__(self):
        return f"<Show {self.id} S{self.season}+{self.offset} {self.start}>"


def _ask(aid, names):
    """The Show AniList tells of; its answer is kept in FOLDER. Raises when any
    part is missing: without an earlier season the episodes would be counted
    wrong."""
    from core import anilist_search
    media, others = anilist_search.family(aid, base_name(names))
    earlier = {}

    def more(i):
        earlier[str(i)] = anilist_search.family(i, "")[0]
        return earlier[str(i)]
    show = Show(media, others, names, more)
    path = os.path.join(FOLDER, f"{int(aid)}.json")
    try:
        os.makedirs(FOLDER, exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"media": media, "others": others, "earlier": earlier}, f, ensure_ascii=False)
        os.replace(path + ".tmp", path)
    except OSError as e:
        _log.info("Couldn't keep AniList's answer about %s: %s", aid, e)
    return show


def _kept(aid, names):
    """The Show from the answer kept in FOLDER, or None."""
    try:
        with open(os.path.join(FOLDER, f"{int(aid)}.json"), encoding="utf-8") as f:
            data = json.load(f)
        return Show(data["media"], data["others"], names, lambda i: data["earlier"].get(str(i)))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def kept_media(aid):
    """The record kept in FOLDER for an AniList id, or None. Asks nobody."""
    try:
        with open(os.path.join(FOLDER, f"{int(aid)}.json"), encoding="utf-8") as f:
            found = json.load(f)["media"]
        return found if isinstance(found, dict) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _is_fake(get):
    return get is not None and get is not torrent._get       # a test's web: no AniList behind it


def show_of(names, season=1, get=None):
    """The Show the names are of: by the AniList id they carry, else the one
    Kitsu matches them to. None when nobody can say (see unproven)."""
    from core import seadex
    aid = id_of(names)
    if not aid:
        if _is_fake(get):
            return None
        try:
            aid = seadex.anilist_id(names, season, get or torrent._get)
        except torrent.TorrentError:
            return None
    if not aid:
        return None
    if aid not in _SHOWS:
        if _is_fake(get) or (aid in _FAILED and time.monotonic() - _FAILED[aid] < RETRY):
            return None
        try:
            show = _ask(aid, names)
        except Exception as e:                        # SearchError, or an answer laid out differently
            show = _kept(aid, names)
            _log.info("AniList couldn't tell show %s's family (%s); %s", aid, type(e).__name__,
                      "using its last answer" if show else "its releases stay unsure")
            if show is None:
                _FAILED[aid] = time.monotonic()
                return None
        _SHOWS[aid] = show
    return _SHOWS[aid]


def unproven(names, season=1, get=None):
    """Is this a show known by its AniList id that AniList can't tell about right
    now? Its releases then only match by name, as a remake's would: unsure."""
    return bool(id_of(names)) and not _is_fake(get) and show_of(names, season, get) is None


def weighed(names, season, releases, ep, get=None, by_id=False):
    """A source's releases judged by the show (judged), or all of them unsure
    while it can't be told (unproven)."""
    show = show_of(names, season, get)
    if show:
        return judged(show, releases, ep, by_id)
    return [dict(r, sure=False) for r in releases] if unproven(names, season, get) else releases


def base_name(names):
    """What to search AniList for to meet the show's look-alikes: its name
    without season, year or subtitle."""
    name = re.sub(r"\s*\((?:19|20)\d\d\)", "", (list(names) or [""])[0]).split(": ")[0]
    return re.sub(r"\s+(?:\d(?:st|nd|rd|th)\s+Season|Season\s+\d|Part\s+\d|II|III|IV|\d)\b.*$", "",
                  name, flags=re.IGNORECASE).strip(" :-") or name


# ------------------------------------------------------------------ reading a release

def _spaced(text):
    """Without the extension, and with its words apart ("Show_-_02", "Show.S01E02")."""
    text = re.sub(r"\.(?:mkv|mp4|avi|m4v)$", "", (text or "").strip(), flags=re.IGNORECASE).replace("_", " ")
    text = re.sub(r"(?<!\d)\.+(?=\S)|(?<=\S)\.+(?!\d)", " ", text) if text[:4].strip()[:1] not in "0123456789" else text
    return text if " " in text.strip() else text.replace("-", " ")


def _read(text, show=None, ep=None):
    """(season stated or None, episode or None, part or None, the text before the
    episode) of a title or file name. show: its names tell a bare "Name 02"."""
    from core import packs
    text = _spaced(text)
    m = _SXE.search(text) or _NXN.search(_LEAD.sub("", text))
    if m:
        head = text[:text.find(m.group(0))]
        return int(m.group(1)), int(m.group(2)), _part(head), head
    body = _LEAD.sub("", text) or text
    if ep is not None:                                # "Gintama - 001-002": two in one file
        for m in _RANGE.finditer(body):
            if int(m.group(1)) <= ep <= int(m.group(2)) and 0 < int(m.group(2)) - int(m.group(1)) <= 2:
                head = body[:m.start()].strip(" -")
                return _stated(head), ep, _part(head), head
    if not re.search(r"\bbatch\b", text, re.IGNORECASE):
        for m in _NUMBER.finditer(body):
            head, number = body[:m.start()], int(next(g for g in m.groups() if g))
            if not 1960 <= number < 2050:
                return _stated(head), number, _part(head), head
        for m in _BARE.finditer(body) if show else ():
            head = body[:m.start()]
            if 1960 <= int(m.group(1)) < 2050:
                continue
            if _core(head) in show.own | show.earlier or _core(head) in show.rivals:
                return _stated(head), int(m.group(1)), _part(head), head
    named = packs.seasons_in(_PART.sub(" ", text))
    return (next(iter(named)) if len(named) == 1 else _stated(text) if not named else None), None, _part(text), text


def _names_in(text):
    """The show names a title gives: "Блич / Bleach [TV]", "Monster (2004) |
    Naoki Urasawa's Monster", "[DBD-Raws][火影忍者/Naruto]..."."""
    text = _spaced(text)
    body = _LEAD.sub("", text)
    out = [body]
    for part in _SPLIT.split(body if body.strip() else text):
        part = part.strip(" -_.~")
        if len(part) > 1 and part not in out:
            out.append(part)
    return out


def _known(show, texts):
    """(whose, the name) the texts give: this show's own name wins over the
    series', the series' over a rival's -- except inside one text, where a
    rival's longer name says what it is."""
    found = {}
    for text in texts:
        whole = _names_in(text)
        first = show.whose(whole[0])
        if first in ("own", "rival"):
            return first, whole[0]
        for part in whole:
            who = show.whose(part)
            if who:
                found.setdefault(who, part)
    for who in ("own", "series", "rival"):
        if who in found:
            return who, found[who]
    return None, ""


def verdict(show, r, ep, by_id=False):
    """SURE, UNSURE or WRONG for a release dict (core/torrent.py) as episode `ep`
    of `show`. by_id: its source was asked by the show's id (Torrentio, SeaDex),
    so a name that isn't recognized is probably a translation."""
    title, name, pack = (str(r.get(k) or "") for k in ("title", "filename", "pack"))
    file = name or title
    outer = pack or (title if title != file else "")
    texts = [t for t in dict.fromkeys((file, outer)) if t]
    if any(_RECUT.search(_spaced(t)) for t in texts) and not any(_RECUT.search(t) for t in show.titles):
        return WRONG
    if name and not any(_EXTRA.search(t) for t in show.titles):
        # Its own words, not a tag ("[OVA]") nor an episode's title after the number.
        plain = _spaced(name)
        at = _SXE.search(plain)
        if _EXTRA.search(re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", plain[:at.start()] if at else plain)):
            return WRONG
    season, number, part, head = _read(file, show, ep)
    by_extra = False
    whose, _named = _known(show, [head] if head.strip(" -_.[]()") else [])
    if season is None and re.search(r"\s[2-9]$", _core(head)):
        # "Kaguya 3 - 02": the season as a bare number after the name.
        base = _core(head)[:-2]
        if _core(head) not in show.own | show.earlier and _core(head) not in show.rivals and show.whose(base):
            season, whose = int(_core(head)[-1]), show.whose(base)
    said_final = _FINAL.search(head) or (outer and season is None and _FINAL.search(_spaced(outer)))
    if outer:
        o_season, o_number, o_part, o_head = _read(outer, show, ep)
        o_whose, _named = _known(show, [o_head])
        # A file that names something nobody knows, in a batch of the show, may be
        # a special ("Barto no Himitsu no Heya! - 02" in One Piece's).
        stranger = whose is None and re.search(r"[^\W\d]{3}", _LEAD.sub("", head)) and _core(head)
        if (whose is None and not stranger) or (whose == "series" and o_whose == "own" and season is None):
            whose = o_whose
        elif stranger and o_whose == "rival":
            whose = "rival"
        season = season if season is not None else o_season
        part = part or (o_part if number is None or season is None else None)
        if o_season == season and not _SXE.search(_spaced(file)) and not head.strip(" -_.[]()") and _EXTRA.search(_spaced(outer)):
            by_extra = True                           # "02 - ...": of the series, or of its extras?
        number = number if number is not None else o_number
    if whose == "rival":
        return WRONG
    if said_final and season is None:
        season = show.final or 99
    dated, guess = False, False
    for text in texts:
        said = _by_date(show, _LEAD.sub("", _spaced(text)), whose, text == outer and whose == "own")
        if said == WRONG:
            return WRONG
        dated = dated or said == SURE
    if number is not None:
        fits = show.fits(season, number, ep, whose, part)
        if fits is False:
            return WRONG
        guess = fits is None
    elif season is not None and not by_id and season not in {s for s, _e in show.numbered(ep)} | {show.local}:
        return WRONG
    if whose is None and not by_id:                   # found by name: a name that isn't the show's
        return WRONG
    if whose is None or number is None or guess or by_extra:
        return UNSURE
    if not dated and (show.twins or show.remakes):
        told = _told_apart(show, r, texts)
        if told == WRONG or (show.twins and told != SURE) or told == UNSURE and r.get("year"):
            return told if told == WRONG else UNSURE
    return SURE


def _by_date(show, text, whose, loose):
    """What the year in a name says: SURE (this show's), WRONG (a namesake's, or
    no year this series began), None (no year, or nothing to learn from it).
    loose: a collection's title around a file whose own name is this show's."""
    m = _YEAR_AT.search(text[:140])
    first, last = show.root or show.start, show.start or show.root
    if not m or not first:
        return None
    year, until = int(m.group(1)), int(m.group(2) or 0)
    others = [_year(n) or 0 for n in show.twins]
    if until > year:                                  # "[2006-2021]": the series' whole run
        inside = year - 1 <= first <= until + 1
        return None if inside or loose else WRONG if _named_year(text, year) else None
    if first - 1 <= year <= last + 1 and not (others and min(abs(o - year) for o in others)
                                              < min(abs((show.start or 0) - year), abs(first - year))):
        return SURE
    if any(abs(o - year) <= 1 for o in others):
        return WRONG
    return WRONG if _named_year(text, year) and not loose else None


def _named_year(text, year):
    """Is `year` part of the show's name (right after it, before any other tags)?"""
    return bool(re.match(rf"^[^\[(]*?[\s(\[]{year}(?![\dpx])", text))


def _told_apart(show, r, texts):
    """For a show with a namesake: SURE or WRONG when the release's episode count
    or upload date says which of the two it is, else UNSURE."""
    counts = {n.get("episodes") for n in show.twins if n.get("episodes")}
    for text in texts:
        for n in re.findall(r"(?:~|-|–|из|of)\s*0*(\d{2,4})(?![\dpx])", text):
            if int(n) == show.episodes and int(n) not in counts:
                return SURE
            if int(n) in counts and int(n) != show.episodes:
                return WRONG
    when = r.get("year")                              # Nyaa's upload date
    if not when or not show.start:
        return UNSURE
    if when < show.start:
        return WRONG
    others = [*show.twins, *show.remakes]
    if all((_year(n) or 0) > when for n in others):
        return SURE                                   # the remake didn't exist yet
    airing = show.airing or when <= (show.end or show.start)
    return SURE if airing and all((_year(n, "endDate") or 9999) < show.start for n in others) else UNSURE


# ------------------------------------------------------------------ AnimeTosho's word

def _listed(aid, get):
    """The info hashes AnimeTosho files under an AniDB id; empty when it can't say."""
    from core import animetosho
    if aid not in _LISTED:
        found = animetosho._feed(f"aid={aid}", get)
        _LISTED[aid] = {str(r.get("info_hash") or "").lower() for r in found if isinstance(r, dict)}
    return _LISTED[aid]


def settle(show, releases, get):
    """Settle the unsure releases AnimeTosho knows: filed under this show's
    AniDB id they are it, under a namesake's they are not. One request a show,
    never one a release (it refuses that quickly); no answer changes nothing."""
    unsure = {(r.get("hash") or "").lower() for r in releases if r.get("sure") is False} - {""}
    if not unsure:
        return releases
    from core import seadex
    mine, theirs = set(), set()
    try:
        aid = seadex.anidb_of(show.id, get)
        mine = _listed(aid, get) if aid else set()
        if unsure - mine and mine:
            for n in show.twins[:2]:
                other = seadex.anidb_of(n["id"], get)
                theirs |= _listed(other, get) if other else set()
    except Exception as e:                            # unreachable, or too many requests
        _log.info("AnimeTosho couldn't settle %s: %s", show.id, type(e).__name__)
    out = []
    for r in releases:
        h = (r.get("hash") or "").lower()
        if r.get("sure") is False and h in theirs and h not in mine:
            continue
        out.append(dict(r, sure=True) if r.get("sure") is False and h in mine else r)
    return out


def judged(show, releases, ep, by_id=False):
    """The releases that can be this episode, each with "sure"."""
    out = []
    for r in releases:
        v = verdict(show, r, ep, by_id)
        if v != WRONG:
            out.append(dict(r, sure=v == SURE))
    return out
