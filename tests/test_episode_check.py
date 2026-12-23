"""core/episode_check.py: is a downloaded episode the one that was asked for?"""
import os
import shutil
import tempfile
import unittest
import urllib.error
from types import SimpleNamespace
from unittest import mock

from PyQt6.QtCore import Qt

__import__("tests")

from core import episode_check as ec
from core import right_show, torrent
from tests.test_right_show import SPY, SPY_2, SPY_3, show

CLOVER_1 = show(97940, "Black Clover", episodes=170, year=2017, end=2021)
CLOVER = right_show.Show(show(195604, "Black Clover 2nd Season", episodes=13, year=2026, prequel=CLOVER_1), [CLOVER_1])
NAMES = right_show.with_id(["Black Clover 2nd Season"], 195604)


def answer(aid, ep, start, alike=.97, title="Show"):
    return {"anilist": {"id": aid, "title": {"romaji": title}}, "episode": ep, "from": start, "similarity": alike}


class StateCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aed_check_test_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for p in (mock.patch.object(ec, "STATE", os.path.join(self.tmp, "state.json")),
                  mock.patch.object(ec, "_out_until", [0.0]), mock.patch.object(ec, "_EPISODES", {}),
                  mock.patch.dict(right_show._SHOWS, {195604: CLOVER}, clear=True),
                  mock.patch.object(right_show, "_FAILED", {})):
            p.start()
            self.addCleanup(p.stop)

    def file(self, *parts, data=b"\0"):
        path = os.path.join(self.tmp, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path


class PictureTests(StateCase):
    def look(self, per_frame, show_=CLOVER, ep=9, dark=0):
        """The verdict when each frame's search answers the next of `per_frame`."""
        asked, seen = [], []
        answers = iter(per_frame)

        def grabber(video, at, folder):
            seen.append(at)
            return at
        with mock.patch.object(ec, "telling", side_effect=lambda p: len(seen) > dark):
            out = ec.look("x.mkv", show_, ep, 1000, grabber, lambda p: asked.append(p) or next(answers))
        return out, asked, seen

    def test_the_right_episode_takes_two_frames(self):
        (verdict, why), asked, _seen = self.look([[answer(195604, 179, 330)], [answer(195604, 179, 520)]])
        self.assertEqual((ec.RIGHT, "", 2), (verdict, why, len(asked)))         # numbered from season 1: 170 + 9

    def test_another_anime(self):
        (verdict, why), asked, _ = self.look([[answer(20, 126, t, title="NARUTO")] for t in (331, 519, 702)])
        self.assertEqual((ec.WRONG, "the picture is from NARUTO Ep 126", 3), (verdict, why, len(asked)))

    def test_another_episode_however_it_is_numbered(self):
        for n in (8, 178):
            (verdict, why), _a, _s = self.look([[answer(195604, n, t, title="Black Clover 2nd Season")]
                                                for t in (331, 519, 702)])
            self.assertEqual((ec.WRONG, "the picture is from Black Clover 2nd Season Ep 8"), (verdict, why))

    def test_chance_matches_are_not_a_wrong_file(self):
        far = [[answer(20, 126, t)] for t in (30, 900, 450)]                    # not the same stretch
        self.assertEqual(ec.UNKNOWN, self.look(far)[0][0])
        recap = [[answer(195604, n, 331)] for n in (3, 4, 5)]                    # a recap of three episodes
        self.assertEqual(ec.UNKNOWN, self.look(recap)[0][0])
        one_right = [[answer(20, 126, 331)], [answer(20, 126, 519)], [answer(195604, 9, 700)]]
        self.assertEqual(ec.UNKNOWN, self.look(one_right)[0][0])
        self.assertEqual(ec.UNKNOWN, self.look([[answer(20, 1, 330, alike=.88)]] * 3)[0][0])

    def test_a_shot_two_episodes_share(self):
        both = [answer(195604, 10, 200, alike=.989), answer(195604, 9, 331, alike=.988)]
        self.assertEqual((ec.RIGHT,), ec.vote(CLOVER, 9, 330, both))

    def test_a_dark_picture_is_not_sent(self):
        _out, asked, seen = self.look([[answer(195604, 9, 337)], [answer(195604, 9, 520)]], dark=1)
        self.assertEqual([330, 337, 520], [round(s) for s in seen])
        self.assertEqual([337, 520], [round(a) for a in asked])
        from PIL import Image
        for name, draw, good in (("black", lambda im: None, False),
                                 ("scene", lambda im: im.paste((230, 200, 180), (0, 0, 320, 360)), True)):
            im = Image.new("RGB", (640, 360), (12, 10, 14) if name == "black" else (40, 60, 90))
            draw(im)
            im.save(os.path.join(self.tmp, name + ".jpg"))
            self.assertEqual(good, ec.telling(os.path.join(self.tmp, name + ".jpg")), name)

    def test_the_halves_of_a_season(self):
        s = right_show.Show(SPY_2, [SPY, SPY_3])                                 # 13 episodes, after 12
        self.assertTrue(ec._is_it(s, 2, 142838, {2}))
        self.assertTrue(ec._is_it(s, 2, 142838, {14}))
        self.assertTrue(ec._is_it(s, 2, 140960, {14}))                           # filed under the first half
        self.assertFalse(ec._is_it(s, 2, 140960, {2}))
        self.assertIsNone(ec._is_it(s, 1, 142838, {13}))                         # its 13th, or its 1st counted on


class SearchTests(StateCase):
    def error(self, code, body):
        import io
        return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(body))

    def test_the_days_searches_used_up(self):
        path = self.file("a.jpg")
        with mock.patch.object(ec, "_open", side_effect=self.error(402, b'{"error":"Search quota depleted"}')) as op:
            for _ in range(2):
                with self.assertRaises(ec.Later) as e:
                    ec._search(path)
        self.assertEqual(1, op.call_count)                                       # not asked again for an hour
        self.assertGreater(e.exception.wait, 3000)

    def test_one_at_a_time_is_tried_again(self):
        busy = self.error(402, b'{"error":"Concurrency limit exceeded"}')
        with mock.patch.object(ec, "_open", side_effect=[busy, {"result": [answer(1, 1, 0)]}]), \
                mock.patch.object(ec.time, "sleep"):
            self.assertEqual(1, len(ec._search(self.file("a.jpg"))))


class CheckTests(StateCase):
    def check(self, minutes, look=None, names=NAMES, ep=9, listed=24, **more):
        with mock.patch("utils.library_scan.video_duration", return_value=minutes and minutes * 60), \
                mock.patch.object(ec, "_minutes", return_value=listed), \
                mock.patch.object(ec, "look", side_effect=look or [(ec.RIGHT, "")]) as looked:
            return ec.check("x.mkv", names, 2, ep, **more), looked.call_count

    def test_a_clip_is_not_the_episode(self):
        found, _n = self.check(2, [(ec.UNKNOWN, "")])
        self.assertEqual((ec.WRONG, "it's only 2 min long, not 24", None), (found.verdict, found.why, found.later))
        self.assertEqual(ec.RIGHT, self.check(2)[0].verdict)                     # the picture knows better
        self.assertEqual(ec.UNKNOWN, self.check(90, [(ec.UNKNOWN, "")])[0].verdict)   # a long first episode is common

    def test_what_isnt_checked(self):
        for why, args in (("no AniList id", dict(names=["Black Clover"])), ("another numbering", dict(ep=99))):
            found, looked = self.check(24, **args)
            self.assertEqual((ec.UNKNOWN, None, 0), (found.verdict, found.later, looked), why)
        self.assertEqual(0, self.check(24, picture=False)[1])
        self.assertEqual(1, self.check(3, [(ec.WRONG, "x")], picture=False)[1])    # an odd length is looked at anyway
        with mock.patch.dict(ec.app_settings, {ec.SETTING: False}):
            found, looked = self.check(24)
        self.assertEqual((ec.UNKNOWN, None, 0), (found.verdict, found.later, looked))

    def test_no_answer_yet_is_asked_again(self):
        self.assertEqual(12 * ec.HOUR, self.check(24, [(ec.UNKNOWN, "")])[0].later)
        self.assertEqual(77, self.check(24, ec.Later("offline", 77))[0].later)
        with mock.patch.object(ec, "searches_left", return_value=21):
            found, looked = self.check(24, reserve=ec.RESERVE)
        self.assertEqual((ec.HOUR, 0), (found.later, looked))                    # kept for new episodes

    def test_a_season_pack_is_sampled(self):
        plan, pack = ec.Plan(range(1, 75)), {"hash": "a" * 40}
        looked = []
        for ep in range(1, 75):
            if plan.wants(ep, pack):
                looked.append(ep)
            plan.note(ep, pack, plan.wants(ep, pack), ec.RIGHT if plan.wants(ep, pack) else ec.UNKNOWN)
        self.assertEqual([1, 38, 74], looked)
        plan = ec.Plan(range(1, 11))
        plan.note(1, pack, True, ec.RIGHT)
        plan.note(2, pack, False, ec.UNKNOWN)
        self.assertEqual([2], plan.note(6, pack, True, ec.WRONG))                # looked at after all
        self.assertTrue(plan.wants(7, pack))
        self.assertTrue(all(ec.Plan([1, 2, 3]).wants(e, pack) for e in (1, 2, 3)))


class TitleTests(StateCase):
    LISTED = {1: ("The Battle Begins", 24), 2: ("The Door to Hell", 24), 3: ("Black Guardian", 24)}

    def test_the_title_in_a_file_name(self):
        for name, title in (("[X] Show - 002 - Body Of The Sanctioned [1080p].mkv", "body of the sanctioned"),
                            ("Monster.2004.S01E02.Downfall.1080p.BluRay.x264-K.mkv", "downfall"),
                            ("Pack/02. The Curtain Goes Up.mkv", "the curtain goes up"),
                            ("[X] Show - 02v2 (1080p) [ABCD].mkv", ""), ("Show S01E02 1080p WEB H264.mkv", "")):
            self.assertEqual(title, ec.title_in(name), name)

    def rows(self, *names, sure=True):
        return [{"title": n, "filename": n, "sure": sure, "hash": str(i)} for i, n in enumerate(names)]

    def test_another_episodes_title_rules_it_out(self):
        with mock.patch.object(ec, "_episodes", return_value=self.LISTED):
            out = ec.by_title(NAMES, 2, 2, self.rows(
                "Black Clover S02E02 The Door to Hell 1080p.mkv", "Black Clover S02E02 Black Guardian 1080p.mkv",
                "Black Clover S02E02 Das Tor zur Hoelle 1080p.mkv", "[SubsPlease] Black Clover S2 - 02 (1080p).mkv"))
            self.assertEqual(["0", "2", "3"], [r["hash"] for r in out])
            [settled] = ec.by_title(NAMES, 2, 2, self.rows("X S02E02 The Door to Hell.mkv", sure=False))
            self.assertTrue(settled["sure"])
        with mock.patch.object(ec, "_episodes", side_effect=torrent.TorrentError("down")):
            rows = self.rows("Black Clover S02E02 Black Guardian 1080p.mkv")
            self.assertEqual(rows, ec.by_title(NAMES, 2, 2, rows))

    def test_a_remakes_title(self):
        old = SimpleNamespace(id=121, twins=[{"id": 5114}])
        titles = {121: {2: ("Body of the Sanctioned", 24)}, 5114: {2: ("The First Day", 24)}}
        with mock.patch.object(right_show, "show_of", return_value=old), \
                mock.patch.object(ec, "_episodes", side_effect=lambda aid, ep, get: titles[aid]):
            out = ec.by_title(NAMES, 1, 2, self.rows("Fullmetal Alchemist - 02 - The First Day.mkv",
                                                     "Fullmetal Alchemist - 02 - Body of the Sanctioned.mkv", sure=False))
        self.assertEqual([("1", True)], [(r["hash"], r["sure"]) for r in out])


class WaitingTests(StateCase):
    def recheck(self, found, now):
        with mock.patch.object(torrent, "show_names", return_value=(NAMES, 2)), \
                mock.patch.object(ec, "check", return_value=found) as check:
            return ec.recheck(now=now), check.call_count

    def test_an_episode_waits_until_it_is_told(self):
        path = self.file("Show", "Show Ep9.mkv")
        ec.wait_for("Show", 9, path, {"hash": "AB"}, wait=100, now=1000)
        self.assertEqual(([], 0), self.recheck(ec.Found(ec.RIGHT), 1050))        # not yet
        self.assertEqual(([], 1), self.recheck(ec.Found(ec.UNKNOWN, later=50), 1200))
        self.assertEqual(1, ec.waiting())
        [bad], _n = self.recheck(ec.Found(ec.WRONG, "the picture is from X Ep 1"), 1300)
        self.assertEqual(("Show", 9, path), (bad["profile"], bad["ep"], bad["path"]))
        self.assertTrue(os.path.exists(path))                                     # the user decides
        self.assertEqual((0, ["ab"]), (ec.waiting(), ec.known_wrong("Show", 9)))

    def test_it_is_not_asked_for_ever(self):
        ec.wait_for("Show", 9, self.file("Show", "Show Ep9.mkv"), now=0)
        self.assertEqual(([], 0), self.recheck(ec.Found(ec.UNKNOWN, later=1), ec.GIVE_UP + 10))
        ec.wait_for("Show", 9, os.path.join(self.tmp, "Show", "gone Ep3.mkv"), now=0)     # deleted since: Ep 9 is found
        os.remove(os.path.join(self.tmp, "Show", "Show Ep9.mkv"))
        self.recheck(ec.Found(ec.RIGHT), 5)
        self.assertEqual(0, ec.waiting())

    def test_a_website_episode_is_checked_later(self):
        self.file("Show", "Show Ep9.mp4")
        folder = os.path.join(self.tmp, "Show")
        with mock.patch.object(torrent, "show_names", return_value=(["Show"], 1)):
            ec.wait_for_site("Show", [9], folder)
        self.assertEqual(0, ec.waiting())                                         # no AniList id of its own
        with mock.patch.object(torrent, "show_names", return_value=(NAMES, 2)):
            ec.wait_for_site("Show", [9, 10], folder)
        self.assertEqual(1, ec.waiting())


class EngineTests(StateCase):
    def run_task(self, verdicts, releases, eps=(9,)):
        """The run with each check answering the next of `verdicts`."""
        from core import torrent_engine as te
        from core.signals import signals
        doubted, reports = [], []
        for signal, into in ((signals.episode_doubted, doubted), (signals.run_report, reports)):
            signal.connect(into.append, Qt.ConnectionType.DirectConnection)     # told from the run's threads
            self.addCleanup(signal.disconnect, into.append)

        def find(names, season, ep, *a, skip=(), **k):
            return next((dict(r) for r in releases if r["hash"] not in skip), None)

        def download(ep, source, temp_dir, task_id, file_index=None, give_up=None):
            with open(os.path.join(temp_dir, os.path.basename(temp_dir) + ".mkv"), "wb") as f:
                f.write(b"\0")
            return True
        with mock.patch.object(te.torrent, "show_names", return_value=(NAMES, 2)), \
                mock.patch.object(te.torrent, "find_release", side_effect=find), \
                mock.patch.object(te, "download_torrent", side_effect=download), \
                mock.patch.object(ec, "check", side_effect=verdicts), \
                mock.patch("utils.arabic_subs.ensure_arabic", return_value="track"), \
                mock.patch("utils.database.log_history"), mock.patch("utils.watch_later.note_downloaded"), \
                mock.patch("utils.skip_times.queue_folder"), mock.patch("utils.config.save_config"), \
                mock.patch.object(te, "ARIA2C_PATH", __file__), mock.patch.object(te.time, "sleep"):
            te.run_torrent_task("Show", list(eps), self.tmp, "", "", 0, get=lambda u, timeout=None: b"d8:e")
        return doubted, reports[-1]["failed"]

    RELEASES = [{"title": h, "torrent": "t", "hash": h * 40, "group": h, "arabic": False} for h in "ab"]

    def test_a_wrong_file_is_set_aside_and_another_release_taken(self):
        [doubt], failed = self.run_task([ec.Found(ec.WRONG, "the picture is from X Ep 1"), ec.Found(ec.RIGHT)],
                                        self.RELEASES)
        self.assertEqual([], failed)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "Show", "Show Ep9.mkv")))
        self.assertEqual(os.path.join(self.tmp, ec.ASIDE, "Show", "a" * 8 + ".mkv"), doubt["path"])
        self.assertTrue(os.path.exists(doubt["path"]))
        self.assertEqual(["a" * 40], ec.known_wrong("Show", 9))
        # The next download of this episode doesn't take it again.
        self.run_task([ec.Found(ec.RIGHT)], self.RELEASES)

    def test_only_wrong_files_found(self):
        doubted, failed = self.run_task([ec.Found(ec.WRONG, "x")] * 2, self.RELEASES)
        self.assertEqual((2, [9]), (len(doubted), failed))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "Show", "Show Ep9.mkv")))

    def test_a_wrong_file_that_cant_be_moved_is_not_deleted(self):
        with mock.patch.object(ec, "set_aside", side_effect=PermissionError(32, "in use")):
            [doubt, _second], _failed = self.run_task([ec.Found(ec.WRONG, "x")] * 2, self.RELEASES)
        self.assertTrue(os.path.exists(doubt["path"]))

    def test_an_unchecked_episode_is_kept_and_waits(self):
        _d, failed = self.run_task([ec.Found(ec.UNKNOWN, later=ec.HOUR)], self.RELEASES)
        self.assertEqual(([], 1), (failed, ec.waiting()))
        self.run_task([ec.Found(ec.RIGHT)], self.RELEASES)                        # downloaded again, and checked
        self.assertEqual(0, ec.waiting())

    def test_a_failing_check_never_costs_the_episode(self):
        _d, failed = self.run_task([RuntimeError("odd")], self.RELEASES)
        self.assertEqual([], failed)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "Show", "Show Ep9.mkv")))


if __name__ == "__main__":
    unittest.main()
