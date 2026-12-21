"""The app's own icons (ui/icons.py): Phosphor files found, filled when selected
or followed, drawn on whole screen pixels."""
import os
import unittest
from unittest import mock


class Icons(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def test_every_icon_the_app_names_is_bundled(self):
        from ui import icons
        named = [g for g in vars(icons).values() if isinstance(g, icons.Glyph)]
        self.assertGreaterEqual(len(named), 18)
        for g in named:
            self.assertTrue(os.path.exists(g.path()), g)
        # The sidebar's and the follow buttons' filled shapes.
        for g in (icons.DOWNLOAD, icons.SEARCH, icons.HEART, icons.LIBRARY, icons.NEWS, icons.PLAYER,
                  icons.SETTINGS):
            self.assertTrue(g.path(weight="fill").endswith("-fill.svg"), g)
            self.assertTrue(os.path.exists(g.path(weight="fill")), g)
        # No filled one (the refresh arrows): the Bold, not a missing file.
        self.assertTrue(icons.REFRESH.path(weight="fill").endswith("arrows-clockwise-bold.svg"))
        self.assertTrue(os.path.exists(os.path.join(os.path.dirname(icons.HEART.path()), "LICENSE")))

    def test_the_icons_next_to_text_are_bundled_too(self):
        from ui import icons
        regular = [g for g in vars(icons.Regular).values() if isinstance(g, icons.Glyph)]
        self.assertGreaterEqual(len(regular), 40)
        for g in regular:
            self.assertEqual("regular", g.weight, g)
            self.assertTrue(g.path().endswith(f"{g.name}-regular.svg"), g)
            self.assertTrue(os.path.exists(g.path()), g)

    def test_the_app_draws_its_own_icons(self):
        """No Fluent icon left in the app's own screens: only the library's
        password field keeps its own eye."""
        import re
        folder = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui")
        left = []
        for name in sorted(os.listdir(folder)):
            if name.endswith(".py") and name != "secret_field.py":
                with open(os.path.join(folder, name), encoding="utf-8") as f:
                    for n, line in enumerate(f, 1):
                        if re.search(r"\bFIF\.|FluentIcon\.[A-Z]", line):
                            left.append(f"{name}:{n}")
        self.assertEqual([], left)

    def test_drawn_areas_get_the_glyph_at_its_box(self):
        from PyQt6.QtGui import QImage, QPainter
        from ui import icons, theme as t
        img = QImage(48, 48, QImage.Format.Format_ARGB32_Premultiplied)
        p = QPainter(img)
        try:
            with mock.patch.object(icons, "paint_glyph") as paint:
                t.tinted(icons.Regular.LIBRARY).paint(p, 0, 0, 40, 40)
            self.assertEqual(1, paint.call_args.args[4])               # an empty page's 40 px icon
            with mock.patch.object(icons, "paint_glyph") as paint:
                icons.Regular.LIBRARY.icon().paint(p, 0, 0, 16, 16)
            self.assertEqual(icons.OPTICAL, paint.call_args.args[4])   # in a button: as a 16 px Fluent one
        finally:
            p.end()
        self.assertEqual(1, icons.Regular.LIBRARY.at(1).optical)
        self.assertEqual(icons.OPTICAL, icons.Regular.LIBRARY.optical)  # the shared one untouched

    def test_accent_icons_follow_the_accent(self):
        from ui import icons, theme as t
        glyph = t.accent_icon(icons.Regular.DOWNLOAD)
        painter = mock.Mock()
        with mock.patch.object(icons, "paint_glyph") as paint, mock.patch.object(t, "ACCENT", "#123456"):
            glyph.render(painter, None)
        self.assertEqual("#123456", paint.call_args.args[3])

    def test_drawn_on_whole_screen_pixels(self):
        from PyQt6.QtCore import QRectF
        from PyQt6.QtGui import QImage, QPainter
        from ui import icons
        img = QImage(100, 100, QImage.Format.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(1.25)
        p = QPainter(img)
        try:
            at = icons.snapped(p, 11.5, 10.3)
            for v in (at.x(), at.y()):
                self.assertAlmostEqual(v * 1.25, round(v * 1.25), places=6)
            with mock.patch.object(icons, "_renderer") as renderer:
                icons.paint_glyph(p, QRectF(11.5, 10, 16, 16), icons.HEART.path(), "#ffffff")
            target = renderer.return_value.render.call_args.args[1]
            self.assertEqual((20.0, 20.0), (target.width(), target.height()))     # 1.25x the box
            self.assertAlmostEqual(target.x() * 1.25, round(target.x() * 1.25), places=6)
        finally:
            p.end()

    def test_a_sidebar_item_fills_in_the_accent_while_selected(self):
        from ui import icons, theme as t
        glyph = icons.nav(icons.SEARCH)

        class Item:
            isSelected = False
        painter = mock.Mock()
        painter.device.return_value = Item()
        with mock.patch.object(icons, "paint_glyph") as paint:
            glyph.render(painter, None)
            self.assertTrue(paint.call_args.args[2].endswith("magnifying-glass-bold.svg"))
            Item.isSelected = True
            glyph.render(painter, None)
            self.assertTrue(paint.call_args.args[2].endswith("magnifying-glass-fill.svg"))
            self.assertEqual(t.ACCENT, paint.call_args.args[3])
            # A plain glyph doesn't care where it is.
            icons.SEARCH.render(painter, None)
            self.assertTrue(paint.call_args.args[2].endswith("magnifying-glass-bold.svg"))

    def test_colours(self):
        from qfluentwidgets import Theme
        from ui import icons
        self.assertEqual("#ff7b6e", icons.DELETE.colored_as("#ff7b6e").color)
        self.assertIsNone(icons.DELETE.color)                             # the shared one untouched
        self.assertEqual("#c6a8ff", icons.HEART.filled("#c6a8ff").color)
        self.assertEqual("fill", icons.HEART.filled().weight)
        # As a FluentIcon: Theme.LIGHT asks for the dark icon (a primary button's).
        def ink(icon):
            img = icon.pixmap(20, 20).toImage()
            self.assertEqual((20, 20), (img.width(), img.height()))
            solid = [img.pixelColor(x, y) for x in range(20) for y in range(20) if img.pixelColor(x, y).alpha() == 255]
            self.assertGreater(len(solid), 10)
            return solid[0].lightness()
        self.assertLess(ink(icons.PLAY.icon(Theme.LIGHT)), 60)              # dark
        with mock.patch.object(icons, "isDarkTheme", return_value=True):
            self.assertGreater(ink(icons.PLAY.icon()), 200)                 # the text's, on the dark theme


class PosterCorner(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def card(self, **kw):
        from ui.search_tab import AnimeResultCard
        c = AnimeResultCard("Show", "https://anilist.co/anime/1", "", followable=True, **kw)
        self.addCleanup(c.deleteLater)
        c.corner.layout().setGeometry(c.corner.rect())     # the buttons placed, as on screen
        return c

    def test_the_follow_button_sits_where_its_mark_stays(self):
        from ui import icons
        for news in (False, True):
            c = self.card(news=news)
            c._set_hover(True)
            corner_x = c.corner.x() + c.btn_follow.geometry().right()
            self.assertEqual(c.mark.geometry().right(), corner_x)            # the very corner
            self.assertEqual(c.mark.size(), c.btn_follow.size())             # same square
            self.assertLess(c.btn_watch_later.x(), c.btn_follow.x())
            self.assertEqual(icons.NEWS if news else icons.HEART, c.mark.icon)
        # Not out yet: the megaphone alone, still in the corner.
        c = self.card(news=True, downloadable=False)
        self.assertEqual(c.mark.geometry().right(), c.corner.x() + c.btn_follow.geometry().right())

    def test_followed_fills_the_icon_in_the_accent(self):
        from ui import icons, theme as t
        c = self.card()
        self.assertEqual(icons.HEART, c.btn_follow._icon)
        c.set_followed(True)
        self.assertEqual("fill", c.btn_follow._icon.weight)
        self.assertEqual(t.ACCENT.lower(), c.btn_follow._icon.color.lower())
        c.set_followed(False)
        self.assertEqual(icons.HEART, c.btn_follow._icon)


if __name__ == "__main__":
    unittest.main()
