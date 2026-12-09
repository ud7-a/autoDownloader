"""Edge cases of the Library and Watchlist flows (audit, 2026-12-09): each test is
a bug found walking follow -> check -> Download new / Download all new, and the
Library's open -> play -> Delete watched -> remove, plus the files both keep."""

import glob
import json
import os
import shutil
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TempDirTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aed_lw_")
        self.addCleanup(shutil.rmtree, self.tmp, True)


class LibraryFileTests(TempDirTest):
    def setUp(self):
        super().setUp()
        from utils import watch_later as wl
        self.wl = wl
        self.file = os.path.join(self.tmp, "watch_later.json")
        p = mock.patch.object(wl, "FILE", self.file)
        p.start()
        self.addCleanup(p.stop)

    def test_a_damaged_library_is_kept_before_it_is_written_over(self):
        # A damaged file read as an empty Library; the next change saved just that
        # change, and every entry was gone with no way back.
        with open(self.file, "w", encoding="utf-8") as f:
            f.write('{"entries": [{"url": "https://a/x", "title": "Frieren"}')     # cut off
        self.assertTrue(self.wl.add("New", "https://a/new", "a"))
        kept = glob.glob(self.file + ".damaged-*")
        self.assertEqual(1, len(kept))
        with open(kept[0], encoding="utf-8") as f:
            self.assertIn("Frieren", f.read())

    def test_a_library_that_stays_locked_is_never_saved_over(self):
        self.wl._save({"entries": [{"url": "https://a/x", "title": "Frieren", "status": "later",
                                    "parts": []}], "log_offset": 0})
        with mock.patch.object(self.wl, "_read", side_effect=PermissionError(13, "locked")), \
                mock.patch.object(self.wl.time, "sleep"):
            self.wl.add("New", "https://a/new", "a")
        self.assertEqual(["Frieren"], [e["title"] for e in self.wl.entries()])

    def test_a_short_lock_is_waited_out(self):
        self.wl._save({"entries": [{"url": "https://a/x", "title": "Frieren", "status": "later",
                                    "parts": []}], "log_offset": 0})
        real = self.wl._read
        calls = []

        def flaky():
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError(13, "locked")
            return real()
        with mock.patch.object(self.wl, "_read", side_effect=flaky), mock.patch.object(self.wl.time, "sleep"):
            self.assertTrue(self.wl.add("New", "https://a/new", "a"))
        self.assertEqual(["Frieren", "New"], [e["title"] for e in self.wl.entries()])


class ConfigFileTests(TempDirTest):
    def test_a_failed_save_leaves_the_file_whole(self):
        # save_config emptied config.json, then wrote: a value json can't write
        # (or a full disk) left half a file, and the next launch lost every
        # profile and the whole Watchlist.
        import utils.config as cfg
        path = os.path.join(self.tmp, "config.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"settings": {"watchlist": [{"url": "u"}]}, "sites": {"Show": {}}}, f)
        with mock.patch.object(cfg, "CONFIG_FILE", path), \
                mock.patch.dict(cfg.app_settings, {"zz_not_json": object()}):
            cfg.save_config()
        with open(path, encoding="utf-8") as f:
            self.assertEqual({"Show": {}}, json.load(f)["sites"])
        self.assertEqual([], [n for n in os.listdir(self.tmp) if n.endswith(".tmp")])

    def test_a_file_another_process_holds_open_is_still_saved(self):
        # Windows can't swap a new file in over one that's open (load_config saved
        # inside its own open(); the watcher reads it): written in place then.
        import utils.config as cfg
        path = os.path.join(self.tmp, "config.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"old": 1}')
        with mock.patch.object(cfg.os, "replace", side_effect=PermissionError(5, "Access is denied")), \
                mock.patch.object(cfg.time, "sleep"):
            cfg.write_whole(path, '{"new": 1}')
        with open(path, encoding="utf-8") as f:
            self.assertEqual({"new": 1}, json.load(f))
        self.assertEqual(["config.json"], os.listdir(self.tmp))

    def test_a_save_still_writes(self):
        import utils.config as cfg
        path = os.path.join(self.tmp, "config.json")
        with mock.patch.object(cfg, "CONFIG_FILE", path), \
                mock.patch.dict(cfg.sites_data, {"Saved": {"url": "u"}, "Temp": {"_transient": 3}}):
            cfg.save_config()
        with open(path, encoding="utf-8") as f:
            sites = json.load(f)["sites"]
        self.assertIn("Saved", sites)
        self.assertNotIn("Temp", sites)

    def test_a_damaged_config_is_kept(self):
        import utils.config as cfg
        path = os.path.join(self.tmp, "config.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"settings": {"watchlist": [{"url": "u", "title": "Frieren"}')
        with mock.patch.object(cfg, "CONFIG_FILE", path):
            cfg.load_config()
        kept = glob.glob(path + ".damaged-*")
        self.assertEqual(1, len(kept))
        with open(kept[0], encoding="utf-8") as f:
            self.assertIn("Frieren", f.read())


class DeleteWatchedTests(TempDirTest):
    def test_only_the_episodes_agreed_to_are_deleted(self):
        # "Delete watched episodes? Ep 1-2": mpv.net finished Ep 3 while the
        # question was open, and Ep 3 went to the Recycle Bin too.
        from utils import storage
        paths = []
        for ep in (1, 2, 3):
            p = os.path.join(self.tmp, f"Show Ep{ep}.mkv")
            open(p, "wb").close()
            paths.append(p)
        entry = {"url": "u", "title": "Show", "parts": [{"profile": "Show"}]}
        gone = []

        def recycle(items):
            gone.extend(items)
            for p in items:
                os.remove(p)
            return True
        with mock.patch.object(storage.wl, "find", return_value=entry), \
                mock.patch.object(storage.wl, "cleanup_candidates",
                                  return_value={0: [(1, paths[0]), (2, paths[1]), (3, paths[2])]}), \
                mock.patch.object(storage.wl, "mark_cleaned"), \
                mock.patch.object(storage, "remove_files",
                                  side_effect=lambda files, permanent, rec: (list(files), [], 0)) as removed:
            storage.clean(self.tmp, 1, url="u", finished_only=False, recycle=recycle,
                          only=paths[:2])
        # The first call is the episodes (the next, their subtitles).
        self.assertEqual(sorted(paths[:2]), sorted(removed.call_args_list[0][0][0]))

    def test_the_dialog_passes_what_it_asked_about(self):
        import ui.watch_later_tab as wlt
        found = {0: [(1, os.path.join(self.tmp, "Show Ep1.mkv"))]}

        class Yes:
            def __init__(self, *a, **k):
                self.yesButton = mock.Mock()
                self.cancelButton = mock.Mock()

            def exec(self):
                return True
        fake = SimpleNamespace(apply=lambda: None, _keep_all=False, url="u", window=lambda: None,
                               accept=mock.Mock(), btn_free=mock.Mock())
        with mock.patch.object(wlt, "MessageBox", Yes), mock.patch.object(wlt, "_settings", return_value={}), \
                mock.patch.object(wlt, "_download_dir", return_value=self.tmp), \
                mock.patch.object(wlt, "_announce_cleanup"), \
                mock.patch.object(wlt.wl, "find", return_value={"title": "Show", "parts": [{}]}), \
                mock.patch.object(wlt.wl, "cleanup_candidates", return_value=found), \
                mock.patch("utils.storage.episode_bytes", return_value=0), \
                mock.patch("utils.storage.clean", return_value=[]) as clean:
            wlt.EntryDialog._on_free_space(fake)
        self.assertEqual([found[0][0][1]], clean.call_args.kwargs["only"])


class DownloadNewTests(unittest.TestCase):
    W = {"url": "https://witanime.site/anime/x/", "title": "Show", "domain": "witanime.site",
         "seen_max": 4, "latest_max": 6, "new_count": 2,
         "latest_template": "https://witanime.site/episode/x-{ep}/"}

    def fake(self):
        from ui.watchlist_tab import pending_download
        return SimpleNamespace(_pending_download=pending_download, refresh_cards=mock.Mock(),
                               download_new_signal=mock.Mock(), download_all_signal=mock.Mock(),
                               window=lambda: None, _choose_release=lambda *a: (True, None))

    def test_download_new_doesnt_mark_them_seen_before_they_download(self):
        # Marked seen up front: a download that couldn't start (no folder), failed,
        # or was still queued when the app closed lost its "new" for good.
        import ui.watchlist_tab as wt
        fake = self.fake()
        with mock.patch.object(wt, "get_watchlist", return_value=[dict(self.W)]), \
                mock.patch.object(wt, "update_watch") as upd:
            wt.WatchlistWidget.on_download_new(fake, self.W["url"])
        upd.assert_not_called()
        fake.download_new_signal.emit.assert_called_once()
        self.assertEqual("5-6", fake.download_new_signal.emit.call_args[0][4])

    def test_download_all_new_doesnt_either(self):
        import ui.watchlist_tab as wt
        fake = self.fake()
        with mock.patch.object(wt, "get_watchlist", return_value=[dict(self.W)]), \
                mock.patch.object(wt, "update_watch") as upd, mock.patch.object(wt, "InfoBar"):
            wt.WatchlistWidget.download_all_new(fake)
        upd.assert_not_called()
        fake.download_all_signal.emit.assert_called_once()

    def test_they_are_marked_seen_once_on_disk(self):
        import ui.watchlist_tab as wt
        with mock.patch.object(wt, "downloaded_episodes", return_value={5}), \
                mock.patch.object(wt, "update_watch") as upd:
            self.assertEqual([self.W["url"]], wt.acknowledge_downloaded([dict(self.W)]))
        self.assertEqual(5, upd.call_args.kwargs["seen_max"])
        self.assertEqual(1, upd.call_args.kwargs["new_count"])


class TransientProfileTests(unittest.TestCase):
    def test_the_first_runs_end_leaves_the_next_runs_profile(self):
        # Discord's Ep 5, then Ep 6 of the same show, queued: Ep 6 started on the
        # profile Ep 5's run had made, then Ep 5's clean-up removed it.
        import ui.downloader_tab as dt
        data = {}
        with mock.patch.object(dt, "sites_data", data):
            first = dt.hold_transient("Show", {"url": "t"})
            self.assertTrue(dt._is_transient("Show"))           # the next run takes it over
            second = dt.hold_transient("Show", {"url": "t", "last_episodes": "6"})
            first()
            self.assertEqual("6", data["Show"]["last_episodes"])
            second()
            self.assertNotIn("Show", data)

    def test_a_saved_profile_is_never_taken_for_a_transient_one(self):
        import ui.downloader_tab as dt
        with mock.patch.object(dt, "sites_data", {"Show": {"url": "t"}}):
            self.assertFalse(dt._is_transient("Show"))
        with mock.patch.object(dt, "sites_data", {}):
            self.assertTrue(dt._is_transient("Show"))


class RetryTests(TempDirTest):
    def test_retry_into_a_missing_folder_says_so(self):
        from ui.downloader_tab import DownloaderWidget
        fake = SimpleNamespace(_task_running=False, _warn=mock.Mock(), _begin_download=mock.Mock(),
                               last_download_params={"site": "Show", "episodes_list": [1],
                                                     "target_dir": os.path.join(self.tmp, "gone")})
        with mock.patch("ui.downloader_tab.sites_data", {"Show": {}}):
            self.assertFalse(DownloaderWidget.retry_episodes(fake, [2]))
        fake._begin_download.assert_not_called()
        fake.last_download_params["target_dir"] = self.tmp
        with mock.patch("ui.downloader_tab.sites_data", {"Show": {}}):
            self.assertTrue(DownloaderWidget.retry_episodes(fake, [2]))
        self.assertEqual([2], fake._begin_download.call_args[0][0]["episodes_list"])


if __name__ == "__main__":
    unittest.main()
