"""AniList and torrents as the main source: shows on a site are tied to their
AniList entry, checked there first, and their site is read only as a fallback.

Run with: py -m unittest discover -s tests
"""

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_APP = []                     # the QApplication, kept alive for the whole run

SITE = "https://witanime.site/anime/black-clover-2nd-season/"
TEMPLATE = "https://witanime.site/episode/black-clover-2nd-season-{x}/"


def result(aid, *names, movie=False):
    """One AniList search result, as core/anilist_search.result shapes it."""
    return {"id": aid, "title": names[0], "names": list(names), "movie": movie}


class AniListOfTests(unittest.TestCase):
    def test_the_id_a_show_is_checked_by(self):
        from core.anilist_search import anilist_of
        self.assertEqual(195604, anilist_of({"url": SITE, "anilist_id": 195604}))
        self.assertEqual(239, anilist_of({"url": "https://anilist.co/anime/239"}))
        self.assertEqual(195604, anilist_of({"url": "https://anilist.co/anime/239", "anilist_id": "195604"}))
        self.assertIsNone(anilist_of({"url": SITE}))
        self.assertIsNone(anilist_of({"url": SITE, "anilist_id": "x"}))
        self.assertIsNone(anilist_of(None))


class SiteFallbackTests(unittest.TestCase):
    """site_check_due: when a show checked on AniList has its site read."""

    def setUp(self):
        from ui import watchlist_tab as wt
        self.wt = wt
        self.entry = {"url": SITE, "anilist_id": 195604, "latest_template": TEMPLATE,
                      "seen_max": 10, "latest_max": 10}

    def test_the_torrents_have_every_aired_episode(self):
        self.assertEqual((False, None), self.wt.site_check_due(self.entry, 11, 11, now=1000))
        # A stamp left from an episode that came out since is cleared.
        self.assertEqual((False, None), self.wt.site_check_due(dict(self.entry, site_wait_since=5), 11, 11))

    def test_an_aired_episode_with_no_torrent_waits_then_goes_to_the_site(self):
        hours = self.wt.SITE_FALLBACK_HOURS * 3600
        self.assertEqual((False, 1000), self.wt.site_check_due(self.entry, 10, 11, now=1000))
        waiting = dict(self.entry, site_wait_since=1000)
        self.assertEqual((False, 1000), self.wt.site_check_due(waiting, 10, 11, now=1000 + hours - 1))
        self.assertEqual((True, 1000), self.wt.site_check_due(waiting, 10, 11, now=1000 + hours))

    def test_the_site_is_read_for_its_episode_link_and_when_nothing_answered(self):
        self.assertEqual(True, self.wt.site_check_due(dict(self.entry, latest_template=""), 11, 11)[0])
        self.assertEqual(True, self.wt.site_check_due(self.entry, None, None)[0])

    def test_a_show_no_site_has_never_waits_for_one(self):
        no_site = {"url": "https://anilist.co/anime/239", "latest_template": ""}
        self.assertEqual((False, None), self.wt.site_check_due(no_site, 8, 9, now=1000))
        self.assertFalse(self.wt.has_site(no_site))
        self.assertTrue(self.wt.has_site(self.entry))
        self.assertTrue(self.wt.on_anilist(self.entry))
        self.assertFalse(self.wt.on_anilist({"url": SITE}))


class AniListFirstCheckTests(unittest.TestCase):
    """WatchlistCheckThread with a site show tied to AniList."""

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def run_check(self, entry, latest, aired, site=None, now=None):
        from PyQt6.QtCore import Qt
        from ui import watchlist_tab as wt
        info_out = {"release_day": "saturday"}
        if aired is not None or latest is not None:
            info_out["aired"] = aired
        th = wt.WatchlistCheckThread([entry], torrent_check=lambda w: (latest, dict(info_out)))
        done, info, total = [], [], []
        direct = Qt.ConnectionType.DirectConnection
        th.entry_done.connect(lambda *a: done.append(a), direct)
        th.entry_info.connect(lambda *a: info.append(a), direct)
        th.all_done.connect(total.append, direct)
        detect = mock.Mock(return_value=site or [])
        with mock.patch("ui.search_tab._make_headless_driver") as driver, \
                mock.patch("ui.search_tab.AnimeDetailsThread.detect_entries", detect), \
                mock.patch.object(wt.time, "time", return_value=now or 50_000):
            th.run()
        return done, info, total, driver, detect

    def entry(self, **extra):
        return dict({"url": SITE, "title": "Black Clover 2nd Season", "anilist_id": 195604,
                     "seen_max": 10, "latest_max": 10, "site_max": 10, "latest_template": TEMPLATE},
                    **extra)

    def test_a_torrent_out_needs_no_browser(self):
        done, info, total, driver, _ = self.run_check(self.entry(), latest=11, aired=11)
        driver.assert_not_called()
        # The site wasn't read: its episode link and count are kept.
        self.assertEqual([(SITE, 11, 1, TEMPLATE, False, 10)], done)
        self.assertEqual([(SITE, {"release_day": "saturday"})], info)
        self.assertEqual([1], total)

    def test_an_aired_episode_without_a_torrent_starts_the_wait(self):
        done, info, _total, driver, _ = self.run_check(self.entry(), latest=10, aired=11, now=50_000)
        driver.assert_not_called()
        self.assertEqual([(SITE, 10, 0, TEMPLATE, False, 10)], done)
        self.assertEqual(50_000, info[0][1]["site_wait_since"])

    def test_after_the_wait_the_site_is_read(self):
        hours = 4 * 3600
        site = [{"max_ep": 11, "template": TEMPLATE}]
        done, _info, total, driver, detect = self.run_check(
            self.entry(site_wait_since=1000), latest=10, aired=11, site=site, now=1000 + hours)
        driver.assert_called()
        detect.assert_called_once()
        # The site had it: Ep 11 is new, and the site's count is 11 now.
        self.assertEqual([(SITE, 11, 1, TEMPLATE, False, 11)], done)
        self.assertEqual([1], total)

    def test_the_first_check_reads_the_site_once_for_its_episode_link(self):
        site = [{"max_ep": 9, "template": TEMPLATE}]
        done, _info, _total, driver, _ = self.run_check(
            self.entry(seen_max=None, latest_max=None, site_max=None, latest_template=""),
            latest=10, aired=10, site=site)
        driver.assert_called()
        # The baseline is everything out: AniList's 10, though the site lists 9.
        self.assertEqual([(SITE, 10, 0, TEMPLATE, True, 9)], done)

    def test_no_browser_still_finishes_it_from_anilist(self):
        from PyQt6.QtCore import Qt
        from ui import watchlist_tab as wt
        th = wt.WatchlistCheckThread([self.entry(latest_template="")],
                                     torrent_check=lambda w: (11, {"aired": 11}))
        done = []
        th.entry_done.connect(lambda *a: done.append(a), Qt.ConnectionType.DirectConnection)
        with mock.patch("ui.search_tab._make_headless_driver", side_effect=OSError("no browser")):
            th.run()
        self.assertEqual([(SITE, 11, 1, "", False, 10)], done)

    def test_a_show_not_tied_to_anilist_is_checked_on_its_site_as_before(self):
        entry = {k: v for k, v in self.entry().items() if k != "anilist_id"}
        torrent_check = mock.Mock()
        from PyQt6.QtCore import Qt
        from ui import watchlist_tab as wt
        th = wt.WatchlistCheckThread([entry], torrent_check=torrent_check)
        done = []
        th.entry_done.connect(lambda *a: done.append(a), Qt.ConnectionType.DirectConnection)
        site = [{"max_ep": 11, "template": TEMPLATE}]
        with mock.patch("ui.search_tab._make_headless_driver"), \
                mock.patch("ui.search_tab.AnimeDetailsThread.detect_entries", return_value=site), \
                mock.patch.object(wt, "torrent_latest", return_value=11):
            th.run()
        torrent_check.assert_not_called()
        self.assertEqual([(SITE, 11, 1, TEMPLATE, False, 11)], done)

    def test_shows_on_anilist_are_checked_every_day_and_take_its_day(self):
        from ui import watchlist_tab as wt
        tied = self.entry(release_day="monday")
        other = {"url": "https://witanime.site/anime/x/", "release_day": "monday"}
        self.assertEqual([tied], wt.entries_airing_today([tied, other], "friday"))


class MatchTests(unittest.TestCase):
    def setUp(self):
        from core import anilist_link
        self.link = anilist_link

    def test_written_the_same_way(self):
        found = self.link.match("Black Clover 2nd Season", [
            result(97940, "Black Clover"),
            result(195604, "Black Clover 2nd Season", "Black Clover Season 2")])
        self.assertEqual(195604, found["id"])

    def test_the_same_season_once_season_words_are_set_aside(self):
        found = self.link.match("Tensei Shitara Ken Deshita II", [
            result(139587, "Tensei Shitara Ken Deshita", "Reincarnated as a Sword"),
            result(159042, "Tensei Shitara Ken Deshita 2nd Season", "Reincarnated as a Sword Season 2")])
        self.assertEqual(159042, found["id"])

    def test_letter_for_letter_but_only_one(self):
        found = self.link.match("86 Eighty Six", [result(116589, "86: Eighty-Six")])
        self.assertEqual(116589, found["id"])
        self.assertIsNone(self.link.match("86 Eighty Six", [
            result(1, "86: Eighty-Six"), result(2, "86 - Eighty Six")]))

    def test_a_title_with_no_season_never_takes_a_later_one(self):
        self.assertIsNone(self.link.match("Overlord", [result(98437, "Overlord II")]))
        self.assertIsNone(self.link.match("Black Clover", [result(195604, "Black Clover 2nd Season")]))

    def test_a_film_is_never_taken_on_a_loose_match(self):
        self.assertIsNone(self.link.match("Kimi no Na wa", [result(21519, "Kimi no Na wa.", movie=True)]))
        self.assertIsNone(self.link.match("", [result(1, "x")]))

    def test_find_asks_without_the_season_words_too(self):
        asked = []

        def search(q):
            asked.append(q)
            if q == "tensei shitara ken deshita":
                return [result(159042, "Tensei Shitara Ken Deshita 2nd Season")]
            return []
        self.assertEqual((159042, ["Tensei Shitara Ken Deshita 2nd Season"]),
                         self.link.find("Tensei Shitara Ken Deshita II", search))
        self.assertEqual("Tensei Shitara Ken Deshita II", asked[0])
        self.assertEqual((None, []), self.link.find("Nothing Like It", lambda q: []))


class LinkAllTests(unittest.TestCase):
    """Existing shows tied to AniList: the Watchlist's, the Library's, profiles."""

    def setUp(self):
        from utils import config as cfg
        from utils import watch_later as wl
        self.cfg, self.wl = cfg, wl
        self.tmp = tempfile.mkdtemp(prefix="aed_link_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for target, attr, value in ((wl, "FILE", os.path.join(self.tmp, "watch_later.json")),
                                    (cfg, "save_config", lambda: None)):
            p = mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)
        watch = mock.patch.dict(cfg.app_settings, {"watchlist": [
            {"url": SITE, "title": "Black Clover 2nd Season"},
            {"url": "https://witanime.site/anime/unknown/", "title": "Unknown Show"},
            {"url": "https://anilist.co/anime/239", "title": "Gankutsuou"}]})
        watch.start()
        self.addCleanup(watch.stop)
        profiles = mock.patch.dict(cfg.sites_data, {
            "Black Clover 2nd Season": {"url": TEMPLATE},
            "Tensei Shitara Ken Deshita II": {"url": "https://witanime.site/episode/tensei-{x}/",
                                              "anilist_id": 159042}}, clear=True)
        profiles.start()
        self.addCleanup(profiles.stop)
        wl.add("Tensei Shitara Ken Deshita II", "https://witanime.site/anime/tensei-2/", "witanime.site")
        wl.set_parts("https://witanime.site/anime/tensei-2/",
                     [{"template": "https://witanime.site/episode/tensei-{x}/", "max_ep": 10}])
        wl.link_profile("https://witanime.site/anime/tensei-2/", 0, "Tensei Shitara Ken Deshita II")

    def search(self, q):
        self.asked.append(q)
        return {"Black Clover 2nd Season": [result(195604, "Black Clover 2nd Season",
                                                   "Black Clover Season 2")]}.get(q, [])

    def test_each_show_is_tied_once_and_its_profile_learns_the_names(self):
        self.asked = []
        with mock.patch("ui.week_board.profile_for",
                        side_effect=lambda w, p: "Black Clover 2nd Season" if w["url"] == SITE else None):
            watch, library = self.link_all()
        self.assertEqual([SITE], watch)
        by_url = {w["url"]: w for w in self.cfg.get_watchlist()}
        self.assertEqual(195604, by_url[SITE]["anilist_id"])
        self.assertEqual(["Black Clover 2nd Season", "Black Clover Season 2"], by_url[SITE]["torrent_names"])
        # Its profile: the AniList entry, and its names join the torrent search.
        profile = self.cfg.sites_data["Black Clover 2nd Season"]
        self.assertEqual(195604, profile["anilist_id"])
        self.assertEqual(["Black Clover 2nd Season", "Black Clover Season 2"], profile["torrent_names"])
        # Nothing certain: asked again after RETRY_DAYS, not at every check.
        unknown = by_url["https://witanime.site/anime/unknown/"]
        self.assertNotIn("anilist_id", unknown)
        self.assertEqual(1_000_000, unknown["anilist_tried"])
        # Kept by its AniList page already: never asked about.
        self.assertNotIn("anilist_tried", by_url["https://anilist.co/anime/239"])
        # The Library show's profile already knew its AniList entry: no search.
        self.assertEqual(["https://witanime.site/anime/tensei-2/"], library)
        self.assertEqual(159042, self.wl.find("https://witanime.site/anime/tensei-2/")["anilist_id"])
        self.assertNotIn("Tensei Shitara Ken Deshita II", self.asked)
        # A second pass inside the week asks nothing.
        self.asked.clear()
        self.assertEqual(([], []), self.link_all(now=1_000_000 + 3600))
        self.assertEqual([], self.asked)
        # After it, the unknown one is asked about again.
        self.link_all(now=1_000_000 + 8 * 86400)
        self.assertIn("Unknown Show", self.asked)

    def test_anilist_unreachable_asks_again_next_time(self):
        def down(q):
            raise OSError("down")
        from core import anilist_link
        anilist_link.link_all(search=down, now=1_000_000, gap=0)
        self.assertTrue(all("anilist_tried" not in w for w in self.cfg.get_watchlist()))

    def link_all(self, now=1_000_000):
        from core import anilist_link
        return anilist_link.link_all(search=self.search, now=now, gap=0)


KAGUYA = {"id": 101921, "link": "https://anilist.co/anime/101921", "title": "Kaguya-sama wa Kokurasetai",
          "names": ["Kaguya-sama wa Kokurasetai", "Kaguya-sama: Love is War"], "last_ep": 12}
KAGUYA_SITE = "https://witanime.site/anime/kaguya-sama/"
KAGUYA_EP = "https://witanime.site/episode/kaguya-sama-{x}/"


class PickHelpersTests(unittest.TestCase):
    def test_the_profile_that_already_downloads_the_show(self):
        from ui.search_tab import profile_for_anilist
        profiles = {"Old": {"url": TEMPLATE}, "Kaguya": {"url": "", "anilist_id": 101921},
                    "Kaguya-sama: Love is War": {"url": KAGUYA_EP}, "Gone": {"anilist_id": 5, "_transient": True}}
        self.assertEqual("Kaguya", profile_for_anilist(profiles, 101921, KAGUYA["names"]))
        del profiles["Kaguya"]
        # Made from the site before: named as the show.
        self.assertEqual("Kaguya-sama: Love is War", profile_for_anilist(profiles, 101921, KAGUYA["names"]))
        self.assertIsNone(profile_for_anilist(profiles, 5, ["Gone"]))        # a scratch profile
        self.assertIsNone(profile_for_anilist(profiles, 7, ["Other"]))

    def test_the_season_of_the_site_page_that_is_the_show(self):
        from ui.search_tab import pick_season
        one = {"label": "", "template": KAGUYA_EP, "max_ep": 12}
        self.assertIs(one, pick_season([one, {"label": "Movie", "template": ""}], ["Kaguya-sama"]))
        s1 = {"label": "", "template": "https://x/s1-{x}/"}
        s2 = {"label": "", "template": "https://x/s2-{x}/"}
        self.assertIs(s2, pick_season([s1, s2], ["Black Clover 2nd Season"]))
        self.assertIs(s1, pick_season([s1, s2], ["Black Clover"]))           # no season stated: the first
        self.assertIsNone(pick_season([s1, s2], ["Black Clover Season 5"]))   # not on that page
        self.assertIsNone(pick_season([], ["Black Clover"]))

    def test_the_site_backup_thread_reads_the_seasons_link(self):
        from PyQt6.QtWidgets import QApplication
        from ui.search_tab import SiteBackupThread
        _APP.append(QApplication.instance() or QApplication([]))   # kept: a collected app deletes the signals
        got = []

        def run(lookup, detect):
            th = SiteBackupThread(KAGUYA["names"], lookup=lookup, detect=detect)
            th.found.connect(lambda *a: got.append(a))
            th.run()                                  # on this thread
            return got.pop() if got else None
        page = lambda names: ("Kaguya-sama", KAGUYA_SITE, "witanime.site")  # noqa: E731
        self.assertEqual(("Kaguya-sama", KAGUYA_SITE, "witanime.site", KAGUYA_EP, 12, 1),
                         run(page, lambda url: [{"label": "", "template": KAGUYA_EP, "max_ep": 12}]))
        self.assertIsNone(run(lambda names: None, lambda url: []))          # no site has it

        def broken(url):
            raise RuntimeError("no browser")
        # The page alone: a followed show still moves there.
        self.assertEqual(("Kaguya-sama", KAGUYA_SITE, "witanime.site", "", 0, 1), run(page, broken))


class SearchHandOffTests(unittest.TestCase):
    """A show picked in Search is taken from the torrents first, its site found
    in the background as the backup."""

    def setUp(self):
        from PyQt6.QtWidgets import QApplication
        from ui import search_tab as st
        from utils import config as cfg, watch_later as wl
        _APP.append(QApplication.instance() or QApplication([]))   # kept: a collected app deletes the signals
        self.st = st
        self.tmp = tempfile.mkdtemp(prefix="aed_pick_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.profiles = {}
        for p in (mock.patch.object(st, "sites_data", self.profiles), mock.patch.object(st, "save_config"),
                  mock.patch.object(cfg, "save_config"), mock.patch.dict(cfg.app_settings, {"watchlist": []}),
                  mock.patch.object(wl, "FILE", os.path.join(self.tmp, "watch_later.json")),
                  mock.patch.object(st, "InfoBar"), mock.patch.object(st, "AniListSearchThread"),
                  mock.patch.object(st, "SiteLookupThread")):
            p.start()
        self.addCleanup(mock.patch.stopall)
        self.torrents = mock.patch.object(st, "TorrentCheckThread").start()
        self.backup = mock.patch.object(st, "SiteBackupThread").start()
        self.w = st.AnimeSearchWidget()
        self.addCleanup(self.w.deleteLater)

    def answer(self, seeded, problem=""):
        self.torrents.return_value.answered.connect.call_args.args[0](seeded, problem)

    def site_found(self, *args):
        self.backup.return_value.found.connect.call_args.args[0](*args)

    def test_download_takes_it_from_torrents_and_gives_it_the_site_later(self):
        opened = []
        self.w.profile_created_signal.connect(opened.append)
        self.w._pick(KAGUYA, "download", "c")
        self.torrents.assert_called_once_with(KAGUYA["names"])
        self.answer(True)
        self.assertEqual(["Kaguya-sama wa Kokurasetai"], opened)
        p = self.profiles["Kaguya-sama wa Kokurasetai"]
        self.assertEqual(("", 101921, KAGUYA["names"]), (p["url"], p["anilist_id"], p["torrent_names"]))
        self.backup.assert_called_once_with(KAGUYA["names"])
        self.assertTrue(self.backup.return_value.background)
        self.site_found("Kaguya-sama", KAGUYA_SITE, "witanime.site", KAGUYA_EP, 12, 1)
        self.assertEqual(KAGUYA_EP, p["url"])                              # the site as its backup
        self.assertTrue(any(p["step_paths"].values()))
        self.st.SiteLookupThread.assert_not_called()

    def test_only_a_result_s_new_download_asks_about_earlier_seasons(self):
        said = []
        self.w.download_signal.connect(lambda *a: said.append(a))
        self.w._pick(KAGUYA, "download", "c")
        self.answer(True)
        self.w._pick(KAGUYA, "download", "c")                              # it has the profile now
        self.profiles.clear()
        with mock.patch("core.anilist_search.result", return_value=KAGUYA):
            self.w.download_anilist({})                                    # the watch order's or next season's button
        self.answer(True)
        name = "Kaguya-sama wa Kokurasetai"
        self.assertEqual([(name, True), (name, False), (name, False)], said)
        self.w._pick(KAGUYA, "download", "c")
        self.w._load_season("Kaguya - Season 2", KAGUYA_EP.replace("-1", "-2"), 12)    # from a site page's list
        self.assertEqual(("Kaguya - Season 2", False), said[-1])

    def test_download_opens_the_profile_it_already_has(self):
        self.profiles["Kaguya"] = {"url": KAGUYA_EP, "anilist_id": 101921, "step_paths": {}}
        with mock.patch.object(self.w, "_open_profile_for") as opened:
            self.w._pick(KAGUYA, "download", "c")
        opened.assert_called_once_with(KAGUYA, "Kaguya")
        self.torrents.assert_not_called()

    def test_an_older_torrent_profile_with_its_site_is_not_looked_up_again(self):
        self.profiles["Kaguya"] = {"url": "", "anilist_id": 101921, "torrent_names": KAGUYA["names"],
                                   "step_paths": {}}
        with mock.patch.object(self.st, "open_or_create_torrent_profile",
                               return_value=("Kaguya", False, None)), \
                mock.patch.object(self.st, "profile_for_anilist", return_value=None):
            self.profiles["Kaguya"]["url"] = KAGUYA_EP
            self.w._pick(KAGUYA, "download", "c")
            self.answer(True)
        self.backup.assert_not_called()

    def test_not_on_torrent_goes_to_the_site_as_before(self):
        self.w._pick(KAGUYA, "download", "c")
        self.answer(False)
        self.st.SiteLookupThread.assert_called_once_with(KAGUYA["names"], background=False)
        self.assertEqual({}, self.profiles)

    def test_follow_is_kept_by_anilist_then_moves_to_its_site(self):
        followed = []
        self.w.follow_signal.connect(lambda *a: followed.append(a))
        self.w._pick(KAGUYA, "follow", "cover")
        self.assertTrue(self.torrents.return_value.background)             # the results stay up
        self.answer(True)
        from utils import config as cfg
        with mock.patch.dict(cfg.app_settings, {"watchlist": []}):         # not followed anymore: it stays out
            self.site_found("Kaguya-sama", KAGUYA_SITE, "witanime.site", "", 0, 1)
            self.assertEqual(1, len(followed))
        with mock.patch.dict(cfg.app_settings, {"watchlist": [{"url": KAGUYA["link"]}]}):
            self.site_found("Kaguya-sama", KAGUYA_SITE, "witanime.site", "", 0, 1)
        self.assertEqual([("Kaguya-sama wa Kokurasetai", KAGUYA["link"], "anilist.co", "cover", ""),
                          ("Kaguya-sama", KAGUYA_SITE, "witanime.site", "cover", KAGUYA["link"])], followed)

    def test_later_already_on_its_site_isnt_looked_up(self):
        from utils import watch_later as wl
        wl.add("Kaguya-sama", KAGUYA_SITE, "witanime.site", anilist_id=101921)
        saved = []
        self.w.watch_later_signal.connect(lambda *a: saved.append(a))
        self.w._pick(KAGUYA, "later", "cover")
        self.answer(True)
        self.assertEqual(1, len(saved))
        self.backup.assert_not_called()
        self.assertTrue(self.st.kept_on_a_site(101921, "later"))
        self.assertFalse(self.st.kept_on_a_site(101921, "follow"))
        self.assertFalse(self.st.kept_on_a_site(None, "later"))


class FollowDedupeTests(unittest.TestCase):
    """The same AniList show is one Watchlist row, whichever page it came by."""

    def setUp(self):
        from PyQt6.QtWidgets import QApplication
        from utils import config as cfg
        _APP.append(QApplication.instance() or QApplication([]))   # kept: a collected app deletes the signals
        self.cfg = cfg
        for p in (mock.patch.object(cfg, "save_config"),
                  mock.patch.dict(cfg.app_settings, {"watchlist": [
                      {"url": KAGUYA_SITE, "title": "Kaguya-sama", "anilist_id": 101921, "cover": ""}]})):
            p.start()
        self.addCleanup(mock.patch.stopall)

    def test_following_its_anilist_page_finds_the_site_row(self):
        from ui import watchlist_tab as wt
        w = wt.WatchlistWidget()
        self.addCleanup(w.deleteLater)
        with mock.patch.object(wt, "WatchlistCheckThread"), mock.patch.object(wt, "ScheduleThread"), \
                mock.patch.object(wt, "InfoBar") as bar:
            w.follow("Kaguya-sama wa Kokurasetai", KAGUYA["link"], "anilist.co")
            self.assertEqual("Already Watching", bar.info.call_args.args[0])
            w.follow("Kaguya-sama", "https://eta.animerco.org/animes/kaguya/", "eta.animerco.org", "",
                     KAGUYA["link"])
        self.assertEqual([KAGUYA_SITE], [e["url"] for e in self.cfg.app_settings["watchlist"]])
        bar.success.assert_not_called()


def tv(aid, title, episodes=12, status="FINISHED", year=2020, fmt="TV", prequel=(), sequel=(), extra=()):
    """One AniList record with its relations, as utils/anime_news.media gives it."""
    def edge(kind, node):
        return {"relationType": kind, "node": dict({"type": "ANIME", "format": "TV", "status": "FINISHED",
                                                    "startDate": {"year": year}}, **node)}
    edges = ([edge("PREQUEL", n) for n in prequel] + [edge("SEQUEL", n) for n in sequel]
             + [edge(k, n) for k, n in extra])
    return {"id": aid, "format": fmt, "status": status, "episodes": episodes, "startDate": {"year": year},
            "title": {"romaji": title, "english": None}, "nextAiringEpisode": None,
            "relations": {"edges": edges}}


# Kaguya-sama: three seasons, a film between the 3rd and nothing after, an announced 4th.
CHAIN = {
    1: tv(1, "Kaguya-sama wa Kokurasetai", year=2019, sequel=[{"id": 2, "startDate": {"year": 2020}}]),
    2: tv(2, "Kaguya-sama wa Kokurasetai? Tensai-tachi no Renai Zunousen", year=2020,
          prequel=[{"id": 1, "startDate": {"year": 2019}}], sequel=[{"id": 3, "startDate": {"year": 2022}}]),
    3: tv(3, "Kaguya-sama wa Kokurasetai: Ultra Romantic", 13, year=2022,
          prequel=[{"id": 2, "startDate": {"year": 2020}}],
          sequel=[{"id": 4, "status": "NOT_YET_RELEASED", "startDate": {"year": 2027}}],
          extra=[("SEQUEL", {"id": 9, "format": "MOVIE", "startDate": {"year": 2022}})]),
}


class SeasonChainTests(unittest.TestCase):
    def media_of(self, aid):
        self.asked.append(aid)
        return CHAIN[aid]

    def setUp(self):
        self.asked = []

    def test_back_to_the_first_then_forward(self):
        from core.anilist_link import season_chain
        self.assertEqual([1, 2, 3], [m["id"] for m in season_chain(2, self.media_of, gap=0)])
        self.assertEqual([2, 1, 3], self.asked)            # each asked once; the film and the 4th never
        self.asked.clear()
        self.assertEqual([1, 2, 3], [m["id"] for m in season_chain(3, self.media_of, gap=0)])

    def test_a_film_alone_and_a_broken_link(self):
        from core.anilist_link import season_chain
        film = tv(9, "Kaguya-sama: First Kiss", 1, fmt="MOVIE", sequel=[{"id": 1}])
        self.assertEqual([9], [m["id"] for m in season_chain(9, lambda a: film, gap=0)])

        def flaky(aid):
            if aid == 1:
                raise OSError("down")
            return CHAIN[aid]
        self.assertEqual([2, 3], [m["id"] for m in season_chain(2, flaky, gap=0)])   # what could be read
        with self.assertRaises(OSError):
            season_chain(1, flaky, gap=0)

    def test_a_long_chain_stops(self):
        from core import anilist_link
        long = {i: tv(i, f"Show {i}", prequel=[{"id": i - 1}] if i > 1 else [], sequel=[{"id": i + 1}])
                for i in range(1, 40)}
        chain = anilist_link.season_chain(20, lambda a: long[a], gap=0)
        self.assertLessEqual(len(chain), anilist_link.MAX_SEASONS)

    def test_the_seasons_as_library_parts(self):
        from core.anilist_link import season_chain, season_parts
        parts = season_parts(season_chain(2, self.media_of, gap=0))
        self.assertEqual([("Season 1", 1, 1, 12), ("Season 2", 2, 2, 12), ("Season 3", 3, 3, 13)],
                         [(p["label"], p["anilist_id"], p["season"], p["max_ep"]) for p in parts])
        self.assertEqual(["Kaguya-sama wa Kokurasetai: Ultra Romantic"], parts[2]["names"])
        self.assertEqual("", season_parts([CHAIN[1]])[0]["label"])    # one season: no label


class LibrarySeasonsTests(unittest.TestCase):
    """One Library row per show: its seasons from AniList, matched to what the
    row already had (utils/watch_later.merge_parts)."""

    LINK = "https://anilist.co/anime/2"

    def setUp(self):
        from utils import watch_later as wl
        self.wl = wl
        self.tmp = tempfile.mkdtemp(prefix="aed_seasons_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(wl, "FILE", os.path.join(self.tmp, "watch_later.json"))
        p.start()
        self.addCleanup(p.stop)

    def parts(self):
        from core.anilist_link import season_chain, season_parts
        return season_parts(season_chain(2, lambda a: CHAIN[a], gap=0))

    def test_the_one_season_saved_before_becomes_its_own_season(self):
        wl = self.wl
        wl.add("Kaguya-sama S2", self.LINK, "anilist.co")
        wl.set_parts(self.LINK, [{"label": "", "template": "", "max_ep": 12, "first_ep": 1}])
        wl.link_profile(self.LINK, 0, "Kaguya-sama S2")
        wl.change_watched(self.LINK, 0, added=[1, 2, 3])
        wl.set_parts(self.LINK, self.parts())
        parts = wl.find(self.LINK)["parts"]
        self.assertEqual(3, len(parts))                                    # no fourth, left-over row
        self.assertEqual(("Kaguya-sama S2", [1, 2, 3], 2), (parts[1]["profile"], parts[1]["watched"],
                                                            parts[1]["anilist_id"]))
        self.assertEqual((None, []), (parts[0]["profile"], parts[0]["watched"]))
        # Read again (a new episode out): each season keeps its own.
        wl.change_watched(self.LINK, 2, added=[1])
        wl.set_parts(self.LINK, self.parts())
        parts = wl.find(self.LINK)["parts"]
        self.assertEqual([[], [1, 2, 3], [1]], [p["watched"] for p in parts])

    def test_the_sites_seasons_take_the_anilist_ones(self):
        wl = self.wl
        wl.add("Kaguya-sama S2", self.LINK, "anilist.co")
        wl.set_parts(self.LINK, self.parts())
        wl.change_watched(self.LINK, 1, added=[1, 2])
        wl.change_watched(self.LINK, 2, added=[5])
        site = "https://witanime.site/anime/kaguya-sama/"
        self.assertEqual(site, wl.move_to_site(self.LINK, site, "witanime.site"))
        # A page with every season, labelled: matched by season number.
        wl.set_parts(site, [{"label": "Season 2", "template": "https://witanime.site/episode/k2-{x}/",
                             "max_ep": 12},
                            {"label": "Season 3", "template": "https://witanime.site/episode/k3-{x}/",
                             "max_ep": 13}])
        parts = wl.find(site)["parts"]
        self.assertEqual([[1, 2], [5]], [p["watched"] for p in parts[:2]])
        self.assertEqual([2, 3], [p.get("anilist_id") for p in parts[:2]])
        self.assertEqual(2, len(parts))                                    # Season 1 held nothing

    def test_a_site_page_of_one_season_takes_the_season_it_was_picked_as(self):
        from utils.watch_later import merge_parts
        old = [dict(p) for p in self.parts()]
        old[1]["watched"] = [4]
        old[0]["watched"] = [1]
        merged = merge_parts(old, [{"label": "", "template": "https://witanime.site/episode/k2-{x}/",
                                    "max_ep": 12}], anilist_id=2)
        self.assertEqual(([4], 2), (merged[0]["watched"], merged[0]["anilist_id"]))
        self.assertEqual([[4], [1]], [p["watched"] for p in merged])       # Season 1 kept: it holds a watch

    def test_the_library_reads_the_chain(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QApplication
        from ui.watch_later_tab import AniListEpisodesThread
        _APP.append(QApplication.instance() or QApplication([]))
        got = []
        th = AniListEpisodesThread(self.LINK, media_of=lambda a: CHAIN[a])
        th.finished.connect(got.extend, Qt.ConnectionType.DirectConnection)
        th.run()
        self.assertEqual([1, 2, 3], [p["anilist_id"] for p in got])


if __name__ == "__main__":
    unittest.main()
