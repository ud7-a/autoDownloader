"""App-wide polish: headings that are bigger than the text under them, and one
drawn placeholder for a missing poster instead of a film emoji.

Run with: py -m unittest discover -s tests
"""

import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")

UI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui")


class Qt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])


class HeadingTests(Qt):
    def styled(self, label):
        """`label` under the app's stylesheet, as in the app."""
        from PyQt6.QtWidgets import QVBoxLayout, QWidget
        from ui.styles import WIN11_QSS
        host = QWidget()
        self.addCleanup(host.deleteLater)
        host.setStyleSheet(WIN11_QSS)
        QVBoxLayout(host).addWidget(label)
        label.ensurePolished()
        return label.font().pixelSize()

    def test_page_titles_and_headings_beat_the_label_rule(self):
        # QLabel { font-size: 14px } made every tab's 20 pt title 14 px.
        from PyQt6.QtWidgets import QLabel
        from qfluentwidgets import SubtitleLabel, TitleLabel
        page = QLabel("Library")
        page.setObjectName("PageTitle")
        self.assertEqual(26, self.styled(page))
        self.assertEqual(20, self.styled(SubtitleLabel("Ep 7 isn't out in FHD yet")))
        self.assertEqual(28, self.styled(TitleLabel("x")))
        self.assertEqual(14, self.styled(QLabel("body text")))              # the rest as before

    def test_every_tab_title_is_a_page_title(self):
        for name, title in (("watch_later_tab.py", "Library"), ("news_tab.py", "Anime news"),
                            ("watchlist_tab.py", "Watchlist"),
                            ("search_tab.py", "Anime Search & Discovery"), ("player_tab.py", "Video Player")):
            with open(os.path.join(UI, name), encoding="utf-8") as f:
                src = f.read()
            at = src.index(f'"{title}")')
            self.assertIn('setObjectName("PageTitle")', src[at:at + 200], name)


class PlaceholderTests(Qt):
    def test_a_drawn_tile_at_the_poster_size(self):
        from ui.styles import placeholder_poster, render_scale
        pix = placeholder_poster(56, 84, 6)
        self.assertFalse(pix.isNull())
        self.assertAlmostEqual(56, pix.width() / pix.devicePixelRatio(), delta=1)
        self.assertAlmostEqual(84, pix.height() / pix.devicePixelRatio(), delta=1)
        self.assertAlmostEqual(render_scale(), pix.devicePixelRatio())
        self.assertIs(pix, placeholder_poster(56, 84, 6))                  # drawn once
        img = pix.toImage()
        self.assertEqual(0, img.pixelColor(0, 0).alpha())                  # rounded corner
        c = img.pixelColor(img.width() // 2, 3)
        self.assertEqual("#1e1e1e", c.name())                              # the tile

    def test_a_poster_without_a_cover_uses_it(self):
        from ui.watch_later_tab import _poster
        label = _poster("", 56, 84)
        self.addCleanup(label.deleteLater)
        self.assertEqual("", label.text())
        self.assertFalse(label.pixmap().isNull())

    def test_no_emoji_left_in_place_of_icons(self):
        # The film emoji placeholders and the TV in the Watchlist's empty state.
        found = []
        for name in os.listdir(UI):
            if name.endswith(".py"):
                with open(os.path.join(UI, name), encoding="utf-8") as f:
                    for i, line in enumerate(f, 1):
                        if line.lstrip().startswith("#"):
                            continue                                       # comments may name them
                        if re.search("[\U0001F39E\U0001F4FA♥]", line):
                            found.append(f"{name}:{i}")
        self.assertEqual([], found)


if __name__ == "__main__":
    unittest.main()
