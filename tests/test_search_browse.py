"""Search before you type (design B of .taste-skill/search_idle_compare): two
seasons before the one airing now, now, two after, and the top anime, from
AniList (core/anilist_search.browse), in Search's own result cards."""
import datetime
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock


def media(i, status="FINISHED", start=None, **extra):
    m = {"id": i, "format": "TV", "status": status, "episodes": 12, "seasonYear": 2026,
         "title": {"romaji": f"Show {i}", "english": None},
         "coverImage": {"extraLarge": "", "large": ""}, "nextAiringEpisode": None,
         "startDate": start or {"year": 2026, "month": None, "day": None}}
    m.update(extra)
    return m


def answer(items, more=False):
    return json.dumps({"data": {"Page": {"pageInfo": {"hasNextPage": more}, "media": items}}}).encode()


class Seasons(unittest.TestCase):

    def test_the_season_airing_now_and_two_each_side(self):
        from core import anilist_search as al
        self.assertEqual(("FALL", 2026), al.season_of(datetime.date(2026, 12, 21)))
        self.assertEqual(("WINTER", 2027), al.season_of(datetime.date(2027, 1, 1)))
        self.assertEqual(("SPRING", 2027), al.season_of(datetime.date(2027, 4, 1)))
        self.assertEqual(("SUMMER", 2027), al.season_of(datetime.date(2027, 9, 30)))
        self.assertEqual(["Spring 2026", "Summer 2026", "Fall 2026", "Winter 2027", "Spring 2027"],
                         [al.season_label(*s) for s in al.seasons_around(datetime.date(2026, 12, 21))])
        # Across the turn of the year the other way.
        self.assertEqual([("FALL", 2026), ("WINTER", 2027), ("SPRING", 2027), ("SUMMER", 2027), ("FALL", 2027)],
                         al.seasons_around(datetime.date(2027, 5, 5)))

    def test_when_a_show_not_out_yet_starts(self):
        from core.anilist_search import meta_words, start_words
        self.assertEqual("starts 3 Apr", start_words({"startDate": {"year": 2027, "month": 4, "day": 3}}))
        self.assertEqual("starts May", start_words({"startDate": {"year": 2027, "month": 5, "day": None}}))
        self.assertEqual("coming soon", start_words({"startDate": {"year": 2027}}))
        self.assertEqual("coming soon", start_words({}))
        self.assertEqual("Movie, starts May", meta_words(
            {"format": "MOVIE", "status": "NOT_YET_RELEASED", "startDate": {"month": 5}}))
        self.assertEqual("Series, coming soon", meta_words({"format": "TV", "status": "NOT_YET_RELEASED"}))

    def test_an_airing_show_says_when_its_next_episode_airs(self):
        from core import anilist_search as al
        now = datetime.datetime(2026, 12, 21, 12, 0).timestamp()           # a Monday, noon
        at = datetime.datetime(2026, 12, 27, 18, 30).timestamp()           # Sunday evening
        airing = {"format": "TV", "status": "RELEASING", "episodes": 24,
                  "nextAiringEpisode": {"episode": 11, "airingAt": at}}
        self.assertEqual("Ep 11 of 24, Sun 18:30", al.meta_words(airing, now=now))
        self.assertEqual("Ep 11, Sun 18:30", al.meta_words(dict(airing, episodes=None), now=now))
        self.assertEqual("today 18:30", al.airing_when(at, now=at - 3600))
        self.assertEqual("tomorrow 18:30", al.airing_when(at, now=at - 86400))
        self.assertEqual("Sun 27 Dec", al.airing_when(at, now=at - 9 * 86400))
        # A page kept from before it aired: the week after, the episode after.
        self.assertEqual((12, at + al.WEEK), al.next_airing(airing, now=at + 60))
        self.assertEqual((13, at + 2 * al.WEEK), al.next_airing(airing, now=at + al.WEEK + 60))
        # Never past the last episode: then what's out, as before.
        last = dict(airing, episodes=11)
        self.assertIsNone(al.next_airing(last, now=at + 60))
        self.assertEqual("Airing now, 10 of 11 episodes", al.meta_words(last, now=at + 60))
        # No time from AniList: as before.
        self.assertEqual("Airing now, 10 of 24 episodes",
                         al.meta_words(dict(airing, nextAiringEpisode={"episode": 11}), now=now))

    def test_the_heading_says_which_page_it_is(self):
        from ui.search_tab import browse_heading
        self.assertEqual(("Airing now", "Fall 2026, most watched first"), browse_heading("FALL-2026", "FALL-2026"))
        self.assertEqual(("Spring 2026", "Most watched first"), browse_heading("SPRING-2026", "FALL-2026"))
        self.assertEqual(("Coming in Winter 2027", "Most anticipated first"),
                         browse_heading("WINTER-2027", "FALL-2026"))
        self.assertEqual(("Top anime", "Highest rated on AniList"), browse_heading("top", "FALL-2026"))


class Browse(unittest.TestCase):

    def setUp(self):
        self.cache = tempfile.mkdtemp(prefix="aed_browse_")
        self.addCleanup(shutil.rmtree, self.cache, True)

    def test_a_season_asks_for_it_most_watched_first(self):
        from core import anilist_search as al
        asked = []

        def request(url, data=None, headers=None, timeout=15):
            asked.append(json.loads(data))
            return answer([media(1), media(2, "NOT_YET_RELEASED", {"year": 2027, "month": 4, "day": 3})], True)
        results, more = al.browse("SPRING-2027", 2, request=request)
        self.assertTrue(more)
        self.assertEqual({"page": 2, "season": "SPRING", "year": 2027}, asked[0]["variables"])
        self.assertIn("POPULARITY_DESC", asked[0]["query"])
        self.assertNotIn("status_not", asked[0]["query"])      # a coming season is all not-out-yet
        self.assertEqual([False, True], [r["upcoming"] for r in results])
        self.assertEqual("Series, starts 3 Apr", results[1]["meta"])
        self.assertEqual(2, results[1]["media"]["id"])          # its record, for Anime news

    def test_the_top_anime_highest_rated_and_out(self):
        from core import anilist_search as al
        asked = []
        al.browse(al.TOP, 1, request=lambda *a, **k: asked.append(json.loads(k["data"])) or answer([media(5)]))
        self.assertEqual({"page": 1}, asked[0]["variables"])
        self.assertIn("SCORE_DESC", asked[0]["query"])
        self.assertIn("status_not: NOT_YET_RELEASED", asked[0]["query"])

    def test_the_rating_out_of_ten(self):
        from core import anilist_search as al
        for score, words in ((91, "9.1"), (90, "9.0"), (100, "10.0"), (None, ""), (0, ""), ("91", ""), (True, "")):
            self.assertEqual(words, al.rating_words({"averageScore": score}), score)
        asked = []
        results, _ = al.browse(al.TOP, 1, request=lambda *a, **k: asked.append(json.loads(k["data"]))
                               or answer([media(5, averageScore=88), media(6)]))
        self.assertIn("averageScore", asked[0]["query"])
        self.assertEqual(["8.8", ""], [r["rating"] for r in results])

    def test_a_page_is_kept_for_a_while(self):
        from core import anilist_search as al
        calls = []

        def request(url, data=None, headers=None, timeout=15):
            calls.append(1)
            return answer([media(len(calls))])
        first, _ = al.browse("FALL-2026", 1, request=request, cache_dir=self.cache, now=1000)
        again, _ = al.browse("FALL-2026", 1, request=request, cache_dir=self.cache, now=1000 + al.BROWSE_TTL - 1)
        self.assertEqual(1, len(calls))
        self.assertEqual(first[0]["id"], again[0]["id"])
        al.browse("FALL-2026", 2, request=request, cache_dir=self.cache, now=1001)     # another page: asked
        self.assertEqual(2, len(calls))
        later_at = 1000 + al.BROWSE_TTL + 1
        later, _ = al.browse("FALL-2026", 1, request=request, cache_dir=self.cache, now=later_at)
        self.assertEqual(3, len(calls))
        self.assertEqual(3, later[0]["id"])
        # A page kept by an older app (fewer fields) is asked again at once.
        with open(os.path.join(self.cache, "browse-FALL-2026-1.json"), "w") as f:
            json.dump({"at": later_at, "page": {"media": [media(99)]}}, f)
        newer, _ = al.browse("FALL-2026", 1, request=request, cache_dir=self.cache, now=later_at + 1)
        self.assertEqual(4, len(calls))
        self.assertEqual(4, newer[0]["id"])
        # A broken cache file is asked again, not an error.
        with open(os.path.join(self.cache, "browse-top-1.json"), "w") as f:
            f.write("{not json")
        al.browse(al.TOP, 1, request=request, cache_dir=self.cache, now=5000)
        self.assertEqual(5, len(calls))

    def test_the_page_saved_last_time_when_anilist_cant_be_reached(self):
        from core import anilist_search as al
        from utils.arabic_subs import SubsError

        def down(*a, **k):
            raise SubsError("URLError")
        al.browse("FALL-2026", 1, request=lambda *a, **k: answer([media(7)], True), cache_dir=self.cache, now=1000)
        later = 1000 + al.BROWSE_TTL + 3 * 3600
        results, more = al.browse("FALL-2026", 1, request=down, cache_dir=self.cache, now=later)
        self.assertEqual([7], [r["id"] for r in results])
        self.assertTrue(more)
        self.assertEqual(1000, results[0]["saved_at"])
        # Back again: asked, and fresh.
        fresh, _ = al.browse("FALL-2026", 1, request=lambda *a, **k: answer([media(8)]), cache_dir=self.cache,
                             now=later)
        self.assertEqual([8], [r["id"] for r in fresh])
        self.assertNotIn("saved_at", fresh[0])
        # Nothing saved, or what was saved is broken: the problem, as before.
        with self.assertRaises(al.SearchError):
            al.browse("FALL-2026", 2, request=down, cache_dir=self.cache, now=later)
        with open(os.path.join(self.cache, "browse-top-1.json"), "w") as f:
            json.dump({"at": 1, "page": "nope"}, f)
        with self.assertRaises(al.SearchError):
            al.browse(al.TOP, 1, request=down, cache_dir=self.cache, now=later)
        with self.assertRaises(al.SearchError):           # unreadable answer, nothing saved
            al.browse("SPRING-2026", 1, request=lambda *a, **k: b"<html>", cache_dir=self.cache, now=later)

    def test_how_long_ago_it_was_saved(self):
        from core.anilist_search import saved_words
        self.assertEqual("Saved less than an hour ago", saved_words(0, now=1800))
        self.assertEqual("Saved 1 hour ago", saved_words(0, now=3600))
        self.assertEqual("Saved 13 hours ago", saved_words(0, now=13.5 * 3600))
        self.assertEqual("Saved yesterday", saved_words(0, now=30 * 3600))
        self.assertEqual("Saved 4 days ago", saved_words(0, now=4 * 86400 + 5))

    def test_problems_say_what_to_do(self):
        from core import anilist_search as al
        from utils.arabic_subs import SubsError

        def down(*a, **k):
            raise SubsError("HTTP 429")
        with self.assertRaises(al.SearchError) as said:
            al.browse("FALL-2026", 1, request=down)
        self.assertIn("too many searches", str(said.exception))
        with self.assertRaises(al.SearchError):
            al.browse("FALL-2026", 1, request=lambda *a, **k: b"<html>")
        with self.assertRaises(al.SearchError):
            al.browse("AUTUMN-26", 1, request=lambda *a, **k: answer([]))


class Page(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def page(self, pages=None):
        """The Search page with AniList answering from `pages` ({(key, page): [media]})."""
        from core import anilist_search as al
        from ui import search_tab as st
        pages = pages or {}
        self.asked = []
        real = al.browse                                   # its parsing stays the real one

        def browse(key, page=1, request=None, cache_dir=None, now=None):
            self.asked.append((key, page))
            items = pages.get((key, page), [media(i + 1) for i in range(3)])
            return real(key, page, request=lambda *a, **k: answer(items, more=True))
        fake = mock.patch.object(al, "browse", side_effect=browse)
        fake.start()
        self.addCleanup(fake.stop)
        sync = mock.patch.object(st.BrowseThread, "start", lambda self: self.run())
        sync.start()
        self.addCleanup(sync.stop)
        bars = mock.patch.object(st, "InfoBar")
        self.infobar = bars.start()
        self.addCleanup(bars.stop)
        w = st.AnimeSearchWidget()
        self.addCleanup(w.deleteLater)
        return w

    def test_the_tabs_and_the_season_airing_now(self):
        from core import anilist_search as al
        w = self.page()
        keys = list(w.browse_tabs.items)
        self.assertEqual(6, len(keys))
        self.assertEqual(al.TOP, keys[-1])
        self.assertEqual("Top anime", w.browse_tabs.items[al.TOP].text())
        self.assertEqual(w._now_key, keys[2])                  # two before it, two after
        self.assertEqual(w._now_key, w.browse_tabs.currentRouteKey())
        w.show_browse()
        self.assertEqual([(w._now_key, 1)], self.asked)
        self.assertEqual("Airing now", w.lbl_status.text())
        self.assertEqual(3, len(w._cards))
        self.assertFalse(w.browse_tabs.isHidden())

    def test_the_rating_is_on_the_top_anime_only(self):
        from core import anilist_search as al
        rated = [media(1, averageScore=91), media(2)]
        w = self.page({(al.TOP, 1): rated})
        w.show_browse()
        self.assertTrue(all(c.lbl_rating is None for c in w._cards.values()))
        w.browse_tabs.setCurrentItem(al.TOP)
        first, second = w._cards.values()
        self.assertEqual("9.1", first.lbl_rating.rating)
        self.assertIsNone(second.lbl_rating)                   # not rated yet: no empty line
        self.assertGreater(first.height(), second.height())

    def test_a_saved_page_says_so(self):
        from core import anilist_search as al
        w = self.page()
        real = al.browse.side_effect

        def saved(key, page=1, request=None, cache_dir=None, now=None):
            results, more = real(key, page, request, cache_dir, now)
            for r in results:
                r["saved_at"] = 0
            return results, more
        al.browse.side_effect = saved
        w.show_browse()
        self.assertEqual("Airing now", w.lbl_status.text())
        self.assertIn("AniList can't be reached right now", w.lbl_query.text())
        self.assertTrue(w.lbl_query.text().startswith("Saved "))

    def test_a_tab_and_the_pages(self):
        from core import anilist_search as al
        w = self.page()
        w.show_browse()
        w.browse_tabs.setCurrentItem(al.TOP)
        self.assertEqual((al.TOP, 1), self.asked[-1])
        self.assertEqual("Top anime", w.lbl_status.text())
        self.assertTrue(w.btn_next_page.isEnabled())
        w._on_next_page()
        self.assertEqual((al.TOP, 2), self.asked[-1])
        # Another tab starts at its first page.
        w.browse_tabs.setCurrentItem(w._now_key)
        self.assertEqual((w._now_key, 1), self.asked[-1])

    def test_a_search_hides_the_seasons_and_an_empty_box_brings_them_back(self):
        w = self.page()
        w.show_browse()
        w.txt_query.setText("frieren")
        with mock.patch.object(w, "_execute_search") as run:
            w.perform_search()
        run.assert_called_once()
        self.assertIsNone(w._browse)
        self.assertTrue(w.browse_tabs.isHidden())
        n = len(self.asked)
        w.txt_query.setText("")                       # emptied: the seasons, where they were left
        self.assertFalse(w.browse_tabs.isHidden())
        self.assertEqual(n + 1, len(self.asked))
        # Enter with nothing typed shows them too, not "Type an anime title".
        w.perform_search()
        self.assertEqual("Airing now", w.lbl_status.text())

    def test_a_show_not_out_yet_is_followed_in_anime_news(self):
        key = "SPRING-2027"
        coming = media(9, "NOT_YET_RELEASED", {"year": 2027, "month": 4, "day": 3})
        w = self.page({(key, 1): [coming, media(10)]})
        w.show_browse(key)
        self.assertEqual("Coming in Spring 2027", w.lbl_status.text())
        card = w._cards["https://anilist.co/anime/9"]
        out = w._cards["https://anilist.co/anime/10"]
        # Under the pointer: no Download on a show not out yet, the other buttons are there.
        for c in (card, out):
            c._set_hover(True)
        self.assertTrue(card.btn_load.isHidden())
        self.assertFalse(card.corner.isHidden())
        self.assertIsNone(card.btn_watch_later)               # the megaphone alone
        self.assertIsNotNone(out.btn_watch_later)
        self.assertFalse(out.btn_load.isHidden())
        card._set_hover(False)
        with mock.patch.object(w, "_pick") as pick:
            card.btn_load.click()                     # nothing to download: it says so
            pick.assert_not_called()
            self.assertIn("isn't out yet", self.infobar.info.call_args.args[0])
            self.assertIn("starts 3 Apr", self.infobar.info.call_args.args[1])
            followed = []
            w.news_follow = lambda m, image=None: followed.append(m) or {"url": "anilist:9"}
            card.btn_follow.click()
            pick.assert_not_called()
        self.assertEqual([9], [m["id"] for m in followed])
        self.assertTrue(card.followed)
        self.assertEqual("Following in Anime news", self.infobar.success.call_args.args[0])
        # Followed already: it says that instead.
        w.news_follow = lambda m, image=None: None
        card.btn_follow.click()
        self.assertEqual("Already in Anime news", self.infobar.info.call_args.args[0])
        # A show that is out downloads as any search result does.
        with mock.patch.object(w, "_pick") as pick:
            w._cards["https://anilist.co/anime/10"].btn_load.click()
        self.assertEqual("download", pick.call_args.args[1])

    def test_a_show_not_airing_is_followed_in_anime_news(self):
        """Finished (or not out yet): nothing new for the Watchlist, so its
        button is Anime news's megaphone and follows it there. An airing show
        keeps the heart and the Watchlist."""
        key = "SPRING-2026"
        airing = media(20, "RELEASING", nextAiringEpisode={"episode": 5})
        w = self.page({(key, 1): [media(21, "FINISHED"), airing, media(22, "NOT_YET_RELEASED")]})
        w.news_tracked = lambda: {22}
        w.show_browse(key)
        done, now, coming = (w._cards[f"https://anilist.co/anime/{i}"] for i in (21, 20, 22))
        self.assertEqual([True, False, True], [c.news for c in (done, now, coming)])
        self.assertEqual("Follow in Anime news", done.btn_follow.toolTip())
        self.assertEqual("Watch for new episodes", now.btn_follow.toolTip())
        self.assertTrue(coming.followed)                       # Anime news follows it already
        self.assertEqual("Following in Anime news", coming.btn_follow.toolTip())
        self.assertEqual("Following in Anime news", coming.mark.toolTip())
        followed = []
        w.news_follow = lambda m, image=None: followed.append(m["id"]) or {"url": f"anilist:{m['id']}"}
        with mock.patch.object(w, "_pick") as pick:
            done.btn_follow.click()
            now.btn_follow.click()
            done.btn_load.click()                              # a finished show still downloads
        self.assertEqual([21], followed)
        self.assertTrue(done.followed)
        self.assertIn("new season", self.infobar.success.call_args.args[1])
        self.assertEqual(["follow", "download"], [c.args[1] for c in pick.call_args_list])

    def test_the_next_tabs_are_fetched_ahead_nearest_first(self):
        from core import anilist_search as al
        w = self.page()
        keys = list(w.browse_tabs.items)
        # Fall 2026 on screen: Summer and Winter next, then Spring 2026, Spring 2027, Top.
        self.assertEqual([keys[1], keys[3], keys[0], keys[4], keys[5]], w._around(keys[2]))
        self.assertEqual([keys[4], keys[3], keys[2], keys[1], keys[0]], w._around(al.TOP))
        # Tests never fetch ahead (AED_NO_AUTO_BROWSE); the app does.
        from ui import search_tab as st
        with mock.patch.object(st.BrowseWarmThread, "start") as start:
            w.warm_browse()
            start.assert_not_called()
            with mock.patch.dict(os.environ, {"AED_NO_AUTO_BROWSE": ""}):
                w.warm_browse()
            start.assert_called_once()
        self.assertEqual([w._now_key], w._threads[-1].keys)

    def test_it_loads_the_first_time_the_page_shows_only(self):
        w = self.page()
        with mock.patch.dict(os.environ, {"AED_NO_AUTO_BROWSE": ""}):
            w.show()
            w.hide()
            w.show()
        self.assertEqual([(w._now_key, 1)], self.asked)
        w.hide()


class Posters(unittest.TestCase):
    """Posters: kept on disk whole, fetched ahead, on connections kept open."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.cache = tempfile.mkdtemp(prefix="aed_posters_")
        self.addCleanup(shutil.rmtree, self.cache, True)

    def png(self):
        from PyQt6.QtCore import QBuffer, QIODevice
        from PyQt6.QtGui import QImage
        img = QImage(230, 325, QImage.Format.Format_RGB32)
        img.fill(0x3366aa)
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        return bytes(buf.data())

    def test_a_poster_is_kept_whole_and_read_back(self):
        from ui.anilist_posters import cached_cover
        fetched = []
        fetch = lambda url, timeout=None: fetched.append(url) or self.png()   # noqa: E731
        img = cached_cover("https://s4.anilist.co/a.png", self.cache, fetch)
        self.assertEqual(400, img.width())                                  # scaled for high-DPI cards
        self.assertGreaterEqual(img.height(), 560)
        self.assertEqual(1, len(os.listdir(self.cache)))                    # no .part left
        self.assertFalse(cached_cover("https://s4.anilist.co/a.png", self.cache, fetch).isNull())
        self.assertIs(True, cached_cover("https://s4.anilist.co/a.png", self.cache, fetch, keep_only=True))
        self.assertEqual(1, len(fetched))
        # Not an image, unreachable, or no longer wanted: None, nothing kept.
        self.assertIsNone(cached_cover("https://s4.anilist.co/b.png", self.cache, lambda u, timeout=None: b"<html>"))
        self.assertIsNone(cached_cover("https://s4.anilist.co/c.png", self.cache,
                                       mock.Mock(side_effect=OSError("down"))))
        self.assertIsNone(cached_cover("https://s4.anilist.co/d.png", self.cache, fetch, stop=lambda: True))
        self.assertEqual(1, len(os.listdir(self.cache)))

    def test_the_tabs_ahead_are_fetched_into_the_caches(self):
        from ui import anilist_posters as ap, search_tab as st
        items = [media(i, coverImage={"extraLarge": f"https://s4.anilist.co/{i}.png", "large": ""})
                 for i in (1, 2, 3)]
        posters = []

        def request(url, data=None, headers=None, timeout=None):
            if url == "https://graphql.anilist.co":
                return answer(items)
            posters.append(url)
            return self.png()
        with mock.patch.object(ap, "_covers_cache_dir", return_value=self.cache):
            st.BrowseWarmThread(["WINTER-2027", "top"], request=request).run()
            self.assertEqual(3, len(posters))                   # the same posters on both pages
            self.assertTrue(os.path.exists(os.path.join(self.cache, "browse-WINTER-2027-1.json")))
            self.assertTrue(os.path.exists(os.path.join(self.cache, "browse-top-1.json")))
            # Again: all from the caches.
            st.BrowseWarmThread(["WINTER-2027", "top"], request=request).run()
            self.assertEqual(3, len(posters))
            # A page shown meanwhile stops it before the next tab.
            stopped = st.BrowseWarmThread(["SPRING-2027"], request=request)
            stopped.isInterruptionRequested = lambda: True     # (a thread not started ignores the request)
            stopped.run()
        self.assertFalse(os.path.exists(os.path.join(self.cache, "browse-SPRING-2027-1.json")))

    def test_posters_share_an_open_connection(self):
        from ui import anilist_posters as ap
        made = []

        class Conn:
            def __init__(self, host, timeout=None):
                self.host, self.sent, self.closed = host, [], False
                made.append(self)

            def request(self, method, path, headers=None):
                if self.sent and self.sent[-1] == "/drop":
                    raise ConnectionResetError("closed by the server")
                self.sent.append(path)

            def getresponse(self):
                status = 302 if self.sent[-1] == "/moved.png" else 200
                return mock.Mock(status=status, read=lambda: b"img:" + self.sent[-1].encode())

            def close(self):
                self.closed = True
        ap._cover_conns.__dict__.clear()
        self.addCleanup(ap._cover_conns.__dict__.clear)
        with mock.patch("http.client.HTTPSConnection", Conn), \
                mock.patch("core.anilist_search._request", return_value=b"followed") as plain:
            self.assertEqual(b"img:/a.png", ap._cover_bytes("https://s4.anilist.co/a.png"))
            self.assertEqual(b"img:/b.png?x=1", ap._cover_bytes("https://s4.anilist.co/b.png?x=1"))
            self.assertEqual(1, len(made))                      # one connection for both
            # A redirect goes through the usual request, which follows it.
            self.assertEqual(b"followed", ap._cover_bytes("https://s4.anilist.co/moved.png"))
            # The server closed the kept connection: once more on a new one.
            made[0].sent.append("/drop")
            self.assertEqual(b"img:/c.png", ap._cover_bytes("https://s4.anilist.co/c.png"))
            self.assertTrue(made[0].closed)
            self.assertEqual(2, len(made))
            # A new connection that fails: said, not tried again.
            made[1].sent.append("/drop")
            with mock.patch.object(Conn, "request", side_effect=OSError("unreachable")):
                with self.assertRaises(OSError):
                    ap._cover_bytes("https://other.host/x.png")
            plain.assert_called_once()


if __name__ == "__main__":
    unittest.main()
