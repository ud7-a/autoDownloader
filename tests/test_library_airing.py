"""An airing anime in the Library (utils/watch_later.py): watching every episode
out so far doesn't make it Completed, and its episode count follows the episodes
that come out. Seen in the app: "Hyouken no Majutsushi ga Sekai wo Suberu II",
airing, in Completed with "5 / 1 watched".

Run with: py -m unittest discover -s tests
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")

URL = "https://witanime.site/anime/hyouken-ii/"
TEMPLATE = "https://witanime.site/episode/hyouken-ii-الحلقة-{x}/"
PROFILE = "Hyouken II"


def news(kind, matched=10, newest=10, url=URL, newest_title="Show"):
    """anime_news's record for the Library anime: matched to AniList `matched`,
    whose newest season is `newest` (named `newest_title`), in state `kind`."""
    return {url: {"anilist_id": matched,
                  "state": {"kind": kind, "anilist_id": newest, "season_title": newest_title}}}


class Base(unittest.TestCase):
    def setUp(self):
        from utils import watch_later as wl
        self.wl = wl
        self.tmp = tempfile.mkdtemp(prefix="aed_airing_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(wl, "FILE", os.path.join(self.tmp, "watch_later.json"))
        p.start()
        self.addCleanup(p.stop)
        self.downloads = os.path.join(self.tmp, "animes")
        self.shows = {}
        # What Anime news knows, instead of its file.
        from utils import anime_news
        p = mock.patch.object(anime_news, "load", side_effect=lambda: {"shows": self.shows,
                                                                     "checked_at": 0, "followed": []})
        p.start()
        self.addCleanup(p.stop)

    def linked(self, max_ep=1):
        wl = self.wl
        wl.add(PROFILE, URL, "witanime.site")
        wl.set_parts(URL, [{"template": TEMPLATE, "max_ep": max_ep, "first_ep": 1}])
        wl.link_profile(URL, 0, PROFILE)

    def play(self, *eps):
        lines = [json.dumps({"path": os.path.join(self.downloads, PROFILE, f"{PROFILE} Ep{ep}.mp4"),
                             "percent": 100.0, "eof": True}) for ep in eps]
        self.wl.apply_progress(lines)
        return self.wl.find(URL)


class SeasonEndedTests(Base):
    def test_what_anime_news_says_when_the_match_is_the_newest_season(self):
        se, entry = self.wl.season_ended, {"url": URL, "title": "Show", "parts": [{}]}
        self.assertIs(False, se(entry, news("airing")))                     # this season airs
        self.assertIs(False, se(entry, news("coming")))                     # not out yet
        self.assertIs(True, se(entry, news("finished")))
        self.assertIs(True, se(entry, news("waiting")))                     # ended, no sequel yet
        self.assertIsNone(se(entry, news("paused")))                        # hiatus: can't tell
        self.assertIsNone(se(entry, news("unknown")))
        self.assertIsNone(se(entry, {}))
        self.assertIsNone(se(entry, {URL: {"anilist_id": None, "state": {"kind": "airing"}}}))

    def test_the_users_library_as_it_was(self):
        # Anime news matches a title to the first season and follows the sequels:
        # which season the entry is comes from the season numbers. These are the
        # records from the Library in the bug report.
        se = self.wl.season_ended
        cases = [
            # (Library title, matched id, newest id, newest title, newest state, ended?)
            ("Hyouken no Majutsushi ga Sekai wo Suberu II", 148116, 212503,
             "The Iceblade Sorcerer Shall Rule the World II", "airing", False),
            ("Black Clover 2nd Season", 97940, 195604, "Black Clover Season 2", "airing", False),
            ("Sousou no Frieren", 154587, 209939, "Sousou no Frieren 3rd Season", "coming", True),
            ("Sousou no Frieren 2nd Season", 154587, 209939, "Sousou no Frieren 3rd Season", "coming", True),
            ("Tongari Boushi no Atelier", 147105, 213702, "Witch Hat Atelier Season 2", "coming", True),
            ("BLEACH: Sennen Kessen-hen - Kashin-tan -", 185874, 185874,
             "BLEACH: Thousand-Year Blood War - The Calamity", "finished", True),
            ("Tengen Toppa Gurren Lagann", 2001, 2001, "Gurren Lagann", "finished", True),
            ("FateZero", 10087, 356, "Fate/stay night", "finished", None),   # numbers don't tell
        ]
        for title, matched, newest, newest_title, kind, expected in cases:
            entry = {"url": URL, "title": title, "parts": [{}]}
            self.assertIs(expected, se(entry, news(kind, matched, newest, newest_title=newest_title)), title)

    def test_several_seasons_in_one_entry_wait_for_the_newest(self):
        entry = {"url": URL, "title": "Show", "parts": [{}, {}]}
        later = dict(matched=10, newest=11, newest_title="Show 2nd Season")
        self.assertIs(False, self.wl.season_ended(entry, news("airing", **later)))
        self.assertIs(True, self.wl.season_ended(entry, news("finished", **later)))
        one = {"url": URL, "title": "Show", "parts": [{}]}
        self.assertIs(True, self.wl.season_ended(one, news("airing", **later)))   # S1 alone: over

    def test_no_news_file_is_unknown(self):
        from utils import anime_news
        with mock.patch.object(anime_news, "load", side_effect=OSError):
            self.assertIsNone(self.wl.season_ended({"url": URL, "parts": []}))


class StatusTests(Base):
    def test_an_airing_anime_isnt_completed(self):
        self.linked(max_ep=1)
        self.shows = news("airing")
        e = self.play(1)
        self.assertEqual(self.wl.WATCHING, e["status"])

    def test_completed_when_it_is_over(self):
        self.linked(max_ep=2)
        self.shows = news("finished")
        self.assertEqual(self.wl.COMPLETED, self.play(1, 2)["status"])

    def test_nothing_known_waits_for_the_last_episode_mark(self):
        self.linked(max_ep=2)
        self.assertEqual(self.wl.WATCHING, self.play(1, 2)["status"])      # might still air
        folder = os.path.join(self.downloads, PROFILE)
        self.wl.record_sources(PROFILE, [3], TEMPLATE, folder, final=3)     # "(Final)" downloaded
        part = self.wl.find(URL)["parts"][0]
        self.assertEqual((3, 3), (part["final_ep"], part["max_ep"]))
        self.assertEqual(self.wl.COMPLETED, self.play(3)["status"])

    def test_the_last_episode_mark_needs_every_episode_up_to_it(self):
        self.linked(max_ep=10)
        self.wl.record_sources(PROFILE, [12], TEMPLATE, os.path.join(self.downloads, PROFILE), final=12)
        self.wl.change_watched(URL, 0, added=range(1, 11))                 # ticked by hand: 1-10
        self.assertEqual(self.wl.WATCHING, self.wl.find(URL)["status"])    # 11 and 12 aren't
        self.wl.change_watched(URL, 0, added=[11, 12])
        self.assertEqual(self.wl.COMPLETED, self.wl.find(URL)["status"])
        # Playing the final episode counts the earlier ones too (as before): done.
        self.assertTrue(self.wl.is_finished(self.wl.find(URL)))

    def test_anime_news_saying_airing_wins_over_a_final_mark(self):
        self.linked(max_ep=3)
        self.wl.record_sources(PROFILE, [3], TEMPLATE, os.path.join(self.downloads, PROFILE), final=3)
        self.shows = news("airing")
        self.assertEqual(self.wl.WATCHING, self.play(1, 2, 3)["status"])

    def test_the_final_mark_survives_a_refresh_and_a_merge(self):
        self.linked(max_ep=3)
        self.wl.record_sources(PROFILE, [3], TEMPLATE, os.path.join(self.downloads, PROFILE), final=3)
        self.wl.set_parts(URL, [{"template": TEMPLATE, "max_ep": 3, "first_ep": 1}])   # Refresh episodes
        self.assertEqual(3, self.wl.find(URL)["parts"][0]["final_ep"])


class CountTests(Base):
    def test_the_count_follows_the_episodes_that_come_out(self):
        self.linked(max_ep=1)
        self.shows = news("airing")
        e = self.play(5)                                   # 1-4 implied, 5 played
        self.assertEqual(5, e["parts"][0]["max_ep"])
        self.assertEqual((5, 5, 0), self.wl.summary(e, self.downloads))
        self.wl.record_sources(PROFILE, [6, 7], TEMPLATE, os.path.join(self.downloads, PROFILE))
        self.assertEqual(7, self.wl.find(URL)["parts"][0]["max_ep"])

    def test_the_total_is_never_below_what_was_watched_or_downloaded(self):
        # A count saved before it grew: max_ep 1, five watched, Ep 6 on disk.
        entry = {"url": URL, "parts": [{"profile": PROFILE, "template": TEMPLATE, "first_ep": 1,
                                        "max_ep": 1, "watched": [1, 2, 3, 4, 5]}]}
        folder = os.path.join(self.downloads, PROFILE)
        os.makedirs(folder)
        open(os.path.join(folder, f"{PROFILE} Ep6.mp4"), "wb").close()
        self.assertEqual((5, 6, 1), self.wl.summary(entry, self.downloads))
        self.assertEqual((0, 0, 0), self.wl.summary({"parts": [{"max_ep": 0}]}, self.downloads))  # unknown


class ReconcileTests(Base):
    def stored(self, status, max_ep=1, watched=(1, 2, 3, 4, 5), by_user=False, url=URL):
        from utils.watch_later import _load, _save
        data = _load()
        e = {"url": url, "title": "x", "domain": "witanime.site", "status": status, "history": [],
             "parts": [{"template": TEMPLATE, "first_ep": 1, "max_ep": max_ep, "watched": list(watched),
                        "profile": PROFILE}]}
        if by_user:
            e["status_by_user"] = True
        data["entries"].append(e)
        _save(data)

    def test_moved_to_completed_while_airing_goes_back(self):
        self.stored(self.wl.COMPLETED)
        self.shows = news("airing")
        self.assertEqual([URL], self.wl.reconcile_statuses())
        e = self.wl.find(URL)
        self.assertEqual(self.wl.WATCHING, e["status"])
        self.assertEqual(5, e["parts"][0]["max_ep"])                       # "5 / 1" put right too

    def test_completed_with_episodes_left_to_watch_goes_back(self):
        # BLEACH Kashin-tan in the report: moved to Completed while its count was
        # stale (2 / 1); the season has ended since, but 2 of 10 are watched.
        self.stored(self.wl.COMPLETED, max_ep=10, watched=(1, 2))
        self.shows = news("finished")
        self.assertEqual([URL], self.wl.reconcile_statuses())
        self.assertEqual(self.wl.WATCHING, self.wl.find(URL)["status"])

    def test_the_users_own_choice_stays(self):
        self.stored(self.wl.COMPLETED, by_user=True)
        self.shows = news("airing")
        self.assertEqual([], self.wl.reconcile_statuses())
        self.assertEqual(self.wl.COMPLETED, self.wl.find(URL)["status"])

    def test_unknown_leaves_a_completed_anime_alone(self):
        self.stored(self.wl.COMPLETED)
        self.assertEqual([], self.wl.reconcile_statuses())
        self.assertEqual(self.wl.COMPLETED, self.wl.find(URL)["status"])

    def test_finished_now_moves_to_completed(self):
        self.stored(self.wl.WATCHING, max_ep=5)
        self.shows = news("finished")
        self.assertEqual([URL], self.wl.reconcile_statuses())
        self.assertEqual(self.wl.COMPLETED, self.wl.find(URL)["status"])

    def test_watch_later_is_never_moved(self):
        self.stored(self.wl.LATER, max_ep=5)
        self.shows = news("finished")
        self.assertEqual([], self.wl.reconcile_statuses())

    def test_choosing_a_status_by_hand_marks_it_the_users(self):
        self.stored(self.wl.WATCHING, max_ep=5)
        self.wl.set_status(URL, self.wl.COMPLETED)
        self.assertTrue(self.wl.find(URL)["status_by_user"])

    def test_the_library_reconciles_when_it_opens(self):
        import inspect
        from ui import watch_later_tab
        self.assertIn("wl.reconcile_statuses()", inspect.getsource(watch_later_tab.WatchLaterWidget.showEvent))


def airing_news(next_at, episodes=12, next_ep=6, url=URL, kind="airing"):
    return {url: {"anilist_id": 10, "state": {"kind": kind, "anilist_id": 10, "season_title": "Show",
                                              "next_at": next_at, "next_ep": next_ep, "when": "Thu 12 Nov",
                                              "episodes": episodes}}}


class SeasonNewsTests(Base):
    def test_anime_news_keeps_the_season_length_and_next_episode(self):
        from utils import anime_news
        from tests.test_news import m
        media = dict(m(4, "Clover S2", status="RELEASING", start=(2026, 10, 3),
                       next_ep={"episode": 6, "airingAt": 1_900_000_000}), episodes=13)
        s = anime_news.describe(media, "RELEASING")
        self.assertEqual((13, 6, 1_900_000_000), (s["episodes"], s["next_ep"], s["next_at"]))
        self.assertIsNone(anime_news.describe(dict(media, episodes=None), "RELEASING")["episodes"])

    def test_what_news_says_about_this_very_season(self):
        entry = {"url": URL, "title": "Show", "parts": [{}]}
        n = self.wl.season_news(entry, airing_news(1_900_000_000))
        self.assertEqual((False, True, 1_900_000_000, 6, 12, "Thu 12 Nov"),
                         (n["ended"], n["applies"], n["next_at"], n["next_ep"], n["episodes"], n["when"]))
        later = news("airing", matched=10, newest=11, newest_title="Show 2nd Season")
        n = self.wl.season_news(entry, later)                          # about another season
        self.assertEqual((True, False, None, None), (n["ended"], n["applies"], n["next_at"], n["episodes"]))
        self.assertEqual(None, self.wl.season_news(entry, {})["ended"])


class AniListCountTests(Base):
    def entry(self, watched=(9, 10)):
        return {"url": URL, "title": "Show", "parts": [{"first_ep": 9, "max_ep": 10,
                                                        "watched": list(watched)}]}

    def test_fewer_episodes_than_anilist_lists_isnt_finished(self):
        # BLEACH Kashin-tan: the site's list read early (Ep 9-10), AniList: 13.
        self.assertFalse(self.wl.is_finished(self.entry(), ended=True, total=13))
        self.assertTrue(self.wl.is_finished(self.entry(), ended=True, total=2))   # counted, not numbered
        self.assertTrue(self.wl.is_finished(self.entry(), ended=True, total=None))

    def test_the_library_moves_it_back(self):
        from utils.watch_later import _load, _save
        data = _load()
        data["entries"].append(dict(self.entry(), status=self.wl.COMPLETED, domain="witanime.site",
                                    history=[]))
        _save(data)
        self.shows = {URL: {"anilist_id": 10, "state": {"kind": "finished", "anilist_id": 10,
                                                        "season_title": "Show", "episodes": 13}}}
        self.assertEqual([URL], self.wl.reconcile_statuses())
        self.assertEqual(self.wl.WATCHING, self.wl.find(URL)["status"])


class AiringRefreshTests(Base):
    def test_which_lists_are_read_again(self):
        self.linked(max_ep=5)
        now = 2_000_000_000
        e = self.wl.find(URL)
        checked = e["parts_checked_at"]                               # set_parts noted the read
        self.assertGreater(checked, 0)
        self.shows = airing_news(next_at=checked + 10)                 # a new episode since
        self.assertEqual([URL], self.wl.airing_due(now=now))
        self.shows = airing_news(next_at=checked - 10, next_ep=5)      # read after it aired, and it's there
        self.assertEqual([], self.wl.airing_due(now=now))
        # Read after it aired but it wasn't on the site yet (5 known, Ep 6 out):
        # read again (tests/test_library_edges2.py).
        self.shows = airing_news(next_at=checked - 10)
        self.assertEqual([URL], self.wl.airing_due(now=now))
        self.shows = airing_news(next_at=now + 3600)                   # not out yet
        self.assertEqual([], self.wl.airing_due(now=now))
        self.shows = airing_news(next_at=checked + 10, kind="finished")
        self.assertEqual([], self.wl.airing_due(now=now))

    def test_a_folder_only_anime_has_no_page_to_read(self):
        from utils.watch_later import _load, _save
        data = _load()
        data["entries"].append({"url": "local://Show", "title": "Show", "status": "watching",
                                "parts": [{"max_ep": 3}], "history": []})
        _save(data)
        self.shows = airing_news(next_at=1, url="local://Show")
        self.assertEqual([], self.wl.airing_due(now=2_000_000_000))

    def test_the_library_reads_them_one_at_a_time(self):
        import types
        from ui.watch_later_tab import WatchLaterWidget
        self.linked(max_ep=5)
        fake = types.SimpleNamespace(_detect=mock.Mock())
        fake._next_airing = lambda: WatchLaterWidget._next_airing(fake)
        with mock.patch.object(self.wl, "airing_due", return_value=[URL, "https://gone/", URL]):
            WatchLaterWidget._refresh_airing(fake)
            self.assertEqual(1, fake._detect.call_count)               # one browser at a time
            WatchLaterWidget._refresh_airing(fake)                      # while busy: no second round
            self.assertEqual(1, fake._detect.call_count)
            after = fake._detect.call_args.kwargs["after"]
            after()                                                    # done: the next one (gone skipped)
            self.assertEqual(2, fake._detect.call_count)
            fake._detect.call_args.kwargs["after"]()
            self.assertFalse(fake._airing_busy)

    def test_the_library_starts_it_when_it_opens(self):
        import inspect
        from ui import watch_later_tab
        src = inspect.getsource(watch_later_tab.WatchLaterWidget.showEvent)
        self.assertIn("self._refresh_airing", src)


class CardNoteTests(Base):
    """The Library card says a season is still coming out: why a fully watched
    anime stays in Watching."""

    def test_the_words(self):
        from ui.watch_later_tab import airing_note
        n = {"applies": True, "kind": "airing", "next_ep": 6, "when": "Thu 12 Nov"}
        self.assertEqual("Airing · Ep 6 on Thu 12 Nov", airing_note(n))
        self.assertEqual("Airing", airing_note(dict(n, next_ep=None)))
        self.assertEqual("Starts April 2027", airing_note(dict(n, kind="coming", when="April 2027")))
        self.assertEqual("Not out yet", airing_note(dict(n, kind="coming", when="No date yet")))
        self.assertEqual("", airing_note(dict(n, kind="finished")))
        self.assertEqual("", airing_note(dict(n, applies=False)))       # about another season
        self.assertEqual("", airing_note(None))

    def test_on_the_card(self):
        import os as _os
        _os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        self._app = QApplication.instance() or QApplication([])
        from ui import watch_later_tab as tab
        self.linked(max_ep=5)
        self.shows = airing_news(next_at=2_000_000_000)
        entry = self.wl.find(URL)
        with mock.patch.object(tab, "_download_dir", return_value=self.downloads):
            row = tab.EntryRow(entry, news=self.wl.season_news(entry))
            self.addCleanup(row.deleteLater)
            self.assertEqual(" · Airing · Ep 6 on Thu 12 Nov", row.airing.text())
            plain = tab.EntryRow(entry)
            self.addCleanup(plain.deleteLater)
            self.assertIsNone(plain.airing)

    def test_the_list_reads_anime_news_once(self):
        import inspect
        from ui import watch_later_tab
        src = inspect.getsource(watch_later_tab.WatchLaterWidget._build_rows)
        self.assertIn("news=wl.season_news(e, shows)", src)
        self.assertEqual(1, src.count("news_records("))


class SourcesTests(Base):
    def test_a_scanned_folder_knows_its_final_episode(self):
        from utils import library_scan
        folder = os.path.join(self.downloads, "Show")
        os.makedirs(folder)
        for name in ("Show Ep1.mp4", "Show Ep2.mp4", "Show Ep3 (Final).mp4"):
            open(os.path.join(folder, name), "wb").close()
        e = library_scan._make_entry("Show", "Show", "Show", None, folder, [], {}, duration=lambda p: 0)
        self.assertEqual(3, e["parts"][0]["final_ep"])

    def test_the_engine_passes_the_final_episode(self):
        import inspect
        import core.selenium_engine as eng
        self.assertIn("final=max(finals) if finals else None", inspect.getsource(eng.run_selenium_task))


if __name__ == "__main__":
    unittest.main()
