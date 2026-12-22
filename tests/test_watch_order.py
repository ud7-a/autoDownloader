"""core/watch_order.py: a story's seasons, films and specials in the order to watch them."""
import json
import os
import tempfile
import unittest
from unittest import mock

from core import watch_order as wo


def entry(i, fmt="TV", year=2020, episodes=12, minutes=24, status="FINISHED"):
    return {"id": i, "type": "ANIME", "format": fmt, "status": status, "episodes": episodes, "duration": minutes,
            "title": {"romaji": f"Show {i}"}, "startDate": {"year": year, "month": 1, "day": 1}}


def web(entries, links):
    """fetch() over these entries. links: (from, to, relation), one way as AniList lists them."""
    by = {m["id"]: m for m in entries}

    def edges(i, deep):
        return {"edges": [{"relationType": k, "node": dict(by[b], relations=edges(b, deep - 1)) if deep else by[b]}
                          for a, b, k in links if a == i]}
    return lambda ids: [dict(by[i], relations=edges(i, 1)) for i in ids if i in by]


def both(a, b):
    return [(a, b, "SEQUEL"), (b, a, "PREQUEL")]


def ids(steps):
    return [[[m["id"] for m in v] for v in s["versions"]] for s in steps]


class OrderTests(unittest.TestCase):
    def order(self, start, entries, links):
        return wo.steps(*wo.story(start, web(entries, links)))

    def test_the_whole_story_from_any_part_of_it(self):
        shows = [entry(i, "MOVIE" if i == 3 else "TV", 2010 + i, 1 if i == 3 else 12) for i in range(1, 8)]
        links = [x for i in range(1, 7) for x in both(i, i + 1)]
        for start in (1, 4, 7):
            self.assertEqual([[[i]] for i in range(1, 8)], ids(self.order(start, shows, links)))

    def test_side_stories_music_and_recaps_are_left_out(self):
        shows = [entry(1), entry(2, year=2022), entry(3, "MOVIE", 2021, 1, 100), entry(4, "MOVIE", 2021, 1, 110),
                 entry(5, "MUSIC", 2021, 1, 4), entry(6, "MOVIE", 2023, 1, 111)]
        links = both(1, 2) + both(2, 5) + [(1, 3, "SIDE_STORY"), (1, 4, "SUMMARY"), (4, 2, "SEQUEL"), (2, 4, "PREQUEL"),
                                           (2, 6, "ALTERNATIVE"), (6, 1, "PREQUEL"), (1, 6, "SEQUEL")]
        # 6 tells 111 of season 2's 288 minutes again, and nothing goes on from it.
        self.assertEqual([[[1]], [[2]]], ids(self.order(1, shows, links)))

    def test_told_twice_is_one_step_with_the_newer_first(self):
        shows = [entry(1, year=2019), entry(2, "MOVIE", 2020, 1, 117), entry(3, year=2021, episodes=7), entry(4, year=2022)]
        links = both(1, 2) + both(1, 3) + both(2, 4) + both(3, 4) + [(2, 3, "ALTERNATIVE"), (3, 2, "ALTERNATIVE")]
        self.assertEqual([[[1]], [[3], [2]], [[4]]], ids(self.order(1, shows, links)))

    def test_a_series_told_again_as_two_films(self):
        shows = [entry(1, year=2011), entry(2, "MOVIE", 2012, 1, 130), entry(3, "MOVIE", 2013, 1, 109), entry(4, "MOVIE", 2014, 1, 116)]
        links = both(1, 4) + both(2, 3) + both(3, 4) + [(1, 2, "ALTERNATIVE"), (1, 3, "ALTERNATIVE")]
        self.assertEqual([[[2, 3], [1]], [[4]]], ids(self.order(4, shows, links)))

    def test_other_routes_with_their_own_sequels_are_steps_of_their_own(self):
        shows = [entry(i, year=2000 + i) for i in range(1, 5)]
        links = both(1, 2) + both(3, 4) + [(1, 3, "ALTERNATIVE"), (3, 1, "ALTERNATIVE")]
        nodes, found = wo.story(1, web(shows, links))
        more, others = wo.story(3, web(shows, links))
        self.assertEqual([[[1]], [[2]], [[3]], [[4]]], ids(wo.steps({**nodes, **more}, {**found, **others})))

    def test_what_came_out_later_and_happens_earlier_says_so(self):
        steps = self.order(1, [entry(1), entry(2, "MOVIE", 2021, 1, 105), entry(3, year=2023)], both(2, 1) + both(1, 3))
        self.assertEqual([[[1]], [[2]], [[3]]], ids(steps))
        self.assertEqual([None, 1, None], [s["before"] and s["before"]["id"] for s in steps])

    def test_the_answer_is_kept_a_day_and_used_when_anilist_is_down(self):
        asked, up = [], [True]
        real = web([entry(1), entry(2, year=2021)], both(1, 2))

        def fetch(wanted):
            asked.append(wanted)
            if not up[0]:
                raise wo.OrderError("down")
            return real(wanted)
        with tempfile.TemporaryDirectory() as d:
            first = wo.order(1, fetch, d, now=1000)
            count = len(asked)
            self.assertEqual(first, wo.order(1, fetch, d, now=1000 + wo.KEEP - 1))
            self.assertEqual(count, len(asked))
            up[0] = False
            self.assertEqual(first, wo.order(1, fetch, d, now=1000 + wo.KEEP + 1))
            with self.assertRaises(wo.OrderError):
                wo.order(2, fetch, d, now=1000)

    def test_after_a_part(self):
        steps = [{"versions": [[entry(1)]]}, {"versions": [[entry(2), entry(3)], [entry(4)]]}, {"versions": [[entry(5)]]}]
        self.assertEqual([[[3]], [[5]]], ids(wo.after(steps, 2)))
        self.assertEqual([[[5]]], ids(wo.after(steps, 4)))
        self.assertEqual([], wo.after(steps, 9))

    def test_where_each_step_stands(self):
        steps = [{"versions": [[entry(i, status="NOT_YET_RELEASED" if i == 6 else "FINISHED")]], "before": None}
                 for i in (1, 2, 3, 4, 5, 6)]
        steps[1]["versions"].append([entry(7, "MOVIE", 2020, 1)])
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "Three"))
            for ep in (3, 4):
                open(os.path.join(d, "Three", f"Three Ep{ep}.mkv"), "w").close()
            library = [
                {"url": "a", "parts": [{"anilist_id": 1, "max_ep": 12, "watched": list(range(1, 13))},
                                       {"anilist_id": 3, "profile": "Three", "max_ep": 12, "watched": [1, 2]}]},
                {"url": "film", "anilist_id": 7, "parts": [{"max_ep": 1, "watched": [1]}]}]
            said = wo.states(steps, library, d, running={4})
        self.assertEqual({1: "watched", 2: "get", 3: "going", 4: "busy", 5: "get", 6: "not_out", 7: "watched"},
                         {i: s["state"] for i, s in said.items()})
        self.assertEqual(("a", 1, 3, 2), tuple(said[3][k] for k in ("url", "part", "ep", "seen")))
        self.assertEqual([True, True, False], [wo.seen_step(s, said) for s in steps[:3]])
        self.assertEqual(2, wo.up_next(steps, said))
        # Season 3 started, the first two watched somewhere else: 3, not 1.
        only = {i: dict(s, state="get", seen=0) if i in (1, 2, 7) else s for i, s in said.items()}
        self.assertEqual(2, wo.up_next(steps, only))

    def test_marked_as_watched_without_being_in_the_library(self):
        from utils import watch_later as wl
        steps = [{"versions": [[entry(1)]]}, {"versions": [[entry(2)]]}, {"versions": [[entry(3, status="RELEASING")]]},
                 {"versions": [[entry(4)]]}]
        library = [{"url": "u", "anilist_id": 2, "parts": [{"max_ep": 12, "watched": [1]}]}]
        with tempfile.TemporaryDirectory() as d, mock.patch.object(wl, "FILE", os.path.join(d, "wl.json")):
            with open(wl.FILE, "w", encoding="utf-8") as f:
                json.dump({"entries": library}, f)
            self.assertEqual(set(), wl.seen_elsewhere())
            wl.mark_seen_elsewhere(1)
            wl.mark_seen_elsewhere(1)
            self.assertEqual({1}, wl.seen_elsewhere())
            said = wo.states(steps, library, d, elsewhere=wl.seen_elsewhere())
            # The Library counts its own (2), and one still airing (3) isn't over.
            self.assertEqual([("watched", False), ("get", None), ("get", None), ("get", True)],
                             [(said[i]["state"], said[i]["mark"]) for i in (1, 2, 3, 4)])
            self.assertEqual((True, 1), (wo.seen_step(steps[0], said), wo.up_next(steps, said)))
            wl.mark_seen_elsewhere(1, False)
            self.assertEqual(set(), wl.seen_elsewhere())
            self.assertEqual(1, len(wl.entries()))                   # the Library is as it was

    def test_an_airing_season_watched_so_far_is_up_to_date(self):
        airing = dict(entry(2, episodes=13, status="RELEASING"), nextAiringEpisode={"episode": 13, "airingAt": 9e9})
        steps = [{"versions": [[entry(1)]]}, {"versions": [[airing]]}]
        library = [{"url": "u", "anilist_id": 2, "parts": [{"max_ep": 12, "watched": list(range(1, 13))}]}]
        with tempfile.TemporaryDirectory() as d:
            said = wo.states(steps, library, d)
            self.assertEqual(("up_to_date", None), (said[2]["state"], wo.up_next(steps, said)))
            airing["nextAiringEpisode"] = {"episode": 14, "airingAt": 9e9}        # episode 13 is out
            said = wo.states(steps, library, d)
            self.assertEqual(("get", 1), (said[2]["state"], wo.up_next(steps, said)))

    def test_parts_of_a_site_page_without_ids(self):
        steps = [{"versions": [[entry(1, episodes=26)]]}, {"versions": [[entry(2, "MOVIE", 2020, 1)]]},
                 {"versions": [[entry(3, episodes=11)]]}]
        page = {"url": "u", "anilist_id": 1, "parts": [{"max_ep": 26, "watched": list(range(1, 27))},
                                                       {"max_ep": 11, "watched": list(range(1, 12))}]}
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(["watched", "get", "watched"], [s["state"] for s in wo.states(steps, [page], d).values()])
            page["parts"][1] = {"max_ep": 24, "watched": [1]}            # counted some other way: not guessed
            self.assertEqual(["watched", "get", "get"], [s["state"] for s in wo.states(steps, [page], d).values()])

    def test_words(self):
        for m, words in ((entry(1, episodes=26), "26 episodes"), (entry(1, episodes=None), "Series"),
                         (entry(1, "MOVIE", 2020, 1, 117), "Film, 1 h 57 min"), (entry(1, "MOVIE", 2020, 1, None), "Film"),
                         (entry(1, "OVA", 2020, 2), "Special, 2 episodes"), (entry(1, "SPECIAL", 2020, 1, 61), "Special, 1 h 1 min")):
            self.assertEqual(words, wo.kind_words(m))


if __name__ == "__main__":
    unittest.main()
