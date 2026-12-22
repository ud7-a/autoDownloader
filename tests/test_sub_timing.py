"""Subtitle timing from the episode's sound (utils/sub_timing.py), and where a
download comes from in Active Tasks.

Run with: py -m unittest discover -s tests
"""

import os
import random
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")

from utils import arabic_subs as subs
from utils import sub_timing as st


def talk(seed, minutes=20):
    """(lines, the measure of an episode where exactly those are spoken, with noise)."""
    rnd, t, lines = random.Random(seed), 5.0, []
    while t < minutes * 60 - 10:
        length = rnd.uniform(0.8, 4.5)
        lines.append((round(t, 2), round(t + length, 2)))
        t += length + rnd.choice((0.3, 0.8, 2.0, 6.0))
    n = int(minutes * 60 / st.STEP)
    m = np.random.default_rng(seed).normal(0, 1.2, n)
    for a, b in lines:
        m[st._steps(a):st._steps(b)] += 1.5
    return lines, (m - m.mean()) / m.std()


def srt(lines):
    return "\n".join(f"{i}\n{subs._srt_time(a)} --> {subs._srt_time(b)}\nنعم\n"
                     for i, (a, b) in enumerate(lines, 1))


class Fit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lines, cls.measure = talk(1)

    def test_right_already(self):
        state, text, pieces = st.corrected(self.measure, srt(self.lines))
        self.assertEqual((st.RIGHT, 1), (state, len(pieces)))
        self.assertEqual(srt(self.lines), text)

    def test_early_or_late(self):
        for off in (-42.5, 3.4, 71.0):
            moved = [(a - off, b - off) for a, b in self.lines if a - off > 0]
            state, text, pieces = st.corrected(self.measure, srt(moved))
            self.assertEqual((st.MOVED, 1), (state, len(pieces)))
            self.assertAlmostEqual(off, pieces[0][1], delta=0.06)
            want = [a for a, _b in self.lines if a - off > 0]
            self.assertLess(max(abs(x - y) for x, y in zip(want, subs.starts(text))), 0.08)

    def test_a_release_cut_differently_halfway(self):
        cut = [(a, b) if a < 600 else (a - 5, b - 5) for a, b in self.lines]
        state, text, pieces = st.corrected(self.measure, srt(cut))
        self.assertEqual((st.MOVED, 2), (state, len(pieces)))
        off = [abs(x - y[0]) for x, y in zip(subs.starts(text), self.lines)]
        self.assertLessEqual(sum(o > 0.35 for o in off), 3)            # at most the lines at the cut

    def test_another_episode_is_left_alone(self):
        for seed in range(2, 8):
            other = srt(talk(seed)[0])
            state, text, _pieces = st.corrected(self.measure, other)
            self.assertEqual((st.UNSURE, other), (state, text), seed)

    def test_too_little_to_say(self):
        self.assertEqual(([], 0.0), st.fit(self.measure, self.lines[:10]))
        self.assertEqual(([], 0.0), st.fit(np.zeros(10), self.lines))

    def test_signs_songs_and_letter_by_letter_karaoke_are_not_speech(self):
        head = "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        said = [f"Dialogue: 0,{subs._ass_time(a)},{subs._ass_time(b)},Default,,0,0,0,,x" for a, b in self.lines[:60]]
        sign = ["Dialogue: 0,0:00:01.00,0:00:04.00,Signs,,0,0,0,,x"]
        letters = ["Dialogue: 0,0:19:%05.2f,0:19:%05.2f,Default,,0,0,0,,x" % (i * .01, 3 + i * .01) for i in range(90)]
        got = st.spoken(head + "\n".join(sign + said + letters))
        self.assertNotIn((1.0, 4.0), got)
        self.assertLessEqual(len(got), 62)

    def test_speech_is_told_from_a_steady_tone(self):
        from utils.intro_detect import RATE
        t = np.arange(RATE * 40) / RATE
        tone = 6000 * np.sin(2 * np.pi * 700 * t)
        syllables = tone * (0.5 + 0.5 * np.sign(np.sin(2 * np.pi * 4 * t)))
        m = st.speech(np.where((t > 15) & (t < 25), syllables, tone))
        i = st._steps([16, 24])
        self.assertGreater(m[i[0]:i[1]].mean(), 1.0)
        self.assertEqual(0, len(st.speech(np.zeros(10))))


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.video = os.path.join(self.tmp, "Show Ep1.mkv")
        open(self.video, "wb").close()
        self.lines, self.measure = talk(1)
        self.late = srt([(a + 4, b + 4) for a, b in self.lines])

    def test_fixing_a_file_can_be_undone(self):
        path = subs.sidecar(self.video, ".srt")
        self.assertEqual((None, []), st.fix_file(self.video, lambda v: self.measure))      # no file
        subs._write(path, self.late)
        with open(path, "rb") as f:
            was = f.read()
        self.assertEqual((None, []), st.fix_file(self.video, lambda v: None))              # nothing to hear
        state, pieces = st.fix_file(self.video, lambda v: self.measure)
        self.assertEqual(st.MOVED, state)
        self.assertAlmostEqual(-4, pieces[0][1], delta=0.06)
        self.assertEqual(st.RIGHT, st.fix_file(self.video, lambda v: self.measure)[0])
        self.assertTrue(st.undo_file(self.video))
        with open(path, "rb") as f:
            self.assertEqual(was, f.read())
        self.assertFalse(st.undo_file(self.video))

    def test_a_sound_that_cant_be_read_is_tried_once_more(self):
        sound = np.random.default_rng(0).normal(0, 3000, 11025 * 5)
        with mock.patch.dict(os.environ), self.assertLogs("aed.utils.sub_timing", "WARNING"):
            os.environ.pop("AED_NO_LISTENING")
            with mock.patch.object(st, "decode", side_effect=[st.DecodeError("x"), sound]):
                self.assertIsNotNone(st.listen(self.video))
            with mock.patch.object(st, "decode", side_effect=st.DecodeError("x")) as tried:
                self.assertIsNone(st.listen(self.video))
            self.assertEqual(2, tried.call_count)

    def borrow(self, found, measure):
        with mock.patch.object(subs, "subtitle_tracks", return_value=[]), \
                mock.patch.object(st, "listen", return_value=measure) as heard:
            got = subs.ensure_arabic(self.video, ["Show"], 1, 1, borrow=lambda: found)
        return got, heard.call_count

    def test_an_episode_without_english_lines_goes_by_the_sound(self):
        wrong = srt(talk(5)[0])
        self.assertEqual(("release", 1), self.borrow([(wrong, ".srt"), (self.late, ".srt")], self.measure))
        with open(subs.sidecar(self.video, ".srt"), encoding="utf-8-sig") as f:
            self.assertAlmostEqual(self.lines[0][0], subs.starts(f.read())[0], delta=0.08)

    def test_another_episodes_subtitle_is_not_taken(self):
        self.assertEqual((None, 1), self.borrow([(srt(talk(5)[0]), ".srt")], self.measure))
        self.assertIsNone(subs.existing_sidecar(self.video))
        self.assertIsNone(self.borrow([(self.late, ".srt")], None)[0])        # no mpv.net: as before

    def test_the_sound_places_what_one_shift_could_not(self):
        # 70 % of the lines agree with the English ones after one shift; the rest are 5 s off.
        cut = [(a, b) if a < 800 else (a - 5, b - 5) for a, b in self.lines]
        reference = [a for a, _b in self.lines]
        with mock.patch.object(st, "listen", return_value=self.measure):
            self.assertTrue(subs.fit_borrowed(self.video, [(srt(cut), ".srt")], "", reference))
        with open(subs.sidecar(self.video, ".srt"), encoding="utf-8-sig") as f:
            self.assertGreater(subs.coverage(reference, subs.starts(f.read())), 0.98)

    def test_the_shift_is_finer_than_its_bins(self):
        offset, share = subs.best_offset([10.0, 21.5, 33.1, 47.9], [7.67, 19.17, 30.77, 45.57])
        self.assertEqual((2.33, 1.0), (offset, share))

    def test_move_by_pieces(self):
        text = "1\n00:00:01,000 --> 00:00:02,000\nx\n\n2\n00:00:10,000 --> 00:00:11,000\ny\n"
        self.assertEqual([1.5, 13.0], subs.starts(subs.move(text, [(0.0, 0.5), (10.0, 3.0)])))
        self.assertEqual(text, subs.move(text, [(0.0, 0.0)]))

    def test_milliseconds_that_start_with_a_zero(self):
        text = "1\n00:00:01,070 --> 00:00:02,005\nx\n"           # was read as 1.700 and 2.500
        self.assertIn("00:00:02,070 --> 00:00:03,005", subs.shift(text, 1.0))


class Words(unittest.TestCase):
    def test_what_the_timing_check_says(self):
        from ui.library_subtitles import describe_timing
        kind, title, body = describe_timing([("", {
            7: (st.MOVED, [(0.0, 2.44)]), 8: (st.MOVED, [(0.0, 0.1), (600.0, -5.0)]),
            9: (st.RIGHT, [(0.0, 0.0)]), 10: (st.UNSURE, []), 11: (None, [])})])
        self.assertEqual(("success", "Subtitle timing fixed"), (kind, title))
        for words in ("Ep 7 moved 2.4 s later.", "Ep 8 moved in 2 parts, its release was cut differently.",
                      "Already in time: Ep 9.", "Left as it was: Ep 10.", "the sound of Ep 11."):
            self.assertIn(words, body)
        self.assertEqual("Subtitles are in time", describe_timing([("", {1: (st.RIGHT, [(0, 0)])})])[1])
        self.assertEqual("warning", describe_timing([("Season 2", {1: (st.UNSURE, [])})])[0])

    def test_where_the_episodes_come_from(self):
        from ui.queue_view import source_words
        self.assertEqual("From torrents.", source_words({"source": "torrent"}))
        self.assertEqual("From the website.", source_words({"source": "website"}))
        none = "no torrent was found"
        self.assertEqual("Episodes 3 and 5 come from the website: no torrent was found. "
                         "Episode 4 comes from the website: the torrent stopped at 43%, nobody was sending the rest.",
                         source_words({"source": "website", "why": {
                             5: none, 3: none, 4: "the torrent stopped at 43%, nobody was sending the rest"}}))

    def test_the_run_panel_after_a_switch(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        from ui.queue_view import RunPanel
        p = RunPanel()
        p.set_run("Show", "Episodes 1 to 4", "")
        p.set_source({"source": "torrent"})
        p.set_count(3, 4)
        p.set_source({"source": "website", "why": {4: "no torrent was found"}, "done": 3, "total": 4})
        p.set_count(0, 1)                                   # the website counts its own
        p.set_source({"source": "website"})                 # and says it has started
        self.assertEqual("Episodes 1 to 4. 3 of 4 downloaded.", p.detail.full_text)
        self.assertIn("no torrent was found", p.source.text())
        p.set_count(1, 1)
        self.assertEqual("Episodes 1 to 4. 4 of 4 downloaded.", p.detail.full_text)
        p.reset()                                           # the next run
        p.set_source({"source": "website"})
        p.set_count(0, 2)
        self.assertEqual(("From the website.", "Episodes 1 to 4. 0 of 2 downloaded."),
                         (p.source.text(), p.detail.full_text))


if __name__ == "__main__":
    unittest.main()
