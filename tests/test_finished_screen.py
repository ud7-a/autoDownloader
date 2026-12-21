"""The finished-download screen (ui/progress_tab.finished_text): what it says
about a run. It said "All downloads completed!" even when episodes had failed."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")

from ui.progress_tab import episodes_words, finished_text  # noqa: E402


class FinishedScreenTests(unittest.TestCase):
    def test_cancelled_episodes_werent_downloaded(self):
        w = finished_text({"profile": "A", "episodes": [1, 2, 3], "failed": [3], "cancelled": [1]})
        self.assertEqual(("1 of 3 episodes downloaded", "Watch episode 2"), (w["heading"], w["watch"]))

    def test_nothing_landed(self):
        w = finished_text({"profile": "A", "episodes": [1, 2], "failed": [1, 2]})
        self.assertEqual(("Nothing was downloaded", 0), (w["heading"], w["got"]))
        self.assertEqual("Try 1 and 2 again", w["retry"])

    def test_episode_words(self):
        self.assertEqual("Episode 12", episodes_words([12]))
        self.assertEqual("Episodes 9 to 12", episodes_words([12, 9, 10, 11]))
        self.assertEqual("Episodes 4 and 5", episodes_words([4, 5]))
        self.assertEqual("Episodes 4 and 7", episodes_words([7, 4]))
        self.assertEqual("Episodes 1, 3 and 5", episodes_words([1, 3, 5]))
        self.assertEqual("Episodes 1-3, 8-12", episodes_words([1, 2, 3, 8, 9, 10, 11, 12]))

    def test_everything_downloaded(self):
        w = finished_text({"profile": "Tensei Shitara Ken Deshita II", "episodes": [9, 10, 11, 12], "failed": []})
        self.assertEqual("4 episodes downloaded", w["heading"])
        self.assertEqual("Episodes 9 to 12 of Tensei Shitara Ken Deshita II.", w["detail"])
        self.assertEqual(("", ""), (w["note"], w["retry"]))
        self.assertEqual("Watch episode 9", w["watch"])
        self.assertEqual((4, 4, []), (w["got"], w["total"], w["failed"]))
        self.assertEqual("1 episode downloaded", finished_text({"profile": "A", "episodes": [3]})["heading"])

    def test_some_failed(self):
        w = finished_text({"profile": "A", "episodes": list(range(1, 13)), "failed": [7, 4]})
        self.assertEqual("10 of 12 episodes downloaded", w["heading"])
        self.assertEqual("Episodes 4 and 7 failed.", w["note"])
        self.assertEqual("Try 4 and 7 again", w["retry"])
        self.assertEqual("Watch episode 1", w["watch"])
        self.assertEqual((10, 12, [4, 7]), (w["got"], w["total"], w["failed"]))
        # The first episode failed: Watch starts at the first one that landed.
        self.assertEqual("Watch episode 2", finished_text({"episodes": [1, 2, 3], "failed": [1]})["watch"])
        self.assertEqual("Try episode 1 again", finished_text({"episodes": [1, 2, 3], "failed": [1]})["retry"])
        self.assertEqual("Try the 3 failed again",
                         finished_text({"episodes": [1, 2, 3, 4], "failed": [1, 2, 3]})["retry"])
        # A failure outside the run is not counted.
        self.assertEqual([2], finished_text({"episodes": [1, 2], "failed": [2, 9]})["failed"])

    def test_no_report(self):
        w = finished_text(None)
        self.assertEqual(("Download finished", "Start watching", []), (w["heading"], w["watch"], w["failed"]))


if __name__ == "__main__":
    unittest.main()
