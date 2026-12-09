"""Edge cases of the download flow (audit, 2026-12-09): each test is a bug found
by walking Start -> release picker -> engine -> finish, resume, retry and the
Watchlist queue."""

import os
import shutil
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_APP = []


def _app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication
    if not _APP:
        _APP.append(QApplication.instance() or QApplication([]))
    return _APP[0]


class FolderNameTests(unittest.TestCase):
    def test_names_windows_would_change_or_refuse(self):
        from utils.naming import safe_folder_name
        # Windows drops a trailing dot: "Gintama." landed in "Gintama", another
        # profile's folder.
        self.assertEqual("Gintama", safe_folder_name("Gintama."))
        self.assertEqual("Kimi no Na wa", safe_folder_name("Kimi no Na wa. "))
        # A tab or newline from a scraped title: WinError 123, the run died.
        self.assertEqual("Bad Name", safe_folder_name("Bad\t Name"))
        self.assertEqual("Two lines", safe_folder_name("Two\n lines"))
        self.assertEqual("Keeps  two", safe_folder_name("Keeps  two"))       # existing folders
        self.assertEqual("ReZero", safe_folder_name("Re:Zero"))
        self.assertEqual("", safe_folder_name("..."))
        self.assertEqual("", safe_folder_name(None))

    def test_episode_files_are_named_safely_whatever_the_profile(self):
        # The torrent engine named files by the raw profile name: "Re:Zero Ep1.mkv"
        # is an NTFS alternate stream of a file called "Re", the video unseen.
        from core.selenium_engine import episode_filename
        self.assertEqual("ReZero Ep1.mkv", episode_filename("Re:Zero", 1, ".mkv"))
        self.assertEqual("A B Ep2 (Final).mp4", episode_filename("A? B", 2, ".mp4", final=True))


class QueueTests(unittest.TestCase):
    def item(self, title):
        return (title, f"https://witanime.site/anime/{title}/", "witanime.site", 5, "5")

    def test_a_show_that_cant_start_doesnt_stall_the_batch(self):
        # "Download all new": one show with no download steps (or nothing to get)
        # never started, so no task_finished came and the others waited forever.
        from ui.app_window import AppWindow
        started = []

        def start(title, template, domain, eps):
            started.append(title)
            return title != "broken"
        w = SimpleNamespace(_download_queue=[self.item("broken"), self.item("good"), self.item("later")],
                            _current_download_key=None, switchTo=lambda *_a: None,
                            downloader_interface=SimpleNamespace(start_watch_download=start, ),
                            _download_key=lambda i: (i[0], i[4]))
        AppWindow._start_next_queued(w)
        self.assertEqual(["broken", "good"], started)
        self.assertEqual(("good", "5"), w._current_download_key)
        self.assertEqual(["later"], [i[0] for i in w._download_queue])

    def test_none_can_start_clears_the_running_key(self):
        from ui.app_window import AppWindow
        w = SimpleNamespace(_download_queue=[self.item("a"), self.item("b")], _current_download_key=("x", "1"),
                            switchTo=lambda *_a: None,
                            downloader_interface=SimpleNamespace(start_watch_download=lambda *a: False),
                            _download_key=lambda i: (i[0], i[4]))
        AppWindow._start_next_queued(w)
        self.assertEqual([], w._download_queue)
        self.assertIsNone(w._current_download_key)


class WatchDownloadStartedTests(unittest.TestCase):
    """start_watch_download says whether a run began, so the queue can move on."""

    def test_returns_false_when_it_cant_start(self):
        from ui.downloader_tab import DownloaderWidget
        fake = SimpleNamespace(_checking=False, _warn=mock.Mock(),
                               txt_dir=SimpleNamespace(text=lambda: r"Z:\nowhere\at\all"))
        self.assertFalse(DownloaderWidget.start_watch_download(fake, "Show", "https://witanime.site/anime/x/",
                                                               "witanime.site", "1-2"))
        fake._checking = True
        self.assertFalse(DownloaderWidget.start_watch_download(fake, "Show", "t", "d", "1"))
        fake._checking = False
        self.assertFalse(DownloaderWidget.start_watch_download(fake, "Show", "t", "d", ""))


class InvalidProfileRunTests(unittest.TestCase):
    def test_a_missing_profile_is_a_failed_run_not_a_finished_one(self):
        # Resuming a Watchlist session (its profile was only in memory) said
        # "Invalid Profile", then showed the success screen with nothing downloaded.
        from core import selenium_engine as se
        from core.signals import signals
        _app()
        finished, cancelled = [], []
        signals.task_finished.connect(finished.append)
        signals.task_cancelled.connect(lambda: cancelled.append(1))
        self.addCleanup(signals.task_finished.disconnect, finished.append)
        tmp = tempfile.mkdtemp(prefix="aed_edge_")
        self.addCleanup(shutil.rmtree, tmp, True)
        with mock.patch.object(se, "sites_data", {}), mock.patch.object(se.time, "sleep"):
            se.run_selenium_task("Gone", [1, 2], tmp, True, "", "", 0, 1)
        self.assertEqual([], finished)
        self.assertEqual([1], cancelled[-1:])
        try:
            signals.task_cancelled.disconnect()
        except TypeError:
            pass


class ResumeTests(unittest.TestCase):
    def setUp(self):
        _app()
        import copy
        import utils.config as cfg
        self.cfg = cfg
        self._saved = copy.deepcopy(cfg.app_settings.get("unfinished_session"))
        self.addCleanup(self._restore)
        self.tmp = tempfile.mkdtemp(prefix="aed_resume_")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _restore(self):
        if self._saved is None:
            self.cfg.app_settings.pop("unfinished_session", None)
        else:
            self.cfg.app_settings["unfinished_session"] = self._saved

    def resume(self, session, profiles):
        import ui.downloader_tab as dt

        class Yes:
            def __init__(self, *a, **k):
                self.yesButton = mock.Mock()
                self.cancelButton = mock.Mock()

            def exec(self):
                return True
        threads, warned = [], []
        combo = SimpleNamespace(count=lambda: 0, itemText=lambda i: "", setCurrentText=lambda t: None)
        fake = SimpleNamespace(_download_started_this_launch=False, _session_at_launch=session,
                               window=lambda: None, combo_site=combo,
                               txt_dir=mock.Mock(), chk_headless=mock.Mock(), txt_webhook=mock.Mock(),
                               spin_concurrency=mock.Mock(), slider_vol=mock.Mock(),
                               _warn=lambda title, content: warned.append((title, content)))
        self.cfg.app_settings["unfinished_session"] = session

        class FakeThread:
            def __init__(self, target=None, args=(), kwargs=None, daemon=None):
                threads.append((target, args, kwargs or {}))

            def start(self):
                pass
        with mock.patch("qfluentwidgets.MessageBox", Yes), mock.patch.object(dt, "sites_data", profiles), \
                mock.patch.object(dt, "save_config"), mock.patch.object(dt.threading, "Thread", FakeThread), \
                mock.patch.object(dt.signals, "task_started"), mock.patch.object(dt.signals, "update_buttons"):
            dt.DownloaderWidget.check_and_prompt_resume(fake)
        return threads, warned

    def test_a_session_whose_profile_is_gone_isnt_started(self):
        session = {"site": "Temp Show", "episodes": [3, 4], "target_dir": self.tmp, "source": "site"}
        threads, warned = self.resume(session, {})
        self.assertEqual([], threads)
        self.assertTrue(warned)
        self.assertNotIn("unfinished_session", self.cfg.app_settings)    # not asked again forever

    def test_a_missing_folder_isnt_started_and_the_session_stays(self):
        session = {"site": "Show", "episodes": [3], "target_dir": os.path.join(self.tmp, "unplugged"),
                   "source": "site"}
        threads, warned = self.resume(session, {"Show": {"url": "u"}})
        self.assertEqual([], threads)
        self.assertTrue(warned)
        self.assertIn("unfinished_session", self.cfg.app_settings)        # plug the drive in, resume later

    def test_resume_keeps_the_release_and_the_pinned_steps(self):
        flow = {"Path 1": [{"xpath": "//a"}]}
        session = {"site": "Show", "episodes": [3], "target_dir": self.tmp, "source": "site",
                   "step_paths_override": flow, "ask_hd": True}
        threads, _ = self.resume(session, {"Show": {"url": "u"}})
        _target, args, _kw = threads[0]
        self.assertEqual(flow, args[8])
        self.assertTrue(args[9])
        prefer = {"group": "SubsPlease", "res": "1080p"}
        session = {"site": "Show", "episodes": [3], "target_dir": self.tmp, "source": "torrent",
                   "prefer": prefer}
        threads, _ = self.resume(session, {"Show": {"url": ""}})
        self.assertEqual(prefer, threads[0][2].get("prefer"))

    def test_begin_download_records_what_resume_needs(self):
        import ui.downloader_tab as dt
        fake = SimpleNamespace()
        p = {"site": "Show", "episodes_list": [1], "target_dir": self.tmp, "headless": True, "webhook": "",
             "selected_sound": "", "volume": 0, "concurrency": 1, "source": "torrent",
             "prefer": {"res": "720p"}, "step_paths_override": {"P": []}, "ask_hd": True}
        with mock.patch.object(dt, "save_config"), mock.patch.object(dt.threading, "Thread"), \
                mock.patch.object(dt.signals, "task_started"), mock.patch.object(dt.signals, "update_buttons"):
            dt.DownloaderWidget._begin_download(fake, p)
        session = self.cfg.app_settings["unfinished_session"]
        self.assertEqual({"res": "720p"}, session["prefer"])
        self.assertEqual({"P": []}, session["step_paths_override"])
        self.assertTrue(session["ask_hd"])


class BoardAndRetryTests(unittest.TestCase):
    def board(self, **kw):
        combo = SimpleNamespace(currentText=lambda: "Show")
        base = dict(_checking=False, _task_running=False, btn_start=SimpleNamespace(isEnabled=lambda: False),
                    combo_site=combo, ep_picker=mock.Mock(), _choose_profile=mock.Mock(),
                    _update_episode_feedback=mock.Mock(), save_settings=mock.Mock(),
                    start_task=mock.Mock(), _warn=mock.Mock())
        base.update(kw)
        return SimpleNamespace(**base)

    def test_a_disabled_start_isnt_taken_for_a_running_download(self):
        # The open anime's range was all filler (Start disabled): the week board's
        # Download for another anime said "A download is running".
        from ui.downloader_tab import DownloaderWidget
        fake = self.board()
        with mock.patch("ui.downloader_tab.sites_data", {"Show": {}}):
            DownloaderWidget.download_from_board(fake, "Show", [3])
        fake.start_task.assert_called_once_with()
        fake._warn.assert_not_called()
        fake = self.board(_task_running=True)
        with mock.patch("ui.downloader_tab.sites_data", {"Show": {}}):
            DownloaderWidget.download_from_board(fake, "Show", [3])
        fake.start_task.assert_not_called()
        fake._warn.assert_called_once()

    def test_retry_waits_for_a_running_download(self):
        # Retry on the finished screen while the batch's next show already runs:
        # a second run took the task id and the running one stopped as cancelled.
        from ui.downloader_tab import DownloaderWidget
        fake = SimpleNamespace(_task_running=True, last_download_params={"site": "Show", "episodes_list": [1]},
                               _warn=mock.Mock(), _begin_download=mock.Mock())
        with mock.patch("ui.downloader_tab.sites_data", {"Show": {}}):
            self.assertFalse(DownloaderWidget.retry_episodes(fake, [2]))
        fake._begin_download.assert_not_called()
        fake._warn.assert_called_once()


class FillerLookupRaceTests(unittest.TestCase):
    def test_no_start_while_the_first_filler_list_is_looked_up(self):
        # Start pressed during "Looking up which episodes are filler…" downloaded
        # every episode: no list yet, so nothing was left out.
        from ui.downloader_tab import DownloaderWidget
        fake = SimpleNamespace(ep_picker=SimpleNamespace(episodes=lambda: ([1, 2, 3], None)),
                               chk_skip_filler=SimpleNamespace(isChecked=lambda: True),
                               _filler_pending=True, _profile_filler=lambda: ([], False),
                               _has_filler_list=lambda: False)
        eps, err, _skipped = DownloaderWidget.selected_episodes(fake)
        self.assertTrue(err)
        # An older list is there: it is used meanwhile, Start isn't held up.
        fake._has_filler_list = lambda: True
        fake._profile_filler = lambda: ([2], False)
        eps, err, skipped = DownloaderWidget.selected_episodes(fake)
        self.assertEqual(([1, 3], None, 1), (eps, err, skipped))


class ReplaceFailureTests(unittest.TestCase):
    def test_an_episode_that_cant_be_moved_fails_alone(self):
        # The episode's file open in mpv (re-downloading what's being watched):
        # os.replace raised, the whole run stopped at "Critical Error".
        from core import torrent_engine as te
        from core.signals import signals
        _app()
        tmp = tempfile.mkdtemp(prefix="aed_edge_")
        self.addCleanup(shutil.rmtree, tmp, True)
        release = {"title": "x", "torrent": "t", "hash": "ab" * 20, "group": "Erai-raws"}

        def fake_download(ep, source, temp_dir, task_id, file_index=None, give_up=None):
            with open(os.path.join(temp_dir, f"ep{ep}.mkv"), "wb") as f:
                f.write(b"\0")
            return True
        real_replace = os.replace

        def replace(src, dst):
            if "Ep1" in os.path.basename(dst):
                raise PermissionError(32, "The process cannot access the file")
            return real_replace(src, dst)
        finished = []
        signals.task_finished.connect(finished.append)
        self.addCleanup(signals.task_finished.disconnect, finished.append)
        with mock.patch.object(te.torrent, "show_names", return_value=(["Show"], 1)), \
                mock.patch.object(te.torrent, "find_release", side_effect=lambda *a, **k: dict(release)), \
                mock.patch.object(te, "download_torrent", side_effect=fake_download), \
                mock.patch.object(te.os, "replace", side_effect=replace), \
                mock.patch("utils.arabic_subs.ensure_arabic", return_value="track"), \
                mock.patch("utils.database.log_history"), \
                mock.patch("utils.watch_later.note_downloaded"), \
                mock.patch("utils.skip_times.queue_folder"), \
                mock.patch.object(te, "ARIA2C_PATH", __file__), \
                mock.patch.object(te.time, "sleep"):
            te.run_torrent_task("Show", [1, 2], tmp, "", "", 100, get=lambda u, timeout=None: b"d8:e")
        self.assertEqual(["Show Ep2.mkv"], os.listdir(os.path.join(tmp, "Show")))
        self.assertEqual([[1]], finished)


if __name__ == "__main__":
    unittest.main()
