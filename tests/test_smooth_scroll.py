"""ui/smooth_scroll.py: scrolling animated at the screen's refresh rate."""
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class SmoothScrollTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def test_the_clock_ticks_at_the_fastest_screens_rate(self):
        from ui import smooth_scroll
        screens = [mock.Mock(**{"refreshRate.return_value": 164.9}),
                   mock.Mock(**{"refreshRate.return_value": 300.0})]
        with mock.patch.object(self._app, "screens", return_value=screens):
            self.assertEqual(300.0, smooth_scroll.refresh_rate())
            self.assertEqual(3, smooth_scroll.ScrollClock().interval())   # ms, not Qt's 16
        with mock.patch.object(self._app, "screens", return_value=[mock.Mock(**{"refreshRate.return_value": 0})]):
            self.assertEqual(16, smooth_scroll.ScrollClock().interval())  # unknown: 60 Hz

    def test_positions_follow_the_time_elapsed(self):
        """Each tick sets the position the ease has reached by now, so a late
        frame catches up instead of slowing the scroll down."""
        from PyQt6.QtCore import QEasingCurve
        from ui import smooth_scroll
        clock = smooth_scroll.ScrollClock()
        now = {"ms": 0}
        clock.clock = mock.Mock(elapsed=lambda: now["ms"])
        bar = mock.Mock(val=0)
        clock.start(bar, 0, 120, 400, QEasingCurve(QEasingCurve.Type.OutCubic))
        self.assertTrue(clock.timer.isActive() and clock.running(bar))
        now["ms"] = 100
        clock.tick()
        quarter = bar.val
        self.assertEqual(round(120 * QEasingCurve(QEasingCurve.Type.OutCubic).valueForProgress(0.25)), quarter)
        now["ms"] = 380                                                  # a late frame
        clock.tick()
        self.assertGreater(bar.val, 115)
        now["ms"] = 400
        clock.tick()
        self.assertEqual(120, bar.val)
        self.assertFalse(clock.running(bar) or clock.timer.isActive())  # done: the timer stops

    def test_installed_scroll_areas_and_lists_use_the_clock(self):
        from PyQt6.QtWidgets import QLabel
        from qfluentwidgets import ListWidget, SmoothScrollArea
        from qfluentwidgets.components.widgets import scroll_bar as sb
        from ui import smooth_scroll
        bar_cls, delegate = sb.SmoothScrollBar, sb.SmoothScrollDelegate
        with mock.patch.object(bar_cls, "setValue", bar_cls.setValue), \
                mock.patch.object(bar_cls, "mousePressEvent", bar_cls.mousePressEvent), \
                mock.patch.object(bar_cls, "mouseMoveEvent", bar_cls.mouseMoveEvent), \
                mock.patch.object(bar_cls, "_aed_clock", False, create=True), \
                mock.patch.object(delegate, "__init__", delegate.__init__):
            smooth_scroll.install()
            smooth_scroll.install()                                      # twice: patched once
            area = SmoothScrollArea()
            page = QLabel("x")
            page.setMinimumHeight(5000)
            area.setWidget(page)
            area.resize(300, 300)
            area.show()
            bar = area.delegate.vScrollBar
            with mock.patch.object(smooth_scroll.clock(), "start") as started:
                bar.scrollValue(120)
            self.assertEqual(120, started.call_args.args[2])             # end position
            self.assertEqual(bar.duration, started.call_args.args[3])
            bar.setValue(40, useAni=False)                               # no animation: straight there
            self.assertEqual(40, area.verticalScrollBar().value())
            self.assertTrue(ListWidget().scrollDelegate.useAni)          # lists: the same animation
            area.deleteLater()

    def test_fast_pages_step_in_whole_screen_pixels(self):
        """Qt copies the pixels on screen only for a scroll of whole device
        pixels: at 125 % that's every 4 px. Other scroll bars keep 1 px steps."""
        from PyQt6.QtCore import QEasingCurve
        from ui import smooth_scroll
        self.assertEqual([1, 4, 2, 4, 1, 1], [smooth_scroll.pixel_step(d) for d in (1.0, 1.25, 1.5, 1.75, 2.0, 1.1)])
        curve = QEasingCurve(QEasingCurve.Type.OutCubic)
        for fast, step in ((True, 4), (False, 1)):
            clock = smooth_scroll.ScrollClock()
            now = {"ms": 0}
            clock.clock = mock.Mock(elapsed=lambda: now["ms"])
            bar = mock.Mock(val=0, _aed_fast=fast, **{"devicePixelRatioF.return_value": 1.25})
            seen = []
            clock.start(bar, 0, 203, 400, curve)
            for ms in range(0, 400, 7):
                now["ms"] = ms
                clock.tick()
                seen.append(bar.val)
            self.assertTrue(all(v % step == 0 for v in seen), (fast, seen))   # 203 only at the end
            self.assertLessEqual(max(seen), 203)
            if not fast:
                self.assertTrue(any(v % 4 for v in seen))
            now["ms"] = 400
            clock.tick()
            self.assertEqual(203, bar.val)                               # the end exactly

    def _page(self, ground):
        """A window painted `ground` holding a transparent SmoothScrollArea."""
        from PyQt6.QtGui import QColor, QPalette
        from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget
        from qfluentwidgets import SmoothScrollArea
        window = QWidget()
        window.setAutoFillBackground(True)
        palette = window.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor(ground))
        window.setPalette(palette)
        area = SmoothScrollArea(window)
        area.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        area.viewport().setStyleSheet("background: transparent;")
        content = QWidget()
        content.setStyleSheet("background: transparent;")
        column = QVBoxLayout(content)
        label = QLabel("a card")
        label.setStyleSheet("background: #3b3b3b;")
        column.addWidget(label)
        column.addStretch()
        content.setMinimumHeight(3000)
        area.setWidget(content)
        area.setWidgetResizable(True)
        QVBoxLayout(window).addWidget(area)
        window.resize(400, 300)
        window.show()
        for _ in range(5):
            self._app.processEvents()
        return window, area, content

    def test_a_fast_page_paints_the_colour_behind_it_and_gives_the_bar_a_strip(self):
        from PyQt6.QtCore import QPoint, Qt
        from PyQt6.QtGui import QColor, QPalette
        from ui import smooth_scroll
        window, area, content = self._page("#232323")
        self.assertTrue(smooth_scroll.fast_page(area))
        self.assertEqual("#232323", area._aed_backdrop.color.name())
        self.assertTrue(content.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent))
        self.assertEqual(smooth_scroll.BAR_STRIP, area.viewportMargins().right())   # the bar beside, not over
        self.assertIs(True, area.delegate.vScrollBar._aed_fast)
        # A new background colour: read from behind again, not from its own fill.
        palette = window.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor("#1d1824"))
        window.setPalette(palette)
        self._app.processEvents()
        self.assertTrue(smooth_scroll.fast_page(area))
        self.assertEqual("#1d1824", area._aed_backdrop.color.name())
        grabbed = window.grab().toImage()
        viewport = area.viewport()
        spot = viewport.mapTo(window, QPoint(viewport.width() // 2, viewport.height() - 20))
        self.assertEqual("#1d1824", grabbed.pixelColor(spot).name())
        window.deleteLater()

    def test_a_page_is_left_alone_when_its_background_isnt_one_colour(self):
        from ui import smooth_scroll
        window, area, content = self._page("#232323")
        with mock.patch.object(smooth_scroll, "color_behind", return_value=None):
            self.assertFalse(smooth_scroll.fast_page(area))
        self.assertFalse(hasattr(area, "_aed_backdrop"))
        self.assertEqual(0, area.viewportMargins().right())
        window.hide()
        self.assertFalse(smooth_scroll.fast_page(area))                  # not on screen: nothing to read
        window.deleteLater()

    def test_fast_pages_applies_to_each_tab_shown_and_after_a_colour_change(self):
        from PyQt6.QtWidgets import QStackedWidget, QWidget
        from ui import smooth_scroll
        changed = []
        window = QWidget()
        window.stackedWidget = QStackedWidget(window)
        pages = [QWidget(), QWidget()]
        for page in pages:
            page.scroll = mock.Mock(delegate=object())
            window.stackedWidget.addWidget(page)
        with mock.patch("ui.theme.on_change", changed.append), \
                mock.patch.object(smooth_scroll, "fast_page", return_value=True) as fast:
            fast_pages = smooth_scroll.FastPages(window)
            fast_pages.current_changed()
            self._app.processEvents()
            window.stackedWidget.setCurrentIndex(1)
            self._app.processEvents()
            self.assertEqual(pages, fast_pages.done)
            self.assertEqual([pages[0].scroll, pages[1].scroll], [c.args[0] for c in fast.call_args_list])
            fast.reset_mock()
            fast_pages.recolour()
            self.assertEqual(2, fast.call_count)
            # On a theme change, at once: a later recolour left the old colour
            # inside the new window colour for a moment.
            self.assertEqual(1, len(changed))
            fast.reset_mock()
            changed[0]()
            self.assertEqual(2, fast.call_count)
        window.deleteLater()


if __name__ == "__main__":
    unittest.main()
