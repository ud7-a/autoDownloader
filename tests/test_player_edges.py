"""Edge cases of the Video Player tab (audit, 2026-12-09): each test is a bug
found walking mpv.net (install, update, open) -> Subtitles -> Openings and
endings -> Picture quality, and closing the app part-way."""

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_APP = []


def _app():
    """The QApplication, kept referenced: collected, it takes the process down."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication
    if not _APP:
        _APP.append(QApplication.instance() or QApplication([]))
    return _APP[0]


def _wait_for(predicate, seconds=3):
    app, end = _app(), time.time() + seconds
    while not predicate() and time.time() < end:
        app.processEvents()
        time.sleep(0.01)
    return predicate()


class ClosingDuringWorkTests(unittest.TestCase):
    def test_closing_the_app_during_an_update_check_doesnt_crash_it(self):
        # The weekly check runs at start-up (up to 10 s), an install for minutes:
        # a QThread still running at exit aborted the process (0xC0000409).
        script = textwrap.dedent(f"""
            import os, sys, time
            sys.path.insert(0, {ROOT!r})
            os.environ["QT_QPA_PLATFORM"] = "offscreen"
            import tests                                    # test data folder, no network
            from PyQt6.QtCore import QTimer
            from PyQt6.QtWidgets import QApplication, QWidget
            app = QApplication([])
            from utils import mpvnet
            mpvnet.check_update = lambda installed: time.sleep(5) or {{"status": "current"}}
            mpvnet.run_winget_install = lambda on_line: time.sleep(5) or 0
            from ui import player_tab
            owner = QWidget()
            for th in (player_tab.UpdateCheckThread("7.1.1.0", owner), player_tab.WingetInstallThread(owner)):
                th.start()
            QTimer.singleShot(300, app.quit)
            code = app.exec()
            del owner
            sys.exit(code)
        """)
        done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60,
                              env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        self.assertEqual(0, done.returncode, done.stderr[-800:])

    def test_the_workers_still_answer(self):
        _app()
        from ui import player_tab
        from utils import mpvnet
        go = threading.Event()
        lines, codes, results = [], [], []

        def install(on_line):
            on_line("Downloading")
            go.wait(3)
            return 0
        with mock.patch.object(mpvnet, "run_winget_install", side_effect=install), \
                mock.patch.object(mpvnet, "check_update", side_effect=lambda v: {"status": "newer", "latest": "8"}):
            th = player_tab.WingetInstallThread()
            th.line.connect(lines.append)
            th.done.connect(codes.append)
            th.start()
            self.assertTrue(th.isRunning())
            go.set()
            self.assertTrue(_wait_for(lambda: codes))
            check = player_tab.UpdateCheckThread("7")
            check.done.connect(results.append)
            check.start()
            self.assertTrue(_wait_for(lambda: results))
        self.assertEqual((["Downloading"], [0]), (lines, codes))
        self.assertEqual("8", results[0]["latest"])
        self.assertTrue(th.wait(1000))
        failed = []
        bad = player_tab.ElevatedThread(lambda: 1 / 0)
        bad.done.connect(failed.append)
        bad.start()
        self.assertTrue(_wait_for(lambda: failed))
        self.assertEqual([-1], failed)


class _Tab(unittest.TestCase):
    def setUp(self):
        _app()
        from utils import mpvnet
        self.cfg = tempfile.mkdtemp(prefix="aed_mpvcfg_")
        self.addCleanup(shutil.rmtree, self.cfg, True)
        exe = os.path.join(self.cfg, "mpvnet.exe")
        self.infobar = mock.MagicMock()
        for p in (mock.patch.object(mpvnet, "find_mpvnet", return_value=(exe, "7.1.2.0")),
                  mock.patch.object(mpvnet, "winget_path", return_value="winget"),
                  mock.patch.object(mpvnet, "default_player_status", return_value={".mp4": True, ".mkv": True}),
                  mock.patch.object(mpvnet, "policy_active", return_value=False),
                  mock.patch.object(mpvnet, "config_dir", return_value=self.cfg),
                  mock.patch("ui.player_tab.InfoBar", self.infobar)):
            p.start()
            self.addCleanup(p.stop)
        from ui.player_tab import PlayerWidget
        self.w = PlayerWidget()
        self.addCleanup(self.w.deleteLater)
        self.w.refresh_status()


class SkipSettingTests(_Tab):
    def test_a_choice_that_couldnt_be_saved_goes_back_and_says_so(self):
        # The file locked or read-only: the box showed "Skip automatically",
        # mpv.net kept asking, and nothing said so.
        from utils import skip_times
        box = self.w.skip_boxes["opening"]
        before = box.currentIndex()
        with mock.patch.object(skip_times, "write_settings", return_value=False):
            box.setCurrentIndex(2)
        self.assertEqual(before, box.currentIndex())
        self.infobar.error.assert_called_once()
        self.assertIn(skip_times.SETTINGS_FILE, self.infobar.error.call_args.args[1])


class QuietCheckTests(_Tab):
    def test_a_last_check_in_the_future_doesnt_hold_checks_back(self):
        # The clock set ahead once (to 2030): no update check until 2030.
        from ui import player_tab
        from utils.config import app_settings
        saved = app_settings.get("mpvnet_update_checked")
        self.addCleanup(lambda: app_settings.__setitem__("mpvnet_update_checked", saved or 0))
        started = []

        class FakeThread:
            def __init__(self, installed, parent=None):
                started.append(installed)
                self.done = mock.Mock()

            def start(self):
                pass
        with mock.patch.object(player_tab, "UpdateCheckThread", FakeThread), \
                mock.patch.object(player_tab, "save_config"):
            app_settings["mpvnet_update_checked"] = 1_900_000_000.0          # 2030
            self.assertTrue(self.w.check_quietly(now=1_800_000_000.0))
            self.w._quiet_thread = None
            app_settings["mpvnet_update_checked"] = "garbage"
            self.assertTrue(self.w.check_quietly(now=1_800_000_000.0))
        self.assertEqual(2, len(started))


class OpenButtonTests(_Tab):
    def test_mpvnet_that_wont_start_says_so(self):
        exe = self.w._exe
        open(exe, "w").close()
        with mock.patch("ui.player_tab.subprocess.Popen", side_effect=PermissionError("Access is denied")):
            self.w.open_player()
        self.infobar.error.assert_called_once()
        self.assertIn("Access is denied", self.infobar.error.call_args.args[1])

    def test_a_config_folder_that_wont_open_says_so(self):
        with mock.patch("ui.player_tab.os.startfile", side_effect=OSError("No application"), create=True):
            self.w.open_config_folder()
        self.infobar.error.assert_called_once()


class SubtitleStyleTests(_Tab):
    def test_a_change_isnt_lost_when_the_tab_is_read_again(self):
        # Within 300 ms of a change (its save delay), "Check for updates" or
        # coming back to the tab read the file over it, then saved the old look.
        from utils import sub_style
        s = self.w.sub_style
        s.switch.setChecked(True)
        s.save()
        s.size.setValue(150)
        self.assertTrue(s._timer.isActive())
        self.w.refresh_status()
        self.assertEqual(150, s.size.value())
        self.assertEqual(150, sub_style.read_settings(self.cfg)["scale"])

    def test_a_change_is_saved_when_the_tab_is_left(self):
        # Another tab or the app closing within 300 ms: never saved.
        from utils import sub_style
        s = self.w.sub_style
        self.w.sections.show_section("subtitles")
        self.w.show()
        self.assertTrue(_wait_for(s.isVisible))
        s.switch.setChecked(True)
        s.save()
        s.size.setValue(80)
        self.w.hide()
        self.assertFalse(s._timer.isActive())
        self.assertEqual(80, sub_style.read_settings(self.cfg)["scale"])


if __name__ == "__main__":
    unittest.main()
