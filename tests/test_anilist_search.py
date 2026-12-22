"""The Search tab's shows from AniList (core/anilist_search.py) and the download
site's page found only when one is picked (ui/search_tab.SiteLookupThread).

Run with: py -m unittest discover -s tests
"""

import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")
# Several classes here patch utils.config.sites_data. A module first imported
# under that patch keeps the test's dict for the rest of the run (it does
# `from utils.config import sites_data`): the Downloader, first imported inside
# one of these tests, broke the Downloader tests run after it.
__import__("ui.downloader_tab")

FRIEREN_2 = {"id": 182255, "format": "TV", "status": "RELEASING", "episodes": 10, "seasonYear": 2026,
             "synonyms": ["Frieren 2", "葬送のフリーレン 第2期"],
             "title": {"romaji": "Sousou no Frieren 2nd Season", "english": "Frieren: Beyond Journey's End Season 2"},
             "coverImage": {"extraLarge": "https://s4.anilist.co/x/large/bx182255.jpg", "large": "l.jpg"},
             "nextAiringEpisode": {"episode": 7}}
KAGUYA = {"id": 101921, "format": "TV", "status": "FINISHED", "episodes": 12, "seasonYear": 2019,
          "synonyms": [], "title": {"romaji": "Kaguya-sama wa Kokurasetai: Tensai-tachi no Renai Zunousen",
                                    "english": "Kaguya-sama: Love is War"},
          "coverImage": {"extraLarge": None, "large": "https://s4.anilist.co/k.jpg"}, "nextAiringEpisode": None}
MOVIE = {"id": 21519, "format": "MOVIE", "status": "FINISHED", "episodes": 1, "seasonYear": 2016,
         "synonyms": [], "title": {"romaji": "Kimi no Na wa.", "english": "Your Name."},
         "coverImage": {}, "nextAiringEpisode": None}


def answer(media, more=False):
    return json.dumps({"data": {"Page": {"pageInfo": {"hasNextPage": more}, "media": media}}}).encode()


class Results(unittest.TestCase):
    def test_a_page_of_shows(self):
        from core import anilist_search as al
        sent = []

        def request(url, data=None, headers=None):
            sent.append((url, json.loads(data)))
            return answer([FRIEREN_2, KAGUYA, MOVIE, {"id": None},
                           {"id": 9, "status": "NOT_YET_RELEASED", "title": {"romaji": "Soon"}}], more=True)
        results, more = al.search("frieren", 2, request=request)
        self.assertTrue(more)
        self.assertEqual(al.API_URL, sent[0][0])
        self.assertEqual({"q": "frieren", "page": 2}, sent[0][1]["variables"])
        self.assertEqual(3, len(results))         # the id-less one and the one not out yet are dropped
        self.assertIn("status_not: NOT_YET_RELEASED", sent[0][1]["query"])
        frieren, kaguya, movie = results
        self.assertEqual("Sousou no Frieren 2nd Season", frieren["title"])
        # Romaji, then English; never the synonyms (loose: a commercial lists a film's name).
        self.assertEqual(["Sousou no Frieren 2nd Season", "Frieren: Beyond Journey's End Season 2"],
                         frieren["names"])
        self.assertIn("POPULARITY_DESC", sent[0][1]["query"])     # "kaguya": Kaguya-sama first
        self.assertEqual("https://anilist.co/anime/182255", frieren["link"])
        self.assertEqual("https://s4.anilist.co/x/large/bx182255.jpg", frieren["cover_url"])
        self.assertEqual("https://s4.anilist.co/k.jpg", kaguya["cover_url"])
        # Symbols are no reason to drop a title (live: it showed as "Anime").
        from core.anilist_search import names_of
        self.assertEqual(["Sousou no Frieren: ●● no Mahou"], names_of(
            {"title": {"romaji": "Sousou no Frieren: ●● no Mahou", "english": "葬送のフリーレン"}}))
        self.assertTrue(movie["movie"])
        self.assertFalse(frieren["movie"])

    def test_what_each_show_is_in_words(self):
        from core.anilist_search import meta_words
        self.assertEqual("Airing now, 6 of 10 episodes", meta_words(FRIEREN_2))
        self.assertEqual("Series, 2019, 12 episodes", meta_words(KAGUYA))
        self.assertEqual("Movie, 2016", meta_words(MOVIE))
        self.assertEqual("Series, coming soon",
                         meta_words({"format": "TV", "status": "NOT_YET_RELEASED", "seasonYear": 2027}))
        self.assertEqual("Airing now, 1 episode out",
                         meta_words({"format": "ONA", "status": "RELEASING", "seasonYear": 2025,
                                     "nextAiringEpisode": {"episode": 2}}))
        self.assertEqual("Airing now",
                         meta_words({"format": "TV", "status": "RELEASING", "seasonYear": 2025}))

    def test_unreachable_or_unreadable_raises(self):
        from core import anilist_search as al
        from utils.arabic_subs import SubsError

        def down(*a, **k):
            raise SubsError("URLError")
        with self.assertRaises(al.SearchError):
            al.search("x", request=down)
        with self.assertRaises(al.SearchError):
            al.search("x", request=lambda *a, **k: b"<html>")

    def test_what_went_wrong_in_words(self):
        from core import anilist_search as al
        from utils.arabic_subs import SubsError

        def failing(text):
            def request(*a, **k):
                raise SubsError(text)
            return request
        said = {}
        for text in ("HTTP 429", "HTTP 503", "URLError", "TimeoutError"):
            with self.assertRaises(al.SearchError) as caught:
                al.search("x", request=failing(text))
            said[text] = str(caught.exception)
        self.assertIn("too many searches", said["HTTP 429"])
        self.assertIn("having trouble", said["HTTP 503"])
        self.assertIn("Check your connection", said["URLError"])
        self.assertIn("Check your connection", said["TimeoutError"])
        with self.assertRaises(al.SearchError) as caught:
            al.search("x", request=lambda *a, **k: b'{"data": null, "errors": [{"message": "x"}]}')
        self.assertIn("can't read", str(caught.exception))


class SiteMatch(unittest.TestCase):
    def test_only_the_same_title_and_season(self):
        from core.anilist_search import site_match
        names = ["Sousou no Frieren 2nd Season", "Frieren: Beyond Journey's End Season 2"]
        site = [{"title": "Sousou no Frieren", "link": "s1"},
                {"title": "Sousou no Frieren 2nd Season", "link": "s2"}]
        self.assertEqual("s2", site_match(names, site)["link"])
        self.assertIsNone(site_match(names, site[:1]))       # season 1 is another show
        # Live, 2026-12-07: AniList's "Tensaitachi" is witanime's "Tensai-tachi", and
        # witanime's search finds nothing for the whole name, only its first part.
        from core.anilist_search import site_queries
        kaguya = ["Kaguya-sama wa Kokurasetai: Tensaitachi no Renai Zunousen", "Kaguya-sama: Love is War"]
        self.assertEqual(kaguya + ["Kaguya-sama wa Kokurasetai", "Kaguya-sama"], site_queries(kaguya))
        witanime = [{"title": "Kaguya-sama wa Kokurasetai? Tensai-tachi no Renai Zunousen 2nd Season"},
                    {"title": "Kaguya-sama wa Kokurasetai: Tensai-tachi no Renai Zunousen", "link": "k1"},
                    {"title": "Kaguya-sama wa Kokurasetai: Tensai-tachi no Renai Zunousen OVA"}]
        self.assertEqual("k1", site_match(kaguya, witanime)["link"])
        self.assertIsNone(site_match(kaguya, witanime[::2]))
        # Live: witanime has "Gintama" (2006), "Gintama." (2017) and "Gintama°" (2015),
        # all "gintama" once normalized. Written the same way wins; otherwise no guess.
        gintama = [{"title": "Gintama.", "link": "g5"}, {"title": "Gintama°", "link": "g4"},
                   {"title": "Gintama&#039;", "link": "g2"}, {"title": "Gintama", "link": "g1"}]
        self.assertEqual("g1", site_match(["Gintama"], gintama)["link"])
        self.assertEqual("g5", site_match(["Gintama."], gintama)["link"])
        self.assertEqual("g2", site_match(["Gintama'"], gintama)["link"])     # the entity decoded
        self.assertIsNone(site_match(["GINTAMA!"], gintama[2:] + gintama[3:]))  # two could be it
        self.assertEqual("g1", site_match(["GINTAMA!"], gintama)["link"])       # "." "°" "'" are others
        # Live: AniList's season 2 is "Kokurasetai?" with no season number; it
        # matched season 1's page while the "?" was thrown away.
        s2 = ["Kaguya-sama wa Kokurasetai?: Tensaitachi no Renai Zunousen", "Kaguya-sama: Love is War?"]
        self.assertIsNone(site_match(s2, witanime))
        # Written differently, same show (all seen live on witanime).
        for ours, theirs in (("[Oshi no Ko]", "OSHI NO KO"), ("86: Eighty Six", "86 EIGHTY-SIX"),
                             ("HUNTER×HUNTER (2011)", "Hunter x Hunter (2011)"),
                             ("NARUTO: Shippuuden", "Naruto Shippuden"), ("Steins;Gate", "Steins;Gate")):
            self.assertEqual("y", (site_match([ours], [{"title": theirs, "link": "y"}]) or {}).get("link"),
                             ours)
        self.assertIsNone(site_match(["Show"], [{"title": ""}, {"link": "x"}]))
        # Matched by the English title when the site writes that one.
        self.assertEqual("e", site_match(["Shingeki no Kyojin", "Attack on Titan"],
                                         [{"title": "Attack on Titan", "link": "e"}])["link"])


class Lookup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def lookup(self, names, pages):
        from PyQt6.QtCore import Qt
        from ui.search_tab import SiteLookupThread
        asked, found, missing = [], [], []

        def searcher(query, domain):
            asked.append((domain, query))
            got = pages.get((domain, query), [])
            if isinstance(got, Exception):
                raise got
            return got
        th = SiteLookupThread(names, searcher=searcher)
        th.found.connect(lambda *a: found.append(a), Qt.ConnectionType.DirectConnection)
        th.missing.connect(lambda *a: missing.append(a), Qt.ConnectionType.DirectConnection)
        th.run()
        return asked, found, missing

    def test_witanime_first_and_the_first_certain_match_wins(self):
        names = ["Kaguya-sama wa Kokurasetai", "Kaguya-sama: Love is War"]
        asked, found, missing = self.lookup(names, {
            ("witanime.site", "Kaguya-sama wa Kokurasetai"): [
                {"title": "Kaguya-sama wa Kokurasetai: Ultra Romantic", "link": "w3"},
                {"title": "Kaguya-sama wa Kokurasetai", "link": "https://witanime.site/anime/kaguya/"}]})
        self.assertEqual([("Kaguya-sama wa Kokurasetai", "https://witanime.site/anime/kaguya/",
                           "witanime.site")], found)
        self.assertEqual([("witanime.site", "Kaguya-sama wa Kokurasetai")], asked)   # stopped there
        self.assertEqual([], missing)

    def test_animerco_when_witanime_has_no_certain_match(self):
        asked, found, missing = self.lookup(["Show"], {
            ("witanime.site", "Show"): [{"title": "Show Movie", "link": "w"}],
            ("eta.animerco.org", "Show"): [{"title": "Show", "link": "a"}]})
        self.assertEqual([("Show", "a", "eta.animerco.org")], found)
        self.assertEqual(["witanime.site", "eta.animerco.org"], [d for d, _q in asked])

    def test_nothing_certain_says_where_something_came_back(self):
        _asked, found, missing = self.lookup(["Show", "Show EN"], {
            ("witanime.site", "Show EN"): [{"title": "Other", "link": "w"}]})
        self.assertEqual([], found)
        self.assertEqual([("witanime.site", "Show EN", [])], missing)
        _asked, found, missing = self.lookup(["Nowhere"], {})
        self.assertEqual([("", "", [])], missing)

    def test_a_site_that_is_down_is_asked_once_and_said(self):
        """witanime unreachable: its other titles aren't tried (each would wait
        10 s), animerco still is, and "not on the sites" isn't claimed."""
        asked, found, missing = self.lookup(["Show", "Show: The Movie"], {
            ("witanime.site", "Show"): RuntimeError("Witanime search failed: timed out")})
        self.assertEqual([("witanime.site", "Show"), ("eta.animerco.org", "Show"),
                          ("eta.animerco.org", "Show: The Movie")], asked)
        self.assertEqual([("", "", ["witanime.site"])], missing)      # that one, not both


class ResetConnection(unittest.TestCase):
    """animerco resets every connection of some browsers: a new one is used."""
    def browsers(self, *resets, error="unknown error: net::ERR_CONNECTION_RESET"):
        from ui import search_tab as st
        made = []
        for reset in resets:
            b = mock.Mock()
            b.get.side_effect = RuntimeError(error) if reset else None
            made.append(b)
        first, rest = made[0], iter(made[1:])
        for p in (mock.patch.object(st, "_shared_driver", first),
                  mock.patch.object(st, "_make_headless_driver", side_effect=lambda: next(rest))):
            p.start()
            self.addCleanup(p.stop)
        return st, made

    def test_a_stuck_browser_is_replaced_and_the_new_one_kept(self):
        st, (stuck, good) = self.browsers(True, False)
        self.assertIs(good, st.open_page(stuck, "https://eta.animerco.org/?s=x"))
        stuck.quit.assert_called_once_with()
        self.assertEqual(1, stuck.get.call_count)          # the same one is never asked twice
        self.assertIs(good, st._shared_driver)

    def test_it_gives_up_and_leaves_no_stuck_browser_behind(self):
        st, made = self.browsers(True, True, True)
        with self.assertRaises(RuntimeError):
            st.open_page(made[0], "https://eta.animerco.org/?s=x")
        for b in made:
            b.quit.assert_called_once_with()
        self.assertIsNone(st._shared_driver)

    def test_other_errors_and_a_callers_own_browser_are_left_alone(self):
        st, (b, _spare) = self.browsers(True, False, error="net::ERR_NAME_NOT_RESOLVED")
        with self.assertRaises(RuntimeError):
            st.open_page(b, "https://eta.animerco.org/")
        b.quit.assert_not_called()
        own = mock.Mock()
        own.get.side_effect = RuntimeError("net::ERR_CONNECTION_RESET")
        with self.assertRaises(RuntimeError):
            st.open_page(own, "https://eta.animerco.org/")
        own.quit.assert_not_called()


class Tab(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def results(self):
        from core.anilist_search import result
        return [result(FRIEREN_2), result(MOVIE)]

    def test_cards_say_what_the_show_is_and_a_pick_finds_its_page(self):
        from ui.search_tab import AnimeSearchWidget
        w = AnimeSearchWidget()
        self.addCleanup(w.deleteLater)
        w._current_page = 1
        w._site_search = None
        w.on_search_finished(self.results(), True)
        self.assertEqual("2 results", w.lbl_status.text())
        self.assertTrue(w.btn_next_page.isEnabled())
        card = w._cards["https://anilist.co/anime/182255"]
        self.assertEqual("Airing now, 6 of 10 episodes", card.lbl_meta.text())
        self.assertIn("Frieren: Beyond Journey's End Season 2", card.toolTip())
        self.assertTrue(w._cards["https://anilist.co/anime/21519"].movie)

        with mock.patch.object(w, "_pick") as pick:
            card.btn_load.click()
            card.btn_follow.click()
            card.btn_watch_later.click()
        self.assertEqual(["download", "follow", "later"], [c.args[1] for c in pick.call_args_list])
        self.assertEqual("Sousou no Frieren 2nd Season", pick.call_args_list[0].args[0]["title"])

    def test_followed_shows_get_the_heart(self):
        """A result already in the Watchlist is marked (by page, or by one of an
        AniList result's names for a show kept under its site page); following
        one from here marks it at once."""
        from ui.search_tab import AnimeSearchWidget, followed_links
        results = self.results()
        frieren, movie = (r["link"] for r in results)
        self.assertEqual(set(), followed_links(results, []))
        self.assertEqual({frieren}, followed_links(results, [
            {"title": "Sousou no Frieren 2nd Season", "url": "https://witanime.site/anime/f2/"}]))
        self.assertEqual({movie}, followed_links(results, [{"title": "x", "url": movie + "/"}]))
        # A site's own result (no AniList names) matches by its page only.
        site = [{"title": "Sousou no Frieren 2nd Season", "link": "https://witanime.site/anime/f2/"}]
        self.assertEqual(set(), followed_links(site, [{"title": "Sousou no Frieren 2nd Season", "url": "u"}]))

        w = AnimeSearchWidget()
        self.addCleanup(w.deleteLater)
        w._current_page, w._site_search, w._query = 1, None, "frieren"
        with mock.patch("utils.config.get_watchlist",
                        return_value=[{"title": "Sousou no Frieren 2nd Season", "url": "https://w/f2/"}]):
            w.on_search_finished(results, False)
        self.assertEqual("for “frieren”", w.lbl_query.text())
        self.assertTrue(w._cards[frieren].followed)
        self.assertFalse(w._cards[movie].followed)
        self.assertEqual("Following", w._cards[frieren].btn_follow.toolTip())
        w.follow_signal.emit("Movie", "https://witanime.site/movie/m/", "witanime.site", "", movie)
        self.assertTrue(w._cards[movie].followed)

    def test_found_page_goes_on_as_before_with_its_site(self):
        from ui.search_tab import AnimeSearchWidget
        w = AnimeSearchWidget()
        self.addCleanup(w.deleteLater)
        followed, later = [], []
        w.follow_signal.connect(lambda *a: followed.append(a))
        w.watch_later_signal.connect(lambda *a: later.append(a))
        with mock.patch.object(w, "on_result_selected") as load:
            w._picked("download", "Show", "https://eta.animerco.org/animes/show/", "eta.animerco.org", "c")
        load.assert_called_once_with("Show", "https://eta.animerco.org/animes/show/", "c", anilist_id=None)
        self.assertEqual("eta.animerco.org", w._site_domain)      # profile gets animerco's flow
        w._picked("follow", "Show", "https://witanime.site/anime/show/", "witanime.site", "c")
        w._picked("later", "Show", "https://witanime.site/anime/show/", "witanime.site", "c")
        self.assertEqual([("Show", "https://witanime.site/anime/show/", "witanime.site", "c", "")], followed)
        self.assertEqual(followed, later)

    def test_no_certain_match_lists_the_sites_results_or_says_it_is_nowhere(self):
        from ui.search_tab import AnimeSearchWidget
        w = AnimeSearchWidget()
        self.addCleanup(w.deleteLater)
        r = self.results()[0]
        with mock.patch.object(w, "_execute_search") as search:
            w._not_on_sites(r, "download", "witanime.site", "Sousou no Frieren 2nd Season")
        search.assert_called_once_with()
        self.assertEqual(("witanime.site", "Sousou no Frieren 2nd Season"), w._site_search)
        w._current_page = 1
        load = mock.patch.object(w, "on_result_selected").start()
        self.addCleanup(mock.patch.stopall)
        w.on_search_finished([{"title": "Frieren S2", "link": "https://witanime.site/anime/f2/",
                               "cover": ""}])
        self.assertEqual("Pick the show on witanime", w.lbl_status.text())
        self.assertEqual("witanime.site", w._site_domain)
        site_card = w._cards["https://witanime.site/anime/f2/"]
        self.assertIsNone(site_card.lbl_meta)
        site_card.btn_load.click()
        # With the AniList show it was listed for (tests/test_search_edges.py).
        load.assert_called_once_with("Frieren S2", "https://witanime.site/anime/f2/", "", anilist_id=r["id"])
        # A new search goes back to AniList.
        with mock.patch("ui.search_tab.AniListSearchThread") as th:
            w.txt_query.setText("frieren")
            w.perform_search()
        th.assert_called_once_with("frieren", page=1)
        self.assertIsNone(w._site_search)

        with mock.patch("ui.search_tab.TorrentCheckThread"):
            w._not_on_sites(r, "download", "", "")              # on no site: torrents next
        self.assertIn("on torrent sites", w.ph_title.text())


class TabEdges(unittest.TestCase):
    """Edge cases of the Search tab's flow (2026-12-07 review)."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def tab(self):
        from ui.search_tab import AnimeSearchWidget
        w = AnimeSearchWidget()
        self.addCleanup(w.deleteLater)
        return w

    def test_pages_stay_on_the_query_searched_not_the_box(self):
        w = self.tab()
        with mock.patch("ui.search_tab.AniListSearchThread") as th:
            w.txt_query.setText("  sousou   no frieren ")
            w.perform_search()
            w.txt_query.setText("bleach")          # edited, Enter not pressed
            w._on_next_page()
        self.assertEqual([mock.call("sousou no frieren", page=1), mock.call("sousou no frieren", page=2)],
                         th.call_args_list)

    def test_a_blank_search_shows_the_seasons(self):
        # Nothing to search for: the seasons again (tests/test_search_browse.py),
        # not a search for "".
        w = self.tab()
        with mock.patch("ui.search_tab.AniListSearchThread") as th, \
                mock.patch("ui.search_tab.BrowseThread") as browse:
            w.txt_query.setText("   ")
            w.perform_search()
        th.assert_not_called()
        self.assertEqual(w._now_key, browse.call_args.args[0])
        self.assertFalse(w.browse_tabs.isHidden())

    def test_a_follow_lookup_survives_a_new_search_and_keeps_the_grids_site(self):
        from core.anilist_search import result
        w = self.tab()
        made = []

        class Lookup:
            def __init__(self, names, background=False):
                from PyQt6.QtCore import QObject, pyqtSignal

                class S(QObject):
                    found = pyqtSignal(str, str, str)
                    missing = pyqtSignal(str, str, bool)
                    finished = pyqtSignal()
                self._s = S()
                self.found, self.missing, self.finished = self._s.found, self._s.missing, self._s.finished
                self.background = background
                self.interrupted = False
                made.append(self)

            def requestInterruption(self):
                self.interrupted = True

            def isRunning(self):
                return True

            def start(self):
                pass
        followed = []
        w.follow_signal.connect(lambda *a: followed.append(a))
        r = result(KAGUYA)
        with mock.patch("ui.search_tab.SiteLookupThread", Lookup), \
                mock.patch("ui.search_tab.TorrentCheckThread") as torrents, \
                mock.patch("ui.search_tab.AniListSearchThread"), mock.patch("ui.search_tab.InfoBar"):
            w._pick(r, "follow", "cover")
            w._pick(r, "follow", "cover")          # heart pressed twice: one torrent check
            self.assertEqual(1, torrents.call_count)
            self.assertTrue(torrents.return_value.background)
            answered = torrents.return_value.answered.connect.call_args.args[0]
            answered(False, "")                    # no torrent: its site page, as before
            torrents.return_value.finished.connect.call_args.args[0]()
            w._pick(r, "follow", "cover")          # the site lookup still running: not again
            self.assertEqual(1, len(made))
            self.assertTrue(made[0].background)
            w.txt_query.setText("frieren")
            w.perform_search()                     # the grid changes hands...
            self.assertFalse(made[0].interrupted)  # ...the follow carries on
            w._site_domain = "eta.animerco.org"    # season cards from animerco on screen
            made[0].found.emit("Kaguya-sama", "https://witanime.site/anime/kaguya/", "witanime.site")
            made[0].finished.emit()
            w._pick(r, "follow", "cover")          # done: it can be asked again
            self.assertEqual(2, torrents.call_count)
        # With its AniList page: an entry kept under it moves here (no second one).
        self.assertEqual([("Kaguya-sama", "https://witanime.site/anime/kaguya/", "witanime.site", "cover",
                           "https://anilist.co/anime/101921")],
                         followed)
        self.assertEqual("eta.animerco.org", w._site_domain)

    def test_a_download_lookup_gives_way_to_a_new_search(self):
        from core.anilist_search import result
        w = self.tab()
        with mock.patch("ui.search_tab.SiteLookupThread") as lookup, \
                mock.patch("ui.search_tab.TorrentCheckThread") as torrents, \
                mock.patch("ui.search_tab.AniListSearchThread"):
            lookup.return_value.background = False
            w._pick(result(KAGUYA), "download", "c")
            self.assertIn("torrent sites", w.ph_sub.text())
            self.assertFalse(torrents.return_value.background)          # stopped by a new search
            torrents.return_value.answered.connect.call_args.args[0](False, "")   # not on torrent
            self.assertEqual(mock.call(["Kaguya-sama wa Kokurasetai: Tensai-tachi no Renai Zunousen",
                                        "Kaguya-sama: Love is War"], background=False),
                             lookup.call_args)
            found = lookup.return_value.found.connect.call_args.args[0]
            w.txt_query.setText("frieren")
            w.perform_search()
            lookup.return_value.requestInterruption.assert_called()
            with mock.patch.object(w, "on_result_selected") as load:
                found("Kaguya-sama", "link", "witanime.site")      # arrived late: ignored
            load.assert_not_called()

    def test_a_torrent_answer_after_a_new_search_is_ignored(self):
        from core.anilist_search import result
        w = self.tab()
        with mock.patch("ui.search_tab.TorrentCheckThread") as torrents, \
                mock.patch("ui.search_tab.AniListSearchThread"):
            w._pick(result(KAGUYA), "download", "c")
            answered = torrents.return_value.answered.connect.call_args.args[0]
            w.txt_query.setText("frieren")
            w.perform_search()
            with mock.patch.object(w, "_take_from_torrents") as take:
                answered(True, "")
            take.assert_not_called()

    def test_sites_down_is_not_called_missing(self):
        from core.anilist_search import result
        w = self.tab()
        with mock.patch("ui.search_tab.TorrentCheckThread"):
            w._not_on_sites(result(KAGUYA), "download", "", "", down=["eta.animerco.org"])
        self.assertEqual("animerco didn't answer, so trying torrents.", w.ph_sub.text())
        with mock.patch("ui.search_tab.InfoBar") as bar, mock.patch("ui.search_tab.TorrentCheckThread") as th:
            w._not_on_sites(result(KAGUYA), "later", "", "", down=["eta.animerco.org"])
        # It may be on the site that's down: not kept by torrent.
        self.assertEqual("Couldn't check every site", bar.warning.call_args.args[0])
        th.assert_not_called()

    def test_errors_and_empty_pages_say_what_to_do(self):
        w = self.tab()
        w._current_page, w._site_search = 1, None
        w.on_search_error("AniList has had too many searches in the last minute. Wait a minute and try again.")
        self.assertIn("too many searches", w.ph_sub.text())
        self.assertTrue(w.paginator_container.isHidden())
        w._site_search = ("witanime.site", "Kaguya-sama")
        w.on_search_finished([])
        self.assertIn("witanime has nothing for “Kaguya-sama”", w.ph_sub.text())
        w._current_page = 3
        w.on_search_finished([], False)
        self.assertEqual("No more results", w.ph_title.text())
        self.assertFalse(w.btn_next_page.isEnabled())


class Posters(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def test_posters_wait_a_bounded_time_and_stop_when_the_page_is_left(self):
        import tempfile
        from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, Qt
        from PyQt6.QtGui import QColor, QImage
        from ui import anilist_posters as ap, search_tab as st
        img = QImage(46, 65, QImage.Format.Format_RGB32)
        img.fill(QColor("#336699"))
        data = QByteArray()
        buf = QBuffer(data)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        media = [dict(FRIEREN_2, id=i, coverImage={"extraLarge": f"https://s4.anilist.co/c{i}.png"})
                 for i in range(1, 9)]
        timeouts, posters = [], []

        def request(url, data_=None, headers=None, timeout=None, data=None):
            if url == "https://graphql.anilist.co":
                return answer(media)
            timeouts.append(timeout)
            return bytes(data_ or b"") or bytes(buf.data())
        cache = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, cache, True)
        th = st.AniListSearchThread("frieren", request=request)
        th.cover_loaded.connect(lambda link, im: posters.append((link, im.width())),
                                Qt.ConnectionType.DirectConnection)
        with mock.patch.object(ap, "_covers_cache_dir", return_value=cache):
            th.run()
            self.assertEqual(8, len(posters))
            self.assertEqual({ap.COVER_TIMEOUT}, set(timeouts))
            self.assertEqual(400, posters[0][1])                 # scaled for high-DPI cards
            # Second time: from the cache, nothing fetched.
            timeouts.clear()
            posters.clear()
            st.AniListSearchThread("frieren", request=request).run()
            self.assertEqual([], timeouts)
            # Left while the posters come: none is handed over after that.
            posters.clear()
            gone = st.AniListSearchThread("frieren", request=request)
            gone.finished.connect(lambda *a: setattr(gone, "isInterruptionRequested", lambda: True),
                                  Qt.ConnectionType.DirectConnection)
            gone.cover_loaded.connect(lambda *a: posters.append(a), Qt.ConnectionType.DirectConnection)
            gone.run()
        self.assertEqual([], posters)

class TorrentOnly(unittest.TestCase):
    """A show no download site has, got by torrent (2026-12-07)."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self):
        from ui import search_tab as st
        self.profiles = {}
        for patch in (mock.patch.object(st, "sites_data", self.profiles), mock.patch.object(st, "save_config"),
                      mock.patch("utils.config.sites_data", self.profiles)):
            patch.start()
        self.addCleanup(mock.patch.stopall)

    def tab(self):
        from ui.search_tab import AnimeSearchWidget
        w = AnimeSearchWidget()
        self.addCleanup(w.deleteLater)
        return w

    def test_episodes_out(self):
        from core.anilist_search import episodes_out
        self.assertEqual(6, episodes_out(FRIEREN_2))                  # airing: the aired ones
        self.assertEqual(12, episodes_out(KAGUYA))
        self.assertEqual(1, episodes_out(MOVIE))
        self.assertEqual(1, episodes_out({"status": "RELEASING", "episodes": 24}))   # schedule unknown
        self.assertEqual(1, episodes_out({"status": "FINISHED"}))

    def test_a_profile_with_no_site_and_reopening_it(self):
        from ui.search_tab import open_or_create_torrent_profile
        names = ["Kaguya-sama wa Kokurasetai?: Tensaitachi no Renai Zunousen", "Kaguya-sama: Love is War?"]
        name, created, new_range = open_or_create_torrent_profile(names[0], names, 112641, 12)
        self.assertEqual(("Kaguya-sama wa Kokurasetai Tensaitachi no Renai Zunousen", True, None),
                         (name, created, new_range))                   # "?" and ":" can't be in a folder
        p = self.profiles[name]
        self.assertEqual("", p["url"])
        self.assertEqual({}, p["step_paths"])
        self.assertEqual("1-12", p["last_episodes"])
        self.assertEqual([1, 12], p["episode_bounds"])
        self.assertEqual(names, p["torrent_names"])                   # as written, "?" kept
        # The same AniList show again, three more episodes out: opened, range moved on.
        again = open_or_create_torrent_profile("Other name", names, 112641, 15)
        self.assertEqual((name, False, "13-15"), again)
        self.assertEqual(1, len(self.profiles))
        # Another show with the same name gets its own.
        other, created, _r = open_or_create_torrent_profile(names[0], names, 999, 1)
        self.assertTrue(created)
        self.assertEqual(f"{name} (2)", other)
        self.assertEqual("1", self.profiles[other]["last_episodes"])

    def test_the_torrent_search_uses_anilists_names(self):
        from core import torrent
        nobody = mock.patch("core.right_show.show_of", return_value=None)      # Kitsu isn't asked who it is
        nobody.start()
        self.addCleanup(nobody.stop)
        self.profiles["Show X"] = {"url": "", "torrent_names": ["Show X?", "Show X EN"]}
        with mock.patch("utils.watch_later.entries", return_value=[]):
            self.assertEqual((["Show X", "Show X?", "Show X EN"], 1), torrent.show_names("Show X"))
        found = [{"ep": 1, "season": 1, "seeders": 5, "source": "nyaa", "name": "Show X", "group": "G",
                  "res": "1080p"}]
        def sources(seadex=(), nyaa=(), pack=(), torrentio=()):
            def run(value):
                def search(*a, **k):
                    if isinstance(value, Exception):
                        raise value
                    return list(value)
                return mock.Mock(side_effect=search)
            return {name: run(v) for name, v in (("_seadex_releases", seadex), ("_episode_releases", nyaa),
                                                 ("_pack_releases", pack), ("_torrentio_releases", torrentio))}
        # Stops at the first source that has it: the slow ones aren't asked.
        fakes = sources(nyaa=found)
        with mock.patch.multiple(torrent, **fakes):
            self.assertTrue(torrent.has_releases(["Show X"], 1))
        self.assertEqual(1, fakes["_episode_releases"].call_args.args[2])   # episode 1
        fakes["_pack_releases"].assert_not_called()
        fakes["_torrentio_releases"].assert_not_called()
        down = torrent.TorrentError("Nyaa didn't answer")
        with mock.patch.multiple(torrent, **sources(nyaa=down, torrentio=found)):
            self.assertTrue(torrent.has_releases(["Show X"], 1))       # Nyaa down, Torrentio has it
        with mock.patch.multiple(torrent, **sources(nyaa=[dict(found[0], seeders=0)])):
            self.assertFalse(torrent.has_releases(["Show X"], 1))      # nobody seeds it
        with mock.patch.multiple(torrent, **sources(nyaa=down, torrentio=torrent.TorrentError("x"))):
            with self.assertRaises(torrent.TorrentError):
                torrent.has_releases(["Show X"], 1)

    def test_check_thread(self):
        from PyQt6.QtCore import Qt
        from core.torrent import TorrentError
        from ui.search_tab import TorrentCheckThread
        asked, said = [], []

        def check(names, season):
            asked.append((names, season))
            return True
        th = TorrentCheckThread(["Show 2nd Season", "Show EN"], check=check)
        th.answered.connect(lambda *a: said.append(a), Qt.ConnectionType.DirectConnection)
        th.run()
        self.assertEqual([(["Show 2nd Season", "Show EN"], 2)], asked)
        self.assertEqual([(True, "")], said)

        def down(names, season):
            raise TorrentError("Nyaa didn't answer")
        th = TorrentCheckThread(["Show"], check=down)
        th.answered.connect(lambda *a: said.append(a), Qt.ConnectionType.DirectConnection)
        th.run()
        self.assertEqual((False, "Nyaa didn't answer"), said[-1])

    def test_no_site_goes_to_the_torrents_and_makes_the_profile(self):
        from core.anilist_search import result
        w = self.tab()
        made = []
        w.profile_created_signal.connect(made.append)
        r = result(dict(KAGUYA, id=555))
        with mock.patch("ui.search_tab.TorrentCheckThread") as th, mock.patch("ui.search_tab.InfoBar"):
            w._not_on_sites(r, "download", "", "", down=False)
            th.assert_called_once_with(r["names"])
            self.assertIn("on torrent sites", w.ph_title.text())
            answered = th.return_value.answered.connect.call_args.args[0]
            answered(True, "")
        self.assertEqual(["Kaguya-sama wa Kokurasetai Tensai-tachi no Renai Zunousen"], made)
        self.assertEqual(555, self.profiles[made[0]]["anilist_id"])
        self.assertEqual("1-12", self.profiles[made[0]]["last_episodes"])

    def test_nothing_on_torrent_or_nobody_answering(self):
        from core.anilist_search import result
        w = self.tab()
        r = result(MOVIE)
        w._torrent_answer(r, False, "")
        self.assertEqual("Nowhere to download it from", w.ph_title.text())
        self.assertIn("no torrent has its first episode", w.ph_sub.text())
        w._torrent_answer(r, False, "", down=["eta.animerco.org"])     # only the site that failed
        self.assertEqual("animerco didn't answer", w.ph_title.text())
        self.assertIn("isn't on witanime, and no torrent", w.ph_sub.text())
        w._torrent_answer(r, False, "", down=["witanime.site", "eta.animerco.org"])
        self.assertEqual("witanime and animerco didn't answer", w.ph_title.text())
        self.assertNotIn("isn't on", w.ph_sub.text())
        w._torrent_answer(r, False, "Nyaa didn't answer")
        self.assertEqual("Couldn't check the torrent sites", w.ph_title.text())
        self.assertEqual({}, self.profiles)

    def test_a_late_answer_is_ignored(self):
        from core.anilist_search import result
        w = self.tab()
        with mock.patch("ui.search_tab.TorrentCheckThread") as th, mock.patch("ui.search_tab.AniListSearchThread"):
            w._by_torrent(result(KAGUYA))
            answered = th.return_value.answered.connect.call_args.args[0]
            w.txt_query.setText("frieren")
            w.perform_search()
            answered(True, "")
        self.assertEqual({}, self.profiles)

    def test_unsure_on_the_site_lists_it_with_the_torrent_way_beside(self):
        from core.anilist_search import result
        w = self.tab()
        r = result(KAGUYA)
        with mock.patch.object(w, "_execute_search"):
            w._not_on_sites(r, "download", "witanime.site", "Kaguya-sama")
        w._current_page = 1
        w.on_search_finished([{"title": "Kaguya-sama S2", "link": "https://witanime.site/anime/k2/", "cover": ""}])
        self.assertFalse(w.btn_torrent.isHidden())
        with mock.patch.object(w, "_by_torrent") as by:
            w.btn_torrent.click()
        by.assert_called_once_with(r)
        w.on_search_finished([])                                       # nothing there either
        self.assertFalse(w.btn_torrent.isHidden())
        with mock.patch("ui.search_tab.AniListSearchThread"):
            w.txt_query.setText("frieren")
            w.perform_search()
        self.assertTrue(w.btn_torrent.isHidden())
        w._current_page = 1
        w.on_search_finished([result(FRIEREN_2)], False)              # AniList results: no button
        self.assertTrue(w.btn_torrent.isHidden())

    def test_following_a_show_no_site_has_keeps_it_by_its_anilist_page(self):
        from core.anilist_search import result
        w = self.tab()
        r = result(KAGUYA)
        followed, later = [], []
        w.follow_signal.connect(lambda *a: followed.append(a))
        w.watch_later_signal.connect(lambda *a: later.append(a))
        with mock.patch("ui.search_tab.TorrentCheckThread") as th, mock.patch("ui.search_tab.InfoBar") as bar:
            w._not_on_sites(r, "follow", "", "", cover="c")
            w._not_on_sites(r, "follow", "", "", cover="c")             # pressed twice: one check
            self.assertEqual(1, th.call_count)
            self.assertTrue(th.return_value.background)                 # a new search doesn't stop it
            answered = th.return_value.answered.connect.call_args.args[0]
            answered(True, "")
            self.assertEqual([(r["title"], "https://anilist.co/anime/101921", "anilist.co", "c", "")], followed)
            w._not_on_sites(r, "later", "", "", cover="c")
            th.return_value.answered.connect.call_args.args[0](True, "")
            self.assertEqual([(r["title"], "https://anilist.co/anime/101921", "anilist.co", "c", "")], later)
            # No torrent has it, or nobody answered: said, and nothing kept.
            w._follow_answer(r, "follow", "c", False, "")
            w._follow_answer(r, "later", "c", False, "Nyaa didn't answer")
        self.assertEqual(["Nowhere to download it from", "Couldn't check the torrent sites"],
                         [c.args[0] for c in bar.warning.call_args_list])
        self.assertIn("so it wasn't followed", bar.warning.call_args_list[0].args[1])
        self.assertEqual(1, len(followed))
        self.assertEqual(1, len(later))

    def test_the_downloader_takes_a_profile_with_no_site_by_torrent(self):
        import types
        from ui import downloader_tab as dt
        self.profiles["Show X"] = {"url": "", "step_paths": {}, "torrent_names": ["Show X"]}
        tab = types.SimpleNamespace(_checking=False, combo_site=mock.Mock(currentText=lambda: "Show X"),
                                    download_source=lambda: "site", _start_torrent=mock.Mock())
        with mock.patch.object(dt, "sites_data", self.profiles):
            dt.DownloaderWidget.start_task(tab)
        tab._start_torrent.assert_called_once_with("Show X")

class TorrentFollowAndLibrary(unittest.TestCase):
    """Following a show no site has, and keeping it in the Library, by its
    AniList page: checked on AniList and torrents, downloaded by torrent
    (2026-12-08)."""

    LINK = "https://anilist.co/anime/239"
    AIRING = {"id": 239, "format": "TV", "status": "RELEASING", "episodes": 24,
              "title": {"romaji": "Gankutsuou", "english": "Gankutsuou: The Count of Monte Cristo"},
              "coverImage": {}, "nextAiringEpisode": {"episode": 9, "airingAt": 1_800_000_000}}

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self):
        import tempfile
        from ui import search_tab as st
        from utils import watch_later as wl
        import shutil
        self.profiles = {}
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for patch in (mock.patch.object(st, "sites_data", self.profiles), mock.patch.object(st, "save_config"),
                      mock.patch("utils.config.sites_data", self.profiles),
                      mock.patch("utils.config.save_config"),
                      mock.patch.dict("utils.config.app_settings", {"watchlist": []}),
                      mock.patch.object(wl, "FILE", os.path.join(self.tmp, "watch_later.json"))):
            patch.start()
        self.addCleanup(mock.patch.stopall)

    # ---- AniList by id
    def test_the_anilist_page_and_one_show_by_id(self):
        from core import anilist_search as al
        self.assertEqual(239, al.anilist_id_of(self.LINK))
        self.assertEqual(239, al.anilist_id_of("anilist.co/anime/239/Gankutsuou/"))
        self.assertIsNone(al.anilist_id_of("https://witanime.site/anime/x/"))
        self.assertIsNone(al.anilist_id_of(None))
        sent = []

        def request(url, data=None, headers=None):
            sent.append(json.loads(data))
            return json.dumps({"data": {"Media": self.AIRING}}).encode()
        self.assertEqual(239, al.media(239, request)["id"])
        self.assertEqual({"id": 239}, sent[0]["variables"])
        with self.assertRaises(al.SearchError):
            al.media(239, lambda *a, **k: json.dumps({"data": {"Media": None}}).encode())
        with self.assertRaises(al.SearchError):
            al.media(239, mock.Mock(side_effect=OSError("URLError")))
        self.assertEqual("", al.release_day({"nextAiringEpisode": None}))
        import time
        from core.schedule import DAY_ORDER
        self.assertEqual(DAY_ORDER[(time.localtime(1_800_000_000).tm_wday + 2) % 7],
                         al.release_day(self.AIRING))

    def test_a_finished_season_says_so_instead_of_having_no_day(self):
        """Tensei Shitara Ken Deshita II after its last episode (2026-12-17): AniList
        has no next airing, so no day -- and says FINISHED, which the Watchlist keeps
        so the board leaves it out rather than say "Day not known yet". A
        season on a break (no date yet) keeps the day it aired on."""
        from core import anilist_search as al
        from ui.watchlist_tab import check_torrent_only
        self.assertFalse(al.season_over(self.AIRING))
        finished = dict(self.AIRING, status="FINISHED", episodes=8, nextAiringEpisode=None)
        self.assertTrue(al.season_over(finished))
        self.assertTrue(al.season_over(dict(finished, status="CANCELLED")))
        entry = {"url": self.LINK, "title": "Gankutsuou", "seen_max": 8, "latest_max": 8,
                 "release_day": "wednesday"}
        info = check_torrent_only(entry, lambda aid: finished, lambda ep: ep <= 8)[1]
        self.assertEqual(("", True), (info["release_day"], info["finished"]))
        on_break = dict(self.AIRING, status="RELEASING", nextAiringEpisode=None)
        info = check_torrent_only(entry, lambda aid: on_break, lambda ep: ep <= 8)[1]
        self.assertFalse(info["finished"])
        self.assertNotIn("release_day", info)                   # Wednesday stays
        info = check_torrent_only(entry, lambda aid: self.AIRING, lambda ep: ep <= 8)[1]
        self.assertEqual((al.release_day(self.AIRING), False), (info["release_day"], info["finished"]))

    # ---- the Watchlist
    def test_checking_a_followed_show_no_site_has(self):
        from ui.watchlist_tab import check_torrent_only
        entry = {"url": self.LINK, "title": "Gankutsuou", "seen_max": None, "latest_max": None}
        asked = []

        def out_up_to(top):
            def out(ep):
                asked.append(ep)
                return ep <= top
            return out
        # The first check: what has aired is the baseline, no torrent asked.
        latest, info = check_torrent_only(entry, lambda aid: self.AIRING, out_up_to(99))
        self.assertEqual(8, latest)
        self.assertEqual([], asked)
        self.assertEqual(["Gankutsuou", "Gankutsuou: The Count of Monte Cristo"], info["torrent_names"])
        self.assertTrue(info["release_day"])
        # Nothing aired since: no torrent asked either.
        entry.update(seen_max=8, latest_max=8)
        self.assertEqual(8, check_torrent_only(entry, lambda aid: self.AIRING, out_up_to(99))[0])
        self.assertEqual([], asked)
        # Two more aired, a torrent for the first only: the newest is asked first.
        aired = dict(self.AIRING, nextAiringEpisode={"episode": 11, "airingAt": 1})
        self.assertEqual(9, check_torrent_only(entry, lambda aid: aired, out_up_to(9))[0])
        self.assertEqual([10, 9], asked)
        # Back after a season: one question, not sixteen.
        asked.clear()
        finished = dict(self.AIRING, status="FINISHED", nextAiringEpisode=None)
        self.assertEqual(24, check_torrent_only(entry, lambda aid: finished, out_up_to(24))[0])
        self.assertEqual([24], asked)
        # Nobody answers: nothing new.
        def down_out(ep):
            raise OSError("Nyaa and Torrentio couldn't be reached")
        self.assertEqual(8, check_torrent_only(entry, lambda aid: aired, down_out)[0])
        # AniList down: counting up from the last found, three at most.
        down = mock.Mock(side_effect=OSError("down"))
        entry["torrent_names"] = ["Gankutsuou"]
        asked.clear()
        self.assertEqual((11, {}), check_torrent_only(entry, down, out_up_to(99)))
        self.assertEqual([9, 10, 11], asked)
        self.assertEqual((None, {}), check_torrent_only(entry, down, out_up_to(8)))   # nothing learned
        self.assertEqual((None, {}), check_torrent_only(dict(entry, seen_max=None), down, out_up_to(8)))

    def test_a_show_anilist_has_no_count_for(self):
        from core.anilist_search import aired_episodes
        from ui import watchlist_tab as wt
        no_schedule = dict(self.AIRING, nextAiringEpisode=None)            # airing, schedule unknown
        hiatus = dict(self.AIRING, status="HIATUS", nextAiringEpisode=None)
        self.assertIsNone(aired_episodes(no_schedule))
        self.assertIsNone(aired_episodes(hiatus))
        self.assertIsNone(aired_episodes({"status": "FINISHED", "episodes": None}))
        self.assertEqual(8, aired_episodes(self.AIRING))
        self.assertEqual(24, aired_episodes(dict(self.AIRING, status="FINISHED", nextAiringEpisode=None)))
        # First check: the torrents' newest is the baseline, not a guessed 1.
        entry = {"url": self.LINK, "seen_max": None}
        self.assertEqual(5, wt.check_torrent_only(entry, lambda aid: no_schedule, lambda ep: ep <= 5)[0])
        with mock.patch.object(wt, "FIRST_PROBE", 4):
            self.assertEqual(4, wt.check_torrent_only(entry, lambda aid: hiatus, lambda ep: True)[0])
        # After that: up from the last one found.
        entry.update(seen_max=5, latest_max=5)
        self.assertEqual(7, wt.check_torrent_only(entry, lambda aid: no_schedule, lambda ep: ep <= 7)[0])
        self.assertEqual(5, wt.check_torrent_only(entry, lambda aid: no_schedule, lambda ep: ep <= 5)[0])
    def test_the_check_needs_no_browser_for_it(self):
        from PyQt6.QtCore import Qt
        from ui.watchlist_tab import WatchlistCheckThread
        entry = {"url": self.LINK, "title": "Gankutsuou", "seen_max": 8, "latest_max": 8}
        done, info, total = [], [], []
        th = WatchlistCheckThread([entry], torrent_check=lambda w: (10, {"release_day": "monday"}))
        direct = Qt.ConnectionType.DirectConnection
        th.entry_done.connect(lambda *a: done.append(a), direct)
        th.entry_info.connect(lambda *a: info.append(a), direct)
        th.all_done.connect(total.append, direct)
        with mock.patch("ui.search_tab._make_headless_driver") as driver:
            th.run()
        driver.assert_not_called()
        # Its AniList page is its episode link; everything is "on torrent", so the site count is the same.
        self.assertEqual([(self.LINK, 10, 2, self.LINK, False, 10)], done)
        self.assertEqual([(self.LINK, {"release_day": "monday"})], info)
        self.assertEqual([2], total)

    def test_its_row_download_new_and_day(self):
        from ui import watchlist_tab as wt
        entry = {"url": self.LINK, "title": "Gankutsuou", "domain": "anilist.co", "seen_max": 8,
                 "latest_max": 10, "site_max": 8, "new_count": 2, "latest_template": self.LINK}
        self.assertEqual(("2 new episodes, up to episode 10", wt.t.AMBER), wt.status_words(entry))
        self.assertEqual(("Gankutsuou", self.LINK, "anilist.co", 10, "9-10"),
                         wt.WatchlistWidget._pending_download(entry))
        card = wt.WatchCard(dict(entry, release_day="monday"))
        self.addCleanup(card.deleteLater)
        self.assertTrue(card.lbl_site.text().startswith("Torrent"))
        # AniList's names and day are kept; the sites' schedules don't touch it.
        import utils.config as cfg
        cfg.app_settings["watchlist"] = [dict(entry)]
        w = mock.Mock()
        wt.WatchlistWidget._on_entry_info(w, self.LINK, {"torrent_names": ["Gankutsuou"],
                                                         "release_day": "monday", "other": 1})
        self.assertEqual("monday", cfg.app_settings["watchlist"][0]["release_day"])
        self.assertEqual(["Gankutsuou"], cfg.app_settings["watchlist"][0]["torrent_names"])
        self.assertNotIn("other", cfg.app_settings["watchlist"][0])
        w.refresh_cards.assert_called_once()
        with mock.patch.object(wt, "ScheduleThread") as sched:
            wt.WatchlistWidget.refresh_schedule(mock.Mock(_schedule_thread=None))
        sched.assert_not_called()                                      # nothing for the sites to read

    def test_download_new_takes_torrents_only(self):
        import types
        from ui import downloader_tab as dt
        import utils.config as cfg
        cfg.app_settings["watchlist"] = [{"url": self.LINK, "title": "Gankutsuou",
                                          "torrent_names": ["Gankutsuou", "Gankutsuou EN"]}]
        begun = []
        tab = types.SimpleNamespace(
            _checking=False, txt_dir=mock.Mock(text=lambda: self.tmp),
            chk_headless=mock.Mock(isChecked=lambda: True), txt_webhook=mock.Mock(text=lambda: ""),
            _begin_download=lambda p: begun.append((p, dict(self.profiles.get(p["site"]) or {}))))
        tab._start_torrent_watch = lambda *a: dt.DownloaderWidget._start_torrent_watch(tab, *a)
        with mock.patch.object(dt, "sites_data", self.profiles), mock.patch.object(dt, "signals") as sig:
            dt.DownloaderWidget.start_watch_download(tab, "Gankutsuou", self.LINK, "anilist.co", "9-10")
            params, profile = begun[-1]
            self.assertEqual("torrent", params["source"])
            self.assertNotIn("site_fallback", params)                  # no site to fall back on
            self.assertEqual([9, 10], params["episodes_list"])
            self.assertEqual("Gankutsuou", params["site"])
            # _transient: the run's token (hold_transient), 1 only in the process's first run.
            self.assertEqual((["Gankutsuou", "Gankutsuou EN"], 239, True, ""),
                             (profile["torrent_names"], profile["anilist_id"], bool(profile["_transient"]),
                              profile["url"]))
            # The in-memory profile goes when the task ends.
            cleanup = sig.task_finished.connect.call_args.args[0]
            self.assertIs(cleanup, sig.task_cancelled.connect.call_args.args[0])
            cleanup([])
            self.assertNotIn("Gankutsuou", self.profiles)
            # Its torrent profile from Search, when there is one, under its own name.
            self.profiles["Gankutsuou (2)"] = {"url": "", "anilist_id": 239, "torrent_names": ["G"]}
            dt.DownloaderWidget.start_watch_download(tab, "Gankutsuou", self.LINK, "anilist.co", "9")
            self.assertEqual("Gankutsuou (2)", begun[-1][0]["site"])
            self.assertNotIn("_transient", self.profiles["Gankutsuou (2)"])

    def test_its_profile_is_found_and_grows(self):
        from ui.search_tab import raise_episode_bound
        from ui.week_board import profile_for
        self.profiles["Count"] = {"url": "", "anilist_id": 239, "episode_bounds": [1, 8]}
        self.profiles["Other"] = {"url": "https://witanime.site/episode/x-{x}/", "episode_bounds": [1, 8]}
        self.assertEqual("Count", raise_episode_bound(self.profiles, self.LINK, 10))
        self.assertEqual([1, 10], self.profiles["Count"]["episode_bounds"])
        self.assertEqual([1, 8], self.profiles["Other"]["episode_bounds"])
        self.assertEqual("Count", profile_for({"url": self.LINK, "title": "Gankutsuou"}, self.profiles))

    def test_the_cloud_service_isnt_sent_it(self):
        import utils.config as cfg
        cfg.app_settings.update(cloud_service_url="https://svc", cloud_subscriber_id="1", cloud_token="t",
                                watchlist=[{"url": self.LINK, "title": "G"},
                                           {"url": "https://witanime.site/anime/x/", "title": "X"}])
        sent = []

        def urlopen(req, timeout=None):
            sent.append(json.loads(req.data))
            raise OSError("offline")
        with mock.patch("urllib.request.urlopen", urlopen):
            try:
                cfg.cloud_sync_watchlist(_allow_recovery=False)
            except OSError:
                pass
        self.assertEqual(["https://witanime.site/anime/x/"], [i["url"] for i in sent[0]["items"]])

    # ---- the Library
    def test_its_episodes_come_from_anilist(self):
        from PyQt6.QtCore import Qt
        from ui.watch_later_tab import AniListEpisodesThread
        got, errors = [], []
        th = AniListEpisodesThread(self.LINK, media_of=lambda aid: self.AIRING)
        th.finished.connect(got.extend, Qt.ConnectionType.DirectConnection)
        th.run()
        self.assertEqual([{"label": "", "template": "", "max_ep": 8, "first_ep": 1,
                           "names": ["Gankutsuou", "Gankutsuou: The Count of Monte Cristo"],
                           "anilist_id": 239, "season": 1}], got)
        th = AniListEpisodesThread(self.LINK, media_of=mock.Mock(side_effect=OSError("AniList down")))
        th.error.connect(errors.append, Qt.ConnectionType.DirectConnection)
        th.run()
        self.assertIn("Couldn't reach AniList", errors[0])

    def test_downloading_it_from_the_library(self):
        import types
        from utils import watch_later as wl
        from ui import watch_later_tab as wlt
        wl.add("Gankutsuou", self.LINK, "anilist.co")
        wl.set_parts(self.LINK, [{"label": "", "template": "", "max_ep": 8, "first_ep": 1}])
        wl.update(self.LINK, torrent_names=["Gankutsuou", "Gankutsuou EN"])
        entry = wl.find(self.LINK)
        self.assertTrue(wl.torrent_only(entry))
        self.assertEqual((0, list(range(1, 9))), wl.missing_episodes(entry, self.tmp))
        ready = []
        ns = types.SimpleNamespace(refresh=lambda: None, window=lambda: None,
                                   profile_ready=types.SimpleNamespace(emit=ready.append))
        with mock.patch.object(wlt, "sites_data", self.profiles), mock.patch.object(wlt, "save_config"), \
                mock.patch.object(wlt, "InfoBar") as bar:
            name = wlt.WatchLaterWidget.download(ns, entry, 0, episodes=[3, 4])
        bar.warning.assert_not_called()
        self.assertEqual(["Gankutsuou"], ready)
        self.assertEqual({"url": "", "anilist_id": 239, "torrent_names": ["Gankutsuou", "Gankutsuou EN"],
                          "last_episodes": "3-4"},
                         {k: self.profiles[name][k] for k in ("url", "anilist_id", "torrent_names",
                                                              "last_episodes")})
        self.assertEqual("Gankutsuou", wl.find(self.LINK)["parts"][0]["profile"])
        # Read again from AniList: the season, its profile and what was watched stay.
        wl.change_watched(self.LINK, 0, added=[1])
        wl.set_parts(self.LINK, [{"label": "", "template": "", "max_ep": 9, "first_ep": 1}])
        part = wl.find(self.LINK)["parts"]
        self.assertEqual((1, 9, "Gankutsuou", [1]),
                         (len(part), part[0]["max_ep"], part[0]["profile"], part[0]["watched"]))

    def test_a_torrent_profiles_download_lands_in_the_library(self):
        from utils import watch_later as wl
        self.profiles["Count"] = {"url": "", "anilist_id": 239, "torrent_names": ["Gankutsuou"],
                                  "episode_bounds": [1, 24]}
        self.assertTrue(wl.record_download("Count", "1-3", "Success", ""))
        e = wl.find(self.LINK)
        self.assertEqual(("Count", "anilist.co", "watching", ["Gankutsuou"]),
                         (e["title"], e["domain"], e["status"], e["torrent_names"]))
        self.assertEqual([("", 24, "Count")], [(p["template"], p["max_ep"], p["profile"]) for p in e["parts"]])
        self.assertEqual("1-3", e["history"][0]["episodes"])
        # Already in the Library, its season not linked yet: linked, not a second season.
        wl.remove(self.LINK)
        wl.add("Gankutsuou", self.LINK, "anilist.co")
        wl.set_parts(self.LINK, [{"label": "", "template": "", "max_ep": 24, "first_ep": 1}])
        self.assertTrue(wl.record_download("Count", "4", "Success", ""))
        parts = wl.find(self.LINK)["parts"]
        self.assertEqual([("", "Count")], [(p["template"], p["profile"]) for p in parts])
        # Any other profile with no site isn't one.
        self.profiles["Hand made"] = {"url": ""}
        self.assertFalse(wl.record_download("Hand made", "1", "Success", ""))

class WatchlistLibraryEdges(unittest.TestCase):
    """Edge cases in the Watchlist and the Library (2026-12-08)."""

    LINK = "https://anilist.co/anime/239"

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self):
        import shutil
        import tempfile
        from ui import search_tab as st
        from utils import watch_later as wl
        self.profiles = {}
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for patch in (mock.patch.object(st, "sites_data", self.profiles), mock.patch.object(st, "save_config"),
                      mock.patch("utils.config.sites_data", self.profiles),
                      mock.patch("utils.config.save_config"),
                      mock.patch.dict("utils.config.app_settings", {"watchlist": []}),
                      mock.patch.object(wl, "FILE", os.path.join(self.tmp, "watch_later.json"))):
            patch.start()
        self.addCleanup(mock.patch.stopall)

    def test_a_check_asked_for_while_one_runs_comes_next(self):
        import utils.config as cfg
        from ui import watchlist_tab as wt
        cfg.app_settings["watchlist"] = [{"url": "u1", "title": "A"}, {"url": "u2", "title": "B"}]
        w = wt.WatchlistWidget()
        self.addCleanup(w.deleteLater)
        busy = mock.Mock(isRunning=lambda: True)
        w._check_thread = busy
        with mock.patch.object(wt, "WatchlistCheckThread") as thread:
            w.check_one("u2")
            w.check_one("u2")                                         # twice: once
            thread.assert_not_called()
            self.assertEqual("Waiting to check…", w._cards["u2"].lbl_status.text())
            cfg.app_settings["watchlist"] = [{"url": "u2", "title": "B"}]   # u1 unfollowed meanwhile
            w._queued.append("u1")
            with mock.patch.object(w, "refresh_schedule"):
                w._on_all_done(0)
        self.assertEqual([[{"url": "u2", "title": "B"}]], [c.args[0] for c in thread.call_args_list])
        self.assertIs(busy, w._retired_check)                        # still referenced
        self.assertEqual([], w._queued)

    def test_shows_no_site_has_are_checked_every_time(self):
        from ui.watchlist_tab import entries_airing_today
        entries = [{"url": "https://witanime.site/anime/a/", "release_day": "monday"},
                   {"url": self.LINK, "release_day": "monday"},
                   {"url": "https://witanime.site/anime/b/", "release_day": ""}]
        self.assertEqual([self.LINK, "https://witanime.site/anime/b/"],
                         [e["url"] for e in entries_airing_today(entries, "tuesday")])

    def test_a_row_with_no_poster_gets_anilists(self):
        from PyQt6.QtCore import Qt
        from ui import watchlist_tab as wt
        info = []
        entry = {"url": self.LINK, "title": "G", "seen_max": 8, "latest_max": 8, "cover": ""}
        th = wt.WatchlistCheckThread([entry], torrent_check=lambda w: (8, {"release_day": "",
                                                                            "cover_url": "https://img/x.jpg"}))
        th.entry_info.connect(lambda *a: info.append(a), Qt.ConnectionType.DirectConnection)
        with mock.patch.object(wt.WatchlistCheckThread, "_poster", return_value="C:/covers/x.img") as poster:
            th.run()
        poster.assert_called_once_with(self.LINK, "https://img/x.jpg")
        self.assertEqual([(self.LINK, {"release_day": "", "cover": "C:/covers/x.img"})], info)
        # A row with its poster: not fetched again, and the link never stored.
        info.clear()
        here = os.path.abspath(__file__)
        th = wt.WatchlistCheckThread([dict(entry, cover=here)],
                                     torrent_check=lambda w: (8, {"cover_url": "https://img/x.jpg"}))
        th.entry_info.connect(lambda *a: info.append(a), Qt.ConnectionType.DirectConnection)
        with mock.patch.object(wt.WatchlistCheckThread, "_poster") as poster:
            th.run()
        poster.assert_not_called()
        self.assertEqual([], info)

    def test_the_cloud_status_counts_what_it_syncs(self):
        import utils.config as cfg
        from ui import watchlist_tab as wt
        cfg.app_settings.update(cloud_notify_enabled=True, cloud_subscriber_id="1",
                                watchlist=[{"url": self.LINK}, {"url": "https://witanime.site/anime/x/"}])
        w = wt.WatchlistWidget()
        self.addCleanup(w.deleteLater)
        self.assertIn("1 anime synced", w.lbl_cloud_status.text())

    def test_a_renamed_torrent_profile_is_followed(self):
        from utils import watch_later as wl
        wl.add("Gankutsuou", self.LINK, "anilist.co")
        wl.set_parts(self.LINK, [{"label": "", "template": "", "max_ep": 24, "first_ep": 1}])
        wl.link_profile(self.LINK, 0, "Gankutsuou")
        self.profiles["Count of Monte Cristo"] = {"url": "", "anilist_id": 239, "torrent_names": ["G"]}
        self.profiles["Unrelated"] = {"url": "", "anilist_id": 1, "torrent_names": ["U"]}
        self.assertTrue(wl.resolve_profiles(self.profiles))
        self.assertEqual("Count of Monte Cristo", wl.find(self.LINK)["parts"][0]["profile"])
        self.assertFalse(wl.resolve_profiles(self.profiles))          # nothing more to move

    def test_a_second_torrent_profile_adds_no_second_season(self):
        import utils.config as cfg
        from utils import watch_later as wl
        cover = os.path.abspath(__file__)
        cfg.app_settings["watchlist"] = [{"url": self.LINK, "title": "Kaguya-sama wa Kokurasetai?",
                                          "cover": cover}]
        self.profiles["Kaguya-sama wa Kokurasetai"] = {"url": "", "anilist_id": 239,
                                                       "torrent_names": ["K"], "_transient": True}
        self.assertTrue(wl.record_download("Kaguya-sama wa Kokurasetai", "1", "Success", ""))
        e = wl.find(self.LINK)
        # The Watchlist's title and poster, not the folder name.
        self.assertEqual(("Kaguya-sama wa Kokurasetai?", cover), (e["title"], e["cover"]))
        self.profiles["Kaguya (2)"] = {"url": "", "anilist_id": 239, "torrent_names": ["K"]}
        self.assertTrue(wl.record_download("Kaguya (2)", "2", "Success", ""))
        e = wl.find(self.LINK)
        self.assertEqual(["Kaguya-sama wa Kokurasetai"], [p["profile"] for p in e["parts"]])
        self.assertEqual(["2", "1"], [h["episodes"] for h in e["history"]])

class ShowMovesToASite(unittest.TestCase):
    """A show followed or kept by torrent (no site had it) turns up on a site and
    is hearted / saved again: the entry moves, it isn't kept twice (2026-12-08)."""

    LINK = "https://anilist.co/anime/239"
    SITE = "https://witanime.site/anime/gankutsuou/"
    TEMPLATE = "https://witanime.site/episode/gankutsuou-%d8%a7%d9%84%d8%ad%d9%84%d9%82%d8%a9-{x}/"

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self):
        import shutil
        import tempfile
        from ui import search_tab as st
        from utils import watch_later as wl, anime_news
        self.profiles = {}
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for patch in (mock.patch.object(st, "sites_data", self.profiles), mock.patch.object(st, "save_config"),
                      mock.patch("utils.config.sites_data", self.profiles),
                      mock.patch("utils.config.save_config"),
                      mock.patch.dict("utils.config.app_settings", {"watchlist": []}),
                      mock.patch.object(wl, "FILE", os.path.join(self.tmp, "watch_later.json")),
                      mock.patch.object(anime_news, "FILE", os.path.join(self.tmp, "anime_news.json"))):
            patch.start()
        self.addCleanup(mock.patch.stopall)

    def followed(self, **fields):
        import utils.config as cfg
        entry = dict({"url": self.LINK, "title": "Gankutsuou", "domain": "anilist.co", "seen_max": 20,
                      "latest_max": 22, "notified_max": 22, "site_max": 22, "new_count": 2,
                      "latest_template": self.LINK, "release_day": "monday", "cover": "c.img",
                      "torrent_names": ["Gankutsuou"]}, **fields)
        cfg.app_settings["watchlist"].append(entry)
        return entry

    # ---- the Watchlist
    def test_the_followed_entry_moves_to_the_site(self):
        import utils.config as cfg
        self.followed()
        self.assertTrue(cfg.move_watch(self.LINK, self.SITE, "witanime.site"))
        [e] = cfg.app_settings["watchlist"]
        self.assertEqual((self.SITE, "witanime.site", 20, 22, 22, "c.img", "", 0),
                         (e["url"], e["domain"], e["seen_max"], e["latest_max"], e["notified_max"],
                          e["cover"], e["latest_template"], e["new_count"]))
        self.assertNotIn("site_max", e)                  # the site's own count: its first check
        # Still checked on AniList first: its AniList id and air day stay.
        self.assertEqual((239, "monday"), (e["anilist_id"], e["release_day"]))
        self.assertFalse(cfg.move_watch(self.LINK, self.SITE, "witanime.site"))   # nothing left to move

    def test_followed_both_ways_becomes_one(self):
        import utils.config as cfg
        self.followed()
        cfg.app_settings["watchlist"].append({"url": self.SITE.rstrip("/"), "title": "Gankutsuou",
                                              "seen_max": None, "latest_max": 21, "cover": ""})
        self.assertTrue(cfg.move_watch(self.LINK, self.SITE, "witanime.site"))
        [e] = cfg.app_settings["watchlist"]
        self.assertEqual((self.SITE.rstrip("/"), 20, 22, 22, "c.img"),
                         (e["url"], e["seen_max"], e["latest_max"], e["notified_max"], e["cover"]))

    def test_hearting_it_on_the_site_moves_the_row(self):
        import utils.config as cfg
        from ui import watchlist_tab as wt
        self.followed()
        w = wt.WatchlistWidget()
        self.addCleanup(w.deleteLater)
        with mock.patch.object(wt, "WatchlistCheckThread") as thread, mock.patch.object(wt, "ScheduleThread"), \
                mock.patch.object(wt, "InfoBar") as bar:
            w.follow("Gankutsuou", self.SITE, "witanime.site", "", self.LINK)
        self.assertEqual("Found on the site", bar.success.call_args.args[0])
        self.assertEqual([self.SITE], [e["url"] for e in cfg.app_settings["watchlist"]])
        self.assertEqual([self.SITE], [e["url"] for e in thread.call_args.args[0]])     # checked on the site
        self.assertEqual([self.SITE], list(w._cards))
        # Not followed by torrent before: an ordinary follow.
        with mock.patch.object(wt, "WatchlistCheckThread"), mock.patch.object(wt, "ScheduleThread"), \
                mock.patch.object(wt, "InfoBar") as bar:
            w.follow("Other", "https://witanime.site/anime/other/", "witanime.site", "",
                     "https://anilist.co/anime/5")
        self.assertEqual("Now Watching", bar.success.call_args.args[0])
        self.assertEqual(2, len(cfg.app_settings["watchlist"]))

    # ---- the Library
    def keep(self):
        from utils import watch_later as wl
        wl.add("Gankutsuou", self.LINK, "anilist.co")
        wl.set_parts(self.LINK, [{"label": "", "template": "", "max_ep": 24, "first_ep": 1}])
        wl.link_profile(self.LINK, 0, "Gankutsuou")
        wl.change_watched(self.LINK, 0, added=[1, 2])

    def test_the_kept_entry_moves_and_keeps_its_season(self):
        from utils import watch_later as wl
        self.keep()
        self.assertEqual(self.SITE, wl.move_to_site(self.LINK, self.SITE, "witanime.site"))
        e = wl.find(self.SITE)
        self.assertEqual(("witanime.site", [self.LINK]), (e["domain"], e["aliases"]))
        self.assertFalse(wl.torrent_only(e))
        self.assertFalse(wl.add("Gankutsuou", self.LINK, "anilist.co"))       # its old address finds it
        # The site's one season takes the torrent one's place: profile and watched kept.
        wl.set_parts(self.SITE, [{"label": "", "template": self.TEMPLATE, "max_ep": 24, "first_ep": 1}])
        [part] = wl.find(self.SITE)["parts"]
        self.assertEqual((self.TEMPLATE, "Gankutsuou", [1, 2]), (part["template"], part["profile"], part["watched"]))
        self.assertIsNone(wl.move_to_site(self.LINK, self.SITE, "witanime.site"))   # a site entry isn't moved

    def test_kept_both_ways_becomes_one(self):
        from utils import watch_later as wl
        self.keep()
        # Saved under the site's page with no seasons yet: moving folds the two.
        wl.add("Gankutsuou", self.SITE, "witanime.site")
        self.assertEqual(self.SITE, wl.move_to_site(self.LINK, self.SITE, "witanime.site"))
        [e] = wl.entries()
        self.assertEqual((self.SITE, [self.LINK]), (e["url"], e["aliases"]))
        self.assertEqual([1, 2], sorted({ep for p in e["parts"] for ep in p.get("watched", [])}))

    def test_reading_the_sites_seasons_folds_them_first(self):
        from utils import watch_later as wl
        self.keep()
        wl.add("Gankutsuou", self.SITE, "witanime.site")
        # Same download folder: the site entry's own episode read takes the other in.
        wl.set_parts(self.SITE, [{"label": "", "template": self.TEMPLATE, "max_ep": 24, "first_ep": 1}])
        [e] = wl.entries()
        self.assertEqual(self.SITE, e["url"])
        self.assertIsNone(wl.move_to_site(self.LINK, self.SITE, "witanime.site"))   # nothing left to move
        self.assertFalse(wl.add("Gankutsuou", self.LINK, "anilist.co"))

    def test_saving_it_on_the_site_moves_it_and_its_news(self):
        from utils import watch_later as wl, anime_news
        from ui import watch_later_tab as wlt
        self.keep()
        anime_news.set_match(self.LINK, 239, "Gankutsuou")
        w = wlt.WatchLaterWidget()
        self.addCleanup(w.deleteLater)
        with mock.patch.object(w, "_detect") as detect, mock.patch.object(wlt, "InfoBar") as bar:
            w.add("Gankutsuou", self.SITE, "witanime.site", "", self.LINK)
        self.assertEqual("Found on the site", bar.success.call_args.args[0])
        self.assertEqual(239, wl.find(self.SITE).get("anilist_id"))     # still checked on AniList
        detect.assert_called_once_with(self.SITE)
        self.assertEqual([self.SITE], [e["url"] for e in wl.entries()])
        shows = anime_news.load()["shows"]
        self.assertEqual((239, False), (shows[self.SITE]["anilist_id"], self.LINK in shows))

    # ---- its torrent profile
    def test_the_torrent_profile_takes_the_site(self):
        from ui.search_tab import give_site_to_torrent_profile
        self.profiles["Gankutsuou"] = {"url": "", "step_paths": {}, "next_btn_xpath": "", "anilist_id": 239,
                                       "torrent_names": ["Gankutsuou"], "episode_bounds": [1, 22]}
        self.profiles["Hand made"] = {"url": "", "step_paths": {}}
        self.assertTrue(give_site_to_torrent_profile("Gankutsuou", self.TEMPLATE, "witanime.site", 24))
        p = self.profiles["Gankutsuou"]
        self.assertEqual((self.TEMPLATE, [1, 24], ["Gankutsuou"]), (p["url"], p["episode_bounds"], p["torrent_names"]))
        self.assertTrue(any(p["step_paths"].values()))                         # witanime's click steps
        self.assertFalse(give_site_to_torrent_profile("Gankutsuou", "https://x/{x}", "witanime.site"))  # has one
        self.assertFalse(give_site_to_torrent_profile("Hand made", self.TEMPLATE, "witanime.site"))
        self.assertEqual("", self.profiles["Hand made"]["url"])

    def test_downloading_it_from_search_uses_the_torrent_profile(self):
        from ui.search_tab import AnimeSearchWidget
        self.profiles["Gankutsuou"] = {"url": "", "step_paths": {}, "anilist_id": 239,
                                       "torrent_names": ["Gankutsuou"], "last_episodes": "1-22",
                                       "episode_bounds": [1, 22]}
        w = AnimeSearchWidget()
        self.addCleanup(w.deleteLater)
        w._site_domain = "witanime.site"
        opened = []
        w.profile_created_signal.connect(opened.append)
        with mock.patch("ui.search_tab.InfoBar"):
            name = w._open_or_create_profile("Gankutsuou", self.TEMPLATE, 24, 1, anilist_id=239)
        self.assertEqual(("Gankutsuou", ["Gankutsuou"], ["Gankutsuou"]), (name, opened, list(self.profiles)))
        self.assertEqual((self.TEMPLATE, "23-24"), (self.profiles[name]["url"], self.profiles[name]["last_episodes"]))
        # Another show: a profile of its own, as before.
        with mock.patch("ui.search_tab.InfoBar"):
            other = w._open_or_create_profile("Other", "https://witanime.site/episode/o-{x}/", 3, 1, anilist_id=5)
        self.assertEqual("Other", other)

    def test_a_watchlist_download_gives_it_the_site_too(self):
        import types
        from ui import downloader_tab as dt
        self.profiles["Gankutsuou"] = {"url": "", "step_paths": {}, "anilist_id": 239,
                                       "torrent_names": ["Gankutsuou"]}
        begun = []
        tab = types.SimpleNamespace(
            _checking=False, txt_dir=mock.Mock(text=lambda: self.tmp),
            chk_headless=mock.Mock(isChecked=lambda: True), txt_webhook=mock.Mock(text=lambda: ""),
            _begin_download=begun.append, _warn=mock.Mock())
        with mock.patch.object(dt, "sites_data", self.profiles):
            dt.DownloaderWidget.start_watch_download(tab, "Gankutsuou", self.TEMPLATE, "witanime.site", "23-24")
        tab._warn.assert_not_called()
        self.assertEqual(("Gankutsuou", [23, 24]), (begun[0]["site"], begun[0]["episodes_list"]))
        self.assertEqual(self.TEMPLATE, self.profiles["Gankutsuou"]["url"])     # the site part of the run works