"""After a season is finished (core/next_season.py, ui/next_season.py): the
Library marking an anime finished, finding its next season on AniList (out,
announced, none, a film in between, already got), pinning it on Anime news
until a season is out, and what the app does with each answer. No test reaches
AniList: every request goes to the fakes below.

Run with: py -m unittest discover -s tests
"""

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")


def node(id, fmt="TV", status="FINISHED", start=(2020, 1, 1), title=None):
    return {"id": id, "type": "ANIME", "format": fmt, "status": status,
            "title": {"romaji": title or f"Show {id}", "english": None},
            "startDate": dict(zip(("year", "month", "day"), start))}


def media(id, sequels=(), fmt="TV", status="FINISHED", episodes=12, next_ep=None, prequels=(), title=None,
          start=(2020, 1, 1)):
    out = node(id, fmt, status, start, title)
    out.update(episodes=episodes, nextAiringEpisode={"episode": next_ep, "airingAt": 1} if next_ep else None,
               coverImage={"large": ""},
               relations={"edges": [{"relationType": "SEQUEL", "node": n} for n in sequels]
                          + [{"relationType": "PREQUEL", "node": n} for n in prequels]})
    return out


class Fake:
    def __init__(self, records):
        self.records, self.asked = records, []

    def __call__(self, aid):
        self.asked.append(aid)
        if aid not in self.records:
            raise RuntimeError("AniList unreachable")
        return self.records[aid]


class ResolveTests(unittest.TestCase):
    def resolve(self, records, entry=None, record=None, profiles=None, library=()):
        from core import next_season as ns
        fake = Fake(records)
        entry = entry or {"url": "u", "title": "Show", "anilist_id": 1, "parts": [{"label": ""}]}
        return ns.resolve(entry, record, profiles or {}, library, media_of=fake, full_media=fake, gap=0)

    def test_the_next_season_is_out(self):
        from core import next_season as ns
        got = self.resolve({1: media(1, [node(2)]), 2: media(2, episodes=12)})
        self.assertEqual((ns.OUT, 1, 2, 12), (got["kind"], got["after"], got["media"]["id"], got["episodes"]))

    def test_airing_counts_the_episodes_out(self):
        from core import next_season as ns
        got = self.resolve({1: media(1, [node(2, status="RELEASING")]),
                            2: media(2, status="RELEASING", episodes=24, next_ep=4)})
        self.assertEqual((ns.OUT, 3), (got["kind"], got["episodes"]))
        # Airing, but episode 1 hasn't aired yet: nothing to watch.
        got = self.resolve({1: media(1, [node(2, status="RELEASING")]),
                            2: media(2, status="RELEASING", episodes=24, next_ep=1)})
        self.assertEqual(ns.NOT_OUT, got["kind"])

    def test_announced_or_none_is_not_out(self):
        from core import next_season as ns
        got = self.resolve({1: media(1, [node(2, status="NOT_YET_RELEASED")])})
        self.assertEqual((ns.NOT_OUT, 2), (got["kind"], got["coming"]["id"]))
        got = self.resolve({1: media(1)})
        self.assertEqual((ns.NOT_OUT, None, 1), (got["kind"], got["coming"], got["after"]))

    def test_a_film_between_seasons_comes_first(self):
        from core import next_season as ns
        records = {1: media(1, [node(5, fmt="MOVIE")]),
                   5: media(5, [node(2, start=(2022, 1, 1))], fmt="MOVIE", episodes=1), 2: media(2)}
        got = self.resolve(records)
        self.assertEqual((ns.OUT, 5), (got["kind"], got["media"]["id"]))
        # Watched already: the season after it. In the Library, not watched: nothing to ask.
        film = {"url": "f", "anilist_id": 5, "parts": [{"max_ep": 1, "watched": [1]}]}
        self.assertEqual(2, self.resolve(records, library=[film])["media"]["id"])
        film["parts"][0]["watched"] = []
        self.assertEqual(ns.HAVE, self.resolve(records, library=[film])["kind"])
        # Marked as watched in the Watch order: the season after it too.
        fake = Fake(records)
        self.assertEqual(2, ns.resolve({"url": "u", "title": "Show", "anilist_id": 1, "parts": [{"label": ""}]}, None, {},
                                       [], media_of=fake, full_media=fake, gap=0, elsewhere={5})["media"]["id"])
        # The film finished in its turn leads on.
        entry = {"url": "f", "title": "Show 5", "anilist_id": 5, "parts": [{"label": ""}]}
        self.assertEqual(2, self.resolve(records, entry=entry)["media"]["id"])

    def test_a_story_told_twice_offers_both_the_newer_first(self):
        from core import next_season as ns
        def told(n, other):
            n["relations"]["edges"].append({"relationType": "ALTERNATIVE", "node": other})
            return n
        film, series, after = node(5, "MOVIE", start=(2020, 10, 1)), node(6, start=(2021, 10, 1)), node(2, start=(2021, 12, 1))
        records = {1: media(1, [film, series]), 2: media(2, start=(2021, 12, 1)),
                   5: told(media(5, [after], fmt="MOVIE", episodes=1, start=(2020, 10, 1)), series),
                   6: told(media(6, [after], episodes=7, start=(2021, 10, 1)), film)}
        got = self.resolve(records)
        self.assertEqual((ns.OUT, 6, [5]), (got["kind"], got["media"]["id"], [m["id"] for m in got["others"]]))
        seen = {"url": "f", "anilist_id": 5, "parts": [{"max_ep": 1, "watched": [1]}]}
        self.assertEqual(2, self.resolve(records, library=[seen])["media"]["id"])     # either one is enough

    def test_the_earliest_sequel_is_next(self):
        later = node(3, start=(2024, 1, 1))
        got = self.resolve({1: media(1, [later, node(2, start=(2022, 1, 1))]), 2: media(2), 3: media(3)})
        self.assertEqual(2, got["media"]["id"])

    def test_already_in_the_downloader_or_library(self):
        from core import next_season as ns
        records = {1: media(1, [node(2)]), 2: media(2)}
        self.assertEqual(ns.HAVE, self.resolve(records, profiles={"Show 2": {"anilist_id": 2}})["kind"])
        self.assertEqual(ns.HAVE, self.resolve(records, library=[{"url": "x", "anilist_id": 2}])["kind"])
        self.assertEqual(ns.HAVE, self.resolve(records, library=[
            {"url": "https://anilist.co/anime/9", "parts": [{"anilist_id": 1}, {"anilist_id": 2}]}])["kind"])
        self.assertEqual(ns.HAVE, self.resolve(records, library=[{"url": "https://anilist.co/anime/2"}])["kind"])
        self.assertEqual(ns.OUT, self.resolve(records, profiles={"Show 1": {"anilist_id": 1}})["kind"])

    def test_which_season_was_finished(self):
        from core import next_season as ns
        # A Library entry of several seasons: its last part.
        entry = {"url": "u", "title": "Show", "parts": [{"anilist_id": 1}, {"anilist_id": 2}]}
        got = self.resolve({2: media(2, [node(3)]), 3: media(3)}, entry=entry)
        self.assertEqual((2, 3), (got["after"], got["media"]["id"]))
        # Kept by its AniList page.
        self.assertEqual(7, ns.own_id({"url": "https://anilist.co/anime/7", "parts": [{}]}))
        # Neither: its season number among the seasons of the show Anime news matched.
        entry = {"url": "u", "title": "Show 2nd Season", "parts": [{}]}
        records = {1: media(1, [node(2)]), 2: media(2, [node(3)], prequels=[node(1)]),
                   3: media(3, prequels=[node(2)])}
        got = self.resolve(records, entry=entry, record={"anilist_id": 1})
        self.assertEqual((2, 3), (got["after"], got["media"]["id"]))

    def test_nothing_known_is_not_out(self):
        from core import next_season as ns
        got = self.resolve({}, entry={"url": "u", "title": "Show", "parts": [{}]})
        self.assertEqual((ns.NOT_OUT, None), (got["kind"], got["after"]))

    def test_unreachable_says_so(self):
        from core import next_season as ns
        with self.assertRaises(ns.LookupFailed):
            self.resolve({})                              # id 1 asked, no answer
        with self.assertRaises(ns.LookupFailed):
            self.resolve({1: media(1, [node(2)])})        # the next season's record fails


class LibraryTriggerTests(unittest.TestCase):
    """Moving to Completed by watching marks the anime; being there already, or
    choosing Completed by hand, doesn't."""

    def setUp(self):
        from utils import anime_news
        from utils import watch_later as wl
        self.wl = wl
        self.tmp = tempfile.mkdtemp(prefix="aed_next_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for p in (mock.patch.object(wl, "FILE", os.path.join(self.tmp, "watch_later.json")),
                  mock.patch.object(anime_news, "FILE", os.path.join(self.tmp, "anime_news.json"))):
            p.start()
            self.addCleanup(p.stop)
        entry = {"url": "https://site/show/", "title": "Show", "status": wl.WATCHING, "added": 1,
                 "parts": [{"label": "", "template": "t", "max_ep": 2, "final_ep": 2, "first_ep": 1,
                            "profile": "Show", "watched": [1]}]}
        with open(wl.FILE, "w", encoding="utf-8") as f:
            json.dump({"entries": [entry], "log_offset": 0}, f)

    def play(self, ep, percent=100.0):
        line = json.dumps({"path": f"C:\\anime\\Show\\Show Ep{ep}.mp4", "percent": percent, "eof": percent >= 100})
        self.wl.apply_progress([line])

    def test_finishing_the_last_episode_marks_it_once(self):
        self.assertEqual([], self.wl.next_season_due())
        self.play(2)
        due = self.wl.next_season_due()
        self.assertEqual((["https://site/show/"], self.wl.COMPLETED),
                         ([e["url"] for e in due], due[0]["status"]))
        first = due[0]["next_season_due"]
        self.play(2)                                       # watched again: not a new finish
        self.assertEqual(first, self.wl.find("https://site/show/")["next_season_due"])
        self.wl.next_season_done("https://site/show/")
        self.play(2)
        self.assertEqual([], self.wl.next_season_due())

    def test_retry_later_and_too_old(self):
        self.play(2)
        url = "https://site/show/"
        now = time.time()
        self.wl.next_season_done(url, retry_at=now + 60)
        self.assertEqual([], self.wl.next_season_due(now=now))
        self.assertEqual([url], [e["url"] for e in self.wl.next_season_due(now=now + 61)])
        self.assertEqual([], self.wl.next_season_due(now=now + self.wl.NEXT_SEASON_FOR + 61))

    def test_not_finished_or_chosen_by_hand(self):
        self.play(1)
        self.assertEqual([], self.wl.next_season_due())
        self.wl.set_status("https://site/show/", self.wl.COMPLETED)
        self.assertEqual([], self.wl.next_season_due())

    def test_noticed_as_mpvnet_closes_without_the_library_open(self):
        """The Library reads mpv.net's log only while on screen: each look for
        finished anime reads what mpv.net added first, once per growth."""
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication, QWidget
        QApplication.instance() or QApplication([])
        from ui.next_season import NextSeason
        log = os.path.join(self.tmp, "progress.log")
        line = json.dumps({"path": "C:\\anime\\Show\\Show Ep2.mp4", "percent": 100.0, "eof": True})
        with open(log, "w", encoding="utf-8") as f:
            f.write(line + "\n")
        window = QWidget()
        self.addCleanup(window.deleteLater)
        window.watch_later_interface = None                    # the Library not built yet
        ns = NextSeason(window, is_busy=lambda: True, progress_log=lambda: log)
        with mock.patch("ui.next_season.LookupThread") as thread:
            ns.poke()
        thread.assert_not_called()                             # mpv.net still open: later
        self.assertEqual(["https://site/show/"], [e["url"] for e in self.wl.next_season_due()])
        with mock.patch.object(self.wl, "ingest_log") as ingest:
            ns.poke()
        ingest.assert_not_called()                             # the log didn't grow
        # Built, the Library reads it (its automatic clean-up runs with it), and
        # redraws only when on screen.
        lib = mock.Mock(_log_path=log)
        lib.isVisible.return_value = False
        window.watch_later_interface = lib
        ns = NextSeason(window, is_busy=lambda: True)
        ns.poke()
        lib._poll_progress.assert_called_once_with(refresh=False)

    def test_reopened_forgets_it(self):
        self.play(2)
        self.assertTrue(self.wl.next_season_due())
        # Anime news says it is still airing: back to Watching, nothing to look for.
        shows = {"https://site/show/": {"anilist_id": 1, "state": {
            "kind": "airing", "anilist_id": 1, "season_title": "Show", "episodes": 12}}}
        self.assertEqual(["https://site/show/"], self.wl.reconcile_statuses(shows))
        e = self.wl.find("https://site/show/")
        self.assertEqual((self.wl.WATCHING, None), (e["status"], e.get("next_season_due")))
        self.assertEqual([], self.wl.next_season_due())


class PinTests(unittest.TestCase):
    def setUp(self):
        from utils import anime_news
        self.news = anime_news
        self.tmp = tempfile.mkdtemp(prefix="aed_pins_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(anime_news, "FILE", os.path.join(self.tmp, "anime_news.json"))
        p.start()
        self.addCleanup(p.stop)

    def state(self, kind, aid, key=None):
        return {"state": {"kind": kind, "anilist_id": aid, "key": key or f"{kind}|{aid}"}}

    def test_pin_and_unpin(self):
        with open(self.news.FILE, "w", encoding="utf-8") as f:
            json.dump({"shows": {"u": self.state("waiting", 1)}, "checked_at": 0, "followed": []}, f)
        self.news.pin("u", after=1)
        pin = self.news.pinned()["u"]
        self.assertEqual((1, "waiting|1"), (pin["after"], pin["key"]))
        self.news.move_show("u", "v")
        self.assertEqual(["v"], list(self.news.pinned()))
        self.assertTrue(self.news.unpin("v"))
        self.assertFalse(self.news.unpin("v"))
        self.assertEqual({}, self.news.pinned())

    def test_when_the_wait_is_over(self):
        settled = self.news.pin_settled
        pin = {"after": 1, "key": "waiting|1"}
        self.assertFalse(settled(pin, self.state("waiting", 1)))           # as pinned
        self.assertFalse(settled(pin, self.state("coming", 2)))            # announced: still waiting
        self.assertFalse(settled(pin, None))                               # not checked
        self.assertTrue(settled(pin, self.state("airing", 2)))             # out
        self.assertTrue(settled(pin, self.state("finished", 2)))           # out, and over already
        # The news it had when pinned already named a later season (a sequel
        # AniList doesn't link): that alone never ends the wait.
        self.assertFalse(settled({"after": 1, "key": "finished|9"}, self.state("finished", 9)))
        # Not knowing the season finished: a season airing ends it.
        self.assertTrue(settled({"after": None, "key": "waiting|1"}, self.state("airing", 1, "airing|1")))
        self.assertFalse(settled({"after": None, "key": "waiting|1"}, self.state("finished", 1, "finished|1")))

    def test_the_tab_lets_go_of_settled_and_gone_pins(self):
        from ui.news_tab import settle_pins
        pins = {"a": {"after": 1, "key": "waiting|1"}, "b": {"after": 5, "key": ""}, "gone": {"after": 1}}
        shows = {"a": self.state("airing", 2), "b": self.state("waiting", 5)}
        dropped = []
        left = settle_pins(pins, shows, {"a", "b"}, unpin=lambda *u: dropped.extend(u))
        self.assertEqual((["b"], ["a", "gone"]), (list(left), sorted(dropped)))
        # The Library unreadable for a moment: nothing unpinned for being gone.
        dropped.clear()
        self.assertEqual({"gone"}, set(settle_pins({"gone": {"after": 1}}, {}, set(),
                                                    unpin=lambda *u: dropped.extend(u))))


class AppActsOnTheAnswerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self):
        from PyQt6.QtWidgets import QWidget
        self.window = QWidget()
        self.window.open_tab = mock.Mock()
        self.window.search_interface = mock.Mock()
        self.window.news_interface = None
        from ui.next_season import NextSeason
        self.ns = NextSeason(self.window, is_busy=lambda: False, progress_log=lambda: "")
        self.entry = {"url": "u", "title": "Show"}

    def test_out_is_offered_and_started(self):
        from core import next_season as ns
        answer = {"kind": ns.OUT, "media": media(2), "episodes": 12, "after": 1}
        with mock.patch("utils.watch_later.next_season_done") as done, \
                mock.patch.object(self.ns, "offer") as offer:
            self.ns._answered(self.entry, answer, None)
        done.assert_called_once_with("u")
        offer.assert_called_once()
        with mock.patch("ui.next_season.NextSeasonDialog") as dialog:
            dialog.return_value.exec.return_value = 1
            self.assertTrue(self.ns.offer(self.entry, answer))
        self.window.open_tab.assert_called_with("search_interface")
        self.window.search_interface.download_anilist.assert_called_once_with(answer["media"])

    def test_not_now_starts_nothing(self):
        from core import next_season as ns
        answer = {"kind": ns.OUT, "media": media(2), "episodes": 12, "after": 1}
        with mock.patch("ui.next_season.NextSeasonDialog") as dialog:
            dialog.return_value.exec.return_value = 0
            self.assertFalse(self.ns.offer(self.entry, answer))
        self.window.search_interface.download_anilist.assert_not_called()

    def test_busy_when_it_answered_asks_again_later(self):
        from core import next_season as ns
        self.ns._is_busy = lambda: True
        with mock.patch("utils.watch_later.next_season_done") as done, \
                mock.patch.object(self.ns, "offer") as offer:
            self.ns._answered(self.entry, {"kind": ns.OUT, "media": media(2)}, None)
        done.assert_not_called()
        offer.assert_not_called()

    def test_not_out_pins_and_have_does_nothing(self):
        from core import next_season as ns
        with mock.patch("utils.watch_later.next_season_done"), \
                mock.patch("utils.anime_news.pin") as pin, mock.patch("ui.next_season.InfoBar"):
            self.ns._answered(self.entry, {"kind": ns.NOT_OUT, "after": 1, "coming": None}, None)
            pin.assert_called_once_with("u", 1)
            pin.reset_mock()
            with mock.patch.object(self.ns, "offer") as offer:
                self.ns._answered(self.entry, {"kind": ns.HAVE, "media": media(2)}, None)
            pin.assert_not_called()
            offer.assert_not_called()

    def test_unreachable_retries_later(self):
        with mock.patch("utils.watch_later.next_season_done") as done:
            self.ns._failed(self.entry, "offline")
        self.assertEqual("u", done.call_args[0][0])
        self.assertGreater(done.call_args[1]["retry_at"], time.time())

    def test_waits_while_busy(self):
        self.ns._is_busy = lambda: True
        with mock.patch("utils.watch_later.next_season_due", return_value=[self.entry]), \
                mock.patch("ui.next_season.LookupThread") as thread:
            self.ns.poke()
        thread.assert_not_called()

    def test_the_words(self):
        from ui.next_season import season_words
        heading, body = season_words("Show", media(2, title="Show Season 2"), 12)
        self.assertEqual("You finished Show. Show Season 2 is out, all 12 episodes.", body)
        airing = media(2, status="RELEASING", title="Show Season 2", next_ep=4)
        self.assertIn("is airing, 3 episodes out so far", season_words("Show", airing, 3)[1])
        self.assertEqual("You finished Show. Show Season 2 is airing.",
                         season_words("Show", airing, None)[1])


if __name__ == "__main__":
    unittest.main()
