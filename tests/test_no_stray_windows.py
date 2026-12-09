"""Lists rebuilt while their dialog or tab is open never flash empty "python"
windows: a row taken out of the list is hidden and deleted in place, not
reparented to nothing (ui/release_picker.py, ui/downloader_tab.py).

Run with: py -m unittest discover -s tests
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")


class _Windows:
    """Records every window with a title bar shown while it is on: what a row cut
    loose from its list shows up as, if only until it is deleted a moment later."""

    def __init__(self, app, *known):
        from PyQt6.QtCore import QObject

        record = self

        class Filter(QObject):
            def eventFilter(self, obj, e):
                record.seen(obj, e)
                return False
        self.app, self.known, self.shown = app, known, []
        self.filter = Filter()
        app.installEventFilter(self.filter)

    def seen(self, obj, e):
        from PyQt6.QtCore import QEvent, Qt
        if e.type() != QEvent.Type.Show or not obj.isWidgetType() or not obj.isWindow():
            return
        flags = obj.windowFlags()
        if (not flags & Qt.WindowType.FramelessWindowHint and obj not in self.known
                and flags & Qt.WindowType.WindowType_Mask in (Qt.WindowType.Window, Qt.WindowType.Dialog)):
            self.shown.append(type(obj).__name__)

    def stop(self):
        self.app.removeEventFilter(self.filter)


class NoStrayWindows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def settle(self):
        # Ordinary events only (the shows Qt queued): flushing the deferred
        # deletes would also free widgets other test files left, whose lambdas on
        # the app-wide signals then crash a later test.
        for _ in range(4):
            self._app.processEvents()

    def run_for(self, ms):
        """Ordinary events for `ms`: a dialog's fade-in (qfluentwidgets) ends by
        touching the dialog, and must not end after the dialog is freed."""
        import time
        end = time.monotonic() + ms / 1000
        while time.monotonic() < end:
            self._app.processEvents()
            time.sleep(0.005)

    def host(self, w, h):
        from PyQt6.QtWidgets import QWidget
        host = QWidget()
        host.resize(w, h)
        host.show()
        self.addCleanup(host.deleteLater)
        self.addCleanup(host.close)
        return host

    def test_the_release_list_filled_and_refiltered(self):
        from ui.release_picker import ReleasePickerDialog
        host = self.host(1100, 800)
        with mock.patch.object(ReleasePickerDialog, "_search", lambda self: None):
            dlg = ReleasePickerDialog("Show", ["Show"], 1, 1, parent=host, website_backup=True)
        dlg.show()
        self.settle()
        windows = _Windows(self._app, host, dlg)
        self.addCleanup(windows.stop)
        releases = [{"title": f"[G{i}] Show - 01 (1080p).mkv", "res": res, "codec": "HEVC",
                     "size": "1 GiB", "seeders": 50 - i, "group": f"G{i}", "source": "nyaa",
                     "arabic": i == 0, "seadex": ""} for i, res in enumerate(("1080p", "1080p", "720p"))]
        dlg._found(releases)                                  # preferred 1080p: the filter is set
        dlg.combo_res.setCurrentIndex(0)
        dlg.combo_codec.setCurrentIndex(2)                    # HEVC: all three
        self.settle()
        self.assertEqual([], windows.shown)
        self.run_for(500)
        self.assertEqual(3, len(dlg.rows))
        self.assertFalse(any(row.isWindow() for row in dlg.rows))

    def test_the_episode_ranges_replaced_twice(self):
        from ui import downloader_tab
        cls = next(c for c in vars(downloader_tab).values()
                   if isinstance(c, type) and hasattr(c, "set_spec") and hasattr(c, "_add_row"))
        host = self.host(900, 300)
        picker = cls()
        picker.setParent(host)
        picker.show()
        self.settle()
        windows = _Windows(self._app, host)
        self.addCleanup(windows.stop)
        picker.set_spec("1-5, 8-12")
        picker.set_spec("3-4, 9")                             # a load sets it twice in a row
        self.settle()
        self.assertEqual([(3, 4), (9, 9)], picker.ranges())
        self.assertEqual([], windows.shown)


if __name__ == "__main__":
    unittest.main()
