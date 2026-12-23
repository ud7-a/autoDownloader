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

    def test_the_menus_openings_item(self):
        from ui.watch_later_tab import openings_words
        self.assertEqual(("Find openings again", "6 of 6", True), openings_words(6, 6, False))
        self.assertEqual(("Find openings to skip", "3 of 7", True), openings_words(3, 7, False))
        self.assertEqual(("Find openings to skip", "0 of 7", True), openings_words(0, 7, False))
        self.assertEqual(("Finding openings\u2026", "3 of 7", False), openings_words(3, 7, True))

    def test_open_folder_shows_the_season_played_last(self):
        from utils import watch_later as wl
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        parts = [{"profile": "Show"}, {"profile": "Show 2"}, {"profile": "Show 3"}]
        self.assertEqual("", wl.episodes_folder({"parts": parts}, root))
        for name in ("Show", "Show 2"):
            os.makedirs(os.path.join(root, name))
            open(os.path.join(root, name, f"{name} Ep1.mkv"), "wb").close()
        self.assertEqual(os.path.join(root, "Show 2"), wl.episodes_folder({"parts": parts}, root))
        played = {"parts": parts, "last_played": {"profile": "Show"}}
        self.assertEqual(os.path.join(root, "Show"), wl.episodes_folder(played, root))
        gone = {"parts": parts, "last_played": {"profile": "Show 3"}}
        self.assertEqual(os.path.join(root, "Show 2"), wl.episodes_folder(gone, root))

    def test_the_menu_leaves_out_what_needs_downloaded_episodes(self):
        from PyQt6.QtWidgets import QApplication
        from ui import watch_later_tab as tab
        from ui.menus import QuietMenu
        from utils import watch_later as wl
        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        entry = {"url": "https://x/1", "title": "Show", "status": wl.WATCHING,
                 "parts": [{"profile": "Show", "template": "x", "max_ep": 3}]}
        shown = []

        def exec_(menu, _pos):
            shown.append(menu)
        on_disk = ["Find openings to skip", "Find Arabic subtitles"]
        with mock.patch.object(tab, "_download_dir", lambda: root), \
                mock.patch.object(QuietMenu, "exec", exec_), \
                mock.patch.object(tab, "open_folder") as opened:
            row = tab.EntryRow(entry)
            row._menu(None)
            words = [a.text() for a in shown[-1].actions()]
            self.assertFalse(set(on_disk) & set(words), words)
            self.assertIsNone(row.folder)
            folder = os.path.join(root, "Show")
            os.makedirs(folder)
            open(os.path.join(folder, "Show Ep1.mkv"), "wb").close()
            row = tab.EntryRow(entry)
            row._menu(None)
            acts = {a.text(): a for a in shown[-1].actions()}
            self.assertTrue(set(on_disk) <= set(acts), list(acts))
            self.assertEqual("0 of 1", acts["Find openings to skip"].property("hint"))
            row.folder.click()
            app.processEvents()
            opened.assert_called_once_with(folder)
            moved = []
            row.move.connect(lambda url, key: moved.append((url, key)))
            acts["Move to Completed"].trigger()
            self.assertEqual([("https://x/1", wl.COMPLETED)], moved)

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

    def test_a_film_has_no_episode_words(self):
        from core import film, right_show
        from ui import theme as t
        from ui.notifier import finished_message
        from ui.watch_later_tab import continue_words, film_length, progress_words, status_line
        from utils import watch_later as wl
        e = {"parts": [{"anilist_id": 5, "max_ep": 1, "profile": "F"}], "status": wl.WATCHING}
        kept = {5: {"format": "MOVIE", "episodes": 1, "duration": 140}, 6: {"format": "TV", "episodes": 12}}
        with mock.patch.object(right_show, "kept_media", side_effect=kept.get):
            self.assertEqual(140, film_length(e))
            self.assertIsNone(film_length({"parts": [{"anilist_id": 6}]}))
            self.assertIsNone(film_length({"parts": [{"anilist_id": 5}, {"anilist_id": 6}]}))
        self.assertEqual(("Film", "Film, 1 h"), (film.words(0), film.words(60)))
        self.assertEqual([("Film, 2 h 20 min", "Watch the film"), ("Film, 2 h 20 min, 40% watched", "Resume the film"),
                          ("Film, 2 h 20 min, not downloaded yet", "Download the film")],
                         [continue_words(e, 0, 1, f, p, 140) for f, p in (("f", 0), ("f", 40.0), (None, 0))])
        self.assertEqual("Film, 2 h 20 min", progress_words(e, 0, 1, 140))
        self.assertEqual([("Ready to watch", t.MINT), ("Watched", t.MUTED), ("Not downloaded", t.MUTED)],
                         [status_line(e, [s], None, 140) for s in ("r", "w", "")])
        failed = dict(e, history=[{"episodes": "1", "status": "Failed"}])
        self.assertEqual("The film failed, try again", status_line(failed, [""], None, 140)[0])
        self.assertEqual("F: the film is downloaded.", finished_message("F", [1], [], True)[1])
        self.assertEqual("Download failed", finished_message("F", [1], [1], True)[0])

    def test_the_progress_words_and_lead(self):
        from ui.watch_later_tab import WatchLaterWidget, progress_words
        self.assertEqual("5 of 12 watched", progress_words({"parts": [{"profile": "X"}]}, 5, 12))
        self.assertEqual("Episodes not looked up yet", progress_words({}, 0, 0))
        self.assertEqual("12 episodes, not started", progress_words({"parts": [{}]}, 0, 12))
        self.assertEqual("28 of 38 watched", progress_words({"parts": [{}, {}]}, 28, 38))    # ticked, none downloaded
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
