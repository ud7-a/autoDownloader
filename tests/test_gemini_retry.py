"""Gemini busy (503 "high demand" on every model): the translation is asked
again a little later instead of failing at once. Seen 2026-12-09: Tensei
Shitara Ken Deshita II Ep 11 failed on all three models, then went through
on a retry 90 s later."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")

from tests.test_torrent import gemini_reply  # noqa: E402
from utils import arabic_subs as subs  # noqa: E402


class Gemini:
    """A Gemini that answers `errors` in turn (one per model asked), then translates."""

    def __init__(self, *errors):
        self.errors, self.asked = list(errors), []

    def __call__(self, url, data=None, headers=None, timeout=None):
        self.asked.append(url.split("/models/")[1].split(":")[0])
        if self.errors:
            raise subs.SubsError(self.errors.pop(0))
        return gemini_reply(data, lambda text: f"ع {text}")


class RetryTests(unittest.TestCase):
    def setUp(self):
        self.waited, self.said = [], []

    def translate(self, gemini):
        return subs.gemini_translate("k", ["a", "b"], "Show", gemini, wait=self.waited.append,
                                     status=self.said.append)

    def test_every_model_busy_is_asked_again_after_a_wait(self):
        gemini = Gemini("HTTP 503", "TimeoutError", "HTTP 503")      # the first round, all three
        self.assertEqual(["ع a", "ع b"], self.translate(gemini))
        self.assertEqual([subs.GEMINI_RETRY_WAITS[0]], self.waited)
        self.assertEqual(4, len(gemini.asked))
        self.assertEqual(subs.GEMINI_MODELS[0][0], gemini.asked[3])   # from the first model again
        self.assertIn("Gemini is busy right now; trying again in 30 seconds...", self.said)
        # The Library takes a status starting "Gemini:" for the final error.
        self.assertFalse(any(s.startswith("Gemini:") for s in self.said))

    def test_still_busy_after_every_wait_reports_it(self):
        rounds = len(subs.GEMINI_RETRY_WAITS) + 1
        gemini = Gemini(*["HTTP 503"] * (3 * rounds))
        with self.assertRaises(subs.SubsError) as e:
            self.translate(gemini)
        self.assertEqual(list(subs.GEMINI_RETRY_WAITS), self.waited)
        self.assertEqual(3 * rounds, len(gemini.asked))
        self.assertIn("HTTP 503: it is busy or too slow", str(e.exception))

    def test_no_wait_for_what_waiting_doesnt_fix(self):
        for errors in (["HTTP 429"] * 3,                       # the day's free quota used up
                       ["HTTP 503", "HTTP 503", "HTTP 429"],   # one model out of quota
                       ["URLError"] * 3):                      # offline
            with self.subTest(errors=errors), self.assertRaises(subs.SubsError):
                self.translate(Gemini(*errors))
        with self.assertRaises(subs.SubsError):                # a refused key: at once, as before
            self.translate(Gemini("HTTP 400"))
        self.assertEqual([], self.waited)

    def test_no_retry_past_the_budget(self):
        """Three models timing out took six minutes: no retry starts after that."""
        now = [0.0]

        def clock():
            now[0] += 360                                      # each look at the clock: a 6-minute round
            return now[0]
        with self.assertRaises(subs.SubsError):
            subs._gemini_ask("k", "p", '["1: a"]', Gemini(*["TimeoutError"] * 9), subs.GEMINI_MODELS,
                             1, wait=self.waited.append, clock=clock)
        self.assertEqual([], self.waited)

    def test_the_episode_translation_says_it_is_waiting(self):
        """machine_translate passes its status on: the Library's dialog shows the wait."""
        import tempfile
        from tests.test_torrent import make_mkv
        tmp = tempfile.mkdtemp(prefix="aed_gemini_")
        self.addCleanup(__import__("shutil").rmtree, tmp, True)
        video = os.path.join(tmp, "Show Ep1.mkv")
        make_mkv(video)
        gemini = Gemini("HTTP 503", "HTTP 503", "HTTP 503")
        from unittest import mock
        with mock.patch.object(subs.time, "sleep") as sleep:
            path, engine = subs.machine_translate(video, gemini, gemini_key="k", status=self.said.append)
        self.assertEqual("gemini", engine)
        sleep.assert_called_once_with(subs.GEMINI_RETRY_WAITS[0])
        self.assertTrue(any("trying again" in s for s in self.said))


if __name__ == "__main__":
    unittest.main()
