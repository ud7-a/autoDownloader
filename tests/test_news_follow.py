"""Anime news: following an anime that isn't in the Library, from the tab's search
bar (utils/anime_news.follow, ui/news_tab.NewsWidget.follow). No test reaches
AniList.

Run with: py -m unittest discover -s tests
"""

import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")

from tests.test_news import FakeAniList, S1, S2, S3, m  # noqa: E402
from tests.test_news_edges import Base, TabBase  # noqa: E402


class FollowStoreTests(Base):
    def test_follow_then_unfollow(self):
        entry = self.news.follow(S1, cover=r"C:\covers\1.img")
        self.assertEqual({"url": "anilist:1", "title": "Show: The Long Road",
                          "cover": r"C:\covers\1.img"}, {k: entry[k] for k in ("url", "title", "cover")})
        self.assertEqual([entry], self.news.followed())
        rec = self.news.load()["shows"]["anilist:1"]
        # Picked on AniList itself: matched already, and never searched by title.
        self.assertEqual((1, True, None, 0), (rec["anilist_id"], rec["manual"], rec["state"],
                                              rec["checked_at"]))
        self.assertIsNone(self.news.follow(S1))                  # followed already
        self.assertEqual(1, len(self.news.followed()))

        self.assertEqual(entry, self.news.unfollow("anilist:1"))
        self.assertEqual([], self.news.followed())
        self.assertNotIn("anilist:1", self.news.load()["shows"])
        self.assertIsNone(self.news.unfollow("anilist:1"))       # gone already

    def test_a_damaged_followed_list_is_cleaned(self):
        self.write_file({"shows": {}, "checked_at": 0, "followed": [
            {"url": "anilist:1", "title": "Kept"}, {"url": "https://site/x", "title": "Not ours"},
            {"url": "anilist:2"}, "junk", None, {"title": "No url"}]})
        self.assertEqual([{"url": "anilist:1", "title": "Kept"}], self.news.followed())
        for broken in ({"shows": {}, "followed": "nope"}, {"shows": {}, "followed": None}, {"shows": {}}):
            self.write_file(broken)
            self.assertEqual([], self.news.followed(), broken)

    def test_is_followed(self):
        self.assertTrue(self.news.is_followed("anilist:5"))
        for url in ("https://witanime/anime/x", "", None):
            self.assertFalse(self.news.is_followed(url))

    def test_a_followed_show_is_checked_by_id_without_a_search(self):
        fake = FakeAniList({1: S1, 2: S2})
        self.news.follow(S1)
        shows, changes, errors = self.news.check(self.news.followed(), fetch=fake, gap=0)
        self.assertEqual(([], []), (changes, errors))
        self.assertFalse(any("search" in c for c in fake.calls))
        state = shows["anilist:1"]["state"]
        self.assertEqual(("coming", 3), (state["kind"], state["anilist_id"]))

    def test_unfollowed_during_a_check_stays_gone(self):
        self.news.follow(S1)
        fake = FakeAniList({1: S1, 2: S2})

        def fetch(query, variables):
            self.news.unfollow("anilist:1")                      # the user, meanwhile
            return fake(query, variables)
        self.news.check(self.news.followed(), fetch=fetch, gap=0)
        self.assertNotIn("anilist:1", self.news.load()["shows"])
        self.assertEqual([], self.news.followed())


class FollowTabTests(TabBase):
    def state(self, kind, anilist_id=None, headline="h"):
        return {"kind": kind, "key": kind, "headline": headline, "detail": "", "when": "",
                "season_title": "S", "site_url": "https://anilist.co/anime/1",
                "anilist_id": anilist_id}

    def follow_file(self, followed, records, library=()):
        """The tab over this Library and file (TabBase.shows writes no followed list)."""
        self.write_file({"shows": records, "checked_at": time.time(), "followed": followed})
        p = mock.patch("ui.news_tab.library_shows", return_value=list(library))
        p.start()
        self.addCleanup(p.stop)
        from ui.news_tab import NewsWidget
        w = NewsWidget()
        self.addCleanup(w.deleteLater)
        w.refresh()
        return w

    def test_a_followed_anime_gets_its_own_row(self):
        lib = [{"url": "https://site/a", "title": "Library Show"}]
        w = self.follow_file([{"url": "anilist:9", "title": "Followed Show", "cover": ""}],
                             {"https://site/a": {"state": self.state("finished", 1)},
                              "anilist:9": {"anilist_id": 9, "manual": True,
                                            "state": self.state("coming", 9)}}, lib)
        self.assertEqual(["anilist:9", "https://site/a"], [r.url for r in w._rows])
        followed_row = w._rows[0]
        labels = [lbl.text() for lbl in followed_row.findChildren(type(w.lead))]
        self.assertNotIn("Following", labels)          # Shelves: no tag; its menu says so
        self.assertEqual(["Watch order", "Open on AniList", "Check this show", "Stop following"],
                         [t for _i, t, _s in followed_row.actions()])
        self.assertEqual(["Open on AniList", "Not the right anime?", "Check this show"],
                         [t for _i, t, _s in w._rows[1].actions()])
        self.assertTrue(w.lead.text().startswith("Tracking 2 shows. "))
        self.assertEqual("1 show from your Library, 1 followed", w.lead.toolTip())

    def test_only_followed_anime(self):
        w = self.follow_file([{"url": "anilist:9", "title": "A"}, {"url": "anilist:8", "title": "B"}],
                             {"anilist:9": {"anilist_id": 9, "state": None},
                              "anilist:8": {"anilist_id": 8, "state": None}})
        self.assertTrue(w.lead.text().startswith("Tracking 2 shows. "))
        self.assertEqual("2 followed shows", w.lead.toolTip())
        self.assertEqual(2, len(w._rows))
        self.assertTrue(w.empty.isHidden())

    def test_a_library_season_leads_over_a_followed_copy(self):
        # The same anime in the Library and followed (its newest season is one id):
        # one row, the Library's, that can still stop following the copy.
        lib = [{"url": "https://site/a", "title": "Show 2nd Season"}]
        w = self.follow_file([{"url": "anilist:1", "title": "Show 3rd Season", "added": time.time()}],
                             {"https://site/a": {"anilist_id": 2, "state": self.state("coming", 3)},
                              "anilist:1": {"anilist_id": 1, "state": self.state("coming", 3)}}, lib)
        self.assertEqual(["https://site/a"], [r.url for r in w._rows])
        row = w._rows[0]
        labels = [lbl.text() for lbl in row.findChildren(type(w.lead))]
        self.assertFalse(any(t.startswith("Also in your Library") for t in labels))
        self.assertNotIn("Following", labels)
        self.assertIn("Stop following", [t for _i, t, _s in row.actions()])
        with mock.patch("ui.news_tab.InfoBar"):
            w.unfollow(row.url)
        self.assertEqual([], self.news.followed())
        self.assertIn("https://site/a", self.news.load()["shows"])     # the Library's stays
        self.assertNotIn("Stop following", [t for _i, t, _s in w._rows[0].actions()])

    def test_a_refresh_waits_for_an_open_row_menu(self):
        # A check ending while the ⋯ menu was open rebuilt the rows: the row and
        # its menu were deleted, and "Stop following" did nothing (2026-12-09).
        from PyQt6.QtWidgets import QApplication
        w = self.follow_file([{"url": "anilist:9", "title": "Followed Show"}],
                             {"anilist:9": {"anilist_id": 9, "state": self.state("coming", 9)}})
        w.show()
        self.addCleanup(w.hide)
        row = w._rows[0]
        opened = []
        row.menu_opened.connect(opened.append)
        row._menu(row)
        menu = opened[0]
        self.assertTrue(menu.isVisible())
        w.refresh()                                   # the check ends
        QApplication.processEvents()
        self.assertIs(row, w._rows[0])                # not rebuilt under the menu
        self.assertTrue(w._refresh_due)
        stop = next(a for a in menu.menuActions() if a.text() == "Stop following")
        with mock.patch("ui.news_tab.InfoBar") as bar:
            menu.close()                              # what a click on the item does
            stop.trigger()
            QApplication.processEvents()
        self.assertEqual([], self.news.followed())
        bar.info.assert_called_once()
        self.assertEqual([], w._rows)
        self.assertFalse(w._refresh_due)

    def test_a_missing_cover_is_fetched_with_the_next_check(self):
        # Picked before its cover had loaded in the pick list: no cover, ever (Blue
        # Exorcist, 2026-12-09). The check fills it in.
        from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
        from PyQt6.QtGui import QColor, QImage
        from ui.news_tab import fill_covers
        img = QImage(8, 12, QImage.Format.Format_RGB32)
        img.fill(QColor("blue"))
        raw = QByteArray()
        buf = QBuffer(raw)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        has = os.path.join(self.tmp, "has.img")
        with open(has, "wb") as f:
            f.write(b"x")
        self.write_file({"shows": {}, "checked_at": 0, "followed": [
            {"url": "anilist:9", "title": "No cover", "cover": ""},
            {"url": "anilist:8", "title": "Gone", "cover": os.path.join(self.tmp, "gone.img")},
            {"url": "anilist:7", "title": "Has one", "cover": has, "cover_id": 7},
            {"url": "anilist:6", "title": "Fails", "cover": ""}]})
        entries = [{"url": "https://site/a", "title": "Library"}] + self.news.followed()
        asked = []

        def cover_url(anilist_id):
            asked.append(anilist_id)
            if anilist_id == 6:
                raise self.news.NewsError("AniList couldn't be reached")
            return f"https://img/{anilist_id}"
        saved = os.path.join(self.tmp, "saved.img")
        with mock.patch("ui.watchlist_tab._persist_cover", return_value=saved) as persist:
            got = fill_covers(entries, cover_url=cover_url, download=lambda url: bytes(raw))
        self.assertEqual([9, 8, 6], asked)                       # not the Library's, not one on disk
        self.assertEqual(["anilist:9", "anilist:8"], got)
        self.assertEqual("anilist:9", persist.call_args_list[0].args[0])
        covers = {e["url"]: e["cover"] for e in self.news.followed()}
        self.assertEqual({"anilist:9": saved, "anilist:8": saved, "anilist:7": has, "anilist:6": ""},
                         covers)

    def test_a_cover_is_the_full_size_one_of_the_season_shown(self):
        # Covers saved from the pick list are AniList's 100-px ones, of the season
        # picked: blurry as a 128-px poster, and of last season once the shelf
        # shows the next (2026-12-19). The check fetches the big one of the season
        # each row shows, once, and again when that season changes.
        from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
        from PyQt6.QtGui import QColor, QImage
        from ui.news_tab import fill_covers, wants_cover
        has = os.path.join(self.tmp, "has.img")
        with open(has, "wb") as f:
            f.write(b"x")
        followed = [{"url": "anilist:1", "title": "Thumbnail", "cover": has},
                    {"url": "anilist:2", "title": "Sequel coming", "cover": has, "cover_id": 2},
                    {"url": "anilist:3", "title": "Up to date", "cover": has, "cover_id": 33}]
        shows = {"anilist:1": {"anilist_id": 1, "state": None},
                 "anilist:2": {"anilist_id": 2, "state": {"kind": "coming", "anilist_id": 22}},
                 "anilist:3": {"anilist_id": 3, "state": {"kind": "coming", "anilist_id": 33}}}
        self.write_file({"shows": shows, "checked_at": 0, "followed": followed})
        self.assertEqual([True, True, False], [wants_cover(e, shows[e["url"]]) for e in followed])
        self.assertFalse(wants_cover({"url": "https://site/a", "cover": ""}))   # a Library one
        img = QImage(460, 650, QImage.Format.Format_RGB32)
        img.fill(QColor("red"))
        raw = QByteArray()
        buf = QBuffer(raw)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        asked = []

        def cover_url(anilist_id):
            asked.append(anilist_id)
            return f"https://img/{anilist_id}"
        saved = os.path.join(self.tmp, "saved.img")
        with open(saved, "wb") as f:
            f.write(b"x")
        with mock.patch("ui.watchlist_tab._persist_cover", return_value=saved):
            got = fill_covers(self.news.followed(), cover_url=cover_url, download=lambda u: bytes(raw))
        self.assertEqual([1, 22], asked)                    # the season each row shows
        self.assertEqual(["anilist:1", "anilist:2"], got)
        now = self.news.load()
        self.assertEqual({"anilist:1": (saved, 1), "anilist:2": (saved, 22), "anilist:3": (has, 33)},
                         {e["url"]: (e["cover"], e.get("cover_id")) for e in now["followed"]})
        self.assertFalse(any(wants_cover(e, now["shows"].get(e["url"])) for e in now["followed"]))

    def test_the_cover_address_is_the_biggest(self):
        got = self.news.cover_url(5, fetch=lambda q, v: {"Media": {"coverImage": {
            "extraLarge": "xl", "large": "l", "medium": "m"}}})
        self.assertEqual("xl", got)
        got = self.news.cover_url(5, fetch=lambda q, v: {"Media": {"coverImage": {"medium": "m"}}})
        self.assertEqual("m", got)

    def test_the_check_thread_fills_covers_after_checking(self):
        from ui.news_tab import CheckThread
        t = CheckThread([{"url": "anilist:9", "title": "A", "cover": ""}], force=True)
        order = []
        with mock.patch.object(self.news, "check", side_effect=lambda *a, **k: order.append("check")
                               or ({}, [], [])), \
                mock.patch("ui.news_tab.fill_covers", side_effect=lambda *a: order.append("covers")):
            t.run()
        self.assertEqual(["check", "covers"], order)

    def test_follow_adds_saves_the_cover_and_checks_quietly(self):
        w = self.follow_file([], {})
        w.search_box.setText("show")
        from PyQt6.QtGui import QColor, QImage
        img = QImage(8, 8, QImage.Format.Format_RGB32)
        img.fill(QColor("red"))
        with mock.patch("ui.news_tab.InfoBar") as bar, \
                mock.patch("ui.watchlist_tab._persist_cover", return_value=r"C:\c.img") as persist, \
                mock.patch.object(w, "check", return_value=True) as check:
            entry = w.follow(S1, img)
        persist.assert_called_once_with("anilist:1", img)
        self.assertEqual(r"C:\c.img", entry["cover"])
        check.assert_called_once_with(force=True, manual=False, entries=[entry])   # not manual: no "nothing new"
        bar.success.assert_called_once()
        self.assertEqual("", w.search_box.text())
        self.assertEqual(["anilist:1"], [r.url for r in w._rows])

    def test_following_without_a_cover(self):
        w = self.follow_file([], {})
        with mock.patch("ui.news_tab.InfoBar"), mock.patch("ui.watchlist_tab._persist_cover") as persist, \
                mock.patch.object(w, "check", return_value=True):
            entry = w.follow(S1, None)
        persist.assert_not_called()
        self.assertEqual("", entry["cover"])

    def test_an_anime_already_here_isnt_followed_twice(self):
        lib = [{"url": "https://site/a", "title": "Show"}]
        # Matched to season 1, its newest season is 3: either id is "already here".
        w = self.follow_file([], {"https://site/a": {"anilist_id": 1, "state": self.state("coming", 3)}}, lib)
        for picked in (S1, S3):
            with mock.patch("ui.news_tab.InfoBar") as bar, mock.patch.object(w, "check") as check:
                self.assertIsNone(w.follow(picked))
            bar.info.assert_called_once()
            check.assert_not_called()
        self.assertEqual([], self.news.followed())

    def test_followed_while_a_check_runs_is_checked_after_it(self):
        w = self.follow_file([], {})
        with mock.patch("ui.news_tab.InfoBar"), mock.patch.object(w, "check", return_value=False):
            entry = w.follow(S1)
        self.assertEqual([entry], w._pending)
        with mock.patch.object(w, "check", return_value=False):
            w._check_pending()                                   # still busy: kept
        self.assertEqual([entry], w._pending)
        with mock.patch.object(w, "check", return_value=True) as check:
            w._check_pending()
        check.assert_called_once_with(force=True, manual=False, entries=[entry])
        self.assertEqual([], w._pending)

    def test_the_search_bar_opens_the_picker(self):
        w = self.follow_file([], {})
        with mock.patch("ui.news_tab.MatchDialog") as dialog:
            w.search_box.setText("   ")
            w.btn_search.click()
            dialog.assert_not_called()                           # nothing typed
            dialog.return_value.exec.return_value = True
            dialog.return_value.picked = S1
            dialog.return_value.picked_image = None
            w.search_box.setText(" frieren ")
            with mock.patch.object(w, "follow") as follow:
                w.search_box.returnPressed.emit()
        dialog.assert_called_once_with("frieren", None, w.window(), follow=True)
        follow.assert_called_once_with(S1, None)

    def test_cancelling_the_picker_follows_nothing(self):
        w = self.follow_file([], {})
        with mock.patch("ui.news_tab.MatchDialog") as dialog, mock.patch.object(w, "follow") as follow:
            dialog.return_value.exec.return_value = False
            w.search_box.setText("frieren")
            w.follow_search()
        follow.assert_not_called()

    def test_followed_rows_find_in_search_but_have_no_match_to_fix(self):
        w = self.follow_file([{"url": "anilist:9", "title": "Show 2nd Season"}],
                             {"anilist:9": {"anilist_id": 9, "state": self.state("airing", 9)}})
        got = []
        w.search_requested.connect(lambda q, d: got.append((q, d)))
        w.find_in_search("anilist:9")
        self.assertEqual([("show", "")], got)
        with mock.patch("ui.news_tab.MatchDialog") as dialog:
            w.pick_match("anilist:9")
        dialog.assert_not_called()

    def test_check_now_and_check_this_show_include_followed(self):
        w = self.follow_file([{"url": "anilist:9", "title": "F"}],
                             {"anilist:9": {"anilist_id": 9, "state": None}},
                             [{"url": "https://site/a", "title": "L"}])
        with mock.patch("ui.news_tab.CheckThread") as thread:
            w.check(force=True, manual=True)
        self.assertEqual(["https://site/a", "anilist:9"], [e["url"] for e in thread.call_args[0][0]])
        with mock.patch.object(w, "check") as check:
            w.recheck("anilist:9")
        self.assertEqual(["anilist:9"], [e["url"] for e in check.call_args.kwargs["entries"]])


class FollowDialogTests(TabBase):
    def dialog(self, found, query, more=False):
        from ui.news_tab import MatchDialog
        from PyQt6.QtWidgets import QWidget
        host = QWidget()
        self.addCleanup(host.deleteLater)
        with mock.patch.object(self.news, "search_page", return_value=(found, more)) as search:
            dlg = MatchDialog(query, None, host, follow=True)
            for t in list(dlg._threads):
                t.wait(5000)
            self._app.processEvents()
        return dlg, search

    def test_follow_mode_searches_what_was_typed(self):
        dlg, search = self.dialog([m(2, "Show 2nd Season")], " Show 2nd Season ")
        # Not cut down to the anime's name, as a Library title is: the user may
        # want exactly that season.
        search.assert_called_once_with("Show 2nd Season", 1)
        self.assertEqual("Follow", dlg.yesButton.text())
        from qfluentwidgets import SubtitleLabel
        self.assertEqual(["Follow an anime"], [lbl.text() for lbl in dlg.findChildren(SubtitleLabel)])

    def test_accept_keeps_the_picked_cover(self):
        from PyQt6.QtGui import QColor, QImage
        dlg, _s = self.dialog([m(2, "Show"), m(3, "Show Two")], "show")
        img = QImage(8, 8, QImage.Format.Format_RGB32)
        img.fill(QColor("red"))
        dlg._cards[1].image = img
        dlg._pick(dlg._cards[1])
        from ui import news_tab
        with mock.patch.object(news_tab.MessageBoxBase, "accept"):
            dlg.accept()
        self.assertEqual(3, dlg.picked["id"])
        self.assertIs(img, dlg.picked_image)


class PickListSearchTests(Base):
    def test_matching_asks_for_10_and_the_pick_list_for_all_anilist_gives(self):
        fake = FakeAniList(search_results={"show": [S1]})
        self.news.search("show", fake)
        self.assertEqual(10, fake.calls[-1]["perPage"])
        self.news.search("show", fake, per_page=self.news.PICK_RESULTS)
        self.assertEqual(50, fake.calls[-1]["perPage"])          # AniList's cap per request

    def test_the_search_thread_gets_every_cover_in_list_order(self):
        import io
        from ui.news_tab import SearchThread
        found = [dict(m(i, f"Fate {i}"), coverImage={"medium": f"https://img/{i}"} if i != 3 else {})
                 for i in range(1, 9)]

        def urlopen(req, timeout):
            if req.full_url.endswith("/5"):
                raise OSError("one cover fails")
            resp = io.BytesIO(req.full_url.encode())
            resp.__enter__ = lambda s=resp: s
            resp.__exit__ = lambda *a: False
            return resp
        for page, offset in ((1, 0), (3, 100)):
            t = SearchThread("fate", 7, page)
            lists, covers = [], []
            t.results.connect(lambda g, f, e, more: lists.append((g, len(f), e, more)))
            t.cover.connect(lambda g, i, d: covers.append((g, i, d)))
            with mock.patch.object(self.news, "search_page", return_value=(found, True)) as search, \
                    mock.patch("urllib.request.urlopen", side_effect=urlopen):
                t.run()                                          # here, not in a thread
            search.assert_called_once_with("fate", page)
            self.assertEqual([(7, 8, "", True)], lists)
            # No cover for 3 (none on AniList) or 5 (failed); the rest in order, by
            # their place in AniList's whole answer (page 3 starts at 100).
            self.assertEqual([(7, offset + i - 1, f"https://img/{i}".encode())
                              for i in (1, 2, 4, 6, 7, 8)], covers)

    def test_search_page_asks_for_a_page_and_reads_whether_more_follow(self):
        calls = []

        def fetch(query, variables):
            calls.append(variables)
            return {"Page": {"pageInfo": {"hasNextPage": variables["page"] < 3},
                             "media": [S1] if variables["page"] < 3 else []}}
        self.assertEqual(([S1], True), self.news.search_page("show", 2, fetch))
        self.assertEqual({"search": "show", "perPage": 50, "page": 2}, calls[-1])
        self.assertEqual(([], False), self.news.search_page("show", 3, fetch))
        # An answer without pageInfo (or no Page at all) has no next page.
        self.assertEqual(([S1], False), self.news.search_page("show", 1, lambda q, v: {"Page": {"media": [S1]}}))
        self.assertEqual(([], False), self.news.search_page("show", 1, lambda q, v: {}))


class ShowMoreTests(TabBase):
    """"Show more results": AniList answers 50 a page; the next page goes under the
    cards already shown."""

    def dialog(self, pages):
        """A follow picker over these AniList pages ([media] per page), searched."""
        from ui.news_tab import MatchDialog
        from PyQt6.QtWidgets import QWidget
        host = QWidget()
        host.resize(900, 2000)
        self.addCleanup(host.deleteLater)
        self.asked = []

        def search_page(query, page):
            self.asked.append(page)
            if isinstance(pages[page - 1], Exception):
                raise pages[page - 1]
            return pages[page - 1], page < len(pages)
        p = mock.patch.object(self.news, "search_page", side_effect=search_page)
        p.start()
        self.addCleanup(p.stop)
        dlg = MatchDialog("fate", None, host, follow=True)
        self.wait(dlg)
        return dlg

    def wait(self, dlg):
        for t in list(dlg._threads):
            t.wait(5000)
        self._app.processEvents()

    def page(self, first, n=50, fmt="TV"):
        return [m(i, f"Fate {i}", fmt=fmt) for i in range(first, first + n)]

    def ids(self, dlg):
        return [c.media["id"] for c in dlg._cards]

    def test_more_pages_are_added_under_the_first(self):
        dlg = self.dialog([self.page(1), self.page(51), self.page(101, 7)])
        self.assertEqual(50, len(dlg._cards))
        self.assertFalse(dlg.btn_more.isHidden())
        dlg._pick(dlg._cards[3])
        dlg.btn_more.click()
        self.assertFalse(dlg.btn_more.isEnabled())                   # while it loads
        self.wait(dlg)
        self.assertEqual([1, 2], self.asked)
        self.assertEqual(100, len(dlg._cards))
        self.assertEqual(list(range(1, 51)), sorted(self.ids(dlg)[:50]))   # the first stay first
        self.assertTrue(dlg._cards[3].selected)                      # and the pick stays
        self.assertTrue(dlg.btn_more.isEnabled())
        self.assertEqual("Show more results", dlg.btn_more.text())
        dlg.btn_more.click()
        self.wait(dlg)
        self.assertEqual(107, len(dlg._cards))
        self.assertTrue(dlg.btn_more.isHidden())                     # AniList has no more
        self.assertIn("107 results", dlg.status.text())
        # The button sits under the last card.
        self.assertEqual(dlg.list_col.count() - 1, dlg.list_col.indexOf(dlg.btn_more))

    def test_one_page_only_has_no_button(self):
        dlg = self.dialog([self.page(1, 12)])
        self.assertEqual(12, len(dlg._cards))
        self.assertTrue(dlg.btn_more.isHidden())

    def test_covers_of_a_later_page_land_on_its_cards(self):
        dlg = self.dialog([self.page(1), self.page(51)])
        dlg.btn_more.click()
        self.wait(dlg)
        card = next(c for c in dlg._cards if c.media["id"] == 60)    # AniList's 60th: index 59
        with mock.patch.object(card, "set_cover") as set_cover:
            dlg._cover(dlg._generation, 59, b"img")
        set_cover.assert_called_once_with(b"img")

    def test_films_and_repeats_on_a_later_page_are_left_out(self):
        later = self.page(51, 3, fmt="MOVIE") + [m(2, "Fate 2")] + self.page(60, 2)
        dlg = self.dialog([self.page(1), later, self.page(200, 1)])
        dlg.btn_more.click()
        self.wait(dlg)
        self.assertEqual(52, len(dlg._cards))                        # only 60 and 61 are new
        self.assertEqual(1, self.ids(dlg).count(2))
        # A page of nothing new says so, and the button stays for the next one.
        dlg2 = self.dialog([self.page(1), self.page(51, 4, fmt="MOVIE"), self.page(300, 1)])
        dlg2.btn_more.click()
        self.wait(dlg2)
        self.assertEqual(50, len(dlg2._cards))
        self.assertIn("films, specials or ones shown already", dlg2.status.text())
        self.assertFalse(dlg2.btn_more.isHidden())

    def test_a_failed_page_can_be_tried_again(self):
        error = self.news.NewsError("AniList couldn't be reached (URLError)")
        pages = [self.page(1), error]
        dlg = self.dialog(pages)
        dlg.btn_more.click()
        self.wait(dlg)
        self.assertEqual(50, len(dlg._cards))
        self.assertIn("Show more results", dlg.status.text())
        self.assertTrue(dlg.btn_more.isEnabled() and not dlg.btn_more.isHidden())
        pages[1] = self.page(51, 5)
        dlg.btn_more.click()
        self.wait(dlg)
        self.assertEqual([1, 2, 2], self.asked)                      # the same page again
        self.assertEqual(55, len(dlg._cards))

    def test_a_new_search_starts_again_from_page_one(self):
        dlg = self.dialog([self.page(1), self.page(51)])
        dlg.btn_more.click()
        self.wait(dlg)
        dlg.search_box.setText("fate zero")
        dlg.btn_search.click()
        self.wait(dlg)
        self.assertEqual([1, 2, 1], self.asked)
        self.assertEqual(50, len(dlg._cards))
        self.assertEqual("fate zero", dlg._query)

    def test_a_late_page_of_an_old_search_is_ignored(self):
        dlg = self.dialog([self.page(1), self.page(51)])
        old = dlg._generation
        dlg._generation += 1                                         # searched again meanwhile
        dlg._more(old, self.page(51), "", True)
        self.assertEqual(50, len(dlg._cards))


if __name__ == "__main__":
    unittest.main()
