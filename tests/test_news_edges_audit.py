"""Edge cases of the News tab (audit, 2026-12-09): each test is a bug found
walking follow -> check -> "Check this show" / "Not the right anime?" -> unfollow,
and the file the tab keeps."""

import glob
import http.client
import json
import os
import shutil
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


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


class StoreTests(NewsFileTest):
    def test_a_damaged_file_is_kept_before_it_is_written_over(self):
        # Read as empty, the next follow saved over every followed show and every
        # match picked by hand.
        with open(self.file, "w", encoding="utf-8") as f:
            f.write('{"shows": {"https://a/x": {"anilist_id": 5, "manual": true}}, "followed": [')
        self.news.follow({"id": 9, "title": {"romaji": "New"}})
        kept = glob.glob(self.file + ".damaged-*")
        self.assertEqual(1, len(kept))
        with open(kept[0], encoding="utf-8") as f:
            self.assertIn('"manual": true', f.read())

    def test_a_locked_file_is_never_saved_over(self):
        self.write({"shows": {}, "followed": [{"url": "anilist:1", "title": "Old"}]})
        with mock.patch.object(self.news, "_read", side_effect=PermissionError(13, "locked")), \
                mock.patch.object(self.news.time, "sleep"), self.assertRaises(self.news.NewsError):
            # Refused, and said (tests/test_news_edges_audit2.py): not silently dropped.
            self.news.follow({"id": 9, "title": {"romaji": "New"}})
        self.assertEqual(["Old"], [e["title"] for e in self.news.followed()])

    def test_a_good_file_still_reads_and_saves(self):
        self.write({"shows": {}, "followed": [{"url": "anilist:1", "title": "Old"}]})
        self.news.follow({"id": 9, "title": {"romaji": "New"}})
        self.assertEqual(["Old", "New"], [e["title"] for e in self.news.followed()])
        self.assertEqual([], glob.glob(self.file + ".damaged-*"))


class NetworkTests(unittest.TestCase):
    def test_a_reply_cut_off_is_a_news_error(self):
        # http.client's IncompleteRead isn't an OSError: it escaped post() and
        # ended the whole check.
        from utils import anime_news as news
        resp = mock.MagicMock()
        resp.__enter__.return_value.read.side_effect = http.client.IncompleteRead(b"{")
        with mock.patch.object(news.urllib.request, "urlopen", return_value=resp):
            with self.assertRaises(news.NewsError):
                news.post("q", {})

    def test_retry_after_given_as_a_date(self):
        from utils import anime_news as news
        self.assertEqual(30, news._retry_after({"Retry-After": "Wed, 09 Dec 2026 10:00:00 GMT"}))
        self.assertEqual(5, news._retry_after({"Retry-After": "5"}))
        self.assertEqual(60, news._retry_after({"Retry-After": "600"}))
        self.assertEqual(30, news._retry_after({}))


class CheckTests(NewsFileTest):
    def test_one_shows_odd_answer_doesnt_stop_the_rest(self):
        self.write({"shows": {"https://a/1": {"anilist_id": 1, "state": None, "checked_at": 0},
                              "https://a/2": {"anilist_id": 2, "state": None, "checked_at": 0}},
                    "followed": []})

        def fetch(query, variables):
            if variables["id"] == 1:
                raise KeyError("episode")             # AniList's answer missing a field
            return {"Media": finished_show(2)}
        entries = [{"url": "https://a/1", "title": "One"}, {"url": "https://a/2", "title": "Two"}]
        shows, _changes, errors = self.news.check(entries, fetch=fetch, gap=0)
        self.assertEqual(["One"], [t for t, _e in errors])
        self.assertEqual("finished", shows["https://a/2"]["state"]["kind"])

    def test_a_second_pick_made_during_the_check_wins(self):
        # Matched by hand to entry 1 before; re-picked as 2 while a check ran: the
        # check's news for 1 replaced the new pick.
        url = "https://a/x"
        self.write({"shows": {url: {"anilist_id": 1, "manual": True, "state": None, "checked_at": 0}},
                    "followed": []})
        picked = []

        def fetch(query, variables):
            if not picked:
                picked.append(1)
                self.news.set_match(url, 2, "Show 2")       # the user's pick, mid-check
            return {"Media": finished_show(variables["id"])}
        self.news.check([{"url": url, "title": "X"}], fetch=fetch, gap=0)
        self.assertEqual(2, self.news.load()["shows"][url]["anilist_id"])

    def test_a_first_pick_made_during_the_check_still_wins(self):
        url = "https://a/x"
        self.write({"shows": {url: {"anilist_id": 1, "manual": False, "state": None, "checked_at": 0}},
                    "followed": []})
        picked = []

        def fetch(query, variables):
            if not picked:
                picked.append(1)
                self.news.set_match(url, 2, "Show 2")
            return {"Media": finished_show(variables["id"])}
        self.news.check([{"url": url, "title": "X"}], fetch=fetch, gap=0)
        self.assertEqual(2, self.news.load()["shows"][url]["anilist_id"])

    def test_the_same_pick_gets_its_news(self):
        url = "https://a/x"
        self.write({"shows": {url: {"anilist_id": 1, "manual": True, "state": None, "checked_at": 0}},
                    "followed": []})
        self.news.check([{"url": url, "title": "X"}], fetch=lambda q, v: {"Media": finished_show(1)}, gap=0)
        self.assertEqual("finished", self.news.load()["shows"][url]["state"]["kind"])


class QueueTests(unittest.TestCase):
    def fake(self, running=True):
        import ui.news_tab as nt
        w = SimpleNamespace(_pending=[], _pending_manual=False, _group={},
                            check=mock.Mock(return_value=not running))
        w._check_or_queue = lambda entries, manual=False: nt.NewsWidget._check_or_queue(w, entries, manual)
        return w

    def test_check_this_show_during_a_check_runs_after_it(self):
        import ui.news_tab as nt
        w = self.fake()
        entry = {"url": "https://a/x", "title": "X"}
        with mock.patch.object(nt, "tracked_shows", return_value=[entry]), mock.patch.object(nt, "InfoBar") as bar:
            nt.NewsWidget.recheck(w, "https://a/x")
        self.assertEqual([entry], w._pending)
        self.assertTrue(w._pending_manual)
        bar.info.assert_called_once()                 # it says so, instead of nothing
        w.check = mock.Mock(return_value=True)
        nt.NewsWidget._check_pending(w)
        w.check.assert_called_once_with(force=True, manual=True, entries=[entry])
        self.assertEqual(([], False), (w._pending, w._pending_manual))

    def test_a_new_pick_during_a_check_is_checked_after_it(self):
        import ui.news_tab as nt
        w = self.fake()
        w.refresh = mock.Mock()
        w.window = lambda: None
        entry = {"url": "https://a/x", "title": "X"}

        class Dialog:
            picked = {"id": 7, "title": {"romaji": "Seven"}}

            def __init__(self, *a, **k):
                pass

            def exec(self):
                return True

            def deleteLater(self):
                pass
        with mock.patch.object(nt, "library_shows", return_value=[entry]), \
                mock.patch.object(nt, "MatchDialog", Dialog), mock.patch.object(nt, "InfoBar"), \
                mock.patch.object(nt.news, "load", return_value={"shows": {}}), \
                mock.patch.object(nt.news, "set_match") as set_match:
            nt.NewsWidget.pick_match(w, "https://a/x")
        set_match.assert_called_once_with("https://a/x", 7, "Seven")
        self.assertEqual([entry], w._pending)

    def test_queued_twice_is_checked_once(self):
        import ui.news_tab as nt
        w = self.fake()
        entry = {"url": "https://a/x", "title": "X"}
        with mock.patch.object(nt, "InfoBar"):
            nt.NewsWidget._check_or_queue(w, [entry])
            nt.NewsWidget._check_or_queue(w, [dict(entry)], manual=True)
        self.assertEqual(1, len(w._pending))
        self.assertTrue(w._pending_manual)


if __name__ == "__main__":
    unittest.main()
