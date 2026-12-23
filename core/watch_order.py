"""The order to watch an anime in: its seasons, and the films and specials that
are part of the same story.

AniList links what continues a story as SEQUEL / PREQUEL, whatever its format:
Demon Slayer's Mugen Train, Jujutsu Kaisen 0, Chainsaw Man's Reze. One Piece's
and My Hero Academia's films are SIDE_STORY, and aren't followed; nor are
spin-offs, crossovers and promotional shorts. Of what is reached (story):

  * a retelling of what is in the order already (SUMMARY: Made in Abyss' first
    two films, Overlord's) is left out;
  * one story told twice (ALTERNATIVE, and the story goes on from both the same
    way: Mugen Train, the film and the seven episodes) is one step with a choice,
    the newer version first. One that tells less than half of it is a recap, and
    left out: Jujutsu Kaisen's Hidden Inventory film is 5 of season 2's 23;
  * the order is the one they came out in, which is the one they were made to be
    watched in. What happens earlier says so ("before": Jujutsu Kaisen 0 came
    after season 1 and takes place before it).

Pure logic; the AniList answers are handed in (`fetch`), so it is unit-testable.
"""

import json
import os
import time

from utils.app_log import get as _get_log
from utils.config import APP_DIR

_log = _get_log(__name__)

FOLDER = os.path.join(APP_DIR, "shows")
KEEP = 24 * 3600                   # s an answer is used before AniList is asked again
ROUNDS, MOST = 6, 50               # requests a story may take, entries it may have
STORY = ("SEQUEL", "PREQUEL")
SERIES = ("TV", "TV_SHORT", "ONA")

_FIELDS = ("id type format status episodes duration title { romaji english } synonyms "
           "startDate { year month day } nextAiringEpisode { episode airingAt } "
           "coverImage { extraLarge large } ")
QUERY = ("query ($ids: [Int]) { Page(perPage: 50) { media(id_in: $ids, type: ANIME) { " + _FIELDS
         + "relations { edges { relationType(version: 2) node { " + _FIELDS
         + "relations { edges { relationType(version: 2) node { id type format } } } } } } } } }")


class OrderError(Exception):
    """AniList couldn't be asked."""


def _ask(ids):
    from utils import anime_news
    try:
        return anime_news.post(QUERY, {"ids": list(ids)}).get("Page", {}).get("media") or []
    except anime_news.NewsError as e:
        raise OrderError(str(e)) from e


def _start(m):
    return tuple((m.get("startDate") or {}).get(k) or 9999 for k in ("year", "month", "day"))


def story(anilist_id, fetch=_ask):
    """({id: entry}, {(from, to): relation}) of everything SEQUEL / PREQUEL leads
    to from this entry, and how they are related."""
    nodes, links, asked, want = {}, {}, set(), {int(anilist_id)}
    for _round in range(ROUNDS):
        if not want or len(nodes) >= MOST:
            break
        asked |= want
        found = fetch(sorted(want))
        if not found and not nodes:
            raise OrderError("AniList doesn't have this show anymore.")
        for m in found:
            nodes[m["id"]] = m
            for kind, n in _edges(m):
                links[m["id"], n["id"]] = kind
                if kind not in STORY or n.get("format") == "MUSIC":
                    continue
                nodes.setdefault(n["id"], n)
                if "relations" not in n and n["id"] not in asked:
                    want.add(n["id"])
                for deeper, x in _edges(n):
                    links[n["id"], x["id"]] = deeper
                    if deeper in STORY and x.get("format") != "MUSIC" and x["id"] not in asked:
                        want.add(x["id"])
        # What was reached without its own links is asked about next.
        want = {i for i in want if i not in asked}
    return nodes, links


def _edges(m):
    for e in (m.get("relations") or {}).get("edges") or []:
        n = (e or {}).get("node") or {}
        if n.get("id") and n.get("type", "ANIME") == "ANIME":
            yield e.get("relationType"), n


def _minutes(entries):
    """How long these are together; 0 when AniList doesn't say."""
    each = [(m.get("duration") or 0) * (m.get("episodes") or 0) for m in entries]
    return sum(each) if all(each) else 0


def _less(some, whole):
    return bool(some) and some < whole / 2


def steps(nodes, links):
    """[{"versions": [[entry, ...], ...], "before": entry or None}] in the order
    to watch. A version is mostly one entry; Madoka's series was retold as two
    films, which are one version together. The newest version is first."""
    def linked(a, b, kind):
        return links.get((a, b)) == kind

    def retells(i):
        return any(linked(j, i, "SUMMARY") for j in nodes)
    kept = {i: m for i, m in nodes.items() if not retells(i)}

    leads = {i: {b for (a, b), kind in links.items() if a == i and kind == "SEQUEL" and b in kept}
             | {a for (a, b), kind in links.items() if b == i and kind == "PREQUEL" and a in kept} for i in kept}

    def later_than(i):
        seen, stack = set(), [i]
        while stack:
            for j in leads[stack.pop()] - seen:
                seen.add(j)
                stack.append(j)
        return seen
    follows = {i: later_than(i) for i in kept}
    # The same day, or no date yet (Infinity Castle 2 and 3): what more follows from is first.
    order = sorted(kept, key=lambda i: (_start(kept[i]), -len(follows[i]), i))

    def again(a, b):
        return linked(a, b, "ALTERNATIVE") or linked(b, a, "ALTERNATIVE")

    def same(a, b):
        # Fate/stay night's routes are alternatives too, each with a sequel of its own.
        return again(a, b) and (bool(follows[a] & follows[b]) or not follows[a] and not follows[b])
    for i in [i for i in order if not follows[i]]:       # a recap nothing goes on from
        if any(again(i, j) and _less(_minutes([kept[i]]), _minutes([kept[j]])) for j in order if j != i):
            order.remove(i)
    out, used = [], set()
    for i in order:
        if i in used:
            continue
        group, grown = [i], True
        while grown:                                     # everything that tells this again
            grown = [j for j in order if j not in used and j not in group and any(same(j, g) for g in group)]
            group += grown
        used.update(group)
        versions = []
        for j in sorted(group, key=order.index):
            home = next((v for v in versions if not any(same(j, k) for k in v)), None)
            if home is None:
                versions.append([j])
            else:
                home.append(j)
        most = max(_minutes([kept[j] for j in v]) for v in versions)
        versions = [v for v in versions if not _less(_minutes([kept[j] for j in v]), most)]
        versions.sort(key=lambda v: (all(is_out(kept[j]) for j in v), _start(kept[v[-1]])), reverse=True)
        out.append({"versions": [[kept[j] for j in v] for v in versions], "ids": set(group)})
    at = {j: n for n, s in enumerate(out) for j in s["ids"]}
    for n, s in enumerate(out):
        # It came out after what it leads to.
        later = [b for (a, b), kind in links.items() if kind == "SEQUEL" and a in s["ids"] and at.get(b, n) < n]
        later += [a for (a, b), kind in links.items() if kind == "PREQUEL" and b in s["ids"] and at.get(a, n) < n]
        s["before"] = min((kept[b] for b in later), key=_start, default=None)
    return [{"versions": s["versions"], "before": s["before"]} for s in out]


def order(anilist_id, fetch=_ask, folder=None, now=None):
    """steps() for the show an AniList id is of. The answer is kept a day, and
    used after that when AniList can't be reached. Raises OrderError."""
    folder, now = folder or FOLDER, time.time() if now is None else now
    path = os.path.join(folder, f"order-{int(anilist_id)}.json")
    kept = None
    try:
        with open(path, encoding="utf-8") as f:
            kept = json.load(f)
        if 0 <= now - kept["at"] < KEEP:
            return kept["steps"]
    except (OSError, ValueError, KeyError, TypeError):
        kept = None
    try:
        found = steps(*story(anilist_id, fetch))
    except OrderError:
        if kept:
            return kept["steps"]
        raise
    try:
        os.makedirs(folder, exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"at": now, "steps": found}, f, ensure_ascii=False)
        os.replace(path + ".tmp", path)
    except OSError as e:
        _log.info("Couldn't keep the watch order of %s: %s", anilist_id, e)
    return found


# ------------------------------------------------------------------ words

def kind_words(m):
    """"26 episodes", "Film, 1 h 57 min", "Special, 2 episodes"."""
    minutes, count = m.get("duration") or 0, m.get("episodes") or 0
    length = ""
    if minutes:
        length = f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 and minutes % 60 else (
            f"{minutes // 60} h" if minutes >= 60 else f"{minutes} min")
    episodes = f"{count} episode{'s' if count != 1 else ''}" if count else ""
    if m.get("format") == "MOVIE":
        return ", ".join(x for x in ("Film", length if count <= 1 else episodes) if x)
    if m.get("format") in SERIES and count != 1:
        return episodes or "Series"
    return ", ".join(x for x in ("Special", episodes if count > 1 else length) if x)


def is_out(m):
    return m.get("status") not in ("NOT_YET_RELEASED", "CANCELLED")


def after(steps_, anilist_id):
    """The steps after an AniList id ([] when it isn't in the order). The rest of
    its own version comes first: Madoka's second film after the first."""
    for n, s in enumerate(steps_):
        for v in s["versions"]:
            at = next((i for i, m in enumerate(v) if m["id"] == anilist_id), None)
            if at is not None:
                return [{"versions": [[m]], "before": None} for m in v[at + 1:]] + steps_[n + 1:]
    return []


# ------------------------------------------------------------------ yours

def find_id(entry, record=None, media_of=None, by_name=None):
    """The AniList id of a Library or Watchlist entry: its own, the one its Anime
    news record leads to, or the one its title is matched to. None when nobody
    can say. Raises OrderError when AniList couldn't be asked."""
    from core import next_season, seadex, torrent
    from core.schedule import season_number
    from utils import anime_news
    found = next_season.own_id(entry)
    if found:
        return found
    title = (entry or {}).get("title") or ""
    try:
        found = next_season.finished_id(entry, record, media_of or anime_news.media)
        return found or (by_name or (lambda t, n: seadex.anilist_id([t], n)))(title, season_number(title) or 1)
    except (anime_news.NewsError, torrent.TorrentError) as e:
        raise OrderError(str(e)) from e


def _parts(library, steps_):
    """{AniList id: (entry, part index)} of what the Library holds. A site page
    whose parts carry no id: its Nth part is the Nth series, when both have as
    many episodes."""
    from core.anilist_search import anilist_of
    from core.next_season import _int
    from utils import watch_later as wl
    series = [m for s in steps_ for m in s["versions"][-1] if m.get("format") in SERIES]
    out = {}
    for e in library or ():
        parts = e.get("parts") or []
        own = anilist_of(e)
        for i, p in enumerate(parts):
            aid = _int(p.get("anilist_id")) or (own if len(parts) == 1 else None)
            if not aid and own in {m["id"] for m in series} and i < len(series):
                count = len(wl._total_eps(p))
                aid = series[i]["id"] if count and count == series[i].get("episodes") else None
            if aid:
                out.setdefault(aid, (e, i))
        if own and not parts:
            out.setdefault(own, (e, None))
    return out


WATCHED, GOING, READY, BUSY, NOT_OUT, GET = "watched", "going", "ready", "busy", "not_out", "get"
UP_TO_DATE = "up_to_date"          # still airing, everything out so far watched


def states(steps_, library, download_dir, running=(), elsewhere=()):
    """{AniList id: {"state", "url", "part", "ep", "seen", "mark"}} for every entry
    of the order. running: the AniList ids downloading now; elsewhere: the ones
    marked as watched by hand (watch_later.seen_elsewhere).
    mark: True when it can be marked so -- all of it is out, and it isn't in the
    Library, which counts its own episodes; False when it was, so the mark can be
    taken off; None for the rest."""
    from core.next_season import episodes_out
    from utils import watch_later as wl
    have, out = _parts(library, steps_), {}
    for m in (m for s in steps_ for v in s["versions"] for m in v):
        entry, i = have.get(m["id"], (None, None))
        said = {"state": GET if is_out(m) else NOT_OUT, "url": (entry or {}).get("url"), "part": i, "ep": None, "seen": 0,
                "mark": None}
        if entry is not None and i is not None:
            part = entry["parts"][i]
            seen = {ep for ep in part.get("watched") or []}
            total = m.get("episodes") or len(wl._known_eps(part))
            said["seen"] = len(seen)
            nxt = wl.next_episode({"parts": [part]}, download_dir)
            if seen and total and len(seen) >= total:
                said["state"] = WATCHED
            elif nxt and nxt[2]:
                said.update(state=GOING if seen or nxt[3] else READY, ep=nxt[1])
            elif seen and m.get("status") == "RELEASING" and len(seen) >= (episodes_out(m) or total or 0) > 0:
                said["state"] = UP_TO_DATE
        if m["id"] in running and said["state"] != WATCHED:
            said["state"] = BUSY
        elif m["id"] in elsewhere and said["state"] != WATCHED:
            said.update(state=WATCHED, mark=False)
        elif said["state"] == GET and i is None and m.get("status") == "FINISHED":
            said["mark"] = True
        out[m["id"]] = said
    return out


def seen_step(step, said):
    """Is this step done: every entry of one of its versions watched?"""
    return any(all(said[m["id"]]["state"] == WATCHED for m in v) for v in step["versions"])


def is_season(m):
    """A season of the story, and not a film, a special or a one-episode ONA."""
    return m.get("format") in SERIES and m.get("episodes") != 1


def skipped(steps_, said, anilist_id, have=(), own=None):
    """The seasons before this one that weren't watched, the first to watch first:
    [[entry, ...]], one version of each. [] when there are none, when AniList's
    order doesn't have it, or when the user is on an earlier season already: in
    the Library, begun, downloading, or in `have` (AniList ids followed or in the
    Downloader). own: the Library entry this season was just added as, which lists
    the earlier ones too without saying they were wanted. It stops at the last season watched: the ones before that were
    seen somewhere else, most likely (as up_next). Films don't count."""
    at = next((n for n, s in enumerate(steps_) for v in s["versions"] for m in v if m["id"] == anilist_id), 0)
    out = []
    for s in reversed(steps_[:at]):
        version = next((v for v in s["versions"] if is_season(v[0]) and is_out(v[0])), None)
        if version is None:
            continue
        if seen_step(s, said):
            break
        for m in (m for v in s["versions"] for m in v):
            its = said[m["id"]]
            if (its["state"] not in (GET, NOT_OUT) or its["url"] and its["url"] != own or its["seen"]
                    or m["id"] in have):
                return []
        out.insert(0, version)
    return out


def up_next(steps_, said):
    """The index of the step to watch next, or None: the first one not watched
    after the last that was started. Someone on season 3 watched the first two
    somewhere else, most likely."""
    def started(s):
        return any(said[m["id"]]["state"] in (WATCHED, GOING, UP_TO_DATE) or said[m["id"]]["seen"] for v in s["versions"] for m in v)
    last = max((n for n, s in enumerate(steps_) if started(s)), default=0)
    return next((n for n, s in enumerate(steps_) if n >= last and not seen_step(s, said)
                 and any(is_out(m) and said[m["id"]]["state"] != UP_TO_DATE for v in s["versions"] for m in v)), None)
