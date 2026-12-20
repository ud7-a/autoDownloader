"""The download screen's status line (ui/progress_tab.status_words): the
engines' "Status: 🛡️ ..." lines in the app's words and colours."""
import os
import unittest


class StatusWordsTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def test_prefix_emoji_and_dots_go(self):
        from ui.progress_tab import status_words
        self.assertEqual("Captcha Solved! Injecting token…",
                         status_words("Status: 🛡️ Captcha Solved! Injecting token...", "#00e676")[0])
        self.assertEqual("Failed to grab Episode 4 after 3 retries.",
                         status_words("Status: ❌ Failed to grab Episode 4 after 3 retries.", "#e74c3c")[0])
        self.assertEqual("Ad blocking mode: strict.", status_words("Status: ⚙️ Ad blocking mode: strict.", "#f39c12")[0])
        # A bracketed step name and plain words stay as they are.
        self.assertEqual("[Main] Executing…", status_words("Status: [Main] Executing...", "#ffffff")[0])
        self.assertEqual("Downloading 3 of 8", status_words("Downloading 3 of 8", "#ffffff")[0])

    def test_colours_by_meaning(self):
        from ui import theme as t
        from ui.progress_tab import status_words
        self.assertEqual(t.CORAL, status_words("x", "#E74C3C")[1])
        self.assertEqual(t.CORAL, status_words("x", "#ff4c4c")[1])
        self.assertEqual(t.MINT, status_words("x", "#2ecc71")[1])
        self.assertEqual(t.AMBER, status_words("x", "amber")[1])
        # Busy, not a problem: orange "Cleaning up..." is plain text, not a warning.
        self.assertEqual(t.TEXT, status_words("x", "#f39c12")[1])
        self.assertEqual(t.TEXT, status_words("x", "")[1])

    def test_the_screen_titles_follow_the_run(self):
        from unittest import mock
        from ui import progress_tab as pt
        tab = pt.ProgressTab()
        self.addCleanup(tab.deleteLater)
        self.assertEqual("Downloading", tab.header.title.text())
        with mock.patch.object(pt, "_kill_aria2"), mock.patch.object(tab, "_fill_paused_panel"):
            tab.pause_task()
        self.assertEqual("Paused", tab.header.title.text())
        self.assertEqual("Paused. Progress saved.", tab.lbl_status.text())
        tab.show_success([])
        self.assertTrue(tab.header.isHidden())
        tab.reset_ui()
        self.assertFalse(tab.header.isHidden())
        self.assertEqual("Downloading", tab.header.title.text())
        pt.pause_event.clear()

    def test_the_run_count_in_words(self):
        from ui.progress_tab import ProgressTab
        tab = ProgressTab()
        self.addCleanup(tab.deleteLater)
        tab.set_progress(3, 8)
        self.assertEqual("3 of 8 episodes downloaded", tab.lbl_prog.text())
        tab.set_progress(1, 1)
        self.assertEqual("1 of 1 episode downloaded", tab.lbl_prog.text())


if __name__ == "__main__":
    unittest.main()
