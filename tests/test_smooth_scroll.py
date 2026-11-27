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


if __name__ == "__main__":
    unittest.main()
