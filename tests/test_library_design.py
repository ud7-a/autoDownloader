"""The Library in design A (the preview's Library screen): the words of the
Status column and the Continue sheet, and the occasional jobs in More.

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


class Words(unittest.TestCase):
    def test_the_progress_strip_fills_from_the_left(self):
        from ui.watch_later_tab import progress_order
        # Episodes 1-2 not got, 3-9 watched, 10 downloaded: watched, ready, the rest.
        self.assertEqual(["w"] * 7 + ["r", "", ""], progress_order(["", ""] + ["w"] * 7 + ["r"]))
        self.assertEqual([], progress_order([]))

    def test_the_status_column(self):
        from ui import theme as t
        from ui.watch_later_tab import status_line
        from utils import watch_later as wl
        parts = [{"template": "x", "max_ep": 8, "profile": "X"}]
        e = {"parts": parts, "status": wl.WATCHING}
        failed = dict(e, history=[{"episodes": "4", "status": "Failed"},
                                  {"episodes": "1-3", "status": "Success"}])
        self.assertEqual(("Ep 4 failed, try again", t.CORAL), status_line(failed, ["w"], None))
        old = dict(e, history=[{"episodes": "5", "status": "Success"},
                               {"episodes": "4", "status": "Failed"}])     # newest first
        self.assertEqual(("Up to date", t.MUTED), status_line(old, ["w"], None))
        self.assertEqual(("New: Episode 7", t.AMBER), status_line(e, ["w", "r"], (0, [7])))
        self.assertEqual(("2 new episodes", t.AMBER), status_line(e, ["w"], (0, [7, 8])))
        self.assertEqual(("3 ready to watch", t.MINT), status_line(e, ["w", "r", "r", "r"], None))
        self.assertEqual(("Up to date", t.MUTED), status_line(e, ["w", "w"], None))
        # Nothing downloaded or watched yet: everything is "missing", none of it new.
        self.assertEqual(("Not started", t.MUTED), status_line(e, ["", ""], (0, [1, 2])))
        self.assertEqual(("Finished", t.MUTED),
                         status_line(dict(e, status=wl.COMPLETED), ["w", "r"], None))
        self.assertEqual(("Episodes not looked up yet", t.MUTED),
                         status_line({"status": wl.LATER}, [], None))

    def test_the_continue_sheet(self):
        from ui.watch_later_tab import continue_words
        one = {"parts": [{"max_ep": 12}]}
        self.assertEqual(("Episode 6, 40% watched", "Resume episode 6"),
                         continue_words(one, 0, 6, "ep6.mp4", 40.0))
        self.assertEqual(("Episode 6 is next", "Resume episode 6"),
                         continue_words(one, 0, 6, "ep6.mp4", 0))
        self.assertEqual(("Episode 6 isn't downloaded yet", "Download Ep 6"),
                         continue_words(one, 0, 6, None, 0))
        two = {"parts": [{"label": "Season 1"}, {"label": "Season 2"}]}
        self.assertEqual("Season 2, episode 3 is next", continue_words(two, 1, 3, "f", 0)[0])

    def test_the_progress_words_and_lead(self):
        from ui.watch_later_tab import WatchLaterWidget, progress_words
        self.assertEqual("5 of 12 watched", progress_words({"parts": [{"profile": "X"}]}, 5, 12))
        self.assertEqual("Episodes not looked up yet", progress_words({}, 0, 0))
        self.assertEqual("12 episodes, not started", progress_words({"parts": [{}]}, 0, 12))
        self.assertEqual("8 shows in D:\\Anime", WatchLaterWidget.lead_text(8, "D:\\Anime"))
        self.assertEqual("1 show", WatchLaterWidget.lead_text(1, ""))


class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self):
        from utils import watch_later as wl
        self.wl = wl
        tmp = tempfile.mkdtemp(prefix="aed_wldesign_")
        self.addCleanup(shutil.rmtree, tmp, True)
        p = mock.patch.object(wl, "FILE", os.path.join(tmp, "watch_later.json"))
        p.start()
        self.addCleanup(p.stop)
        d = mock.patch("ui.watch_later_tab._download_dir", return_value=os.path.join(tmp, "animes"))
        d.start()
        self.addCleanup(d.stop)
        for i in range(2):
            url = f"https://witanime.site/anime/show-{i}/"
            wl.add(f"Show {i}", url, "witanime.site")
            wl.set_parts(url, [{"template": f"https://witanime.site/episode/show-{i}-الحلقة-{{x}}/",
                                "max_ep": 12}])
            wl.set_status(url, wl.WATCHING)

    def page(self, width):
        from PyQt6.QtWidgets import QVBoxLayout, QWidget
        from ui.watch_later_tab import WatchLaterWidget
        host = QWidget()
        self.addCleanup(host.deleteLater)
        w = WatchLaterWidget()
        w.fetch_posters = lambda: None
        w._check_mpv = lambda: None
        QVBoxLayout(host).addWidget(w)
        host.resize(width, 900)
        host.show()
        w.refresh()
        for _ in range(3):
            self._app.processEvents()
        self.addCleanup(host.close)
        return w

    def test_more_holds_the_occasional_jobs(self):
        w = self.page(1400)
        self.assertEqual(["Scan anime folder", "Add shortcuts", "Free up space"],
                         [a.text() for a in w.more_menu.actions()])
        self.assertEqual("More", w.btn_more.text())
        w.btn_storage.setText("Free up space: keep 3")         # its words show in the menu
        self.assertEqual("Free up space: keep 3", w.more_menu.actions()[2].text())

    def test_the_two_anime_played_last_share_the_row(self):
        from qfluentwidgets import PrimaryPushButton
        w = self.page(1400)
        self.assertEqual(2, len(w._continue_cards))
        self.assertEqual("Download Ep 1", w._continue_cards[0].button.text())
        # One accent button on the page: the second card's is a plain one.
        self.assertEqual([True, False], [isinstance(c.button, PrimaryPushButton) for c in w._continue_cards])
        # Equal columns filling the row, none capped at a half-empty width.
        first, second = w._continue_cards
        self.assertLessEqual(abs(first.width() - second.width()), 1)
        self.assertGreater(first.width() + second.width(), w.continue_host.width() - 40)

    def test_one_anime_being_watched_fills_the_row(self):
        self.wl.set_status("https://witanime.site/anime/show-1/", self.wl.LATER)
        w = self.page(1400)
        self.assertEqual(1, len(w._continue_cards))
        self.assertGreater(w._continue_cards[0].width(), w.continue_host.width() - 2)


if __name__ == "__main__":
    unittest.main()
