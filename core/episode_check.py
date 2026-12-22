"""Is a downloaded episode really the anime and episode chosen? Three checks
behind core/right_show.py, which only reads a release's name:

  * title (before the download): the episode title in a release's file name
    ("... - 002 - Body of the Sanctioned") against the titles Kitsu lists. One
    that is another episode's rules the release out; the right one settles an
    unsure release (by_title).
  * picture (after it): 2 or 3 frames are looked up on trace.moe, which answers
    with the AniList id, the episode and the time each is from (look). Only the
    pictures are sent. Settings > Downloads turns it off.
  * length (after it): a video far shorter than the episode is a clip or a
    preview, unless the picture says otherwise.

A file is only called wrong on strong evidence: two frames from the same other
episode, as far apart there as in the file, and none from the right one. A recap
or a shot used twice never adds up to that. What trace.moe can't say yet (a new
episode, its 100 searches a day used up, no connection) keeps the episode and is
asked again later (recheck). A show is only checked with an AniList id of its
own: one matched by name could itself be the mistake.

Measured 2026-12-22 on 10 episodes of 3 airing shows: 29 of 30 frames found the
show and 28 the episode; every episode had at least 2 right frames.

APP_DIR/episode_checks.json keeps the episodes still to check and the releases
found wrong. No Qt here but the signal.
"""
import ctypes
import difflib
import json
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.request

from core import right_show, torrent
from utils.app_log import get as _get_log
from utils.config import APP_DIR, APP_VERSION, app_settings, config_lock

_log = _get_log(__name__)          # app.log (utils/app_log.py)

RIGHT, WRONG, UNKNOWN = "right", "wrong", "unknown"

SETTING = "picture_check"
STATE = os.path.join(APP_DIR, "episode_checks.json")
ASIDE = ".aed-set-aside"           # in the download folder: files found wrong, never deleted by the app

SEARCH_URL = "https://api.trace.moe/search?anilistInfo&cutBorders"
QUOTA_URL = "https://api.trace.moe/me"
SPOTS = (.33, .52, .70)            # of the episode: clear of the opening and the ending
ALIKE = .90                        # trace.moe's similarity below this says nothing
OTHER = .93                        # ... and to call it another show, at least this
CLOSE = .02                        # answers this near the best one count as much
DRIFT = 45                         # s: how far apart two frames' offsets may be in one episode
RESERVE = 20                       # searches a day kept for new episodes when a big download runs
FEW = 6                            # a run of more episodes than this samples a pack instead of checking all
SHORT = .4                         # of the listed length: too short to be the episode

HOUR, DAY = 3600, 86400
GIVE_UP = 14 * DAY
BAD_KEPT = 180 * DAY

_state_lock = threading.Lock()
_search_lock = threading.Lock()    # trace.moe takes one search at a time
_out_until = [0.0]                 # time.time() before which the day's searches are used up
_EPISODES = {}                     # (Kitsu id, page) -> {episode: (title, minutes)}


class Later(Exception):
    """The picture can't be looked up now; `wait`: seconds before trying again."""

    def __init__(self, why, wait=HOUR):
        super().__init__(why)
        self.wait = wait


def enabled():
    with config_lock:
        return bool(app_settings.get(SETTING, True))


# ------------------------------------------------------------------ Kitsu: titles and lengths

def _episodes(anilist_id, ep, get):
    """{episode: (title, minutes)} of the 20 episodes around `ep`; {} when unknown."""
    from core import torrentio
    kid = torrentio.kitsu_of(anilist_id, get)
    if not kid or ep < 1:
        return {}
    page = (ep - 1) // 20
    if (kid, page) not in _EPISODES:
        data = torrentio._json(get(f"https://kitsu.io/api/edge/anime/{kid}/episodes"
                                   f"?page[limit]=20&page[offset]={page * 20}"), "Kitsu")
        found = {}
        for e in data.get("data") or []:
            a = (e or {}).get("attributes") or {}
            if isinstance(a.get("number"), int):
                found[a["number"]] = (a.get("canonicalTitle") or "", a.get("length") or 0)
        _EPISODES[kid, page] = found
    return _EPISODES[kid, page]


_TAGS = re.compile(r"\b(?:\d{3,4}p|\d{3,4}x\d{3,4}|blu-?ray|bd(?:rip|remux)?|dvd(?:rip)?|web(?:-?dl|-?rip)?|remux|"
                   r"x26[45]|h ?26[45]|hevc|avc|av1|aac|flac|opus|dual|multi|amzn|nf|cr|hidive|dsnp|repack|v\d)\b.*$",
                   re.IGNORECASE)


def _words(text):
    return " ".join(re.findall(r"[^\W_]+", re.sub(r"['’`]", "", text or "").lower()))


def title_in(filename):
    """The episode title a file's name carries after the episode number, as plain
    words, or ""."""
    name = os.path.splitext(os.path.basename((filename or "").replace("\\", "/")))[0]
    if " " not in name:
        name = re.sub(r"[._]", " ", name)
    m = next((m for m in (rx.search(name) for rx in (right_show._SXE, right_show._NXN, right_show._NUMBER)) if m), None)
    if not m:
        return ""
    tail = re.split(r"[\[({【]", name[m.end():])[0]
    words = _words(_TAGS.sub("", tail))
    return words if len(words) >= 5 and re.search(r"[^\W\d]{4}", words) else ""


def _same(a, b):
    return bool(a and b) and difflib.SequenceMatcher(None, a, b).ratio() >= .87


def by_title(names, season, ep, releases, get=None):
    """The releases without those whose file name carries another episode's title;
    an unsure one with this episode's title is sure. No title, or one Kitsu words
    differently, changes nothing."""
    told = {id(r): title_in(r.get("filename") or r.get("title")) for r in releases}
    if not any(told.values()):
        return releases
    show = right_show.show_of(names, season, get)
    if show is None:
        return releases
    get = get or torrent._get
    try:
        listed = {n: _words(t) for n, (t, _m) in _episodes(show.id, ep, get).items()}
        # A remake's episode of the same number: only asked where it matters.
        others = [_words(_episodes(n["id"], ep, get).get(ep, ("", 0))[0]) for n in show.twins[:2]
                  ] if any(told[id(r)] and r.get("sure") is False for r in releases) else []
    except Exception as e:                            # unreachable, or laid out differently
        _log.info("Kitsu couldn't tell the episode titles of %s: %s", show.id, type(e).__name__)
        return releases
    mine, out = listed.get(ep, ""), []
    for r in releases:
        title = told[id(r)]
        if title and _same(title, mine):
            alone = len(others) == len(show.twins) and all(others) and not any(_same(title, o) for o in others)
            out.append(dict(r, sure=True) if r.get("sure") is False and (alone or not show.twins) else r)
        elif title and mine and (any(_same(title, t) for n, t in listed.items() if n != ep)
                                 or (r.get("sure") is False and any(_same(title, o) for o in others))):
            _log.info("Left out for its episode title (Ep %s wanted): %s", ep, r.get("filename") or r.get("title"))
        else:
            out.append(r)
    return out


# ------------------------------------------------------------------ frames

def grab(video, at, folder):
    """A 640 px wide JPEG of the picture `at` seconds in, without subtitles, by
    mpv.net's libmpv (as utils/intro_detect.py decodes sound). Its path."""
    from utils import intro_detect
    dll = intro_detect.find_libmpv()
    if not dll:
        raise Later("mpv.net isn't installed", DAY)
    lib = intro_detect._load(dll)
    out = tempfile.mkdtemp(dir=folder)
    h = lib.mpv_create()
    if not h:
        raise Later("the picture couldn't be read")
    try:
        for k, v in {"vo": "image", "vo-image-format": "jpg", "vo-image-outdir": out, "vo-image-jpeg-quality": "85",
                     "frames": "1", "start": f"{at:.2f}", "aid": "no", "sid": "no", "hwdec": "no",
                     "vf": "scale=640:-2", "terminal": "no", "msg-level": "all=no", "idle": "no",
                     "load-scripts": "no", "ytdl": "no", "config": "no"}.items():
            lib.mpv_set_option_string(h, k.encode(), v.encode("utf-8"))
        if lib.mpv_initialize(h) < 0:
            raise Later("the picture couldn't be read")
        lib.mpv_command(h, (ctypes.c_char_p * 3)(b"loadfile", video.encode("utf-8"), None))
        end = time.monotonic() + 40
        while time.monotonic() < end:
            if lib.mpv_wait_event(h, 1.0).contents.event_id in (intro_detect._MPV_EVENT_SHUTDOWN,
                                                                intro_detect._MPV_EVENT_END_FILE):
                break
    finally:
        lib.mpv_terminate_destroy(h)
    made = sorted(os.listdir(out))
    if not made:
        raise Later("the picture couldn't be read")
    return os.path.join(out, made[0])


def telling(picture):
    """Is there enough in the picture to recognize? Not a black, white or flat one."""
    from PIL import Image
    with Image.open(picture) as im:
        grey = im.convert("L").resize((64, 36))
        seen = grey.histogram()
    count = sum(seen)
    mean = sum(i * n for i, n in enumerate(seen)) / count
    spread = (sum(n * (i - mean) ** 2 for i, n in enumerate(seen)) / count) ** .5
    return 25 <= mean <= 235 and spread >= 18


# ------------------------------------------------------------------ trace.moe

def _open(url, data=None):
    headers = {"User-Agent": f"AutoEpisodesDownloader/{APP_VERSION}"}
    if data is not None:
        headers["Content-Type"] = "image/jpeg"
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=30) as resp:
        return json.loads(resp.read())


def _search(picture):
    """trace.moe's answers for a picture file, the likeliest first. Raises Later."""
    if time.time() < _out_until[0]:
        raise Later("today's searches are used up", _out_until[0] - time.time())
    with open(picture, "rb") as f:
        data = f.read()
    for last in (False, True):
        try:
            with _search_lock:
                found = _open(SEARCH_URL, data).get("result")
            return [r for r in found or [] if isinstance(r, dict)]
        except urllib.error.HTTPError as e:
            try:
                said = e.read().decode("utf-8", "replace").lower()
            except OSError:
                said = ""
            if e.code == 402 and "concurren" not in said:
                _out_until[0] = time.time() + HOUR
                raise Later("today's searches are used up") from e
            if last or e.code not in (402, 429, 503):
                raise Later(f"trace.moe answered with an error ({e.code})") from e
        except (urllib.error.URLError, OSError, ValueError, AttributeError) as e:
            raise Later(f"trace.moe couldn't be reached ({type(e).__name__})") from e
        time.sleep(2)
    return []


def searches_left():
    """How many of the day's searches are left, or None when it can't be told."""
    try:
        me = _open(QUOTA_URL)
        return int(me["quota"]) - int(me["quotaUsed"])
    except Exception:
        return None


# ------------------------------------------------------------------ what the frames say

def _numbers(value):
    """The episode numbers in trace.moe's "episode": 13, "13", "1-2", [1, 2]."""
    if isinstance(value, bool) or value is None:
        return set()
    if isinstance(value, (int, float)):
        return {int(value)}
    if isinstance(value, (list, tuple)):
        return set().union(*map(_numbers, value)) if value else set()
    return {int(n) for n in re.findall(r"\d+", str(value))}


def _own_numbers(show, numbers):
    """The show's own episodes these numbers can mean, however they're counted:
    Black Clover's 179 is the 2nd season's Ep 9."""
    before = {0, show.offset} | ({show.total} if show.counted else set())
    return {n - b for n in numbers for b in before if show.episodes and 1 <= n - b <= show.episodes}


def _is_it(show, ep, anilist_id, numbers):
    """Is an answer this show's episode? True, False, or None when its number
    can be read either way."""
    running = {show.offset + ep, show.total + ep if show.counted else ep}
    if anilist_id == show.id:
        if ep in numbers:
            return True
        if not numbers:
            return None
        # Counted on from the season's first half, or the series' first episode.
        if numbers & running:
            return True if show.episodes and min(numbers & running) > show.episodes else None
        return False if _own_numbers(show, numbers) else None
    # Its files may be listed under the season (or half) before it.
    for node, _season, _offset in show.before:
        if node.get("id") == anilist_id and numbers & running:
            return True if node.get("episodes") and min(numbers & running) > node["episodes"] else False
    return False


def vote(show, ep, at, answers):
    """What one frame says: ("right",), ("other", AniList id, episode, offset,
    title) or None."""
    good = [r for r in answers if (r.get("similarity") or 0) >= ALIKE]
    if not good:
        return None
    top = max(r["similarity"] for r in good)
    read = []
    for r in good:
        if r["similarity"] < top - CLOSE:
            continue
        info = r.get("anilist")
        aid = info.get("id") if isinstance(info, dict) else info
        numbers = _numbers(r.get("episode"))
        read.append((_is_it(show, ep, aid, numbers), aid, numbers, r))
    if any(k[0] for k in read):
        return (RIGHT,)
    if top < OTHER or any(k[0] is None for k in read):
        return None
    _no, aid, numbers, r = max(read, key=lambda k: k[3]["similarity"])
    info = r.get("anilist")
    names = (info.get("title") or {}) if isinstance(info, dict) else {}
    if aid == show.id:
        numbers = _own_numbers(show, numbers) or numbers
    return ("other", aid, min(numbers) if numbers else None, at - (r.get("from") or 0),
            names.get("romaji") or names.get("english") or "")


def judge(votes):
    """(RIGHT, WRONG or UNKNOWN, the other vote it matched) from the frames' votes."""
    right = sum(1 for v in votes if v and v[0] == RIGHT)
    others = [v for v in votes if v and v[0] == "other"]
    if right:
        return (RIGHT if right >= 2 or (len(votes) >= len(SPOTS) and not others) else UNKNOWN), None
    for i, a in enumerate(others):
        for b in others[i + 1:]:
            if a[1:3] == b[1:3] and abs(a[3] - b[3]) <= DRIFT:
                return WRONG, a
    return UNKNOWN, None


def look(video, show, ep, length, grabber=None, search=None):
    """(verdict, why) of the picture. Raises Later."""
    folder = tempfile.mkdtemp(prefix="aed_check_")
    votes = []
    try:
        for spot in SPOTS:
            picture = None
            for shift in (0, 7, 14, -9):               # past a black or empty picture
                at = length * spot + shift
                picture = (grabber or grab)(video, at, folder)
                if telling(picture):
                    break
                picture = None
            if picture is None:
                votes.append(None)
                continue
            votes.append(vote(show, ep, at, (search or _search)(picture)))
            if sum(1 for v in votes if v and v[0] == RIGHT) >= 2:
                break
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    verdict, other = judge(votes)
    _log.info("Picture check, %s Ep %s: %s %s", show.id, ep, verdict, votes)
    if other is None:
        return verdict, ""
    what = other[4] or f"AniList {other[1]}"
    return verdict, f"the picture is from {what}" + (f" Ep {other[2]}" if other[2] else "")


# ------------------------------------------------------------------ one downloaded file

class Found:
    """The verdict on a file; `why` in words; `later`: seconds until it can be
    checked again (None: nothing more to ask)."""

    def __init__(self, verdict, why="", later=None):
        self.verdict, self.why, self.later = verdict, why, later


def _minutes(show, ep, get):
    """The shortest length AniList and Kitsu list for the episode, or None."""
    try:
        kitsu = _episodes(show.id, ep, get).get(ep, ("", 0))[1]
    except Exception:
        kitsu = 0
    return min([m for m in (kitsu, show.minutes) if m], default=None)


def check(video, names, season, ep, get=None, picture=True, reserve=0):
    """Found, for a downloaded file. picture: False leaves the picture check out
    (off, or this pack was sampled already) unless the length is odd. reserve:
    searches to leave for others today."""
    from utils.library_scan import video_duration
    if not right_show.id_of(names):
        return Found(UNKNOWN)
    show = right_show.show_of(names, season, get)
    if show is None:
        return Found(UNKNOWN, later=HOUR if right_show.unproven(names, season, get) else None)
    if show.episodes and ep > show.episodes:           # numbered some other way than AniList does
        return Found(UNKNOWN)
    length = video_duration(video)
    listed = _minutes(show, ep, get or torrent._get)
    short = bool(length and listed and length / 60 < SHORT * listed)
    why = f"it's only {max(1, round(length / 60))} min long, not {listed}" if short else ""
    if not length or not enabled() or not (picture or short):
        return Found(WRONG if short else UNKNOWN, why)
    try:
        if reserve:
            left = searches_left()
            if left is not None and left < reserve + len(SPOTS):
                raise Later("the rest of today's searches are kept for new episodes")
        verdict, seen = look(video, show, ep, length)
    except Later as e:
        _log.info("Ep %s of %s isn't checked yet: %s", ep, show.id, e)
        return Found(WRONG if short else UNKNOWN, why, None if short else e.wait)
    if verdict == UNKNOWN:                             # not in trace.moe yet, most likely
        return Found(WRONG if short else UNKNOWN, why, None if short else 12 * HOUR)
    return Found(verdict, seen)


class Plan:
    """Which episodes of a run get the picture check: all in a small one. In a
    bigger one a season pack is sampled -- the first episode taken from it, the
    run's middle one and its last -- until one of its files is wrong: then the
    rest are checked too."""

    def __init__(self, episodes):
        eps = sorted(set(episodes))
        self.big = len(eps) > FEW
        self.marks = {eps[len(eps) // 2], eps[-1]} if eps else set()
        self.good, self.bad, self.skipped = set(), set(), {}

    def wants(self, ep, release):
        pack = release.get("hash") or ""
        return not (self.big and pack in self.good and pack not in self.bad and ep not in self.marks)

    def note(self, ep, release, looked, verdict):
        """Returns the episodes skipped before that must be checked after all."""
        pack = release.get("hash") or ""
        if verdict == WRONG:
            self.bad.add(pack)
            return self.skipped.pop(pack, [])
        if not looked:
            self.skipped.setdefault(pack, []).append(ep)
        elif verdict == RIGHT and pack:
            self.good.add(pack)
        return []


def set_aside(download_dir, profile, video, get_name=None):
    """Move a wrong file out of the way, under its own name; where it went.
    Raises OSError when it can't be moved."""
    from utils.naming import safe_folder_name
    folder = os.path.join(download_dir, ASIDE, safe_folder_name(profile))
    os.makedirs(folder, exist_ok=True)
    stem, ext = os.path.splitext(os.path.basename(get_name or video))
    target, n = os.path.join(folder, stem + ext), 2
    while os.path.exists(target):
        target, n = os.path.join(folder, f"{stem} ({n}){ext}"), n + 1
    os.replace(video, target)
    return target


# ------------------------------------------------------------------ still to check, and known wrong

def _load():
    try:
        with open(STATE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    for part in ("waiting", "wrong"):
        if not isinstance(data.get(part), dict):
            data[part] = {}
    return data


def _change(edit):
    with _state_lock:
        data = _load()
        edit(data)
        try:
            os.makedirs(os.path.dirname(STATE), exist_ok=True)
            with open(STATE + ".tmp", "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(STATE + ".tmp", STATE)
        except OSError as e:
            _log.info("Couldn't keep which episodes are still to check: %s", e)


def _key(profile, ep):
    return f"{profile}|{int(ep)}"


def wait_for(profile, ep, path, release=None, wait=0, now=None):
    """Check this Library episode's picture later."""
    now = time.time() if now is None else now
    record = {"profile": profile, "ep": int(ep), "path": path, "since": int(now), "next": int(now + wait),
              "hash": (release or {}).get("hash") or "", "doubt": bool((release or {}).get("sure") is False)}
    _change(lambda d: d["waiting"].__setitem__(_key(profile, ep), record))


def wait_for_site(profile, episodes, folder):
    """The website's episodes just downloaded into `folder`, to check later. Only
    of a show with an AniList id of its own."""
    from utils.watch_later import episode_files
    if not enabled() or not episodes or not right_show.id_of(torrent.show_names(profile)[0]):
        return
    files = episode_files(folder)
    for ep in episodes:
        if ep in files:
            wait_for(profile, ep, files[ep])


def forget(profile, ep):
    """The episode was just checked (or replaced): nothing is waiting for it."""
    if _key(profile, ep) in _load()["waiting"]:
        _change(lambda d: d["waiting"].pop(_key(profile, ep), None))


def waiting():
    """How many episodes are still to check."""
    return len(_load()["waiting"])


def mark_wrong(profile, ep, release_hash, now=None):
    """Never take this release for this episode again."""
    if not release_hash:
        return
    now = int(time.time() if now is None else now)

    def edit(d):
        d["wrong"] = {k: {h: t for h, t in v.items() if now - t < BAD_KEPT} for k, v in d["wrong"].items()}
        d["wrong"].setdefault(_key(profile, ep), {})[release_hash.lower()] = now
    _change(edit)


def known_wrong(profile, ep):
    """The info hashes of releases found wrong for this episode."""
    return list(_load()["wrong"].get(_key(profile, ep)) or {})


def recheck(stop=lambda: False, now=None, get=None):
    """Check the waiting episodes that are due, doubtful ones first. Returns the
    records found wrong ({"profile", "ep", "why", "path"}): they stay in the
    Library, for the user to decide."""
    if not enabled():
        return []
    now, out = time.time() if now is None else now, []
    due = sorted((r for r in _load()["waiting"].values() if (r.get("next") or 0) <= now),
                 key=lambda r: (not r.get("doubt"), r.get("since") or 0))
    for r in due:
        if stop():
            break
        profile, ep, path = r["profile"], r["ep"], r.get("path") or ""
        key = _key(profile, ep)
        if not os.path.isfile(path):                   # renamed or moved by the app, or deleted
            from utils.watch_later import episode_files
            path = episode_files(os.path.dirname(path)).get(ep, "")
        if not path or now - (r.get("since") or 0) > GIVE_UP:
            _change(lambda d, k=key: d["waiting"].pop(k, None))
            continue
        names, season = torrent.show_names(profile)
        found = check(path, names, season, ep, get, reserve=RESERVE)
        if found.later is not None:
            _change(lambda d, k=key, w=found.later: d["waiting"].get(k, {}).update(next=int(now + w)))
            if time.time() < _out_until[0]:
                break                                  # no searches left: the others wait too
            continue
        _change(lambda d, k=key: d["waiting"].pop(k, None))
        if found.verdict == WRONG:
            mark_wrong(profile, ep, r.get("hash"), now)
            out.append({"profile": profile, "ep": ep, "why": found.why, "path": path})
    return out


_stop = threading.Event()
_thread = [None]


def start():
    """recheck() in the background; each wrong episode is told with
    signals.episode_doubted. True when it was started."""
    if (_thread[0] is not None and _thread[0].is_alive()) or not enabled() or not waiting():
        return False
    _stop.clear()

    def run():
        from core.signals import signals
        try:
            for r in recheck(_stop.is_set):
                signals.episode_doubted.emit(dict(r, aside=False))
        except Exception:
            _log.exception("Checking the downloaded episodes failed")
    _thread[0] = threading.Thread(target=run, daemon=True, name="episode-check")
    _thread[0].start()
    return True


def stop(wait=1.5):
    _stop.set()
    if _thread[0] is not None:
        _thread[0].join(wait)
