"""Anime news tab, second pass (2026-12-09): the background check's timing, the
change notices, and what the tab says when the news file is locked."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_APP = []


def _app():
    """The QApplication, kept referenced: collected, it takes the process down."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication
    if not _APP:
        _APP.append(QApplication.instance() or QApplication([]))
    return _APP[0]


def finished_show(anilist_id):
    return {"id": anilist_id, "status": "FINISHED", "format": "TV", "source": "ORIGINAL",
            "title": {"romaji": f"Show {anilist_id}"}, "relations": {"edges": []}}


class NewsFileTest(unittest.TestCase):
    def setUp(self):
        from utils import anime_news as news
        self.news = news
        self.tmp = tempfile.mkdtemp(prefix="aed_news_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.file = os.path.join(self.tmp, "anime_news.json")
        p = mock.patch.object(news, "FILE", self.file)
        p.start()
        self.addCleanup(p.stop)

    def write(self, data):
        with open(self.file, "w", encoding="utf-8") as f:
            json.dump(data, f)


class CheckTimingTests(NewsFileTest):
    def test_a_show_checked_in_the_future_is_checked_again(self):
        # The clock was set ahead once (to 2030): every show "checked" then was
        # skipped by each daily check until 2030 came.
        now = 1_800_000_000.0
        self.write({"shows": {"https://a/x": {"anilist_id": 5, "manual": True, "checked_at": 1_900_000_000.0,
                                              "state": {"kind": "finished", "key": "finished|5"}}},
                    "followed": []})
        asked = []

        def fetch(query, variables):
            asked.append(variables)
            return {"Media": finished_show(5)}
        self.news.check([{"url": "https://a/x", "title": "X"}], fetch=fetch, gap=0, now=now)
        self.assertTrue(asked)
        self.assertEqual(now, self.news.load()["shows"]["https://a/x"]["checked_at"])

    def test_a_show_checked_an_hour_ago_still_waits(self):
        now = 1_800_000_000.0
        self.write({"shows": {"https://a/x": {"anilist_id": 5, "manual": True, "checked_at": now - 3600,
                                              "state": {"kind": "finished", "key": "finished|5"}}},
                    "followed": []})
        fetch = mock.Mock()
        self.news.check([{"url": "https://a/x", "title": "X"}], fetch=fetch, gap=0, now=now)
        fetch.assert_not_called()


class NoticeTests(unittest.TestCase):
    def test_the_next_season_airing_after_the_last_one_is_news(self):
        # Season 2 was airing when the app was last open; by the next check
        # season 3 is airing. Airing -> airing said nothing at all.
        from utils import anime_news as news
        old = {"kind": news.AIRING, "anilist_id": 2, "key": f"{news.AIRING}|2", "season_title": "Show 2"}
        new = {"kind": news.AIRING, "anilist_id": 3, "key": f"{news.AIRING}|3", "season_title": "Show 3"}
        self.assertEqual("Show: Show 3 has started airing.", news.change_message("Show", old, new))

    def test_the_same_season_still_airing_isnt(self):
        from utils import anime_news as news
        old = {"kind": news.AIRING, "anilist_id": 2, "key": f"{news.AIRING}|2", "when": "Sat 7 Nov"}
        new = dict(old, when="Sat 14 Nov")
        self.assertIsNone(news.change_message("Show", old, new))


class LockedFileTests(NewsFileTest):
    def locked(self):
        return (mock.patch.object(self.news, "_read", side_effect=PermissionError(13, "locked")),
                mock.patch.object(self.news.time, "sleep"))

    def test_following_while_the_file_is_locked_says_it_wasnt_saved(self):
        # It said "Following" and nothing was kept: the row never showed up.
        _app()
        from ui import news_tab
        self.write({"shows": {}, "followed": []})
        w = news_tab.NewsWidget()
        self.addCleanup(w.deleteLater)
        a, b = self.locked()
        with a, b, mock.patch.object(news_tab, "InfoBar") as bar:
            self.assertIsNone(w.follow({"id": 9, "title": {"romaji": "New"}}))
        bar.success.assert_not_called()
        bar.warning.assert_called_once()
        self.assertIn("in use", bar.warning.call_args.args[1])

    def test_a_pick_while_the_file_is_locked_says_it_wasnt_saved(self):
        _app()
        from ui import news_tab
        self.write({"shows": {}, "followed": []})
        w = news_tab.NewsWidget()
        self.addCleanup(w.deleteLater)

        class Picked:
            picked = {"id": 7, "title": {"romaji": "Right one"}}

            def __init__(self, *a, **k):
                pass

            def exec(self):
                return True

            def deleteLater(self):
                pass
        a, b = self.locked()
        with mock.patch.object(news_tab, "library_shows", return_value=[{"url": "https://a/x", "title": "X"}]), \
                mock.patch.object(news_tab, "MatchDialog", Picked), \
                mock.patch.object(news_tab, "InfoBar") as bar, \
                mock.patch.object(w, "_check_or_queue") as check, a, b:
            w.pick_match("https://a/x")
        bar.warning.assert_called_once()
        check.assert_not_called()

    def test_a_pick_saves_when_the_file_is_fine(self):
        self.write({"shows": {}, "followed": []})
        self.news.set_match("https://a/x", 7, "Right one")
        self.assertEqual(7, self.news.load()["shows"]["https://a/x"]["anilist_id"])


if __name__ == "__main__":
    unittest.main()
