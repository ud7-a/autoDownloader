"""How a download run is kept in the history (core/run_outcome.py): cancelled is
not failed, a failure says why, and nothing downloaded is never a success."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock


class Outcome(unittest.TestCase):

    def test_what_a_run_is_kept_as(self):
        from core.run_outcome import outcome
        why = {1: "no torrent was found", 2: "no torrent was found", 3: "it sent no data"}
        for args, expected in (
            (([1, 2], [], []), ("Success", "Completed successfully.")),
            (([1], [], [1]), ("Cancelled", "You cancelled it.")),
            (([1, 2, 3], [], [1, 2, 3]), ("Cancelled", "You cancelled all 3 episodes.")),
            (([], [], []), ("Cancelled", "Every episode was skipped.")),
            (([1, 2, 3], [], [3]), ("Partial", "2 of 3 downloaded, 1 cancelled.")),
            (([1], [1], [], why), ("Failed", "No torrent was found.")),
            (([1], [1], [1], why), ("Failed", "No torrent was found.")),        # not counted twice
            (([1, 2], [1, 2], [], why), ("Failed", "All 2 failed: no torrent was found.")),
            (([1, 2, 3, 4], [1, 2, 3], [], why), ("Partial", "1 of 4 downloaded, 3 failed. Ep 1-2: no torrent was "
                                                  "found. Ep 3: it sent no data.")),
            (([1, 2], [2], [1], why), ("Failed", "0 of 2 downloaded, 1 failed, 1 cancelled. "
                                                 "Ep 2: no torrent was found.")),
            (([1], [1], []), ("Failed", "It couldn't be downloaded.")),
        ):
            self.assertEqual(expected, outcome(*args), args)
        self.assertEqual("Cancelled", outcome([1, 2], [1], [], why, stopped=True)[0])

    def test_lines_kept_as_failed_though_nothing_had(self):
        from core.run_outcome import corrected
        self.assertEqual("Cancelled", corrected("Failed", "Failed/Cancelled: 0/2 out of 2.")[0])
        self.assertEqual(("Cancelled", "Ended early, no episode failed. (torrent, Nyaa)"),
                         corrected("Failed", "Failed: 0 out of 3. (torrent, Nyaa)"))
        for kept in (("Failed", "Failed/Cancelled: 1/0 out of 1."), ("Failed", "Failed: 11 out of 11. (torrent, Nyaa)"),
                     ("Partial", "Failed: 0, Cancelled: 1"), ("Failed", "No torrent was found.")):
            self.assertEqual(kept, corrected(*kept))

    def test_the_library_reads_them_corrected(self):
        from utils import watch_later as wl
        folder = tempfile.mkdtemp(prefix="aed_outcome_")
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "watch_later.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"entries": [{"title": "A", "url": "u", "status": "later", "parts": [], "history": [
                {"status": "Failed", "notes": "Failed: 0 out of 1. (torrent, Nyaa)", "episodes": "5"},
                {"status": "Failed", "notes": "Failed/Cancelled: 1/0 out of 1.", "episodes": "4"}]}]}, f)
        with mock.patch.object(wl, "FILE", path):
            history = wl._load()["entries"][0]["history"]
        self.assertEqual(["Cancelled", "Failed"], [h["status"] for h in history])

    def test_why_a_page_couldnt_be_used(self):
        from core.selenium_engine import page_problem
        for error, words in (("unknown error: net::ERR_CONNECTION_RESET", "the website didn't answer"),
                             ("timeout: Timed out receiving message", "its page took too long to load"),
                             ("net::ERR_NAME_NOT_RESOLVED", "the website's address wasn't found"),
                             ("invalid session id", "the app's browser closed"), ("odd", "its page couldn't be used")):
            self.assertIn(words, page_problem(Exception(error)))


class Runs(unittest.TestCase):
    """The two engines, up to what they keep."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aed_outcome_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.history, self.reports = [], []
        from core.signals import signals
        signals.run_report.connect(self.reports.append)
        self.addCleanup(signals.run_report.disconnect, self.reports.append)

    def torrents(self, episodes, find, download=None):
        from core import torrent_engine as te
        with mock.patch.object(te.torrent, "show_names", return_value=(["Show"], 1)), \
                mock.patch.object(te.torrent, "find_release", side_effect=find), \
                mock.patch.object(te, "download_torrent", side_effect=download), \
                mock.patch("utils.database.log_history", side_effect=lambda *a: self.history.append(a)), \
                mock.patch.object(te, "ARIA2C_PATH", __file__), mock.patch.object(te.time, "sleep"):
            te.run_torrent_task("Show", episodes, self.tmp, "", "", 100, get=lambda url, timeout=None: b"d")
        return self.history[-1][2:]

    RELEASE = {"title": "Show - 01", "torrent": "t", "hash": "ab" * 20, "group": "G"}

    def test_a_torrent_run_says_why(self):
        from core import torrent_engine as te
        self.assertEqual(("Failed", "No torrent was found. (torrent, Nyaa)"),
                         self.torrents([1], lambda *a, **k: None))

        def away(*a, **k):
            raise te.torrent.TorrentError("Nyaa couldn't be reached")
        self.assertEqual(("Failed", "Nyaa couldn't be reached. (torrent, Nyaa)"), self.torrents([1], away))

        def stalls(ep, *a, **k):
            te._reached[ep] = 43
            return False

        def too_long(ep, _file, temp_dir, *a, **k):
            # All forty characters of the hash took a pack's paths past Windows' 260.
            self.assertEqual("abababab", os.path.basename(temp_dir))
            with mock.patch.object(te.subprocess, "Popen") as popen:
                popen.return_value.stdout = ["Exception: [util.cc:1948] errNum=2 errorCode=18 Failed to make the directory C:/x"]
                popen.return_value.wait.return_value = 18
                return real(ep, _file, temp_dir, *a, **k)
        real = te.download_torrent
        self.assertIn("a shorter path helps", self.torrents([1], lambda *a, **k: self.RELEASE, too_long)[1])
        self.assertIn("stopped at 43%", self.torrents([1], lambda *a, **k: self.RELEASE, stalls)[1])
        self.assertEqual([1], self.reports[-1]["failed"])

    def test_torrents_cancelled_one_by_one_did_not_fail(self):
        from core import selenium_engine as se

        def cancelled(ep, *a, **k):
            se.ep_cancel_events[ep].set()
            return False
        self.assertEqual(("Cancelled", "You cancelled all 2 episodes. (torrent, Nyaa)"),
                         self.torrents([1, 2], lambda *a, **k: self.RELEASE, cancelled))
        self.assertEqual([], self.reports[-1]["failed"])

    def test_a_torrent_run_that_breaks_fails_what_it_never_got_to(self):
        def breaks(*a, **k):
            raise RuntimeError("boom")
        with self.assertLogs("aed.core.torrent_engine", "ERROR"):
            status, note = self.torrents([1, 2], breaks)
        self.assertEqual("Failed", status)
        self.assertIn("unexpected error", note)
        self.assertEqual([1, 2], self.reports[-1]["failed"])          # offered again

    def test_a_browser_that_cant_start_is_not_a_success(self):
        import core.selenium_engine as eng
        from selenium.common.exceptions import SessionNotCreatedException
        from utils.config import config_lock, sites_data
        with config_lock:
            sites_data["_outcome"] = {"url": "https://example.test/{x}", "step_paths": {}}
        self.addCleanup(sites_data.pop, "_outcome", None)
        finished = []
        from core.signals import signals
        signals.task_finished.connect(finished.append)
        self.addCleanup(signals.task_finished.disconnect, finished.append)
        from utils import watch_later as wl
        in_library = []

        def no_browser(*_a):
            in_library.extend(e for e in wl.entries() if wl.is_downloading(e))
            raise SessionNotCreatedException("no chrome")
        with mock.patch.object(eng, "create_browser", side_effect=no_browser), \
                mock.patch.object(eng, "kill_stuck_chrome_processes", lambda: None), \
                mock.patch.object(eng.time, "sleep"), \
                mock.patch.object(eng, "log_history", lambda *a: self.history.append(a)), \
                self.assertLogs("aed.core.selenium_engine", "ERROR"):
            eng.run_selenium_task("_outcome", [1, 2], self.tmp, True, "", "", 0, 1)
        self.assertEqual(("_outcome", "1-2", "Failed", "All 2 failed: the app's browser couldn't start."),
                         self.history[-1])
        self.assertEqual([], finished)                                # no success screen
        self.assertEqual(["_outcome"], [e["parts"][0]["profile"] for e in in_library])   # from the start
        self.assertFalse(any(wl.is_downloading(e) for e in wl.entries()))
        wl.remove(in_library[0]["url"])
        self.assertEqual([1, 2], self.reports[-1]["failed"])


if __name__ == "__main__":
    unittest.main()
