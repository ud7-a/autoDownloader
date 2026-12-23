"""Selecting and copying anime names (ui/name_select.py)."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6 import sip
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget

LEFT = Qt.MouseButton.LeftButton
LONG = "Tensei Shitara Ken Deshita II: The Second Coming of the Reincarnated Sword"


class NameSelectTests(unittest.TestCase):

    def setUp(self):
        from unittest import mock
        from ui import name_select, theme as t
        type(self)._app = QApplication.instance() or QApplication([])
        self.ns, self.t = name_select, t
        self.host = QWidget()
        self.host.resize(700, 500)
        self.col = QVBoxLayout(self.host)
        self.clip = mock.Mock()                       # never the PC's own clipboard
        patch = mock.patch.object(name_select.QApplication, "clipboard", return_value=self.clip)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(lambda: sip.isdeleted(self.host) or sip.delete(self.host))
        self.addCleanup(name_select.clear)

    def show(self, *widgets):
        for w in widgets:
            self.col.addWidget(w)
        self.host.show()
        QTest.qWait(20)

    def spot(self, widget, index):
        """Where character `index` starts."""
        line = next(li for li in widget._name_select.lines() if li.start <= index <= li.end)
        return QPoint(round(line.x(index)) + 1, round(line.rect.center().y()))

    def drag(self, widget, a, b):
        QTest.mousePress(widget, LEFT, pos=self.spot(widget, a))
        QTest.mouseMove(widget, self.spot(widget, (a + b) // 2))
        QTest.mouseMove(widget, self.spot(widget, b))
        QTest.mouseRelease(widget, LEFT, pos=self.spot(widget, b))

    def copied(self):
        self.clip.setText.reset_mock()
        QTest.keyClick(self.host, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        return self.clip.setText.call_args[0][0] if self.clip.setText.called else None

    def test_drag_and_copy(self):
        name = self.ns.selectable(self.t.label("Black Clover", 20))
        plain = self.t.label("Black Clover", 20)
        self.show(name, plain)
        self.assertIsNone(self.copied())
        self.drag(name, 0, 5)
        self.assertEqual("Black", self.copied())
        self.drag(name, 12, 6)                                 # backwards
        self.assertEqual("Clover", self.copied())
        QTest.mouseClick(plain, LEFT)                          # a press elsewhere ends it
        self.assertIsNone(self.copied())
        self.drag(name, 0, 5)
        QTest.mouseClick(name, LEFT, pos=QPoint(name.width() - 3, 5))      # or beside the name
        self.assertIsNone(self.copied())

    def test_a_name_shown_cut_off_is_copied_whole(self):
        from ui.week_board import Clamp, ShowButton
        one = self.ns.selectable(self.t.Elided(LONG, 17))
        two = Clamp(LONG, 17, 600)
        card = ShowButton({"title": LONG, "line": "Episode 8 ready", "tone": "", "profile": "x"})
        for w in (one, two, card):
            w.setFixedWidth(230)
        self.show(one, two, card)
        for w in (one, two, card):
            shown = w._name_select.text()
            self.assertTrue(shown.endswith("…"))
            w._name_select.range = (0, len(shown))
            w._name_select.select(7, len(shown))
            self.assertEqual(LONG[7:], self.copied())
            w._name_select.select(0, 14)
            self.assertEqual(LONG[:14], self.copied())

    def test_a_click_still_reaches_the_card_and_a_drag_does_not(self):
        from ui.week_board import Clamp, ShowButton
        row = self.t.HoverRow()
        row.setCursor(Qt.CursorShape.PointingHandCursor)
        inside = QVBoxLayout(row)
        name = Clamp("Black Clover", 20, 700)
        inside.addWidget(name)
        card = ShowButton({"title": "Black Clover", "line": "Episode 8 ready", "tone": "", "profile": "x"})
        self.show(row, card)
        for widget, clicked in ((name, row.clicked), (card, card.clicked)):
            clicks = []
            clicked.connect(lambda *_, c=clicks: c.append(1))
            QTest.mouseClick(widget, LEFT, pos=self.spot(widget, 3))
            self.assertEqual([1], clicks)
            self.drag(widget, 0, 5)
            self.assertEqual([1], clicks)
            self.assertEqual("Black", self.copied())
            QTest.mouseClick(widget, LEFT, pos=self.spot(widget, 8))
            self.assertEqual([1, 1], clicks)
            self.assertIsNone(self.copied())

    def test_a_click_that_deletes_the_name(self):
        row = self.t.HoverRow()
        name = self.ns.selectable(self.t.label("Black Clover", 20))
        QVBoxLayout(row).addWidget(name)
        self.show(row)
        spot = self.spot(name, 3)
        row.mousePressEvent = lambda _e: sip.delete(name)
        QTest.mousePress(name, LEFT, pos=spot)
        QTest.mouseRelease(name, LEFT, pos=spot)
        self.assertTrue(sip.isdeleted(name))

    def test_words_and_the_whole_name(self):
        name = self.ns.selectable(self.t.label("Black Clover", 20))
        self.show(name)
        spot = self.spot(name, 8)
        QTest.mouseClick(name, LEFT, pos=spot)
        QTest.mouseDClick(name, LEFT, pos=spot)
        self.assertEqual("Clover", self.copied())
        QTest.mousePress(name, LEFT, pos=spot)
        QTest.mouseRelease(name, LEFT, pos=spot)
        self.assertEqual("Black Clover", self.copied())

    def test_only_the_names_in_a_sentence(self):
        text = "You finished Naruto. Naruto Shippuden is out, all 500 episodes."
        said = self.ns.selectable(self.t.label(text, 15), ["Naruto", "Naruto Shippuden"])
        none = self.ns.selectable(self.t.label("No anime chosen", 15), lambda: "")
        self.show(said, none)
        self.drag(said, 0, 12)                                 # "You finished"
        self.assertIsNone(self.copied())
        self.drag(said, 24, len(text))                         # it stops where the name does
        self.assertEqual("uto Shippuden", self.copied())
        self.drag(said, 18, 0)
        self.assertEqual("Narut", self.copied())
        self.drag(none, 0, 8)
        self.assertIsNone(self.copied())

    def test_the_search_box_keeps_its_own_copy(self):
        name, box = self.ns.selectable(self.t.label("Black Clover", 20)), QLineEdit("bleach")
        self.show(name, box)
        self.drag(name, 0, 5)
        QTest.keyClick(box, Qt.Key.Key_End)                    # typing there ends the selection
        self.assertIsNone(self.copied())

    def test_a_new_text_or_a_hidden_name_ends_it(self):
        name = self.ns.selectable(self.t.label("Black Clover", 20))
        self.show(name)
        self.drag(name, 0, 5)
        name.setText("Bleach")
        self.assertIsNone(self.copied())
        self.drag(name, 0, 3)
        name.hide()
        self.assertIsNone(self.ns._current)


if __name__ == "__main__":
    unittest.main()
