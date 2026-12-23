"""Slow releases: how fast torrents come on this connection (core/torrent_speed.py),
leaving a slow one and coming back (core/torrent_switch.py), and the release list's
labels. A whole run with the searches, the clock and aria2c replaced."""
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

__import__("tests")

from PyQt6.QtCore import Qt  # noqa: E402

from core import torrent, torrent_engine as te, torrent_speed as ts, torrent_switch  # noqa: E402
from core.signals import signals  # noqa: E402
from utils.config import app_settings  # noqa: E402

MB = 1024 ** 2
USUAL = 28 * MB              # a quarter: 7 MB/s


def on(network):
    return mock.patch.dict(os.environ, {"AED_NETWORK": network})


class SpeedTests(unittest.TestCase):
    def test_each_connection_has_its_own_usual_speed(self):
        with mock.patch.dict(app_settings, {"torrent_speeds": [20 * MB, 30 * MB, 28 * MB]}):
            with on("home"):
                self.assertEqual(28 * MB, ts.normal())       # from before connections were told apart
                ts.note(29 * MB)
            with on("phone"):
                self.assertEqual((0, 0), (ts.usual(), ts.normal()))
                ts.note(2 * MB)
                ts.note(2 * MB)
                self.assertEqual((2 * MB, 0), (ts.usual(), ts.normal()))      # too few to judge by
                ts.note(2 * MB)
                self.assertEqual(2 * MB, ts.normal())
            with on("home"):
                self.assertEqual(29 * MB, ts.normal())
            with on(""):                                     # Windows can't tell: nothing is judged
                self.assertEqual(0, ts.normal())

    def test_the_routers_address_isnt_kept(self):
        with mock.patch.dict(os.environ), mock.patch.object(ts, "_known", [None, 0.0]), \
                mock.patch.object(ts, "_gateway", return_value="a1b2c3d4e5f6") as asked, \
                mock.patch.object(ts.sys, "platform", "win32"):
            del os.environ["AED_NETWORK"]
            name = ts.network()
            self.assertEqual((12, name), (len(name), ts.network(look=True)))
            self.assertNotIn(name, "a1b2c3d4e5f6")
            asked.assert_called_once_with()                  # looked at once a minute at most

    def test_when_a_release_is_slow(self):
        def slow(speed, left=1400, going=None, share=1, part=1):
            return (ts.is_slow(speed * MB, USUAL, (going or speed) * MB, share, part)
                    and ts.sooner_elsewhere(speed * MB, left * MB, 1400 * MB, USUAL, share, part))
        self.assertEqual([True, True, False], [slow(0), slow(6.9), slow(7.1)])
        self.assertFalse(slow(6, left=500))                  # done sooner than another would be
        self.assertFalse(slow(5, going=26, share=3))         # the others fill the connection: its share
        self.assertTrue(slow(2, going=26, share=3))
        self.assertTrue(slow(3, going=9, share=3))           # room to spare: its own fault
        self.assertFalse(slow(5, going=26, share=6, part=3))
        self.assertTrue(slow(3, going=26, share=6, part=3))  # three of a pack share this one

    def test_what_to_expect_of_a_release(self):
        def r(seeders, name="x"):
            return {"seeders": seeders, "hash": name * 40}
        self.assertEqual([ts.FAST, ts.MEDIUM, ts.SLOW], [ts.expect(r(n)) for n in (50, 12, 9)])
        ts.remember(r(200, "a"), True)
        self.assertEqual([ts.SLOW, ts.FAST], [ts.expect(r(900, "a")), ts.expect(r(200))])     # that very one
        ts.remember(r(150, "b"), True)
        ts.remember(r(260, "c"), True)
        self.assertEqual([ts.SLOW, ts.FAST], [ts.expect(r(200)), ts.expect(r(900))])          # those like it
        for name in "abc":
            ts.remember(r(5, name), False)                   # a few people with fast lines
        self.assertEqual(ts.FAST, ts.expect(r(6)))
        with on("phone"):
            self.assertEqual([ts.FAST, ts.SLOW], [ts.expect(r(200, "a")), ts.expect(r(6))])
        with mock.patch.object(ts, "_today", return_value=ts._today() + 61):
            self.assertEqual(ts.SLOW, ts.expect(r(6)))       # long ago


class ChoiceTests(unittest.TestCase):
    @staticmethod
    def rel(group, seeders, title="", **kw):
        return dict({"title": f"[{group}] Show - 01 {title}", "name": "Show", "group": group, "seeders": seeders,
                     "season": 1, "ep": 1, "res": "1080p", "codec": "AVC", "hash": group * 8, "size": "1.4 GiB",
                     "source": "torrentio"}, **kw)

    def test_labels(self):
        rel = self.rel
        for want, r in (("Best quality, medium speed", rel("A", 12, seadex="best", source="seadex")),
                        ("Best quality, fast", rel("A", 80, "(BD 1080p)")),
                        ("Best quality, slow", rel("A", 4, "(BD 1080p)")),
                        ("Good quality, fast", rel("SubsPlease", 900)),
                        ("Good quality, fast", rel("A", 90, "(BD 1080p HEVC)", size="500 MiB")),
                        ("Lower quality, fast", rel("A", 90, res="720p")),
                        ("Lower quality, slow", rel("A", 3, size="150 MiB")),
                        ("Lower quality, fast", rel("A", 90, "[BILIBILI WebRip]")),
                        ("Good quality, fast", rel("A", 90, res="", size=""))):
            self.assertEqual(want, torrent.label(r), r["title"])

    def test_a_slow_release_comes_after_the_others(self):
        few, many, old = self.rel("Erai-raws", 8), self.rel("X", 30), self.rel("Y", 3)

        def order(*rels, **kw):
            return [r["group"] for r in torrent.candidates(rels, ["Show"], 1, 1, **kw)]
        self.assertEqual(["X", "Erai-raws", "Y"], order(old, few, many))
        self.assertEqual(["Erai-raws", "X"], order(few, many, prefer={"group": "Erai-raws"}))      # picked
        self.assertEqual(["X", "Erai-raws"], order(few, many, prefer={"group": "Erai-raws"}, avoid={"Erai-raws"}))
        ts.remember(many, True)
        self.assertEqual("Erai-raws", order(few, many)[0])   # both slow: the trusted group
        best = self.rel("Z", 40, seadex="best", source="seadex")
        self.assertEqual([best], torrent.recommended([best, few]))
        ts.remember(best, True)
        fast = self.rel("W", 300)
        self.assertEqual([fast], torrent.recommended([best, fast]))


class RunTests(unittest.TestCase):
    """A run of episodes whose releases come at the given speeds (MB/s)."""
    SIZE = 1400

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aed_slow_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        app_settings["torrent_networks"] = {"tests": {"speeds": [USUAL] * 4, "seen": []}}
        self.ran, self.asked, self.over = [], [], []
        signals.release_slow.connect(self._slow, Qt.ConnectionType.DirectConnection)
        self.addCleanup(signals.release_slow.disconnect, self._slow)
        self.reply = None
        self.clock = threading.local()

    def _slow(self, info):
        (self.over if info.get("over") else self.asked).append(info)
        if not info.get("over") and self.reply is not None:
            te.answer_slow(info["eps"], self.reply)

    @staticmethod
    def rel(name, res="1080p", **kw):
        return dict({"title": name, "magnet": name, "hash": name * 40, "group": name, "res": res, "seeders": 100}, **kw)

    def go(self, speeds, eps=(1,), releases=None, prefer=None, broken=()):
        """`speeds`: {release: MB/s, or a function of the second}. What was run: [(release, from which MB)]."""
        releases = releases or [self.rel(n) for n in speeds]

        def find(_n, _s, _ep, quality, _get, prefer=None, skip=(), avoid=()):
            left = [r for r in releases if r["hash"] not in skip]
            left.sort(key=lambda r: (r["res"] != quality, r["group"] in avoid,
                                     bool(prefer) and r["group"] != prefer["group"]))
            return left[0] if left else None

        def download(ep, source, temp_dir, task_id, file_index=None, give_up=None):
            path = os.path.join(temp_dir, "x.mkv")
            done = os.path.getsize(path) if os.path.exists(path) else 0       # one byte a MB
            self.ran.append((source, done))
            give_up.began()
            speed = speeds[source]
            for second in range(4000):
                self.clock.now = getattr(self.clock, "now", 0) + 1
                rate = speed(second) if callable(speed) else speed
                if source in broken and second > 5:
                    give_up.ended()
                    return False
                if give_up.leave(rate * MB, done * MB, self.SIZE * MB):
                    self.left_at = second
                    give_up.ended()
                    return False
                done += rate
                with open(path, "wb") as f:
                    f.write(source.encode() * int(done))
                if done >= self.SIZE:
                    give_up.ended()
                    return True
            self.fail("never ended")
        reports = []
        signals.run_report.connect(reports.append, Qt.ConnectionType.DirectConnection)
        self.addCleanup(signals.run_report.disconnect, reports.append)
        clock = mock.Mock(monotonic=lambda: getattr(self.clock, "now", 0))
        with mock.patch.object(te.torrent, "show_names", return_value=(["Show"], 1)), \
                mock.patch.object(te.torrent, "find_release", side_effect=find), \
                mock.patch.object(te, "download_torrent", side_effect=download), \
                mock.patch.object(torrent_switch, "time", clock), mock.patch.object(te, "ARIA2C_PATH", __file__), \
                mock.patch("utils.arabic_subs.ensure_arabic", return_value="track"), \
                mock.patch("utils.database.log_history"), mock.patch("utils.watch_later.note_downloaded"), \
                mock.patch("utils.skip_times.queue_folder"):
            te.run_torrent_task("Show", list(eps), self.tmp, "", "", 100, prefer=prefer)
        self.assertEqual([], reports[-1]["failed"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, te.TEMP_DIR)))        # nothing parked left behind
        return [self.saved(ep) for ep in eps]

    def saved(self, ep):
        with open(os.path.join(self.tmp, "Show", f"Show Ep{ep}.mkv"), "rb") as f:
            return f.read(1).decode()

    def test_a_slow_one_is_left_after_half_a_minute(self):
        self.assertEqual(["b"], self.go({"a": 1, "b": 27}))
        self.assertEqual([("a", 0), ("b", 0)], self.ran)
        self.assertEqual(30, self.left_at)
        self.assertEqual([], self.asked)                     # its own choice: no question
        seen = {s[2][0]: s[1] for s in app_settings["torrent_networks"]["tests"]["seen"]}
        self.assertEqual({"a": True, "b": False}, seen)      # for the next choice

    def test_one_that_starts_slowly_stays(self):
        self.assertEqual(["a"], self.go({"a": lambda s: min(27, s), "b": 27}))
        self.assertEqual([("a", 0)], self.ran)

    def test_one_that_becomes_slow_is_left(self):
        self.assertEqual(["b"], self.go({"a": lambda s: 20 if s < 20 else 0.5, "b": 27}))

    def test_back_to_the_faster_one_where_it_was(self):
        self.assertEqual(["a"], self.go({"a": 4, "b": 1}))
        self.assertEqual(["a", "b", "a"], [r for r, _at in self.ran])
        self.assertGreater(self.ran[2][1], 100)              # not from the start

    def test_the_fastest_of_three_slow_ones(self):
        self.assertEqual(["b"], self.go({"a": 1, "b": 4, "c": 2, "d": 27}))      # 3 tries per episode
        self.assertEqual(["a", "b", "c", "b"], [r for r, _at in self.ran])

    def test_a_dead_one_isnt_stayed_for(self):
        self.assertEqual(["a"], self.go({"a": 4, "b": 1}, broken=("b",)))
        self.assertGreater(self.ran[-1][1], 100)

    def test_a_lower_resolution_isnt_faster(self):
        releases = [self.rel("a"), self.rel("b", res="720p")]
        self.assertEqual(["a"], self.go({"a": 2, "b": 27}, releases=releases))
        self.assertEqual([("a", 0)], self.ran)
        self.assertTrue(app_settings["torrent_networks"]["tests"]["seen"][0][1])

    def test_nor_one_that_nobody_shares(self):
        self.go({"a": 2, "b": 27}, releases=[self.rel("a"), self.rel("b", seeders=2)])
        self.assertEqual([("a", 0)], self.ran)

    def test_the_next_episodes_dont_start_with_the_slow_group(self):
        with mock.patch.object(te, "at_once", return_value=1):
            self.assertEqual(["b", "b", "b"], self.go({"a": 1, "b": 27}, eps=(1, 2, 3)))
        self.assertEqual("abbb", "".join(r for r, _at in self.ran))

    def test_a_slow_connection_isnt_the_releases_fault(self):
        with mock.patch.object(te, "at_once", return_value=1):
            self.go({"a": 3, "b": 2, "c": 2.5}, eps=(1, 2, 3))
        after = [r for r, _at in self.ran]
        self.assertLessEqual(len(after), 6)                  # it stops trying after two for nothing
        self.assertEqual(1, len(after[4:-1]) or 1)

    def test_no_usual_speed_yet(self):
        app_settings["torrent_networks"] = {}
        with mock.patch.dict(app_settings, {"torrent_speeds": []}):
            self.assertEqual(["a"], self.go({"a": 1, "b": 27}))      # 23 minutes: under the old 40
        self.assertEqual([("a", 0)], self.ran)

    def test_your_own_choice_is_left_when_you_say_so(self):
        self.reply = True
        self.assertEqual(["b"], self.go({"a": 1, "b": 27}, prefer={"group": "a", "res": "1080p"}))
        [asked] = self.asked
        self.assertEqual(([1], USUAL, "Release by b"), (asked["eps"], asked["usual"], asked["to"]))
        self.assertAlmostEqual(MB, asked["speed"], delta=MB / 10)

    def test_your_own_choice_stays_when_you_dont(self):
        for reply in (False, None):
            self.reply, self.ran, self.asked = reply, [], []
            app_settings["torrent_networks"] = {"tests": {"speeds": [USUAL] * 4, "seen": []}}
            with mock.patch.object(te, "at_once", return_value=1):
                self.assertEqual(["a", "a"], self.go({"a": 1, "b": 27}, eps=(1, 2), prefer={"group": "a", "res": "1080p"}))
            self.assertEqual(["a", "a"], [r for r, _at in self.ran])
            self.assertEqual(1 if reply is False else 2, len(self.asked))    # said no: not asked again

    def test_the_question_goes_when_it_is_fast_again(self):
        self.go({"a": lambda s: 1 if s < 60 else 27, "b": 27}, prefer={"group": "a", "res": "1080p"})
        self.assertEqual(([[1]], [[1]]), ([a["eps"] for a in self.asked], [o["eps"] for o in self.over]))


class MessageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from core import selenium_engine as se
        from ui import progress_tab
        self.tab = progress_tab.ProgressTab()
        self.tab.resize(1200, 700)
        for cleanup in (self.tab.deleteLater, se.ep_pause_events.clear, se.ep_cancel_events.clear):
            self.addCleanup(cleanup)
        for ep in (5, 6):
            self.tab.add_active_card(ep)
        patch = mock.patch.object(te, "answer_slow")
        self.answer = patch.start()
        self.addCleanup(patch.stop)

    def ask(self, eps=(5,)):
        self.tab._release_slow({"eps": list(eps), "speed": 0.9 * MB, "usual": USUAL, "to": "Blu-ray by X"})
        return next(iter(self.tab._slow_bars.values()))

    def test_what_it_says_and_switch(self):
        from qfluentwidgets import PushButton
        bar = self.ask()
        self.assertEqual("Episode 5 is downloading slowly", bar.title)
        self.assertEqual("921.6 KB/s from the release you chose. Your usual speed is 28.0 MB/s. "
                         "This one should be faster: Blu-ray by X.".replace("921.6 KB", "922 KB"), bar.content)
        bar.findChild(PushButton).click()
        self.answer.assert_called_once_with([5], True)
        self.assertEqual({}, self.tab._slow_bars)
        self.assertEqual("Episodes 5 to 6 are downloading slowly", self.ask((5, 6)).title)

    def test_closed_is_no_and_gone_is_nothing(self):
        self.ask().close()
        self.answer.assert_called_once_with([5], False)
        self.answer.reset_mock()
        self.ask()
        self.tab._release_slow({"eps": [5], "over": True})
        self.ask((5, 6))
        self.tab.remove_active_card(5)
        self.assertEqual(1, len(self.tab._slow_bars))        # 6 is still slow
        self.tab.remove_active_card(6)
        self.assertEqual({}, self.tab._slow_bars)
        self.answer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
