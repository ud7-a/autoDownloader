"""The Downloader's anime carousel (ui/cover_carousel.py): any cover in view
one click away, one anime per wheel notch however fast, the keys,
and the Downloader applying only the last of several quick picks.

Run with: py -m unittest discover -s tests
"""

import copy
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")

TITLES = ["One Piece", "Black Clover", "Hyouken II", "Ken Deshita", "Ken Deshita II", "Frieren", "Bleach"]


class Carousel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def run_for(self, ms):
        end = time.monotonic() + ms / 1000
        while time.monotonic() < end:
            self._app.processEvents()
            time.sleep(0.005)

    def make(self, n=5):
        from ui.cover_carousel import CoverCarousel
        c = CoverCarousel()
        c.setWindowTitle("carousel")
        c.set_items(TITLES[:n], [""] * n)
        c.show()
        self._app.processEvents()                  # the first paint (imports on a cold run) before timing
        self.addCleanup(c.deleteLater)
        self.addCleanup(c.close)
        self.picks = []
        c.picked.connect(self.picks.append)
        return c

    def wheel(self, c, dy):
        from PyQt6.QtCore import QPoint, QPointF, Qt
        from PyQt6.QtGui import QWheelEvent
        at = QPointF(c.width() / 2, c.height() / 2)
        ev = QWheelEvent(at, c.mapToGlobal(at), QPoint(0, 0), QPoint(0, dy), Qt.MouseButton.NoButton,
                         Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        self._app.sendEvent(c, ev)

    def click(self, c, point):
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        QTest.mouseClick(c, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point.toPoint())

    def test_the_short_way_round(self):
        from ui.cover_carousel import wrapped
        self.assertEqual(1, wrapped(1, 5))
        self.assertEqual(-1, wrapped(4, 5))        # the last is just left of the first
        self.assertEqual(2, wrapped(-3, 5))
        self.assertAlmostEqual(-0.5, wrapped(6.5, 7))

    def test_any_cover_in_view_is_one_click(self):
        c = self.make(7)
        far = next(r for i, _a, r, _o in c._layout() if i == 2)          # two to the right
        self.click(c, far.center())
        self.assertEqual([2], self.picks)
        self.assertEqual(2, c.current)
        self.run_for(250)
        left = next(r for i, _a, r, _o in c._layout() if i == 0)         # now two to the left
        self.click(c, left.center())
        self.assertEqual([2, 0], self.picks)

    def test_the_arrows(self):
        c = self.make(5)
        prev, nxt = c._arrow_rects()
        self.click(c, nxt.center())
        self.click(c, nxt.center())
        self.click(c, prev.center())
        self.assertEqual([1, 2, 1], self.picks)

    def test_every_wheel_notch_counts_however_fast(self):
        c = self.make(7)
        for _ in range(3):
            self.wheel(c, -120)                    # three notches down, at once
        self.assertEqual(3, c.current)
        self.assertEqual([1, 2, 3], self.picks)
        self.wheel(c, 120)
        self.assertEqual(2, c.current)
        self.wheel(c, -40)                         # a trackpad: small deltas add up
        self.wheel(c, -40)
        self.assertEqual(2, c.current)
        self.wheel(c, -40)
        self.assertEqual(3, c.current)
        self.wheel(c, -240)                        # a fast wheel's double notch: two anime
        self.assertEqual(5, c.current)

    def test_keys(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        c = self.make(5)
        c.setFocus()
        QTest.keyClick(c, Qt.Key.Key_Right)
        QTest.keyClick(c, Qt.Key.Key_End)
        QTest.keyClick(c, Qt.Key.Key_Right)        # wraps to the first
        QTest.keyClick(c, Qt.Key.Key_Left)
        QTest.keyClick(c, Qt.Key.Key_Home)
        self.assertEqual([1, 4, 0, 4, 0], self.picks)

    def test_set_current_is_not_a_pick(self):
        c = self.make(5)
        c.set_current(3)
        self.assertEqual((3, []), (c.current, self.picks))

    def test_set_items_keeps_the_place_and_handles_none(self):
        c = self.make(5)
        c.set_current(4, animate=False)
        c.set_items(TITLES[:3], [""] * 3)          # a profile was deleted
        self.assertEqual(2, c.current)
        c.set_items([], [])
        self.assertEqual([], c._layout())
        self.wheel(c, -120)                        # nothing to pick: no error
        self.assertEqual([], self.picks)


class DownloaderPicksWithTheCarousel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def run_for(self, ms):
        end = time.monotonic() + ms / 1000
        while time.monotonic() < end:
            self._app.processEvents()
            time.sleep(0.005)

    def test_quick_picks_apply_the_last_one_once(self):
        import ui.downloader_tab as dt
        import utils.config as cfg
        saved = copy.deepcopy(cfg.app_settings)
        self.addCleanup(lambda: (cfg.app_settings.clear(), cfg.app_settings.update(saved)))
        names = TITLES[:5]
        with cfg.config_lock:
            before = dict(cfg.sites_data)
            for name in names:
                cfg.sites_data[name] = {"url": f"https://site/episode/{name}-{{x}}/"}
        self.addCleanup(lambda: (cfg.sites_data.clear(), cfg.sites_data.update(before)))
        p = mock.patch.object(dt, "save_config", lambda: None)
        p.start()
        self.addCleanup(p.stop)
        w = dt.DownloaderWidget()
        w.setWindowTitle("downloader")
        self.addCleanup(w.deleteLater)
        w.refresh_dropdown()
        w.combo_site.setCurrentText(names[0])
        w.resize(1300, 900)
        w.show()
        self.run_for(50)
        car = w.overview.carousel
        self.assertTrue(car.isVisible())
        self.assertFalse(w.combo_site.isVisible())             # the carousel is the picker
        self.assertEqual(sorted(cfg.sites_data), sorted(car.titles))
        start = car.titles.index(names[0])
        self.assertEqual(start, car.current)
        selects = []
        real = w.on_site_select
        w.combo_site.currentTextChanged.disconnect()
        w.combo_site.currentTextChanged.connect(lambda text: (selects.append(text), real(text)))
        for _ in range(3):
            car.step(1)                                        # three quick picks
        target = car.titles[(start + 3) % len(car.titles)]
        self.assertEqual(f"{(start + 3) % len(car.titles) + 1} of {len(car.titles)}", w.overview.count.text())
        self.assertEqual([], selects)                          # not yet: still moving
        self.run_for(250)
        self.assertEqual([target], selects)                    # once, the last one
        self.assertEqual(target, w.combo_site.currentText())
        self.assertEqual(car.titles.index(target), car.current)
        w.combo_site.setCurrentText(names[1])                  # picked elsewhere (the week board)
        self.run_for(200)
        self.assertEqual(car.titles.index(names[1]), car.current)
        w.hide()


if __name__ == "__main__":
    unittest.main()
