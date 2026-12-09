"""A wheel turn over a capped tab's side margins scrolls the page smoothly, as
one over the page itself (ui/responsive.py).

Run with: py -m unittest discover -s tests
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")


class WheelOverTheMargins(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def test_the_margin_scrolls_with_the_smooth_animation(self):
        from PyQt6.QtCore import QAbstractAnimation, QPoint, QPointF, Qt
        from PyQt6.QtGui import QWheelEvent
        from PyQt6.QtWidgets import QApplication, QVBoxLayout, QWidget
        from qfluentwidgets import SmoothScrollArea
        from ui import smooth_scroll
        from ui.responsive import cap_width

        page = QWidget()
        self.addCleanup(page.deleteLater)
        page.scroll = SmoothScrollArea()
        page.scroll.setWidgetResizable(True)
        tall = QWidget()
        tall.setMinimumHeight(4000)
        page.scroll.setWidget(tall)
        QVBoxLayout(page).addWidget(page.scroll)
        cap = cap_width(page, 400)
        page.resize(1200, 600)
        page.show()
        self.addCleanup(page.close)
        QApplication.processEvents()
        self.assertGreater(cap.side_margin(), 300)

        at = QPoint(40, 300)                       # left of the 400 px column
        self.assertFalse(page.scroll.geometry().contains(at))
        QApplication.sendEvent(page, QWheelEvent(
            QPointF(at), QPointF(page.mapToGlobal(at)), QPoint(0, 0), QPoint(0, -120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase, False))
        bar = page.scroll.delegate.vScrollBar
        animating = (smooth_scroll.clock().running(bar)
                     or bar.ani.state() == QAbstractAnimation.State.Running)
        self.assertTrue(animating)                 # eased, not a 3-line jump
        self.assertEqual(0, page.scroll.verticalScrollBar().value())   # nothing moved at once


if __name__ == "__main__":
    unittest.main()
