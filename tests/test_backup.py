"""The daily backup and putting one back (utils/backup.py)."""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

DAY = datetime.date(2026, 12, 23)


class Backups(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="aed_backup_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.write("sites_config.json", {"settings": {"volume": 30, "watchlist": [1, 2], "download_queue": ["old"]},
                                         "sites": {"Show": {"url": "u"}}})
        self.write("watch_later.json", {"entries": [{"title": "A"}, {"title": "ب"}]})
        self.write("anime_news.json", {"shows": {}})

    def write(self, name, data):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8") as f:
            f.write(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False))

    def read(self, name):
        with open(os.path.join(self.dir, name), encoding="utf-8") as f:
            return json.load(f)

    def names(self):
        return sorted(os.listdir(os.path.join(self.dir, "backups")))

    def test_one_a_day_and_the_last_seven(self):
        from utils import backup
        self.assertTrue(backup.daily(self.dir, DAY))
        self.write("watch_later.json", {"entries": []})
        self.assertFalse(backup.daily(self.dir, DAY))              # the day's first is the one kept
        self.assertEqual(2, backup.copies(self.dir)[0]["library"])
        for i in range(1, 10):
            backup.daily(self.dir, DAY + datetime.timedelta(days=i))
        self.assertEqual(7, len(self.names()))
        self.assertEqual("2027-01-01", backup.copies(self.dir)[0]["name"])      # newest first
        self.assertEqual("2026-12-26", self.names()[0])

    def test_a_damaged_file_is_never_copied(self):
        from utils import backup
        self.write("watch_later.json", '{"entries": [{"ti')
        backup.daily(self.dir, DAY)
        self.assertEqual(["anime_news.json", "sites_config.json"], backup.copies(self.dir)[0]["files"])
        for name in backup.FILES:
            self.write(name, "")
        self.assertFalse(backup.daily(self.dir, DAY + datetime.timedelta(days=1)))
        self.assertEqual(["2026-12-23"], self.names())

    def test_a_restore_happens_at_the_next_start_and_can_be_undone(self):
        from utils import backup
        self.addCleanup(setattr, backup, "restored", None)
        backup.daily(self.dir, DAY)
        self.write("watch_later.json", {"entries": []})
        self.write("sites_config.json", {"settings": {"volume": 5, "download_queue": ["now"]}, "sites": {}})
        backup.ask_restore("2026-12-23", self.dir)
        self.assertEqual([], self.read("watch_later.json")["entries"])           # not while the app runs
        backup.at_start(self.dir)
        self.assertEqual({"name": "2026-12-23", "ok": True}, backup.restored)
        self.assertEqual("ب", self.read("watch_later.json")["entries"][1]["title"])
        config = self.read("sites_config.json")
        self.assertEqual((30, ["Show"]), (config["settings"]["volume"], list(config["sites"])))
        self.assertEqual(["now"], config["settings"]["download_queue"])          # what's going on now stays
        before = next(c for c in backup.copies(self.dir) if c["before"])
        self.assertEqual(0, before["library"])
        backup.restored = None
        backup.at_start(self.dir)                                                # asked once, done once
        self.assertIsNone(backup.restored)
        later = datetime.datetime.now() + datetime.timedelta(minutes=1)
        self.assertTrue(backup.restore(before["name"], self.dir, now=later))
        self.assertEqual([], self.read("watch_later.json")["entries"])

    def test_a_restore_that_fails_half_way_changes_nothing(self):
        from utils import backup, config
        backup.daily(self.dir, DAY)
        self.write("sites_config.json", {"settings": {"volume": 5}, "sites": {}})
        self.write("watch_later.json", '{"entries": [{"ti')                      # damaged: put back as found
        real, calls = config.write_whole, []

        def fails_third(path, text):
            calls.append(path)
            if len(calls) == 3:
                raise OSError("disk full")
            real(path, text)
        with mock.patch.object(config, "write_whole", fails_third), \
                self.assertLogs("aed.utils.backup", "WARNING"):
            self.assertFalse(backup.restore("2026-12-23", self.dir))
        self.assertEqual(5, self.read("sites_config.json")["settings"]["volume"])
        with open(os.path.join(self.dir, "watch_later.json"), encoding="utf-8") as f:
            self.assertEqual('{"entries": [{"ti', f.read())

    def test_only_a_name_of_ours_is_restored(self):
        from utils import backup
        self.addCleanup(setattr, backup, "restored", None)
        backup.daily(self.dir, DAY)
        for bad in ("../elsewhere", "..", 7, None):
            backup.ask_restore(bad, self.dir)
            self.assertIsNone(backup._pending(self.dir))
        backup.ask_restore("2020-01-01", self.dir)                               # gone since
        with self.assertLogs("aed.utils.backup", "WARNING"):
            backup.at_start(self.dir)
        self.assertEqual({"name": "2020-01-01", "ok": False}, backup.restored)
        self.assertEqual(2, len(self.read("watch_later.json")["entries"]))

    def test_the_new_app_waits_for_the_old_one(self):
        from utils import backup
        old = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1)"])
        self.addCleanup(old.wait)
        started = time.monotonic()
        with mock.patch.dict(os.environ, {backup.WAIT_ENV: str(old.pid)}):
            backup.wait_for_old_app()
            self.assertNotIn(backup.WAIT_ENV, os.environ)                        # not passed on
        self.assertIsNotNone(old.poll())
        self.assertLess(time.monotonic() - started, 20)

    def test_it_starts_again_only_when_asked(self):
        from utils import backup
        self.addCleanup(setattr, backup, "_relaunch", False)
        with mock.patch.object(backup.subprocess, "Popen") as popen:
            self.assertFalse(backup.relaunch())
            popen.assert_not_called()
            backup.relaunch_on_exit()
            self.assertTrue(backup.relaunch())
        self.assertEqual(str(os.getpid()), popen.call_args.kwargs["env"][backup.WAIT_ENV])

    def test_the_words(self):
        from ui.backup_dialog import copy_words, held_words, last_words
        at = lambda *a: datetime.datetime(*a)  # noqa: E731
        copy = {"name": "2026-12-22", "at": at(2026, 12, 22), "before": False, "library": 4, "watchlist": 3,
                "shows": 1, "files": ["sites_config.json", "watch_later.json"]}
        self.assertEqual("Yesterday, Tuesday 22 December", copy_words(copy, DAY))
        self.assertEqual("It has 4 in the Library, 3 on the Watchlist and 1 website download.", held_words(copy))
        self.assertIn("made yesterday", last_words([copy], DAY))
        self.assertIn("next time the app starts", last_words([], DAY))
        self.assertEqual("Before the restore of 23 December, 14:05",
                         copy_words(dict(copy, before=True, at=at(2026, 12, 23, 14, 5)), DAY))


class AskingForOne(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_not_while_something_downloads(self):
        from ui.app_window import AppWindow
        from utils import backup
        for running, waiting, engine in ((True, [], False), (False, ["x"], False), (False, [], True)):
            window = mock.Mock()
            window.queue.running, window.queue.items = running, waiting
            window.downloader_interface.engine_busy.return_value = engine
            with mock.patch.object(backup, "ask_restore") as ask, mock.patch.object(backup, "copies") as copies:
                AppWindow._restore_backup(window)
            ask.assert_not_called()
            copies.assert_not_called()
            window.close.assert_not_called()
            window._toast.assert_called_once()


if __name__ == "__main__":
    unittest.main()
