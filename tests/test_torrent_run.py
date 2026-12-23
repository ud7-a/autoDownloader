"""Several torrent episodes at the same time: which start when (core/torrent_run.py),
and those of one season pack as one torrent (core/torrent_pack.py)."""
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

__import__("tests")

from core import selenium_engine as se  # noqa: E402
from core import torrent_engine as te  # noqa: E402
from core import torrent_pack, torrent_run  # noqa: E402

WAIT = 10


class RunTests(unittest.TestCase):
    """`torrents`: {episode: the torrents to try, in turn}; a "pack" one can hold others."""

    def setUp(self):
        self.lock = threading.Lock()
        self.now, self.most, self.started = set(), 0, []
        self.finished, self.failed, self.dropped, self.cancelled = [], [], [], set()
        self.dead, self.wrong, self.keys_of = set(), set(), {}
        self.over = False
        self.hold = None                         # called with the jobs while they download
        self.seen, self.discarded = None, []     # called with the episode while it is looked up

    def go(self, torrents, limit=3):
        def find(job):
            job.shown = True
            if job.wanted:
                job.key, job.pack, job.wanted = job.wanted, False, None
                return True
            if self.seen:
                self.seen(job.ep)
            keys = [k for k in torrents[job.ep] if k not in job.tried]
            if not keys:
                return False
            job.tried.append(keys[0])
            job.release, job.key, job.pack = {}, keys[0], keys[0].startswith("pack")
            return True

        def download(jobs, landed):
            key = jobs[0].key
            self.keys_of.update({j.ep: key for j in jobs})
            with self.lock:
                self.assertNotIn(key, {k for _e, k in self.now}, "one torrent twice")
                self.started.append([j.ep for j in jobs])
                self.now |= {(j.ep, key) for j in jobs}
                self.most = max(self.most, len(self.now))
            if self.hold:
                self.hold(jobs)
            for j in jobs:
                with self.lock:
                    self.now.discard((j.ep, key))
                if j.ep in self.run.leaving:
                    continue
                if key not in self.dead and j.ep not in self.cancelled:
                    landed(j.ep, f"{key}/{j.ep}")

        def finish(job, video):
            if video in self.wrong:
                return False
            self.finished.append(job.ep)
            return True
        self.run = run = torrent_run.Run(sorted(torrents), limit, find=find, download=download, finish=finish,
                              failed=lambda j: self.failed.append(j.ep), dropped=lambda j: self.dropped.append(j.ep),
                              stopped=lambda ep=None: self.over or ep in self.cancelled, paused=lambda: False,
                              discard=self.discarded.append)
        thread = threading.Thread(target=run.run, daemon=True)
        thread.start()
        thread.join(WAIT)
        self.assertFalse(thread.is_alive(), "the run never ended")

    def until_ready(self, ep):
        """Change `ep` once it is looked up and waiting for its turn (limit 2: one of
        the pack has to be out first, so a slot is freed by hand)."""
        self.run.limit = 4
        end = time.monotonic() + WAIT
        while time.monotonic() < end and not any(j.ep == ep for j in self.run.ready):
            time.sleep(0.01)
        self.assertTrue(self.run.change(ep, "new"))

    def together(self, n):
        """Downloads wait for each other: it only goes on once `n` run at once."""
        gate = threading.Barrier(n, timeout=WAIT)
        self.hold = lambda jobs: gate.wait()

    def test_episodes_from_their_own_torrents_download_together(self):
        self.together(3)
        self.go({ep: [f"t{ep}"] for ep in range(1, 7)})
        self.assertEqual((3, [1, 2, 3, 4, 5, 6]), (self.most, sorted(self.finished)))

    def test_the_setting_is_the_limit(self):
        self.hold = lambda jobs: time.sleep(0.02)
        self.go({ep: [f"t{ep}"] for ep in range(1, 6)}, limit=1)
        self.assertEqual((1, [1, 2, 3, 4, 5]), (self.most, self.finished))

    def test_a_season_pack_is_one_torrent(self):
        self.go({ep: ["pack"] for ep in range(1, 6)})
        self.assertEqual([[1, 2, 3], [4, 5]], self.started)
        self.assertEqual([1, 2, 3, 4, 5], sorted(self.finished))

    def test_a_pack_beside_single_episodes(self):
        self.go({1: ["pack"], 2: ["pack"], 3: ["t3"], 4: ["pack"]})
        self.assertIn([1, 2], self.started)
        self.assertEqual([1, 2, 3, 4], sorted(self.finished))

    def test_a_dead_torrent_or_a_wrong_file_gives_way_to_the_next(self):
        self.dead, self.wrong = {"pack"}, {"b2/2"}
        self.go({1: ["pack", "a1"], 2: ["pack", "b2", "c2"], 3: ["pack"]})
        self.assertEqual(([1, 2], [3]), (sorted(self.finished), self.failed))

    def test_an_episode_without_a_torrent_holds_nothing_up(self):
        self.go({1: [], 2: ["t2"], 3: []})
        self.assertEqual(([2], [1, 3]), (self.finished, self.failed))

    def test_a_cancelled_episode_and_a_cancelled_run_did_not_fail(self):
        self.hold = lambda jobs: self.cancelled.update({1} & {j.ep for j in jobs})
        self.go({1: ["t1"], 2: ["t2"]})
        self.assertEqual(([2], [1], []), (self.finished, self.dropped, self.failed))

        def stop(_jobs):
            self.over = True
            self.cancelled.update(range(1, 9))
        self.hold, self.finished, self.dropped, self.cancelled = stop, [], [], set()
        self.go({ep: [f"t{ep}"] for ep in range(1, 9)}, limit=1)
        self.assertEqual(([], list(range(1, 9)), []), (self.finished, sorted(self.dropped), self.failed))

    def test_a_release_changed_while_it_downloads(self):
        def change(jobs):
            if jobs[0].key == "t1":
                self.assertTrue(self.run.change(1, "new"))
        self.hold = change
        done = []
        with mock.patch.object(self, "wrong", mock.MagicMock(__contains__=lambda _s, v: done.append(v))):
            self.go({1: ["t1"], 2: ["t2"]})
        self.assertEqual(["new/1", "t2/2"], sorted(done))                         # only that episode
        self.assertEqual(([], []), (self.failed, self.dropped))
        self.assertFalse(self.run.change(1, "again"))                             # it is here now

    def test_a_release_changed_during_the_search_or_before_its_turn(self):
        self.seen = lambda ep: ep == 1 and self.run.change(1, "new")
        self.go({1: ["t1"]})
        self.assertEqual([[1]], self.started)
        self.assertEqual("new", self.keys_of[1])
        self.seen, self.started = None, []
        self.hold = lambda jobs: jobs[0].key == "pack" and jobs[0].ep == 1 and self.until_ready(3)
        self.go({1: ["pack"], 2: ["pack"], 3: ["pack"], 4: ["pack"]}, limit=2)    # 3 waits for the pack
        self.assertEqual("new", self.keys_of[3])
        self.assertEqual([1, 2, 3, 4], sorted(self.finished[1:]))

    def test_one_of_a_pack_changed_as_it_arrives(self):
        """The file that came is dropped: the user was told that another one is coming."""
        def late(jobs):
            if jobs[0].key == "pack":
                self.run.change(2, "new")
                self.run.leaving.clear()                                          # the download didn't see it
        self.hold = late
        self.go({1: ["pack"], 2: ["pack"]})
        self.assertEqual((["pack/2"], "new", [1, 2]), (self.discarded, self.keys_of[2], sorted(self.finished)))

    def test_an_error_costs_one_episode(self):
        def breaks(jobs):
            if jobs[0].ep == 1:
                raise RuntimeError("boom")
        self.hold = breaks
        with self.assertLogs("aed.core.torrent_run", "ERROR"):
            self.go({1: ["t1"], 2: ["t2"]})
        self.assertEqual(([2], [1]), (self.finished, self.failed))


class PackTests(unittest.TestCase):
    """download() with aria2c and its RPC answers replaced."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aed_pack_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.folder = os.path.join(self.tmp, "abababab")
        os.makedirs(self.folder)
        se.cancel_event.clear()
        se.pause_event.clear()
        for ep in (1, 2):
            se.ep_pause_events[ep], se.ep_cancel_events[ep] = threading.Event(), threading.Event()
            self.addCleanup(se.ep_pause_events.pop, ep, None)
            self.addCleanup(se.ep_cancel_events.pop, ep, None)
            with open(self.file(ep), "wb") as f:
                f.write(bytes([ep]) * 100)
        self.landed = {}

    def file(self, ep):
        return os.path.join(self.folder, f"Show - {ep}.mkv")

    def download(self, *runs):
        """`runs`: one per aria2c start: (exit code, [(done of Ep 1, done of Ep 2) or a function, ...])."""
        commands, answers = [], []

        def popen(cmd, **_k):
            commands.append(next(a for a in cmd if a.startswith("--select-file=")))
            code, steps = runs[len(commands) - 1]

            def lines():
                for step in steps:
                    if callable(step):
                        step()
                        yield "[NOTICE] x\n"
                        continue
                    answers[:] = [{i: (d, 100, self.file(i + 1)) for i, d in enumerate(step)}]
                    yield f"[#1a2b3c {sum(step)}MiB/200MiB({sum(step) // 2}%) CN:3 SD:2 DL:2.0MiB]\n"
            proc = mock.Mock(stdout=lines())
            proc.wait.return_value = code
            proc.poll.return_value = code
            return proc
        with mock.patch.object(torrent_pack.subprocess, "Popen", side_effect=popen), \
                mock.patch.object(torrent_pack.Rpc, "files", side_effect=lambda: answers[0]), \
                mock.patch.object(te, "note_speed"), mock.patch.object(torrent_pack.time, "sleep"):
            torrent_pack.download({1: (0, "Show - 1.mkv"), 2: (1, "Show - 2.mkv")}, "x.torrent", self.folder,
                                  se.CURRENT_TASK_ID, self.landed.__setitem__)
        return commands

    def content(self, ep):
        with open(self.landed[ep], "rb") as f:
            return set(f.read())

    def test_an_episode_is_handed_over_while_the_other_goes_on(self):
        early = []
        self.assertEqual(["--select-file=1,2"], self.download(
            (0, [(50, 0), (100, 10), lambda: early.extend(self.landed), (100, 100)])))
        self.assertEqual([1], early)
        self.assertEqual(([{1}, {2}]), [self.content(1), self.content(2)])
        self.assertNotEqual(self.folder, os.path.dirname(self.landed[1]))        # the torrent's folder can go

    def test_without_hard_links_both_come_at_the_end(self):
        early = []
        with mock.patch.object(torrent_pack.os, "link", side_effect=OSError(1, "Incorrect function")):
            self.download((0, [(100, 10), lambda: early.extend(self.landed), (100, 100)]))
        self.assertEqual(([], [1, 2]), (early, sorted(self.landed)))

    def test_cancelling_or_pausing_one_leaves_the_other(self):
        self.assertEqual(["--select-file=1,2", "--select-file=2"], self.download(
            (1, [(10, 10), se.ep_cancel_events[1].set]), (0, [(10, 100)])))
        self.assertEqual([(1, None), (2, True)], [(ep, v and True) for ep, v in self.landed.items()])   # at once
        with open(self.file(1), "wb") as f:                  # what a cancelled one had is gone
            f.write(bytes([1]) * 100)
        se.ep_cancel_events[1].clear()
        self.landed.clear()
        pause = se.ep_pause_events[2]
        self.assertEqual(["--select-file=1,2", "--select-file=1", "--select-file=1,2"], self.download(
            (1, [(10, 10), pause.set]), (1, [(60, 10), pause.clear]), (0, [(100, 100)])))
        self.assertEqual([1, 2], sorted(self.landed))

    def test_a_handed_over_episode_is_never_written_again(self):
        """Once in the Library it is the same file as the torrent's: before aria2c is
        started again, the torrent's name for it goes."""
        gone = []
        self.download((7, [(50, 10), (100, 20)]), (0, [lambda: gone.append(os.path.exists(self.file(1))), (100, 100)]))
        self.assertEqual([False], gone)
        self.assertEqual({1}, self.content(1))
        self.assertEqual([1, 2], sorted(self.landed))

    def test_an_episode_changed_to_another_release_leaves_the_pack(self):
        run = mock.Mock(leaving=set())
        with mock.patch.object(te, "_run", [run]):
            self.assertEqual(["--select-file=1,2", "--select-file=2"], self.download(
                (1, [(10, 10), lambda: run.leaving.add(1)]), (0, [(10, 100)])))
        self.assertEqual((None, {2}), (self.landed[1], self.content(2)))
        self.assertFalse(os.path.exists(self.file(1)))                            # what it had is gone

    def test_one_that_was_paused_leaves_while_the_others_go_on(self):
        """Its new release waited for the rest of the pack: nothing had changed for aria2c."""
        run, early = mock.Mock(leaving=set()), []
        with mock.patch.object(te, "_run", [run]):
            self.assertEqual(["--select-file=1,2", "--select-file=2"], self.download(
                (1, [(10, 10), se.ep_pause_events[1].set]),
                (0, [(10, 20), lambda: run.leaving.add(1), (10, 30), lambda: early.extend(self.landed), (10, 100)])))
        self.assertEqual([1], early)

    def test_a_torrent_nobody_sends_ends(self):
        self.assertEqual(1, len(self.download((7, [(0, 0), (0, 0)]))))
        self.assertEqual({}, self.landed)

    def test_the_rpc_answer(self):
        rpc = torrent_pack.Rpc()
        self.assertIn("--rpc-listen-all=false", rpc.options())                    # this PC only
        self.assertEqual({}, rpc.files())                                         # nothing listens yet
        body = (b'{"result": [{"files": [{"index": "1", "completedLength": "0", "length": "9", "path": "[METADATA]P"}]},'
                b'{"files": [{"index": "2", "completedLength": "5", "length": "9", "path": "C:/a.mkv"}]}]}')
        answer = mock.MagicMock()
        answer.__enter__.return_value.read.return_value = body
        rpc._open = mock.Mock(return_value=answer)
        self.assertEqual({1: (5, 9, "C:/a.mkv")}, rpc.files())

    def test_aria2c_is_ended_when_its_torrent_is(self):
        """With RPC on it waits for more work: the run never went on to the next episodes."""
        for stopped, result in (([{"errorCode": "0"}], 0), ([{"errorCode": "0"}, {"errorCode": "7"}], 7), ([], 1)):
            rpc, asked, over = torrent_pack.Rpc(), [], threading.Event()
            stats = iter([("1", "0"), ("0", "0"), ("1", "0")])          # a magnet: its torrent follows

            def ask(method, *_a, asked=asked, stats=stats, stopped=stopped, over=over):
                asked.append(method)
                if method == "getGlobalStat":
                    active, waiting = next(stats, ("0", "0"))
                    return {"numActive": active, "numWaiting": waiting}
                if method == "forceShutdown":
                    over.set()
                return stopped
            rpc.ask = ask
            with mock.patch.object(torrent_pack, "LOOK", 0.001):
                rpc.close_after(mock.Mock(**{"poll.return_value": None}))
                self.assertTrue(over.wait(WAIT))
            self.assertEqual((result, 5), (rpc.result, asked.count("getGlobalStat")))


class ChangeTests(unittest.TestCase):
    """change_release through a whole run, the searches and aria2c replaced."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aed_change_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.sources, self.skips = [], []

    @staticmethod
    def release(name):
        return {"title": name, "magnet": name, "hash": name * 40, "group": name, "res": "1080p"}

    def go(self, picks, alive, finds="abc", eps=(1,)):
        """`picks`: {release downloading: the one changed to meanwhile}; `alive`: those that finish."""
        def find(_n, _s, _ep, *_a, prefer=None, skip=()):
            self.skips.append([h[0] for h in skip])
            return next((self.release(n) for n in finds if n * 40 not in skip), None)

        def download(ep, source, temp_dir, task_id, file_index=None, give_up=None):
            self.sources.append((source, give_up is not None))
            with open(os.path.join(temp_dir, "x.mkv"), "wb") as f:
                f.write(source.encode())
            if source in picks:
                now = te.changeable(ep)
                self.assertEqual((["Show"], source), (now["names"], now["release"]["title"]))
                new = self.release(picks.pop(source))
                self.assertTrue(te.change_release(ep, new, [new, self.release("z")]))
                self.assertTrue(te._gone(task_id, ep))
                return False
            return source in alive
        reports = []
        from PyQt6.QtCore import Qt
        te.signals.run_report.connect(reports.append, Qt.ConnectionType.DirectConnection)
        self.addCleanup(te.signals.run_report.disconnect, reports.append)
        with mock.patch.object(te.torrent, "show_names", return_value=(["Show"], 1)), \
                mock.patch.object(te.torrent, "find_release", side_effect=find), \
                mock.patch.object(te, "download_torrent", side_effect=download), \
                mock.patch("utils.arabic_subs.ensure_arabic", return_value="track") as self.arabic, \
                mock.patch("utils.database.log_history"), mock.patch("utils.watch_later.note_downloaded"), \
                mock.patch("utils.skip_times.queue_folder"), mock.patch.object(te, "ARIA2C_PATH", __file__), \
                mock.patch.object(te.time, "sleep"):
            te.run_torrent_task("Show", list(eps), self.tmp, "", "", 100)
        self.assertIsNone(te.changeable(1))                                       # the run is over
        return reports[-1]["failed"]

    def saved(self):
        with open(os.path.join(self.tmp, "Show", "Show Ep1.mkv"), "rb") as f:
            return f.read().decode()

    def test_the_chosen_release_is_the_one_saved(self):
        self.assertEqual([], self.go({"a": "q"}, "aq"))
        self.assertEqual("q", self.saved())
        self.assertEqual([("a", True), ("q", True)], self.sources)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, te.TEMP_DIR)))     # nor the old one's part kept

    def test_a_chosen_one_nobody_shares_gives_way_to_the_next_best(self):
        self.assertEqual([], self.go({"a": "q"}, "ab"))
        self.assertEqual("b", self.saved())                                       # not the one they left

    def test_the_one_they_left_is_the_last_resort(self):
        self.assertEqual([], self.go({"a": "q"}, "a", finds="a"))
        self.assertEqual("a", self.saved())

    def test_a_choice_after_dead_releases_is_tried_too(self):
        self.assertEqual([], self.go({"c": "q"}, "q"))                            # the 3rd, the last by itself
        self.assertEqual("q", self.saved())

    def test_nothing_to_change_outside_a_torrent_run(self):
        self.assertIsNone(te.changeable(1))
        self.assertFalse(te.change_release(1, self.release("a")))


class RowTests(unittest.TestCase):
    """Active Tasks' button."""

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from ui import progress_tab
        self.tab = progress_tab.ProgressTab()
        self.addCleanup(self.tab.deleteLater)
        self.addCleanup(se.ep_pause_events.clear)
        self.addCleanup(se.ep_cancel_events.clear)
        self.tab._set_source({"source": "torrent"})
        self.tab.add_active_card(5)
        self.new = {"title": "new", "hash": "b"}

    def click(self, answer, open_now=True, accepted=True):
        """The button pressed; the list answers `answer`. (paused while it was open, change_release's call)."""
        paused = []

        def dialog(*_a, **kw):
            self.assertTrue(kw["changing"])
            paused.append(se.ep_pause_events[5].is_set())
            return mock.Mock(chosen=answer, releases=[answer], **{"exec.return_value": bool(answer)})
        now = {"names": ["Show"], "season": 1, "release": {"title": "old", "res": "720p"}}
        with mock.patch("ui.release_picker.ReleasePickerDialog", side_effect=dialog), \
                mock.patch.object(te, "changeable", return_value=now if open_now else None), \
                mock.patch.object(te, "change_release", return_value=accepted) as change, \
                mock.patch("ui.progress_tab.InfoBar.info") as said:
            self.tab.change_release(5)
        return paused, change.call_args, said.called

    def test_only_a_torrents_episode_has_it(self):
        button = self.tab.active_cards[5]["change_btn"]
        self.assertFalse(button.isHidden())
        self.tab._release_open(5, False)                                          # its file is here
        self.assertTrue(button.isHidden())
        self.tab._set_source({"source": "website", "why": {6: "x"}})
        self.tab.add_active_card(6)
        self.assertTrue(self.tab.active_cards[6]["change_btn"].isHidden())

    def test_the_episode_waits_while_you_choose(self):
        self.assertEqual(([True], mock.call(5, self.new, [self.new]), False), self.click(self.new))
        self.assertFalse(se.ep_pause_events[5].is_set())
        self.assertEqual(([True], None, False), self.click(None))                 # closed: it goes on
        self.assertFalse(se.ep_pause_events[5].is_set())

    def test_one_you_paused_stays_paused_unless_you_change_it(self):
        self.tab.pause_episode(5, True)
        self.click(None)
        self.assertTrue(se.ep_pause_events[5].is_set())
        self.click(self.new)
        self.assertFalse(se.ep_pause_events[5].is_set())

    def test_too_late(self):
        self.assertEqual(([], None, True), self.click(self.new, open_now=False))
        self.assertTrue(self.click(self.new, accepted=False)[2])


class EngineTests(unittest.TestCase):
    def test_how_many_at_once(self):
        self.assertEqual([3, 3, 5, 6, 3], [te.at_once(s) for s in (
            {}, {"concurrency_auto": True, "concurrency": 1}, {"concurrency_auto": False, "concurrency": 5},
            {"concurrency_auto": False, "concurrency": 40}, {"concurrency_auto": False, "concurrency": "x"})])

    def test_only_the_packs_wanted_files(self):
        self.assertIn("--select-file=3,7", te.aria2_command("x", "d", [2, 6]))
        self.assertIn("--select-file=3", te.aria2_command("x", "d", 2))

    def test_sharing_the_connection_is_not_crawling(self):
        gib = 1024 ** 3
        self.assertTrue(te.too_slow(50 * 1024 ** 2, gib, 5, 200, 1))               # over an hour to go
        self.assertFalse(te.too_slow(50 * 1024 ** 2, gib, 5, 200, 3))

    def test_the_speed_kept_is_the_connections(self):
        """Two episodes at half the speed each: twice what either of them had."""
        kept = []
        with mock.patch.object(te, "note_speed", side_effect=lambda moved, s: kept.append((moved, s))), \
                mock.patch.object(te.time, "monotonic", side_effect=[0, 0, 100, 100]):
            a, b = te.Flow(), te.Flow()
            a.saw("1GiB", 0)
            b.saw("2GiB", 0)
            b.saw("2GiB", 500)
            a.saw("1GiB", 500)
            a.note()
        self.assertEqual([(1000, 100)], kept)


if __name__ == "__main__":
    unittest.main()
