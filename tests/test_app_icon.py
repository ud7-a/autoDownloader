"""The app icon: drawn from assets/app_icon*.svg in the user's accent and background.

Run with: py -m unittest discover -s tests
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class AppIconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self):
        from ui import app_icon, theme as t
        self.ai, self.t = app_icon, t

    def test_the_default_colours_give_the_artwork_back(self):
        for small in (False, True):
            self.assertEqual(self.ai._artwork(small),
                             self.ai.svg(self.t.DEFAULT_ACCENT, self.t.DEFAULT_GROUND, small))

    def test_every_colour_it_swaps_is_in_both_artworks(self):
        for small in (False, True):
            art = self.ai._artwork(small)
            for old in self.ai.colours(self.t.DEFAULT_ACCENT, self.t.DEFAULT_GROUND):
                self.assertIn(old, art)

    def test_the_play_mark_and_the_tile_follow_the_users_colours(self):
        out = self.ai.svg("#7fc8f8", "#202a38")
        self.assertIn("#7fc8f8", out)
        self.assertNotIn("#f7a1c4", out)
        self.assertIn("#2d374b", out)              # tile top: the page, lifted
        self.assertIn("#1f293b", out)              # tile bottom
        self.assertNotIn("#212127", out)
        self.assertIn("#eef0f4", out)              # light tray on a dark page

    def test_a_light_page_gets_a_dark_tray_and_edge(self):
        out = self.ai.svg(self.t.DEFAULT_ACCENT, "#f2f2f2")
        self.assertNotIn("#eef0f4", out)
        self.assertIn("#1b1d22", out)
        self.assertNotIn('stroke="#ffffff"', out)

    def test_an_accent_equal_to_another_artwork_colour_swaps_cleanly(self):
        # The accent is the artwork's tray colour: the tray must stay the tray.
        swaps = self.ai.colours("#eef0f4", self.t.DEFAULT_GROUND)
        out = self.ai.svg("#eef0f4", self.t.DEFAULT_GROUND)
        self.assertEqual(out.count("#eef0f4"),
                         self.ai._artwork(False).count("#f7a1c4") + self.ai._artwork(False).count("#eef0f4"))
        self.assertNotIn("@@", out)
        self.assertEqual(swaps["#f7a1c4"], "#eef0f4")

    def test_it_draws_at_every_size_and_redraws_on_a_colour_change(self):
        from PyQt6.QtGui import QColor
        ico = self.ai.icon("#7fc8f8", "#141414")
        self.assertEqual(sorted(s.width() for s in ico.availableSizes()), sorted(self.ai.SIZES))
        img = self.ai.image(64, "#7fc8f8", "#141414")
        self.assertGreater(img.pixelColor(32, 32).alpha(), 0)
        self.assertEqual(0, img.pixelColor(0, 0).alpha())          # outside the rounded tile

        app = self._app
        before_accent, before_ground = self.t.ACCENT, self.t.GROUND
        listeners = list(self.t._listeners)
        installed = list(self.ai._installed)
        self.ai._installed.clear()
        try:
            self.ai.install(app)
            first = app.windowIcon().pixmap(64).toImage().pixelColor(32, 22)
            self.t.set_accent("#33cc66")
            second = app.windowIcon().pixmap(64).toImage().pixelColor(32, 22)
            self.assertNotEqual(first.name(), second.name())
            self.assertGreater(second.green(), second.red())
            self.assertIsInstance(second, QColor)
        finally:
            self.t.set_accent(before_accent)
            self.t.set_background(before_ground)
            self.t._listeners[:] = listeners
            self.ai._installed[:] = installed

    def test_the_sandbox_never_shares_the_installed_apps_taskbar_identity(self):
        from unittest import mock
        from utils import config
        with mock.patch.object(config, "IS_ISOLATED", True):
            self.assertEqual(self.ai.SANDBOX_APP_ID, self.ai.app_id())
        with mock.patch.object(config, "IS_ISOLATED", False):
            self.assertEqual(self.ai.APP_ID, self.ai.app_id())
        self.assertNotEqual(self.ai.APP_ID, self.ai.SANDBOX_APP_ID)

    def test_the_title_bar_gets_the_icon_and_its_recolours(self):
        from qfluentwidgets import FluentWindow
        win = FluentWindow()
        try:
            self._app.setWindowIcon(self.ai.icon("#7fc8f8", "#141414"))
            self.ai.dress(win)
            self.assertFalse(win.titleBar.iconLabel.pixmap().isNull())
            before = win.windowIcon().pixmap(64).toImage().pixelColor(32, 22).name()
            with self._colours("#33cc66"):
                self.ai.apply(self._app)
                after = win.windowIcon().pixmap(64).toImage().pixelColor(32, 22).name()
            self.assertNotEqual(before, after)
        finally:
            win.deleteLater()

    def _colours(self, accent):
        import contextlib
        t = self.t

        @contextlib.contextmanager
        def ctx():
            old = t.ACCENT
            listeners = list(t._listeners)
            t.set_accent(accent, restyle_now=False)
            try:
                yield
            finally:
                t.set_accent(old, restyle_now=False)
                t._listeners[:] = listeners
        return ctx()


if __name__ == "__main__":
    unittest.main()
