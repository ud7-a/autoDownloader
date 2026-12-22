"""The app's own log (utils/app_log.py), the notice when an unexpected error is
recorded (utils/error_report.py, ui/app_window.py) and the window's keyboard
shortcuts (ui/keys.py).

Run with: py -m unittest discover -s tests
"""

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")


class AppLog(unittest.TestCase):
    def setUp(self):
        from utils import app_log
        self.app_log = app_log
        self.dir = tempfile.mkdtemp(prefix="aed_applog_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.addCleanup(app_log.close)
        app_log._held.records.clear()

    def read(self):
        with open(os.path.join(self.dir, "app.log"), encoding="utf-8") as f:
            return f.read()

    def test_lines_from_before_setup_are_written_once_it_runs(self):
        log = self.app_log.get("tests.early")
        log.warning("Couldn't read the settings file: %s", "bad JSON")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "app.log")))
        self.app_log.setup(self.dir, console=False)
        log.info("Version %s started", "9.9")
        text = self.read()
        self.assertIn("aed.tests.early: Couldn't read the settings file: bad JSON", text)
        self.assertLess(text.index("bad JSON"), text.index("Version 9.9 started"))

    def test_no_file_until_something_is_written(self):
        self.app_log.setup(self.dir, console=False)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "app.log")))

    def test_a_caught_error_keeps_its_traceback(self):
        self.app_log.setup(self.dir, console=False)
        log = self.app_log.get("tests.trace")
        try:
            {}["cover"]
        except KeyError:
            log.exception("Looking for the poster failed")
        text = self.read()
        self.assertIn("ERROR   aed.tests.trace: Looking for the poster failed", text)
        self.assertIn("KeyError: 'cover'", text)

    def test_held_lines_are_capped(self):
        log = self.app_log.get("tests.many")
        for i in range(self.app_log.HELD + 50):
            log.info("line %d", i)
        self.assertEqual(self.app_log.HELD, len(self.app_log._held.records))
        self.assertEqual("line 50", self.app_log._held.records[0].getMessage())

    def test_the_file_is_capped_and_cleared_with_the_other_logs(self):
        from utils.log_cleanup import put_away_logs
        with mock.patch.object(self.app_log, "MAX_BYTES", 2000):
            self.app_log.setup(self.dir, console=False)
        log = self.app_log.get("tests.big")
        for i in range(200):
            log.info("a long enough line to roll the file over %d", i)
        self.assertLessEqual(os.path.getsize(os.path.join(self.dir, "app.log")), 2000)
        self.assertTrue(os.path.exists(os.path.join(self.dir, "app.log.1")))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "app.log.2")))
        self.app_log.close()
        cleared, busy = put_away_logs(self.dir)
        self.assertEqual({"app.log", "app.log.1"}, set(cleared))
        self.assertEqual([], busy)

    def test_nothing_reaches_the_console_unless_asked(self):
        import io
        err = io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            self.app_log.setup(self.dir, console=False)
            self.app_log.get("tests.quiet").warning("quiet")
        self.assertEqual("", err.getvalue())
        with mock.patch.object(sys, "stderr", err):
            self.app_log.setup(self.dir, console=True)
            self.app_log.get("tests.loud").warning("loud")
            self.app_log.get("tests.loud").info("not this")
        self.assertEqual("[aed.tests.loud] loud\n", err.getvalue())


class ErrorNotice(unittest.TestCase):
    def test_the_window_is_told_after_the_error_is_written(self):
        from utils import error_report
        heard = []
        tmp = tempfile.mkdtemp(prefix="aed_errors_")
        self.addCleanup(shutil.rmtree, tmp, True)
        with mock.patch.object(error_report, "_path", os.path.join(tmp, "last_errors.txt")):
            error_report.on_error(lambda s: heard.append(
                (s, os.path.exists(os.path.join(tmp, "last_errors.txt")))))
            self.addCleanup(error_report.on_error, None)
            try:
                {}["cover"]
            except KeyError as e:
                with mock.patch.object(sys, "stderr", None):
                    error_report._excepthook(KeyError, e, e.__traceback__)
        self.assertEqual([("KeyError: 'cover'", True)], heard)

    def test_a_listener_that_fails_is_passed_over(self):
        from utils import error_report

        def gone(_summary):
            raise RuntimeError("wrapped C/C++ object has been deleted")
        error_report.on_error(gone)
        self.addCleanup(error_report.on_error, None)
        error_report._tell(ValueError, ValueError("x"))      # no exception

    def test_the_summary_is_one_line(self):
        from utils.error_report import summary
        self.assertEqual("ValueError: bad", summary(ValueError, ValueError("bad\nsecond line")))
        self.assertEqual("TimeoutError", summary(TimeoutError, TimeoutError()))

    def test_said_at_most_every_ten_minutes(self):
        from ui.app_window import error_notice_due, ERROR_NOTICE_GAP
        self.assertTrue(error_notice_due(None, 5.0))
        self.assertFalse(error_notice_due(100.0, 100.0 + ERROR_NOTICE_GAP - 1))
        self.assertTrue(error_notice_due(100.0, 100.0 + ERROR_NOTICE_GAP))


class WindowKeys(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def window(self):
        """Enough of AppWindow for ui/keys.py: the pages, the sidebar, the stack."""
        from PyQt6.QtWidgets import QWidget
        w = QWidget()
        self.addCleanup(w.deleteLater)
        w.navigationInterface = QWidget(w)
        w.stackedWidget = mock.Mock()
        w.switchTo = mock.Mock()
        w.open_tab = mock.Mock()
        w.downloader_interface = mock.Mock(name="downloader")
        w.search_interface = mock.Mock(name="search")
        w.watchlist_interface = mock.Mock(name="watchlist")
        w.news_interface = mock.Mock(name="news")
        w.watch_later_interface = mock.Mock(name="library")
        return w

    def test_the_keys_follow_the_sidebar(self):
        from ui import app_window, keys
        sidebar = (["downloader_interface"] + [k for k, _i, _t in app_window.AppWindow.DEFERRED_TABS]
                   + [app_window.AppWindow.SETTINGS_TAB[0]])
        self.assertEqual(sidebar, [page for _key, page in keys.PAGES])
        self.assertEqual("Search Anime (Ctrl+2)", keys.with_key("Search Anime", "search_interface"))
        self.assertEqual("Profiles", keys.with_key("Profiles", "manager_interface"))

    def test_a_page_key_opens_its_page(self):
        from ui import keys
        w = self.window()
        self.assertTrue(keys.go_to(w, "news_interface"))
        w.open_tab.assert_called_once_with("news_interface")
        self.assertTrue(keys.go_to(w, "downloader_interface"))
        w.switchTo.assert_called_once_with(w.downloader_interface)

    def test_nothing_while_a_download_locks_the_sidebar(self):
        from ui import keys
        w = self.window()
        w.navigationInterface.setEnabled(False)
        self.assertFalse(keys.go_to(w, "search_interface"))
        self.assertFalse(keys.focus_search(w))
        w.open_tab.assert_not_called()

    def test_nothing_while_a_dialog_is_open(self):
        from qfluentwidgets import MessageBox
        from ui import keys
        w = self.window()
        w.resize(800, 600)
        w.show()
        self.addCleanup(w.hide)
        box = MessageBox("Title", "Text", w)
        box.show()
        self.assertFalse(keys.go_to(w, "search_interface"))
        w.stackedWidget.currentWidget.return_value = w.watchlist_interface
        self.assertEqual("", keys.refresh(w))
        w.watchlist_interface.check_all.assert_not_called()
        # The dialog's fade-in ends in a callback on it: let it run before the
        # window (and the dialog with it) is deleted, or it runs on freed memory.
        import time
        end = time.monotonic() + 0.6
        while time.monotonic() < end:
            self._app.processEvents()
            time.sleep(0.01)
        box.hide()

    def test_ctrl_f_readies_the_search_box(self):
        from ui import keys
        w = self.window()
        self.assertTrue(keys.focus_search(w))
        w.open_tab.assert_called_once_with("search_interface")
        w.search_interface.txt_query.selectAll.assert_called_once()

    def test_f5_runs_the_pages_own_check(self):
        from ui import keys
        w = self.window()
        cases = []
        w.stackedWidget.currentWidget.return_value = w.search_interface
        w.search_interface.txt_query.text.return_value = "frieren"
        cases.append(keys.refresh(w))
        w.search_interface.txt_query.text.return_value = "  "
        cases.append(keys.refresh(w))
        w.stackedWidget.currentWidget.return_value = w.watchlist_interface
        cases.append(keys.refresh(w))
        w.stackedWidget.currentWidget.return_value = w.news_interface
        cases.append(keys.refresh(w))
        w.stackedWidget.currentWidget.return_value = w.watch_later_interface
        cases.append(keys.refresh(w))
        w.stackedWidget.currentWidget.return_value = w.downloader_interface
        cases.append(keys.refresh(w))
        self.assertEqual(["search", "browse", "watchlist", "news", "library", ""], cases)
        w.search_interface.perform_search.assert_called_once()
        w.search_interface.show_browse.assert_called_once_with()
        w.watchlist_interface.check_all.assert_called_once()
        w.news_interface.check.assert_called_once_with(force=True, manual=True)
        w.watch_later_interface.scan_folder.assert_called_once_with(announce=True)

    def test_f5_waits_while_a_check_runs(self):
        from ui import keys
        w = self.window()
        w.stackedWidget.currentWidget.return_value = w.news_interface
        w.news_interface.btn_check.isEnabled.return_value = False
        self.assertEqual("", keys.refresh(w))
        w.news_interface.check.assert_not_called()

    def test_esc_clears_the_search_box(self):
        from PyQt6.QtCore import QEvent, Qt
        from PyQt6.QtGui import QKeyEvent
        from qfluentwidgets import LineEdit
        from ui import keys
        box = LineEdit()
        self.addCleanup(box.deleteLater)
        keys.clear_on_escape(box)
        box.setText("frieren")
        esc = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        self._app.sendEvent(box, esc)
        self.assertEqual("", box.text())
        other = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier, "a")
        self._app.sendEvent(box, other)
        self.assertEqual("a", box.text())


if __name__ == "__main__":
    unittest.main()
