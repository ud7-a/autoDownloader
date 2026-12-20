"""The consistency spec (.taste-skill/consistency_spec.md, agreed 2026-12-21): one
page column for every tab, the airing cards filling their row, the Watchlist's
empty state, section tabs without leads, setting rows as separate tiles."""
import os
import shutil
import tempfile
import unittest
from unittest import mock


class ConsistencyTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def test_every_tab_shares_one_column(self):
        # Each tab had its own cap (1200 to 2000), centred: the left edge jumped
        # from tab to tab. Now one width, so one edge.
        from ui.app_window import AppWindow
        from ui.theme import PAGE_MAX_W
        self.assertEqual({PAGE_MAX_W}, set(AppWindow.DEFERRED_WIDTHS.values()))

    def test_airing_cards_take_as_many_columns_as_fit(self):
        from PyQt6.QtWidgets import QWidget
        from ui.news_tab import CARD_GAP, CARD_H, CARD_MIN_W, CardGrid
        cards = [QWidget() for _ in range(4)]
        grid = CardGrid(cards)
        self.addCleanup(grid.deleteLater)
        self.assertEqual(3, grid.columns(1321))               # the 1440 px window's row
        self.assertEqual(1, grid.columns(CARD_MIN_W - 1))      # never none
        self.assertEqual(2 * CARD_H + CARD_GAP, grid.heightForWidth(1321))   # 4 cards: two rows
        from PyQt6.QtCore import QSize
        from PyQt6.QtGui import QResizeEvent
        grid.resize(1321, grid.heightForWidth(1321))
        grid.resizeEvent(QResizeEvent(QSize(1321, 400), QSize(0, 0)))
        widths = {c.width() for c in cards}
        self.assertTrue(all(abs(w - (1321 - 2 * CARD_GAP) / 3) <= 1 for w in widths), widths)
        self.assertEqual(0, cards[0].x())
        self.assertEqual(1321, cards[2].geometry().right() + 1)   # the row's last column ends at its edge
        self.assertEqual(CARD_H + CARD_GAP, cards[3].y())

    def test_one_card_keeps_a_column_not_the_row(self):
        from PyQt6.QtCore import QSize
        from PyQt6.QtGui import QResizeEvent
        from PyQt6.QtWidgets import QWidget
        from ui.news_tab import CardGrid
        card = QWidget()
        grid = CardGrid([card])
        self.addCleanup(grid.deleteLater)
        grid.resize(1321, 200)
        grid.resizeEvent(QResizeEvent(QSize(1321, 200), QSize(0, 0)))
        self.assertLess(card.width(), 1321 / 2)

    def test_a_two_line_title_breaks_evenly(self):
        from PyQt6.QtGui import QFontMetrics
        from ui import theme as t
        from ui.news_tab import two_lines
        font = t.font(16, 600)
        fm = QFontMetrics(font)
        title = "The Iceblade Sorcerer Shall Rule the World II"
        width = fm.horizontalAdvance("The Iceblade Sorcerer Shall Rule the World") + 2
        first, second = two_lines(title, font, width).split("\n")
        self.assertNotEqual("II", second)                           # never one word left alone
        self.assertLess(abs(fm.horizontalAdvance(first) - fm.horizontalAdvance(second)),
                        fm.horizontalAdvance("Sorcerer Shall"))
        # Too long for two lines: the first fills, the second ends in "…".
        long = "word " * 40
        self.assertTrue(two_lines(long.strip(), font, 200).endswith("…"))
        self.assertEqual("Short", two_lines("Short", font, 200))

    def test_the_carousel_is_as_wide_as_the_covers_it_shows(self):
        from ui.cover_carousel import CoverCarousel
        c = CoverCarousel()
        self.addCleanup(c.deleteLater)
        widths = {}
        for n in (2, 3, 4, 5, 8):
            c.set_items([f"Show {i}" for i in range(n)], [""] * n)
            widths[n] = c.width()
        self.assertEqual(widths[3], widths[4])
        self.assertEqual(widths[5], widths[8])
        self.assertLess(widths[2], widths[3])
        self.assertLess(widths[3], widths[5])
        # The arrows sit next to the outermost cover that shows.
        c.set_items(["A", "B", "C"], [""] * 3)
        prev, _nxt = c._arrow_rects()
        outer = min(rect.left() for _i, _a, rect, _o in c._layout())
        self.assertLessEqual(outer - prev.right(), 12)

    def test_section_tabs_have_no_lead_and_tip_their_tab(self):
        from PyQt6.QtWidgets import QWidget
        from ui import theme as t
        tabs = t.SectionTabs()
        self.addCleanup(tabs.deleteLater)
        page = tabs.add("a", "Downloads", "Where episodes are saved.", QWidget())
        self.assertTrue(page.desc.isHidden())
        self.assertEqual("Where episodes are saved.", tabs.strip.tips["a"])

    def test_setting_rows_are_separate_rounded_tiles(self):
        from ui import theme as t
        group = t.SettingsGroup(t.SettingRow("One"), t.SettingRow("Two"), t.SettingRow("Three"))
        self.addCleanup(group.deleteLater)
        group.show()
        group.round_corners()
        self.assertEqual(t.ROW_GAP, group.box.spacing())
        self.assertEqual({(t.TILE_RADIUS, t.TILE_RADIUS)}, {p.corners() for p in group.visible_parts()})


class WatchlistEmptyTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self):
        from utils import watch_later as wl
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for patch in (mock.patch("utils.config.save_config"),
                      mock.patch.dict("utils.config.app_settings", {"watchlist": []}),
                      mock.patch.object(wl, "FILE", os.path.join(self.tmp, "watch_later.json"))):
            patch.start()
        self.addCleanup(mock.patch.stopall)

    def test_nothing_followed_offers_search_and_hides_the_actions(self):
        from ui import watchlist_tab as wt
        w = wt.WatchlistWidget()
        self.addCleanup(w.deleteLater)
        self.assertFalse(w.empty_sheet.isHidden())
        self.assertTrue(w.btn_check_all.isHidden())
        self.assertTrue(w.btn_download_all.isHidden())
        got = []
        w.search_requested.connect(lambda: got.append(True))
        w.empty_sheet.action.click()
        self.assertEqual([True], got)

    def test_a_followed_show_brings_the_actions_back(self):
        import utils.config as cfg
        from ui import watchlist_tab as wt
        cfg.app_settings["watchlist"] = [{"url": "u1", "title": "A"}]
        w = wt.WatchlistWidget()
        self.addCleanup(w.deleteLater)
        self.assertTrue(w.empty_sheet.isHidden())
        self.assertFalse(w.btn_check_all.isHidden())
        self.assertEqual("1", w._counts["rest"].text())


if __name__ == "__main__":
    unittest.main()
