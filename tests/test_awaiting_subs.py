"""Torrent episodes with no Arabic subtitles yet: the website's episode (Arabic
burned in) is taken meanwhile, and the torrent file swaps in once subtitles
turn up (utils/awaiting_subs.py, core/torrent_engine.py).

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
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_APP = []                     # the QApplication, kept alive for the whole run

FALLBACK = {"headless": True, "concurrency": 2, "step_paths_override": None, "ask_hd": False}
DAY = 86400


def write(path, data=b"\0"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aed_await_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.show = os.path.join(self.tmp, "Show")

    def run_task(self, subs, site_gives=(), fallback=FALLBACK, eps=(7, 8)):
        """Ep 8 has no torrent; `subs`: what ensure_arabic answers; the site
        delivers the episodes in `site_gives`."""
        from core import torrent_engine as te
        release = {"title": "[SubsPlease] Show - 07 (1080p)", "torrent": "t", "hash": "ee" * 20,
                   "group": "SubsPlease", "arabic": False}

        def fake_download(ep, source, temp_dir, task_id, file_index=None, give_up=None):
            write(os.path.join(temp_dir, "x.mkv"))
            return True

        def site(profile, episodes, *a):
            for ep in episodes:
                if ep in site_gives:
                    write(os.path.join(self.show, f"Show Ep{ep}.mp4"))
        with mock.patch.object(te.torrent, "show_names", return_value=(["Show"], 1)), \
                mock.patch.object(te.torrent, "find_release",
                                  side_effect=lambda n, s, ep, *a, **k: release if ep != 8 else None), \
                mock.patch.object(te, "download_torrent", side_effect=fake_download), \
                mock.patch("utils.arabic_subs.ensure_arabic", return_value=subs), \
                mock.patch("utils.database.log_history"), \
                mock.patch("utils.watch_later.note_downloaded") as noted, \
                mock.patch("utils.skip_times.queue_folder"), \
                mock.patch("utils.config.save_config"), \
                mock.patch.object(te.se, "run_selenium_task", side_effect=site) as site_run, \
                mock.patch.object(te, "ARIA2C_PATH", __file__), \
                mock.patch.object(te.time, "sleep"):
            te.run_torrent_task("Show", list(eps), self.tmp, "", "", 100, get=lambda u, timeout=None: b"d8:e",
                                site_fallback=fallback)
        return site_run, noted

    def test_no_arabic_takes_the_sites_episode_and_keeps_the_torrent_aside(self):
        from utils import awaiting_subs as aw
        site, noted = self.run_task(None, site_gives=(7, 8))
        self.assertEqual([7, 8], site.call_args.args[1])                   # Ep 7 too: Arabic burned in
        self.assertEqual(["Show Ep7.mp4", "Show Ep8.mp4"], sorted(os.listdir(self.show)))
        waiting = os.path.join(aw.root(self.tmp), "Show", "Show Ep7.mkv")
        self.assertTrue(os.path.exists(waiting))                          # out of the show's folder
        [(key, record)] = aw.load(self.tmp).items()
        self.assertEqual(("Show/Show Ep7.mkv", "Show", 7, "SubsPlease"),
                         (key, record["profile"], record["ep"], record["group"]))
        noted.assert_not_called()                                         # the site's run notes them

    def test_the_site_failing_too_gives_the_torrent_file_back(self):
        from utils import awaiting_subs as aw
        _site, noted = self.run_task(None, site_gives=())
        self.assertEqual(["Show Ep7.mkv"], os.listdir(self.show))         # no Arabic beats no episode
        self.assertEqual({}, aw.load(self.tmp))
        self.assertFalse(os.path.exists(aw.root(self.tmp)))
        noted.assert_called_once_with("Show", [7])

    def test_with_arabic_or_no_site_the_torrent_stays(self):
        from utils import awaiting_subs as aw
        site, _ = self.run_task("subdl", site_gives=(8,))
        self.assertEqual([8], site.call_args.args[1])
        self.assertEqual(["Show Ep7.mkv", "Show Ep8.mp4"], sorted(os.listdir(self.show)))
        shutil.rmtree(self.show)
        site, _ = self.run_task(None, fallback=None, eps=(7,))           # no website to take it from
        site.assert_not_called()
        self.assertEqual(["Show Ep7.mkv"], os.listdir(self.show))
        self.assertEqual({}, aw.load(self.tmp))


class SwapTests(unittest.TestCase):
    def setUp(self):
        from utils import awaiting_subs as aw
        self.aw = aw
        self.tmp = tempfile.mkdtemp(prefix="aed_swap_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.show = os.path.join(self.tmp, "Show")
        self.site_file = os.path.join(self.show, "Show Ep7.mp4")
        write(self.site_file, b"site")
        torrent_file = os.path.join(self.tmp, "Show Ep7.mkv")
        write(torrent_file, b"torrent")
        self.parked = aw.park(self.tmp, "Show", 7, torrent_file, "SubsPlease", now=1000)
        self.binned = []

    def recycle(self, path):
        self.binned.append(os.path.basename(path))
        os.remove(path)
        return True

    def swap(self, find, now=1000 + DAY, recycle=None):
        return self.aw.swap_all(self.tmp, find=find, recycle=recycle or self.recycle, now=now)

    def test_arabic_found_swaps_the_torrent_file_in(self):
        from utils import arabic_subs

        def find(video, record):
            self.assertEqual((7, "SubsPlease"), (record["ep"], record["group"]))
            write(arabic_subs.sidecar(video, ".ass"), b"[Script Info]")   # ensure_arabic saved one
            return True
        self.assertEqual({"swapped": [("Show", 7)], "given_up": []}, self.swap(find))
        self.assertEqual(["Show Ep7.mp4"], self.binned)                   # the site's episode
        with open(os.path.join(self.show, "Show Ep7.mkv"), "rb") as f:
            self.assertEqual(b"torrent", f.read())
        self.assertTrue(os.path.exists(os.path.join(self.show, "Subtitles", "Show Ep7.ar.ass")))
        self.assertFalse(os.path.exists(self.aw.root(self.tmp)))          # nothing left waiting

    def test_the_releases_seen_with_arabic_are_kept_and_asked_first(self):
        """Parked with the releases seen with Arabic beside it: each later check
        asks AnimeTosho for those by hash first (a new episode's often isn't
        there yet when it downloads)."""
        other = os.path.join(self.tmp, "Show Ep8.mkv")
        write(other, b"torrent")
        donors = [("ab" * 20, "[Erai-raws] Show - 08 [1080p][ARA]")]
        self.aw.park(self.tmp, "Show", 8, other, "SubsPlease", now=1000, donors=donors)
        record = self.aw.load(self.tmp)["Show/Show Ep8.mkv"]
        self.assertEqual(donors, self.aw.donors_of(record))
        self.assertEqual([], self.aw.donors_of(self.aw.load(self.tmp)["Show/Show Ep7.mkv"]))   # none saved
        self.assertEqual([], self.aw.donors_of({"donors": [["", "x"], "junk", [1, 2, 3]]}))     # written oddly
        with mock.patch("core.torrent.show_names", return_value=(["Show"], 1)), \
                mock.patch("utils.arabic_subs.ensure_arabic", side_effect=lambda *a, **k: k["borrow"]()), \
                mock.patch("core.animetosho.arabic_subtitles", return_value=[("x", ".ass")]) as borrow:
            self.assertTrue(self.aw._default_find(self.parked, record))
        self.assertEqual(donors, borrow.call_args.kwargs["donors"])

    def test_still_none_waits_then_gives_up(self):
        self.assertEqual({"swapped": [], "given_up": []}, self.swap(lambda v, r: False))
        self.assertTrue(os.path.exists(self.parked))
        out = self.swap(lambda v, r: False, now=1000 + (self.aw.GIVE_UP_DAYS + 1) * DAY)
        self.assertEqual([("Show", 7)], out["given_up"])
        self.assertEqual(["Show Ep7.mkv"], self.binned)                   # the torrent file; the site's stays
        self.assertTrue(os.path.exists(self.site_file))
        self.assertEqual({}, self.aw.load(self.tmp))

    def test_the_sites_episode_gone_means_it_isnt_brought_back(self):
        os.remove(self.site_file)                                         # watched and freed up
        asked = []
        out = self.swap(lambda v, r: asked.append(v) or True)
        self.assertEqual(([], [("Show", 7)]), (asked, out["given_up"]))
        self.assertEqual([], os.listdir(self.show))

    def test_an_episode_playing_is_swapped_next_time(self):
        out = self.swap(lambda v, r: True, recycle=lambda p: False)
        self.assertEqual({"swapped": [], "given_up": []}, out)
        self.assertTrue(os.path.exists(self.parked))
        self.assertEqual(1, len(self.aw.load(self.tmp)))

    def test_removed_by_hand_is_forgotten_and_nothing_waiting_costs_nothing(self):
        os.remove(self.parked)
        self.assertEqual({"swapped": [], "given_up": []}, self.swap(lambda v, r: self.fail("asked")))
        self.assertEqual({}, self.aw.load(self.tmp))
        self.assertEqual({"swapped": [], "given_up": []}, self.swap(lambda v, r: self.fail("asked")))
        self.assertEqual({"swapped": [], "given_up": []}, self.aw.swap_all(""))

    def test_the_watchlist_starts_the_check_only_when_something_waits(self):
        from PyQt6.QtWidgets import QApplication
        from ui import watchlist_tab as wt
        _APP.append(QApplication.instance() or QApplication([]))   # kept: a collected app deletes the signals
        with mock.patch.object(wt, "AwaitingSubsThread") as th:
            self.assertTrue(wt.check_awaiting_subs(None, self.tmp))
            th.assert_called_once_with(self.tmp)
            th.return_value.start.assert_called_once()
            wt._awaiting_thread[0] = None
            self.assertFalse(wt.check_awaiting_subs(None, os.path.join(self.tmp, "empty")))
        th = wt.AwaitingSubsThread(self.tmp, swap=lambda d, stop: {"swapped": [("Show", 7)], "given_up": []})
        got = []
        th.done.connect(got.append)
        th.run()
        self.assertEqual([{"swapped": [("Show", 7)], "given_up": []}], got)


if __name__ == "__main__":
    unittest.main()
