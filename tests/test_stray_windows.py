"""No empty "python" windows: a widget shown before it is in a layout becomes a
window of its own for a moment. ui.theme.set_shown() avoids that for the
labels the pages build, and ui/stray_windows.py keeps any other one off screen.

Run with: py -m unittest discover -s tests
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")


class _Shown:
    """Every top-level widget shown while it is on."""

    def __init__(self, app):
        from PyQt6.QtCore import QEvent, QObject

        record = self

        class Filter(QObject):
            def eventFilter(self, obj, e):
                if e.type() == QEvent.Type.Show and obj.isWidgetType() and obj.isWindow():
                    record.windows.append(type(obj).__name__)
                return False
        self.app, self.windows, self.filter = app, [], Filter()
        app.installEventFilter(self.filter)

    def stop(self):
        self.app.removeEventFilter(self.filter)


class StrayWindows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def settle(self):
        for _ in range(4):                    # ordinary events only (see test_no_stray_windows)
            self._app.processEvents()

    def host(self):
        from PyQt6.QtWidgets import QVBoxLayout, QWidget
        host = QWidget()
        host.setWindowTitle("host")           # a real window, as the app's main window
        host.resize(900, 600)
        QVBoxLayout(host)
        host.show()
        self.addCleanup(host.deleteLater)
        self.addCleanup(host.close)
        self.settle()
        return host

    def guard(self):
        from ui import stray_windows
        log = mock.patch.object(stray_windows, "_log", lambda text: None)
        log.start()
        self.addCleanup(log.stop)
        guard = stray_windows._Guard()
        self._app.installEventFilter(guard)
        self.addCleanup(self._app.removeEventFilter, guard)
        return guard

    def watch(self):
        shown = _Shown(self._app)
        self.addCleanup(shown.stop)
        return shown

    def test_set_shown_never_makes_a_window(self):
        from PyQt6.QtWidgets import QLabel
        from ui import theme as t
        host = self.host()
        shown = self.watch()
        on, again, off = QLabel("on"), QLabel("hidden, then on"), QLabel("off")
        t.set_shown(on, True)
        t.set_shown(again, False)
        t.set_shown(again, True)
        t.set_shown(off, False)
        for lbl in (on, again, off):
            host.layout().addWidget(lbl)
        self.settle()
        self.assertEqual([], shown.windows)
        self.assertEqual([True, True, False], [on.isVisible(), again.isVisible(), off.isVisible()])
        t.set_shown(off, True)                # in its layout now: an ordinary show
        self.assertTrue(off.isVisible())

    def test_the_settings_parts_build_without_windows(self):
        from ui import theme as t
        from ui.section_panel import HintIcon
        host = self.host()
        shown = self.watch()
        parts = [t.SettingRow("Volume", "How loud the sound is.", t.label("x")),
                 t.SettingRow("Volume", ""),
                 t.SettingSet("Websites", "Sign-ins.", t.label("body")),
                 t.SettingSet("", "", t.label("body")),
                 t.page_heading("Settings", "Everything the app does."),
                 HintIcon("What it does"), HintIcon("")]
        for part in parts:
            host.layout().addWidget(part)
        self.settle()
        self.assertEqual([], shown.windows)
        row, empty = parts[0], parts[1]
        self.assertTrue(row.hint.isVisible())
        self.assertFalse(empty.hint.isVisible())
        self.assertTrue(parts[5].isVisible())
        self.assertFalse(parts[6].isVisible())

    def test_the_guard_keeps_a_loose_widget_off_screen(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QFrame, QLabel, QVBoxLayout
        from ui import stray_windows
        guard = self.guard()
        loose = QFrame()
        QVBoxLayout(loose).addWidget(QLabel("a cut-loose row"))
        self.addCleanup(loose.deleteLater)
        loose.show()
        self.settle()
        self.assertTrue(loose.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen))
        self.assertEqual(1, len(guard.caught))
        self.assertIn("a cut-loose row", guard.caught[0])
        host = self.host()                    # taken into a layout after all: drawn there
        host.layout().addWidget(loose)
        self.settle()
        self.assertFalse(loose.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen))
        self.assertTrue(loose.isVisible())
        self.assertFalse(loose.property(stray_windows.KEPT_OFF))

    def test_real_windows_are_left_alone(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QDialog, QWidget
        guard = self.guard()
        titled, dialog, frameless = QWidget(), QDialog(), QWidget()
        titled.setWindowTitle("A real window")
        frameless.setWindowFlags(Qt.WindowType.FramelessWindowHint)
        for w in (titled, dialog, frameless):
            self.addCleanup(w.deleteLater)
            self.addCleanup(w.close)
            w.show()
        self.settle()
        self.assertEqual([], guard.caught)
        self.assertFalse(any(w.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
                             for w in (titled, dialog, frameless)))

    # ---- edge cases

    def run_for(self, ms):
        """Ordinary events for `ms`: a dialog's fade-in must end before it is freed."""
        import time
        end = time.monotonic() + ms / 1000
        while time.monotonic() < end:
            self._app.processEvents()
            time.sleep(0.005)

    def test_set_shown_on_then_off_before_the_layout_stays_hidden(self):
        from PyQt6.QtWidgets import QLabel
        from ui import theme as t
        host = self.host()
        lbl = QLabel("on, then off")
        t.set_shown(lbl, True)
        t.set_shown(lbl, False)
        host.layout().addWidget(lbl)
        self.settle()
        self.assertFalse(lbl.isVisible())

    def test_set_shown_into_a_page_shown_later(self):
        from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget
        from ui import theme as t
        shown = self.watch()
        page = QWidget()                      # a tab built before it is ever shown
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        page.setWindowTitle("page")
        QVBoxLayout(page)
        on, off = QLabel("on"), QLabel("off")
        t.set_shown(on, True)
        t.set_shown(off, False)
        page.layout().addWidget(on)
        page.layout().addWidget(off)
        page.show()
        self.settle()
        self.assertEqual(["QWidget"], shown.windows)      # the page itself, nothing else
        self.assertEqual([True, False], [on.isVisible(), off.isVisible()])

    def test_set_shown_still_opens_a_real_window(self):
        from PyQt6.QtWidgets import QDialog, QWidget
        from ui import theme as t
        titled, dialog = QWidget(), QDialog()
        titled.setWindowTitle("A real window")
        for w in (titled, dialog):
            self.addCleanup(w.deleteLater)
            self.addCleanup(w.close)
            t.set_shown(w, True)
        self.settle()
        self.assertTrue(titled.isVisible())
        self.assertTrue(dialog.isVisible())

    def test_rows_that_depend_on_the_data(self):
        """Buttons that show only for some anime: a set shortcut, a download
        history, watched episodes still on disk."""
        from ui.library_shortcuts import _ShortcutRow
        host = self.host()
        shown = self.watch()
        with_key, without = _ShortcutRow("library", "Ctrl+Alt+K"), _ShortcutRow("library", "")
        host.layout().addWidget(with_key)
        host.layout().addWidget(without)
        self.settle()
        self.assertEqual([], shown.windows)
        self.assertTrue(with_key.btn_remove.isVisible())
        self.assertFalse(without.btn_remove.isVisible())

    def test_the_details_dialog_with_history_and_files(self):
        from utils import storage
        from utils import watch_later as wl
        from ui.watch_later_tab import EntryDialog
        host = self.host()
        shown = self.watch()
        entry = {"url": "https://witanime.site/anime/edge/", "title": "Edge", "status": wl.WATCHING,
                 "parts": [{"template": "", "max_ep": 12, "watched": [1]}],
                 "history": [{"date": "2026-12-01", "episodes": "1-3", "status": "Success"}]}
        with mock.patch.object(wl, "cleanup_candidates", lambda *a, **k: {0: [(1, "ep1.mkv")]}), \
                mock.patch.object(storage, "episode_bytes", lambda paths: 2 ** 30):
            full = EntryDialog(entry, host)
        empty = EntryDialog(dict(entry, history=[]), host)
        for dlg in (full, empty):
            self.addCleanup(dlg.deleteLater)
            self.addCleanup(dlg.hide)
            dlg.show()
            self.run_for(450)
        self.assertEqual([], shown.windows)
        self.assertTrue(full.btn_clear_history.isVisibleTo(full))
        self.assertTrue(full.btn_free.isVisibleTo(full))
        self.assertFalse(full.lbl_no_history.isVisibleTo(full))
        self.assertTrue(empty.lbl_no_history.isVisibleTo(empty))
        self.assertFalse(empty.btn_clear_history.isVisibleTo(empty))

    def test_whats_new_with_one_page_and_several(self):
        from ui.whats_new import WhatsNewDialog
        host = self.host()
        shown = self.watch()
        feature = {"title": "A thing", "summary": "It does a thing."}
        several = WhatsNewDialog([("9.9.0", "2026-12-01", [feature, dict(feature, title="B")])], host)
        one = WhatsNewDialog([("9.9.0", "2026-12-01", [feature])], host)
        for dlg in (several, one):
            self.addCleanup(dlg.deleteLater)
            self.addCleanup(dlg.hide)
            dlg.show()
            self.run_for(450)
        self.assertEqual([], shown.windows)
        self.assertTrue(several.pager.isVisibleTo(several))
        self.assertFalse(one.pager.isVisibleTo(one))

    def test_a_kept_off_widget_is_drawn_once_in_its_layout(self):
        from PyQt6.QtGui import QColor
        from PyQt6.QtWidgets import QFrame
        self.guard()
        loose = QFrame()
        loose.setStyleSheet("background: #ff0000;")
        loose.setFixedSize(60, 60)
        loose.show()
        self.settle()
        host = self.host()
        host.setStyleSheet("background: #000000;")
        host.layout().setContentsMargins(0, 0, 0, 0)
        host.layout().addWidget(loose)
        self.settle()
        at = loose.mapTo(host, loose.rect().center())
        self.assertEqual(QColor("#ff0000"), host.grab().toImage().pixelColor(at))

    def test_the_guard_leaves_widgets_kept_off_screen_on_purpose(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QWidget
        guard = self.guard()
        offscreen = QWidget()                 # e.g. rendered to an image, never shown
        offscreen.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        self.addCleanup(offscreen.deleteLater)
        offscreen.show()
        self.settle()
        host = self.host()
        host.layout().addWidget(offscreen)
        self.settle()
        self.assertEqual([], guard.caught)
        self.assertTrue(offscreen.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen))

    def test_the_guard_ignores_popups_and_tooltips(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QLabel, QMenu
        guard = self.guard()
        menu = QMenu()
        menu.addAction("x")
        tip = QLabel("tip", None, Qt.WindowType.ToolTip)
        tool = QLabel("tool", None, Qt.WindowType.Tool)
        for w in (menu, tip, tool):
            self.addCleanup(w.deleteLater)
            self.addCleanup(w.close)
            w.show()
        self.settle()
        self.assertEqual([], guard.caught)

    def test_the_guard_logs_each_widget_once_and_survives_errors(self):
        from PyQt6.QtWidgets import QFrame
        from ui import stray_windows
        guard = self.guard()
        loose = QFrame()
        self.addCleanup(loose.deleteLater)
        for _ in range(3):                    # shown, hidden, shown again: still loose
            loose.show()
            self.settle()
            loose.hide()
        loose.show()
        self.settle()
        self.assertEqual(1, len(guard.caught))
        other = QFrame()
        self.addCleanup(other.deleteLater)
        with mock.patch.object(stray_windows, "describe", side_effect=RuntimeError("boom")):
            other.show()                      # no exception reaches Qt
            self.settle()

    def test_the_log_rotates_and_never_raises(self):
        import tempfile
        from ui import stray_windows
        folder = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        path = os.path.join(folder, stray_windows.LOG_NAME)
        with mock.patch.object(stray_windows, "log_path", lambda: path), \
                mock.patch.object(stray_windows, "MAX_LOG_BYTES", 100):
            stray_windows._log("x" * 150)
            stray_windows._log("second")
            stray_windows._log("third")
        with open(path, encoding="utf-8") as f:
            self.assertIn("third", f.read())
        with open(path + ".1", encoding="utf-8") as f:
            self.assertIn("x" * 150, f.read())
        with mock.patch.object(stray_windows, "log_path",
                               lambda: os.path.join(folder, "missing", "dir", "log.txt")):
            stray_windows._log("nowhere to write")           # swallowed

    def test_main_installs_the_guard(self):
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main.py"),
                  encoding="utf-8") as f:
            source = f.read()
        self.assertIn("stray_windows.install(app)", source)


if __name__ == "__main__":
    unittest.main()
