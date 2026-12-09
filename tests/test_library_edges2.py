"""Library tab, second pass (2026-12-09): what "Continue" plays across seasons,
and when an airing anime's episode list is read again."""

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")

URL = "https://witanime.site/anime/show/"


def part(profile, max_ep=12, watched=(), progress=None, template="https://witanime.site/episode/{x}/"):
    return {"profile": profile, "template": template, "max_ep": max_ep, "first_ep": 1,
            "watched": list(watched), "progress": dict(progress or {})}


class ContinueAcrossSeasonsTests(unittest.TestCase):
    def setUp(self):
        from utils import watch_later as wl
        self.wl = wl
        self.tmp = tempfile.mkdtemp(prefix="aed_lib2_")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def entry(self, parts, last=None):
        e = {"url": URL, "title": "Show", "status": self.wl.WATCHING, "parts": parts}
        if last:
            e["last_played"] = {"profile": last, "ep": 3, "ts": 1}
        return e

    def test_a_half_watched_episode_of_an_earlier_season_is_left_behind(self):
        # Season 1 Ep 5 stopped at 40%, then all of Season 2 so far: Continue
        # kept offering Season 1 Ep 5.
        e = self.entry([part("Show", watched=range(1, 5), progress={"5": 40.0}),
                        part("Show S2", watched=range(1, 4))], last="Show S2")
        self.assertEqual((1, 4), self.wl.next_episode(e, self.tmp)[:2])

    def test_it_still_comes_first_in_the_season_being_watched(self):
        e = self.entry([part("Show", watched=range(1, 5), progress={"5": 40.0}),
                        part("Show S2", watched=range(1, 4))], last="Show")       # rewatching S1
        self.assertEqual((0, 5, None, 40.0), self.wl.next_episode(e, self.tmp))

    def test_one_season_is_as_before(self):
        e = self.entry([part("Show", watched=range(1, 3), progress={"4": 55.0})], last="Show")
        self.assertEqual((0, 4, None, 55.0), self.wl.next_episode(e, self.tmp))
        e = self.entry([part("Show", watched=range(1, 3))])
        self.assertEqual((0, 3), self.wl.next_episode(e, self.tmp)[:2])

    def test_a_finished_season_goes_on_to_the_next(self):
        e = self.entry([part("Show", watched=range(1, 13)), part("Show S2")], last="Show")
        self.assertEqual((1, 1), self.wl.next_episode(e, self.tmp)[:2])


class AiringReadAgainTests(unittest.TestCase):
    def setUp(self):
        from utils import watch_later as wl
        from utils import anime_news
        self.wl = wl
        self.tmp = tempfile.mkdtemp(prefix="aed_lib2_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(wl, "FILE", os.path.join(self.tmp, "watch_later.json"))
        p.start()
        self.addCleanup(p.stop)
        self.shows = {}
        p = mock.patch.object(anime_news, "load", side_effect=lambda: {"shows": self.shows, "followed": []})
        p.start()
        self.addCleanup(p.stop)
        wl.add("Show", URL, "witanime.site")
        wl.set_parts(URL, [{"template": "https://witanime.site/episode/{x}/", "max_ep": 5, "first_ep": 1}])

    def airing(self, next_at, next_ep):
        self.shows = {URL: {"anilist_id": 10, "state": {"kind": "airing", "anilist_id": 10, "season_title": "Show",
                                                        "next_at": next_at, "next_ep": next_ep, "episodes": 12}}}

    def read_at(self, when, max_ep=5):
        self.wl.set_parts(URL, [{"template": "https://witanime.site/episode/{x}/", "max_ep": max_ep, "first_ep": 1}])
        self.wl.update(URL, parts_checked_at=when)

    def test_a_list_read_before_the_site_had_the_episode_is_read_again(self):
        # Ep 6 aired at 1000; the Library read the site's list at 1100, before
        # the site had it. It wasn't read again until Ep 7 aired, a week later.
        aired = 2_000_000_000
        self.read_at(aired + 100)
        self.airing(next_at=aired, next_ep=6)
        self.assertEqual([], self.wl.airing_due(now=aired + 600))                 # just read: not yet
        self.assertEqual([URL], self.wl.airing_due(now=aired + 4 * 3600))          # a few hours on
        # Anime news has moved on to Ep 7 (next week): Ep 6 is still missing.
        self.airing(next_at=aired + 7 * 86400, next_ep=7)
        self.assertEqual([URL], self.wl.airing_due(now=aired + 5 * 3600))

    def test_found_on_the_site_it_rests_until_the_next_episode(self):
        aired = 2_000_000_000
        self.read_at(aired + 4 * 3600, max_ep=6)
        self.airing(next_at=aired + 7 * 86400, next_ep=7)
        self.assertEqual([], self.wl.airing_due(now=aired + 10 * 3600))
        self.assertEqual([URL], self.wl.airing_due(now=aired + 7 * 86400 + 60))   # Ep 7 out


if __name__ == "__main__":
    unittest.main()
