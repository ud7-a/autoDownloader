"""ui/watch_order.py: what the window's buttons do, and the choice of a story told twice."""
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import QApplication, QWidget

from core import watch_order as wo
from tests.test_watch_order import entry


class FakeThread(QObject):
    found, failed, poster, finished = pyqtSignal(list, dict), pyqtSignal(str), pyqtSignal(str, QImage), pyqtSignal()

    def start(self):
        pass

    def requestInterruption(self):
        pass


def said(state=wo.GET, **more):
    return dict({"state": state, "url": None, "part": None, "ep": None, "seen": 0}, **more)


class WatchOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = QWidget()
        self.window.resize(1200, 800)
        self.window.open_tab = mock.Mock()
        self.window.search_interface = mock.Mock()
        self.window.watch_later_interface = None
        self.addCleanup(self.window.deleteLater)

    def dialog(self):
        from ui.watch_order import WatchOrderDialog
        threads = []

        def make():
            threads.append(FakeThread())
            return threads[-1]
        dlg = WatchOrderDialog({"title": "Show"}, "", self.window, thread=make)
        return dlg, threads

    def test_the_chosen_version_is_the_one_downloaded(self):
        dlg, threads = self.dialog()
        steps = [{"versions": [[entry(1)]], "before": None},
                 {"versions": [[entry(3, year=2021, episodes=7)], [entry(2, "MOVIE", 2020, 1)]], "before": None}]
        threads[0].found.emit(steps, {1: said(wo.WATCHED), 2: said(), 3: said()})
        series, film = dlg.rows[1].versions.versions
        self.assertEqual((True, False), (not series.lines[0].button.isHidden(), not film.lines[0].button.isHidden()))
        film.mark.click()
        self.assertEqual((True, False), (series.lines[0].button.isHidden(), film.lines[0].button.isHidden()))
        film.lines[0].button.click()
        self.assertEqual(2, dlg.chosen[0]["id"])

    def test_marking_a_season_watched_and_taking_it_back(self):
        from utils import watch_later as wl
        steps = [{"versions": [[entry(i)]], "before": None} for i in (1, 2)]
        with tempfile.TemporaryDirectory() as d, mock.patch.object(wl, "FILE", os.path.join(d, "wl.json")):
            dlg, threads = self.dialog()
            threads[0].found.emit(steps, wo.states(steps, [], ""))
            dlg.rows[0].lines[0].mark.click()
            self.assertEqual(({1}, "Watch order, 1 of 2 watched"), (wl.seen_elsewhere(), dlg.lead.text()))
            self.assertIsNone(dlg.rows[0].lines[0].button)           # "Watched", no Download
            dlg.rows[0].lines[0].mark.click()
            self.assertEqual((set(), "Watch order, 0 of 2 watched"), (wl.seen_elsewhere(), dlg.lead.text()))

    def test_the_version_already_started_is_chosen(self):
        from ui.watch_order import Versions
        v = Versions([[entry(3)], [entry(2, "MOVIE")]], {3: said(), 2: said(wo.READY, ep=1)})
        self.assertEqual(2, v.chosen()[0]["id"])
        v.deleteLater()

    def test_nothing_else_and_no_answer(self):
        dlg, threads = self.dialog()
        threads[0].failed.emit("down")
        self.assertEqual("AniList didn't answer", dlg.empty.title.text())
        dlg.empty.action.click()
        self.assertEqual(2, len(threads))
        threads[1].found.emit([{"versions": [[entry(1)]], "before": None}], {1: said()})
        self.assertEqual("This is the whole story", dlg.empty.title.text())
        dlg.look()
        threads[2].failed.emit("unknown")
        self.assertEqual("AniList doesn't know this one", dlg.empty.title.text())

    def test_what_a_button_does(self):
        from ui import watch_order as ui
        film = entry(2, "MOVIE")
        ui.act(self.window, film, said())
        self.window.open_tab.assert_called_once_with("search_interface")
        self.window.search_interface.download_anilist.assert_called_once_with(film)
        held = {"url": "u", "status": "watching", "parts": [{"template": "t", "profile": "P"}]}
        library = self.window.watch_later_interface = mock.Mock()
        with mock.patch("utils.watch_later.find", return_value=held), \
                mock.patch("utils.watch_later.playlist_from", return_value=["a.mkv"]) as files, \
                mock.patch("utils.mpvnet.open_videos") as play:
            ui.act(self.window, entry(1), said(url="u", part=0))
            library.download.assert_called_once_with(held, 0)
            play.assert_not_called()
            ui.act(self.window, entry(1), said(wo.GOING, url="u", part=0, ep=3))
            self.assertEqual(3, files.call_args[0][2])
            play.assert_called_once_with(["a.mkv"])
        self.window.search_interface.download_anilist.assert_called_once()

    def test_the_offer_starts_the_version_chosen(self):
        from ui.next_season import NextSeasonDialog, season_words
        film, series = entry(5, "MOVIE", 2020, 1, 117), entry(6, year=2021, episodes=7)
        dlg = NextSeasonDialog("Show 1", series, 7, None, self.window, None, [film])
        self.assertEqual(6, dlg.chosen()["id"])
        dlg.versions.versions[1].mark.click()
        self.assertEqual(5, dlg.chosen()["id"])
        heading, body = season_words("Show 1", film, 1, entry(1))
        self.assertEqual("A film comes next", heading)
        self.assertEqual("You finished Show 1. Show 5 is part of the same story (1 h 57 min). It takes place before Show 1.", body)


if __name__ == "__main__":
    unittest.main()
