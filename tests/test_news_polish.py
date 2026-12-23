"""Anime news and Library polish: a followed anime's way to its episodes ("Find to
download", the notice that says so, a click on it opening the news), the New
filter and airing order, and each season's "Skip opening" status in the Library's
details window. No test reaches AniList or decodes audio.

Run with: py -m unittest discover -s tests
"""

import json
import os
import shutil
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")

from tests.test_news import FakeAniList, m  # noqa: E402
from tests.test_news_edges import TabBase  # noqa: E402


def airing(id=10, title="Clover", at=None, english=None):
    return m(id, title, status="RELEASING", start=(2026, 10, 3), english=english,
             next_ep={"episode": 6, "airingAt": at or time.time() + 86400})


class FollowedToDownloadTests(TabBase):
    def tab(self, followed, records, library=()):
        self.write_file({"shows": records, "checked_at": time.time(), "followed": followed})
        p = mock.patch("ui.news_tab.library_shows", return_value=list(library))
        p.start()
        self.addCleanup(p.stop)
        from ui.news_tab import NewsWidget
        w = NewsWidget()
        self.addCleanup(w.deleteLater)
        w.refresh()
        return w

    def airing_state(self, anilist_id, next_at=None):
        return dict(self.state("airing"), anilist_id=anilist_id, next_at=next_at)

    def test_the_sites_name_is_the_romaji_one(self):
        frieren = m(1, "Sousou no Frieren", english="Frieren: Beyond Journey's End")
        self.assertEqual("Sousou no Frieren", self.news.site_name(frieren))
        native = {"id": 2, "title": {"romaji": None, "english": None, "native": "まかでみ"}}
        self.assertEqual("まかでみ", self.news.site_name(native))
        self.assertEqual("?", self.news.site_name(None))
        entry = self.news.follow(frieren)
        self.assertEqual(("Frieren: Beyond Journey's End", "Sousou no Frieren"),
                         (entry["title"], entry["site_name"]))
        self.assertEqual("Sousou no Frieren", self.news.followed()[0]["site_name"])

    def test_find_asks_the_sites_for_the_romaji_name(self):
        w = self.tab([{"url": "anilist:1", "title": "Frieren: Beyond Journey's End",
                       "site_name": "Sousou no Frieren 2nd Season"},
                      {"url": "anilist:2", "title": "Old Follow"}],      # from before site_name
                     {"anilist:1": {"anilist_id": 1, "state": self.airing_state(1)},
                      "anilist:2": {"anilist_id": 2, "state": self.airing_state(2)}})
        got = []
        w.search_requested.connect(lambda q, d: got.append((q, d)))
        w.find_in_search("anilist:1")
        w.find_in_search("anilist:2")
        self.assertEqual([("sousou no frieren", ""), ("old follow", "")], got)

    def test_a_followed_airing_anime_offers_to_download_it(self):
        from qfluentwidgets import PrimaryPushButton, PushButton
        lib = [{"url": "https://site/a", "title": "Library Show"}]
        w = self.tab([{"url": "anilist:9", "title": "Followed", "site_name": "Followed"}],
                     {"https://site/a": {"state": self.airing_state(1)},
                      "anilist:9": {"anilist_id": 9, "state": self.airing_state(9)}}, lib)
        rows = {r.url: r for r in w._rows}
        followed, library = rows["anilist:9"].btn_find, rows["https://site/a"].btn_find
        self.assertEqual("Find to download", followed.text())
        # A compact secondary button, not a filled primary: three airing cards
        # made three accent buttons on one page (the consistency spec).
        self.assertIsInstance(followed, PushButton)
        self.assertNotIsInstance(followed, PrimaryPushButton)
        self.assertEqual(34, followed.maximumHeight())
        self.assertIn("heart button", followed.toolTip())
        self.assertEqual("Find in Search", library.text())
        got = []
        w.search_requested.connect(lambda q, d: got.append(q))
        followed.click()
        self.assertEqual(["followed"], got)

    def test_a_followed_anime_that_is_only_coming_has_nothing_to_find(self):
        w = self.tab([{"url": "anilist:9", "title": "F"}],
                     {"anilist:9": {"anilist_id": 9, "state": dict(self.state("coming"), anilist_id=9)}})
        self.assertIsNone(w._rows[0].btn_find)

    def test_the_notice_says_how_to_get_its_episodes(self):
        coming = {"kind": "coming", "key": "coming|10|", "when": "No date yet", "headline": "h",
                  "detail": "", "season_title": "Clover", "site_url": "", "anilist_id": 10}
        self.write_file({"shows": {
            "anilist:10": {"anilist_id": 10, "manual": True, "state": coming, "checked_at": 0},
            "https://site/c": {"anilist_id": 11, "manual": True, "state": dict(coming, anilist_id=11),
                               "checked_at": 0}},
            "checked_at": 0, "followed": [{"url": "anilist:10", "title": "Clover"}]})
        fake = FakeAniList({10: airing(10, "Clover"), 11: airing(11, "Spade")})
        _shows, changes, _errors = self.news.check(
            [{"url": "https://site/c", "title": "Spade"}] + self.news.followed(), fetch=fake, gap=0)
        self.assertEqual([("Spade", "Spade: Spade has started airing."),
                          ("Clover", "Clover: Clover has started airing. "
                                     "Find it in Search to download it.")], changes)

    def test_an_announcement_for_a_followed_anime_says_nothing_more(self):
        waiting = {"kind": "waiting", "key": "waiting|10", "when": "", "headline": "h",
                   "detail": "", "season_title": "Clover", "site_url": "", "anilist_id": 10}
        self.write_file({"shows": {"anilist:10": {"anilist_id": 10, "manual": True,
                                                  "state": waiting, "checked_at": 0}},
                         "checked_at": 0, "followed": [{"url": "anilist:10", "title": "Clover"}]})
        coming = m(10, "Clover", status="NOT_YET_RELEASED", start=(2027, 4, None))
        _s, changes, _e = self.news.check(self.news.followed(), fetch=FakeAniList({10: coming}), gap=0)
        self.assertEqual([("Clover", "Clover: Clover has been announced for April 2027.")], changes)


class NewFilterAndOrderTests(TabBase):
    def record(self, kind, changed=None, next_at=None):
        rec = {"state": dict(self.state(kind), next_at=next_at), "checked_at": time.time()}
        if changed is not None:
            rec["changed_at"] = changed
        return rec

    def test_describe_keeps_when_the_next_episode_airs(self):
        s = self.news.describe(airing(at=1_900_000_000), "RELEASING")
        self.assertEqual(1_900_000_000, s["next_at"])
        no_date = m(4, "X", status="RELEASING", next_ep=None)
        self.assertIsNone(self.news.describe(no_date, "RELEASING")["next_at"])

    def test_new_shows_the_news_of_the_last_7_days(self):
        now = time.time()
        w = self.shows([{"url": "a", "title": "Fresh"}, {"url": "b", "title": "Old News"},
                        {"url": "c", "title": "Never Changed"}],
                       {"a": self.record("coming", now - 3600),
                        "b": self.record("airing", now - 8 * 86400),
                        "c": self.record("finished")})
        self.assertEqual("New  1", w.seg.widget("new").text())
        self.assertEqual("All  3", w.seg.widget("all").text())
        w.show_filter("new")
        self.assertEqual("new", w.seg.currentRouteKey())
        self.assertEqual(["a"], [r.url for r in w._rows])
        self.assertTrue(w.empty.isHidden())

    def test_new_with_nothing_new(self):
        w = self.shows([{"url": "a", "title": "A"}], {"a": self.record("finished")})
        w.show_filter("new")
        self.assertEqual([], w._rows)
        self.assertEqual("No news in the last 7 days.", w.empty.text())
        w.show_filter("finished")
        self.assertEqual(["a"], [r.url for r in w._rows])

    def test_airing_shows_come_soonest_first(self):
        now = time.time()
        w = self.shows([{"url": u, "title": t} for u, t in
                        (("a", "Aaa"), ("b", "Bbb"), ("c", "Ccc"), ("d", "Ddd"), ("e", "Eee"))],
                       {"a": self.record("airing", next_at=now + 5 * 86400),
                        "b": self.record("airing", next_at=now + 3600),
                        "c": self.record("airing"),                       # no date: last of them
                        "d": self.record("coming"),
                        "e": self.record("airing", next_at="junk")})
        self.assertEqual(["b", "a", "c", "e", "d"], [r.url for r in w._rows])


class CardTests(TabBase):
    """The cleaned-up card: a named date, one action plus the menu."""

    LONG = "Ore dake Level Up na Ken: Season 2 -Arise from the Shadow-"

    def tab(self, width=1300, height=1000):
        now = time.time()
        entries = [{"url": "a", "title": "Airing"}, {"url": "c", "title": "Coming"},
                   {"url": "n", "title": "Coming undated"}, {"url": "w", "title": self.LONG}]
        recs = {"a": {"state": dict(self.state("airing", when="Sat 7 Nov"), next_at=now + 3600)},
                "c": {"state": self.state("coming", when="April 2027"), "changed_at": now},
                "n": {"state": self.state("coming", when="No date yet")},
                "w": {"state": self.state("waiting")}}
        w = self.shows(entries, recs)
        w.resize(width, height)
        w.show()
        self.addCleanup(w.hide)                  # hidden before it's deleted (see test_app)
        for _ in range(3):
            self._app.processEvents()
        return w, {r.url: r for r in w._rows}

    def test_the_date_is_named(self):
        _w, rows = self.tab()
        # Airing: a card with its next episode, named. Coming: a poster with its
        # start date under it (a caption only once that date has gone by).
        self.assertEqual("Next episode", rows["a"].when_caption.text())
        self.assertEqual(("Apr 2027", "No date yet"), (rows["c"].when.text(), rows["n"].when.text()))
        self.assertIsNone(rows["c"].when_caption)
        self.assertIsNone(rows["w"].when_caption)                    # nothing to date

    def test_one_action_and_anilist_in_the_menu(self):
        from qfluentwidgets import PushButton
        _w, rows = self.tab()
        self.assertEqual(["Find in Search"], [b.text() for b in rows["a"].findChildren(PushButton)])
        self.assertEqual([], [b.text() for b in rows["c"].findChildren(PushButton)])
        with mock.patch("ui.news_tab.QDesktopServices.openUrl") as open_url:
            rows["a"].anilist.emit("a")
        self.assertEqual("https://anilist.co/anime/1", open_url.call_args.args[0].toString())

    def test_the_new_tag_says_what_it_means(self):
        from PyQt6.QtWidgets import QLabel
        _w, rows = self.tab()
        tag = next(lbl for lbl in rows["c"].findChildren(QLabel) if lbl.text() == "New")
        self.assertIn("7 days", tag.toolTip())


class ShelvesTests(TabBase):
    """The Shelves layout: each state in its own form, the coming shelf's paging
    and View all, and the one-line words each form shows."""

    def tab(self, n_coming=12, width=1300):
        now = time.time()
        entries = [{"url": "a", "title": "Airing"}, {"url": "w", "title": "Waiting"}]
        recs = {"a": {"state": dict(self.state("airing", when="Sat 7 Nov"), next_at=now + 3600, next_ep=12)},
                "w": {"state": dict(self.state("waiting"), ended=[2026, 12, 16],
                                    detail="W ended 16 December 2026. The story it adapts is still going.")}}
        for i in range(n_coming):
            entries.append({"url": f"c{i}", "title": f"Coming {i}"})
            recs[f"c{i}"] = {"state": dict(self.state("coming", when="2027"), start=[2027, 1, i + 1])}
        w = self.shows(entries, recs)
        w.resize(width, 1000)
        w.show()
        self.addCleanup(w.hide)
        for _ in range(3):
            self._app.processEvents()
        return w

    def test_each_state_has_its_own_form(self):
        from ui.news_tab import AiringCard, ComingTile, ListRow, Shelf
        w = self.tab()
        kinds = {r.url: type(r) for r in w._rows}
        self.assertIs(AiringCard, kinds["a"])
        self.assertIs(ComingTile, kinds["c0"])
        self.assertIs(ListRow, kinds["w"])
        self.assertEqual(1, len(w.findChildren(Shelf)))
        self.assertEqual("Episode 12 airs", w._rows[0].when_caption.text())

    def test_a_coming_season_clicked_shows_the_watch_order(self):
        from PyQt6.QtCore import QPoint, Qt
        from PyQt6.QtTest import QTest
        w = self.tab(n_coming=2)
        rows = {r.url: r for r in w._rows}
        left = Qt.MouseButton.LeftButton
        with mock.patch("ui.watch_order.show_watch_order") as opened:
            for url in ("a", "w"):                        # airing has Find, waiting nothing to come
                QTest.mouseClick(rows[url], left, pos=QPoint(4, 4))
            self._app.processEvents()
            opened.assert_not_called()
            QTest.mouseClick(rows["c1"].poster, left)
            opened.assert_not_called()                    # not inside the click: the page may be rebuilt
            w.refresh()
            self._app.processEvents()
            window, entry = opened.call_args.args
            self.assertIs(w.window(), window)
            self.assertEqual(("Coming 1", self.state("coming")["anilist_id"]), (entry["title"], entry["anilist_id"]))
            rows = {r.url: r for r in w._rows}
            QTest.mouseClick(rows["c0"].title, left, pos=QPoint(6, 8))      # its name can be selected, and clicked
            self._app.processEvents()
            self.assertEqual("Coming 0", opened.call_args.args[1]["title"])
        self.assertEqual(["Watch order"], [text for _i, text, _s in rows["c0"].actions()][:1])
        self.assertNotIn("Watch order", [text for _i, text, _s in rows["a"].actions()])

    def test_the_shelf_pages_and_view_all_opens_it_into_a_grid(self):
        from ui.news_tab import Shelf
        w = self.tab()
        shelf, = w.findChildren(Shelf)
        back, forward = shelf.arrows
        self.assertTrue(shelf.overflows())
        self.assertFalse(back.isEnabled())
        self.assertTrue(forward.isEnabled())
        for _ in range(10):
            shelf.page(1)                                 # never past the last poster
        self.assertEqual(12 - shelf._across(), shelf._first)
        self.assertFalse(forward.isEnabled())
        self.assertTrue(back.isEnabled())
        view_all = shelf.controls[2]
        self.assertEqual("View all 12", view_all.text())
        view_all.click()
        self.assertEqual([], w.findChildren(Shelf))      # a grid now, every poster shown
        self.assertEqual(12, sum(1 for r in w._rows if r.url.startswith("c")))
        w._switch("coming")                               # the Coming filter is a grid too
        self.assertEqual([], w.findChildren(Shelf))

    def test_view_all_and_back_dont_shake_the_page(self):
        """The page was painted once half laid out, and folding it while scrolled
        down moved all of it: it is laid out by the time the click returns, and
        stays where it was scrolled to."""
        w = self.tab(n_coming=30, width=900)
        w.resize(900, 560)
        self._app.processEvents()
        bar, page = w.scroll.verticalScrollBar(), w.scroll.widget()

        def places():
            return [(b.y(), b.height()) for b in w._headings] + [page.height(), bar.value()]
        row_height = page.height()
        w._toggle_coming_grid()
        now = places()
        for _ in range(4):
            self._app.processEvents()
        self.assertEqual(now, places())
        self.assertGreater(page.height(), row_height)
        down = row_height - w.scroll.viewport().height() + 90            # further than the row goes
        bar.setValue(down)
        w._toggle_coming_grid()
        now = places()
        self.assertEqual(down, bar.value())
        for _ in range(4):
            self._app.processEvents()
        self.assertEqual(now, places())
        bar.setValue(0)                                                   # and no longer than needed
        self._app.processEvents()
        self.assertEqual(row_height, page.height())

    def test_the_slide_ends_on_the_page_it_was_sent_to(self):
        from ui.news_tab import Shelf
        from ui.smooth_scroll import clock
        w = self.tab(n_coming=30)
        shelf, = w.findChildren(Shelf)
        n = shelf._across()
        shelf.page(1)
        self.assertTrue(clock().running(shelf.slide))        # at the screen's rate, not Qt's 60 Hz
        self.assertFalse(shelf.slide.isHidden())
        shelf.slide.val = shelf.slide.dist // 2
        shelf.page(1)                                        # clicked again on the way
        self.assertEqual(2 * n, shelf._first)
        shelf.slide.val = shelf.slide.dist                   # there
        self.assertTrue(shelf.slide.isHidden())
        self.assertFalse(clock().running(shelf.slide))
        self.assertEqual(shelf._left(), shelf.strip.pos())
        shelf.page(-1)
        shelf.resize(shelf.width() - 200, shelf.height())    # the window resized on the way
        self.assertTrue(shelf.slide.isHidden())
        self.assertEqual(shelf._left(), shelf.strip.pos())

    def test_a_touchpad_swipe_is_one_page(self):
        """Every small step of a swipe went a page further: to the end at once."""
        from PyQt6.QtCore import QPoint, QPointF, Qt
        from PyQt6.QtGui import QWheelEvent
        from ui.news_tab import Shelf
        w = self.tab(n_coming=31)
        shelf, = w.findChildren(Shelf)

        def turn(dx):
            shelf.wheelEvent(QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(dx, 0),
                                         Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                         Qt.ScrollPhase.NoScrollPhase, False))
        for _ in range(20):
            turn(-15)
        self.assertEqual(shelf._across(), shelf._first)
        shelf.slide.val = shelf.slide.dist
        turn(120)                                            # a mouse wheel's notch: a page
        self.assertEqual(0, shelf._first)

    def test_only_whole_posters_at_any_width_and_on_any_page(self):
        """The last poster on the shelf was cut by the window's edge."""
        from ui.news_tab import TILE_GAP, Shelf
        w = self.tab(n_coming=30)
        shelf, = w.findChildren(Shelf)
        for width in (331, 700, 1013, 1384, 1561, 2438, 3700):
            shelf.resize(width, 300)
            for _page in range(4):
                x = shelf._left().x()
                edges = [(tile.x() + x, tile.x() + x + tile.width()) for tile in shelf.tiles]
                seen = [e for e in edges if e[1] > 0 and e[0] < width]
                self.assertTrue(all(a >= 0 and b <= width for a, b in seen), (width, seen))
                self.assertEqual(shelf._across(), len(seen))
                self.assertLess(width - seen[-1][1], TILE_GAP)         # and they fill it
                shelf.page(1)
            shelf._first = 0

    def test_a_wider_card_gives_the_name_back_its_extra_line(self):
        # A QLabel never asks for less than the height it was given: names that
        # needed three lines in a narrow card kept the third, empty, in a wide one.
        from ui.news_tab import ComingTile

        def tile():
            made = ComingTile({"url": "x", "title": "Mushoku Tensei: Jobless Reincarnation Season 3"},
                              {"state": self.state("coming", when="2027")})
            self.addCleanup(made.deleteLater)
            return made
        first, again = tile(), tile()
        again.fit(90)
        self.assertGreater(again.title.height(), 40)
        first.fit(400)
        again.fit(400)
        self.assertLess(again.title.height(), 40)                     # one line there
        self.assertEqual(first.title.height(), again.title.height())

    def test_a_long_name_is_shown_in_full(self):
        from ui.news_tab import ComingTile
        name = "The World's Finest Assassin Gets Reincarnated in Another World as an Aristocrat"
        tile = ComingTile({"url": "x", "title": name}, {"state": self.state("coming", when="2027")})
        self.addCleanup(tile.deleteLater)
        for width in (120, 148, 200):
            high = tile.fit(width)
            self.assertEqual(name, tile.title.text())
            self.assertGreaterEqual(tile.title.height(), tile.title.heightForWidth(width))
            self.assertGreater(high, tile.poster.height() + tile.title.height())

    def test_a_shelf_that_fits_has_no_arrows(self):
        from ui.news_tab import Shelf
        w = self.tab(n_coming=2)
        shelf, = w.findChildren(Shelf)
        self.assertFalse(shelf.overflows())
        self.assertTrue(all(c.isHidden() for c in shelf.controls))

    def test_the_words_on_each_form(self):
        from ui.news_tab import card_caption, list_note, short_date
        self.assertEqual(("16 Dec 2026", "Dec 2026", "2026", ""),
                         (short_date((2026, 12, 16)), short_date((2026, 12, None)),
                          short_date((2026, None, None)), short_date(None)))
        now = time.time()
        self.assertEqual("Episode 12 airs", card_caption({"kind": "airing", "next_at": now + 60, "next_ep": 12}, now))
        self.assertEqual("Episode 12 aired", card_caption({"kind": "airing", "next_at": now - 60, "next_ep": 12}, now))
        self.assertEqual("Next episode", card_caption({"kind": "airing", "next_at": now + 60}, now))
        self.assertEqual("Ended 16 Dec 2026. Story still running", list_note(
            {"kind": "waiting", "ended": [2026, 12, 16], "detail": "The story it adapts is still going."}))
        self.assertEqual("Ended Sep 2007. Original anime", list_note(
            {"kind": "finished", "ended": [2007, 9, None], "detail": "An original anime."}))
        self.assertEqual("Waiting for the first check.", list_note({}))
        self.assertIn("⋯", list_note({"kind": "unknown"}))


class NotificationClickTests(unittest.TestCase):
    def notifier(self):
        from ui.notifier import Notifier
        window = mock.Mock()
        window.isActiveWindow.return_value = False
        window.isMinimized.return_value = False
        n = Notifier(window)
        n._ensure_tray = mock.Mock(return_value=mock.Mock())
        return n, window

    def test_a_click_brings_the_window_back_then_runs_its_action(self):
        from utils.config import app_settings
        n, window = self.notifier()
        action = mock.Mock()
        with mock.patch.dict(app_settings, {"windows_notifications": True}):
            self.assertTrue(n.notify("Anime news", "x", action))
            n._clicked()
            window.activateWindow.assert_called_once()
            action.assert_called_once_with()
            n.notify("Download complete", "y")           # the next one has no action
            n._clicked()
        action.assert_called_once_with()

    def test_news_notices_open_the_new_filter(self):
        from ui.app_window import AppWindow
        from utils.config import app_settings
        fake = types.SimpleNamespace(notifier=mock.Mock(), _show_news=object())
        with mock.patch.dict(app_settings, {"news_notify": True}):
            AppWindow._on_news_changes(fake, [("A", "A: news.")])
            AppWindow._on_news_changes(fake, [(str(i), "n") for i in range(5)])
        calls = fake.notifier.notify.call_args_list
        self.assertEqual([fake._show_news, fake._show_news], [c.args[2] for c in calls])
        tabs = types.SimpleNamespace(open_tab=mock.Mock(), news_interface=mock.Mock())
        AppWindow._show_news(tabs)
        tabs.open_tab.assert_called_once_with("news_interface")
        tabs.news_interface.show_filter.assert_called_once_with("new")


class SkipStatusTests(unittest.TestCase):
    def setUp(self):
        from utils import skip_times
        self.st = skip_times
        self.tmp = tempfile.mkdtemp(prefix="aed_skips_")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def files(self, eps):
        for ep in eps:
            with open(os.path.join(self.tmp, f"Show Ep{ep}.mp4"), "wb") as f:
                f.write(b"\0" * (1000 + ep))

    def saved(self, ops):
        """The skip file: {episode: opening or None}, stamped for the files as they are."""
        eps = {}
        for ep, op in ops.items():
            path = os.path.join(self.tmp, f"Show Ep{ep}.mp4")
            eps[os.path.basename(path)] = dict(self.st.stamp(path), op=op, ed=None)
        with open(os.path.join(self.tmp, self.st.SKIP_FILE), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "episodes": eps}, f)

    def test_no_folder_or_no_episodes_says_nothing(self):
        self.assertEqual("", self.st.skip_status(""))
        self.assertEqual("", self.st.skip_status(None))
        self.assertEqual("", self.st.skip_status(os.path.join(self.tmp, "gone")))
        self.assertEqual("", self.st.skip_status(self.tmp))

    def test_fewer_than_three_episodes(self):
        self.files([1, 2])
        self.assertEqual("Skip opening: needs 3 episodes in the folder to find the opening "
                         "(2 so far).", self.st.skip_status(self.tmp))

    def test_ready_for_every_episode(self):
        self.files(range(1, 5))
        self.saved({ep: [10, 100] for ep in range(1, 5)})
        self.assertEqual("Skip opening: ready for every episode.", self.st.skip_status(self.tmp))

    def test_found_none_found_and_not_looked_at(self):
        self.files(range(1, 7))
        self.saved({1: None, 2: [5, 95], 3: [5, 95], 4: [5, 95]})
        self.assertEqual("Skip opening: ready for Ep 2-4; no opening found in Ep 1; Ep 5-6 not "
                         "looked at yet (Find openings to skip, in the card's ··· menu, looks now).",
                         self.st.skip_status(self.tmp))

    def test_a_replaced_episode_is_looked_at_again(self):
        self.files(range(1, 4))
        self.saved({ep: [5, 95] for ep in range(1, 4)})
        with open(os.path.join(self.tmp, "Show Ep2.mp4"), "wb") as f:
            f.write(b"\0" * 9000)
        self.assertIn("ready for Ep 1, 3; Ep 2 not looked at yet", self.st.skip_status(self.tmp))

    def test_only_none_found(self):
        self.files(range(1, 4))
        self.saved({ep: None for ep in range(1, 4)})
        self.assertEqual("Skip opening: no opening found in Ep 1-3.", self.st.skip_status(self.tmp))

    def test_a_folder_in_the_queue_or_being_looked_at(self):
        self.files(range(1, 4))
        with self.st._queue_lock:
            self.st._queue.append((self.tmp + os.sep, False))      # the same folder, spelled apart
        self.addCleanup(self.st._queue.clear)
        self.assertTrue(self.st.is_queued(self.tmp))
        self.assertIn("(being looked at now)", self.st.skip_status(self.tmp))
        self.st._queue.clear()
        self.assertFalse(self.st.is_queued(self.tmp))
        with mock.patch.object(self.st, "_current", self.tmp):
            self.assertTrue(self.st.is_queued(self.tmp))
        self.assertFalse(self.st.is_queued(""))

    def test_the_worker_says_which_folder_it_is_on(self):
        seen = []
        fake = types.SimpleNamespace(detect_folder=lambda folder, **_k: seen.append(
            (folder, self.st._current, self.st.is_queued(folder))))
        import threading
        import utils
        # A fresh stop flag: an app window closed by an earlier test sets the real one.
        with mock.patch.dict(sys.modules, {"utils.intro_detect": fake}), \
                mock.patch.object(utils, "intro_detect", fake, create=True), \
                mock.patch.object(self.st, "_stop", threading.Event()):
            self.st._queue.append((self.tmp, False))
            self.st._run()
        self.assertEqual([(self.tmp, self.tmp, True)], seen)
        self.assertIsNone(self.st._current)
        self.assertFalse(self.st.is_queued(self.tmp))


class DetailsSkipLineTests(unittest.TestCase):
    URL = "https://witanime.site/anime/space-show/"
    PROFILE = "Space Show"

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self):
        from utils import watch_later as wl
        self.wl = wl
        self.tmp = tempfile.mkdtemp(prefix="aed_details_skips_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(wl, "FILE", os.path.join(self.tmp, "watch_later.json"))
        p.start()
        self.addCleanup(p.stop)
        self.downloads = os.path.join(self.tmp, "animes")
        self.folder = os.path.join(self.downloads, self.PROFILE)
        wl.add(self.PROFILE, self.URL, "witanime.site")
        wl.set_parts(self.URL, [{"template": "https://witanime.site/episode/space-show-{x}/",
                                 "max_ep": 12, "first_ep": 1}])
        wl.link_profile(self.URL, 0, self.PROFILE)

    def texts(self):
        from PyQt6.QtWidgets import QLabel, QWidget
        from ui import watch_later_tab as tab
        host = QWidget()
        self.addCleanup(host.deleteLater)
        with mock.patch.object(tab, "_settings", return_value={}), \
                mock.patch.object(tab, "_download_dir", return_value=self.downloads):
            dlg = tab.EntryDialog(self.wl.find(self.URL), host)
        self.addCleanup(dlg.deleteLater)
        return [lbl.text() for lbl in dlg.findChildren(QLabel)]

    def test_each_season_says_its_skip_status(self):
        os.makedirs(self.folder)
        for ep in range(1, 5):
            with open(os.path.join(self.folder, f"{self.PROFILE} Ep{ep}.mp4"), "wb") as f:
                f.write(b"x")
        self.assertTrue(any(t.startswith("Skip opening: Ep 1-4 not looked at yet") for t in self.texts()))

    def test_nothing_downloaded_says_nothing_about_skips(self):
        self.assertFalse(any(t.startswith("Skip opening") for t in self.texts()))


if __name__ == "__main__":
    unittest.main()
