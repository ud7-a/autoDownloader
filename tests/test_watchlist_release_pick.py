"""Downloading from the Watchlist lets the user choose the torrent release, as
the Downloader's Start does (ui/release_picker.py). Before, Download new and
Select episodes took the release picked last in the Downloader, unasked."""

import os
import sys
import tempfile
import shutil
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_APP = []

SITE = "https://witanime.site/anime/show/"
TEMPLATE = "https://witanime.site/episode/show-{x}/"
ANILIST = "https://anilist.co/anime/239"
PICK = {"title": "[Group] Show - 05 (1080p)", "res": "1080p", "group": "Group", "codec": "HEVC",
        "source": "nyaa", "seeders": 50}


def _app():
    from PyQt6.QtWidgets import QApplication
    if not _APP:
        _APP.append(QApplication.instance() or QApplication([]))
    return _APP[0]


class FakePicker:
    """ReleasePickerDialog without a window or a search: answers as told."""
    answer = "pick"                      # "pick", "website", "cancel"
    made = []

    def __init__(self, show, names, season, ep, parent=None, preferred_res="1080p", website_backup=False):
        FakePicker.made.append({"show": show, "names": names, "season": season, "ep": ep,
                                "res": preferred_res, "website_backup": website_backup})
        self.chosen = PICK if self.answer == "pick" else None
        self.use_website = self.answer == "website"

    def exec(self):
        return self.answer != "cancel"


class ChooseReleaseTests(unittest.TestCase):
    def setUp(self):
        _app()
        from utils.config import app_settings
        self.settings = app_settings
        self.saved = {k: app_settings.get(k) for k in ("watchlist_source", "torrent_pick")}
        self.addCleanup(lambda: app_settings.update(self.saved))
        app_settings["torrent_pick"] = {"res": "720p", "group": "Old", "codec": ""}
        FakePicker.made, FakePicker.answer = [], "pick"
        for target, value in (("ui.release_picker.ReleasePickerDialog", FakePicker),
                              ("ui.watchlist_tab.save_config", mock.Mock()),
                              ("ui.downloader_tab.watch_search_names", lambda t, l: ([t], 1))):
            p = mock.patch(target, value)
            p.start()
            self.addCleanup(p.stop)

    def widget(self):
        from ui.watchlist_tab import WatchlistWidget, pending_download
        fake = SimpleNamespace(_pending_download=pending_download, download_new_signal=mock.Mock(),
                               window=lambda: None)
        fake._choose_release = lambda *a: WatchlistWidget._choose_release(fake, *a)
        return fake

    def entry(self, **extra):
        return dict({"url": SITE, "title": "Show", "domain": "witanime.site", "seen_max": 4,
                     "latest_max": 6, "site_max": 6, "new_count": 2, "latest_template": TEMPLATE}, **extra)

    def download_new(self, entry):
        import ui.watchlist_tab as wt
        fake = self.widget()
        with mock.patch.object(wt, "get_watchlist", return_value=[entry]), \
                mock.patch("utils.config.get_watchlist", return_value=[entry]):
            wt.WatchlistWidget.on_download_new(fake, entry["url"])
        return fake.download_new_signal.emit

    def test_download_new_asks_which_release(self):
        self.settings["watchlist_source"] = "torrent"
        emit = self.download_new(self.entry())
        self.assertEqual(1, len(FakePicker.made))
        made = FakePicker.made[0]
        self.assertEqual((5, "720p", True), (made["ep"], made["res"], made["website_backup"]))
        emit.assert_called_once()
        self.assertEqual(("Show", TEMPLATE, "witanime.site", 6, "5-6"), emit.call_args[0][:5])
        prefer = emit.call_args[0][5]
        self.assertEqual({"res": "1080p", "group": "Group", "codec": "HEVC", "source": "nyaa"}, prefer)
        self.assertEqual(prefer, self.settings["torrent_pick"])         # the next one follows it

    def test_cancelling_the_picker_downloads_nothing(self):
        self.settings["watchlist_source"] = "torrent"
        FakePicker.answer = "cancel"
        self.download_new(self.entry()).assert_not_called()

    def test_nothing_seeded_and_the_website_chosen(self):
        self.settings["watchlist_source"] = "torrent"
        FakePicker.answer = "website"
        emit = self.download_new(self.entry())
        self.assertEqual("website", emit.call_args[0][5])

    def test_from_the_website_only_there_is_nothing_to_choose(self):
        self.settings["watchlist_source"] = "site"
        emit = self.download_new(self.entry())
        self.assertEqual([], FakePicker.made)
        self.assertIsNone(emit.call_args[0][5])
        # ...unless the episode is only out on torrent so far.
        emit = self.download_new(self.entry(site_max=5))
        self.assertEqual(1, len(FakePicker.made))

    def test_a_show_no_site_has_always_asks_without_a_website(self):
        self.settings["watchlist_source"] = "site"
        entry = {"url": ANILIST, "title": "Show", "seen_max": 4, "latest_max": 6, "new_count": 2,
                 "latest_template": ANILIST}
        emit = self.download_new(entry)
        self.assertFalse(FakePicker.made[0]["website_backup"])
        self.assertEqual(PICK["group"], emit.call_args[0][5]["group"])

    def test_select_episodes_asks_for_the_first_one_chosen(self):
        import ui.watchlist_tab as wt
        self.settings["watchlist_source"] = "torrent"
        entry = self.entry(latest_max=9, site_max=9, new_count=5)
        fake = self.widget()

        class Select:
            def __init__(self, *a):
                self.selected = [8, 7]

            def exec(self):
                return True
        with mock.patch.object(wt, "get_watchlist", return_value=[entry]), \
                mock.patch.object(wt, "EpisodeSelectDialog", Select):
            wt.WatchlistWidget.on_select_episodes(fake, SITE)
        self.assertEqual(7, FakePicker.made[0]["ep"])
        self.assertEqual("7-8", fake.download_new_signal.emit.call_args[0][4])


class StartWithPickTests(unittest.TestCase):
    """DownloaderWidget.start_watch_download follows the release picked."""

    def setUp(self):
        _app()
        from ui import downloader_tab as dt
        from utils.config import app_settings
        self.dt, self.settings = dt, app_settings
        self.saved = app_settings.get("watchlist_source")
        self.addCleanup(lambda: app_settings.__setitem__("watchlist_source", self.saved))
        self.tmp = tempfile.mkdtemp(prefix="aed_pick_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(dt, "save_config")
        p.start()
        self.addCleanup(p.stop)
        self.tab = dt.DownloaderWidget()
        self.tab._save_timer.stop()
        self.addCleanup(self.tab.deleteLater)
        self.begun = []
        self.tab._begin_download = self.begun.append
        self.tab.txt_dir.setText(self.tmp)

    def test_the_pick_goes_to_the_run_whatever_the_watchlist_source(self):
        prefer = {"res": "1080p", "group": "Group", "codec": "HEVC"}
        self.settings["watchlist_source"] = "site"
        self.assertTrue(self.tab.start_watch_download("Show", TEMPLATE, "witanime.site", "5-6", prefer))
        p = self.begun[-1]
        self.assertEqual(("torrent", prefer), (p["source"], p["prefer"]))
        self.assertIn("site_fallback", p)                   # what no torrent has: the site's
        self.assertEqual(prefer, self.tab.last_watch_prefer)     # a retry follows it

    def test_the_website_picked_instead(self):
        self.settings["watchlist_source"] = "torrent"
        self.tab.start_watch_download("Show", TEMPLATE, "witanime.site", "5", "website")
        self.assertNotIn("source", self.begun[-1])

    def test_no_pick_is_as_before(self):
        self.settings["watchlist_source"] = "torrent"
        self.tab.start_watch_download("Show", TEMPLATE, "witanime.site", "5")
        self.assertEqual("torrent", self.begun[-1]["source"])
        self.assertNotIn("prefer", self.begun[-1])

    def test_a_show_no_site_has(self):
        prefer = {"res": "720p", "group": "G", "codec": ""}
        with mock.patch("utils.config.get_watchlist", return_value=[]):
            self.tab.start_watch_download("Show", ANILIST, "anilist.co", "5", prefer)
        self.assertEqual(("torrent", prefer), (self.begun[-1]["source"], self.begun[-1]["prefer"]))


class QueueTests(unittest.TestCase):
    def test_the_pick_rides_the_queue_to_the_downloader(self):
        from ui.app_window import AppWindow
        prefer = {"res": "1080p", "group": "Group", "codec": ""}
        calls = []
        w = SimpleNamespace(_download_running=True, _current_download_key=("x", "1"), _download_queue=[],
                            _download_key=AppWindow._download_key, switchTo=lambda _w: None,
                            downloader_interface=SimpleNamespace(
                                start_watch_download=lambda *a: calls.append(a) or True))
        w._queue_remote_downloads = lambda items, remote=True: AppWindow._queue_remote_downloads(w, items, remote)
        with mock.patch("qfluentwidgets.InfoBar.info"):
            AppWindow.on_watch_download_new(w, "Show", TEMPLATE, "witanime.site", 6, "5-6", prefer)
            AppWindow.on_watch_download_new(w, "Show", TEMPLATE, "witanime.site", 6, "5-6", prefer)  # same: once
        self.assertEqual(1, len(w._download_queue))
        AppWindow._start_next_queued(w)
        self.assertEqual([("Show", TEMPLATE, "witanime.site", "5-6", prefer)], calls)


if __name__ == "__main__":
    unittest.main()
