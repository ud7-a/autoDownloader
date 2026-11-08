"""Openings and endings from AniSkip while a folder has fewer than three
episodes (utils/aniskip.py), and the audio detection taking over at three.

Run with: py -m unittest discover -s tests
"""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")

from utils import aniskip, skip_times  # noqa: E402

LENGTH = 1420.0


def answer(op=(90.0, 180.0), ed=(1300.0, 1390.0), length=LENGTH, found=True):
    results = []
    if op:
        results.append({"interval": {"startTime": op[0], "endTime": op[1]}, "skipType": "op",
                        "skipId": "a", "episodeLength": length})
    if ed:
        results.append({"interval": {"startTime": ed[0], "endTime": ed[1]}, "skipType": "ed",
                        "skipId": "b", "episodeLength": length})
    return {"found": found and bool(results), "results": results}


class PickTimesTests(unittest.TestCase):
    def test_times_for_a_release_of_the_same_length(self):
        self.assertEqual({"op": [90.0, 180.0], "ed": [1300.0, 1390.0]},
                         aniskip.pick_times(answer(length=LENGTH + 2), LENGTH))

    def test_a_different_cut_is_not_used(self):
        # A logo cut in front shifts every time: nothing beats skipping part of it.
        self.assertEqual({"op": None, "ed": None},
                         aniskip.pick_times(answer(length=LENGTH + 10), LENGTH))

    def test_the_closest_length_wins_and_odd_segments_are_dropped(self):
        a = answer(op=(10.0, 100.0), ed=None, length=LENGTH + 2.5)
        a["results"] += answer(op=(12.0, 102.0), ed=None, length=LENGTH - 0.5)["results"]
        a["results"] += answer(op=(0.0, 5.0), ed=None, length=LENGTH)["results"]         # too short
        a["results"] += [{"skipType": "recap", "interval": {"startTime": 0, "endTime": 60},
                          "episodeLength": LENGTH}, {"skipType": "op"}]                  # other / broken
        self.assertEqual([12.0, 102.0], aniskip.pick_times(a, LENGTH)["op"])

    def test_nothing_found_or_unknown_length(self):
        self.assertEqual({"op": None, "ed": None}, aniskip.pick_times({"found": False}, LENGTH))
        self.assertEqual({"op": None, "ed": None}, aniskip.pick_times(answer(), 0))
        self.assertEqual({"op": None, "ed": None}, aniskip.pick_times(None, LENGTH))


class GetTests(unittest.TestCase):
    def test_asks_for_openings_and_endings_by_mal_id_and_episode(self):
        seen = []

        def urlopen(req, timeout):
            seen.append((req.full_url, req.get_header("User-agent")))
            return io.BytesIO(json.dumps(answer()).encode())
        with mock.patch("urllib.request.urlopen", urlopen):
            self.assertTrue(aniskip.get(52991, 5)["found"])
        url, agent = seen[0]
        self.assertTrue(url.startswith("https://api.aniskip.com/v2/skip-times/52991/5?"))
        self.assertIn("types[]=op", url)
        self.assertIn("types[]=ed", url)
        self.assertIn("AutoEpisodesDownloader", agent)

    def test_404_is_none_found_and_other_failures_raise(self):
        def http(code):
            def urlopen(req, timeout):
                raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO(b"{}"))
            return urlopen
        with mock.patch("urllib.request.urlopen", http(404)):
            self.assertFalse(aniskip.get(1, 1)["found"])
        for failure in (http(500), mock.Mock(side_effect=urllib.error.URLError("offline")),
                        mock.Mock(return_value=io.BytesIO(b"not json"))):
            with mock.patch("urllib.request.urlopen", failure):
                with self.assertRaises(aniskip.AniSkipError):
                    aniskip.get(1, 1)


class SeasonEpisodeTests(unittest.TestCase):
    def test_numbers(self):
        part = {"first_ep": 1}
        self.assertEqual(5, aniskip.season_episode(5, part, 12))
        self.assertEqual(5, aniskip.season_episode(5, part, None))          # count unknown
        # A site counting on across seasons: season 2 listed from Ep 13.
        self.assertEqual(1, aniskip.season_episode(13, {"first_ep": 13}, 12))
        self.assertEqual(12, aniskip.season_episode(24, {"first_ep": 13}, 12))
        self.assertIsNone(aniskip.season_episode(30, {"first_ep": 13}, 12))   # fits neither
        self.assertIsNone(aniskip.season_episode(13, part, 12))


def media(i, mal, title, sequel=None, episodes=12):
    edges = [{"relationType": "SEQUEL",
              "node": {"type": "ANIME", "format": "TV", "id": sequel, "startDate": {"year": 2026}}}
             ] if sequel else []
    return {"id": i, "idMal": mal, "format": "TV", "title": {"romaji": title}, "episodes": episodes,
            "relations": {"edges": edges}}


class FindMalIdTests(unittest.TestCase):
    URL = "https://site/anime/show"

    def fetch(self, *found):
        calls = []
        entries = {10: media(10, 100, "Show", sequel=11), 11: media(11, 200, "Show 2nd Season", None, 13)}

        def fetch(query, variables):
            calls.append(variables)
            if "search" in variables:
                return {"Page": {"media": list(found)}}
            return {"Media": entries.get(variables["id"])}
        return fetch, calls

    def find(self, part, shows, fetch, title="Show"):
        return aniskip.find_mal_id({"url": self.URL, "title": title}, part, fetch=fetch, gap=0,
                                   shows=shows)

    def test_follows_the_news_match_to_this_season(self):
        fetch, calls = self.fetch()
        shows = {self.URL: {"anilist_id": 10}}
        self.assertEqual((100, 12), self.find({"profile": "Show"}, shows, fetch))
        self.assertEqual((200, 13), self.find({"profile": "Show 2nd Season"}, shows, fetch))
        self.assertEqual((200, 13), self.find({"label": "Season 2", "profile": "x"}, shows, fetch))
        self.assertFalse(any("search" in c for c in calls))                 # matched already

    def test_searches_anilist_when_news_has_no_match(self):
        fetch, calls = self.fetch(media(10, 100, "Show", sequel=11))
        self.assertEqual((200, 13), self.find({"profile": "Show 2nd Season"}, {}, fetch))
        self.assertEqual("show", calls[0]["search"])

    def test_no_match_no_such_season_or_no_mal_id(self):
        fetch, _calls = self.fetch()                                        # search finds nothing
        self.assertEqual((None, None), self.find({}, {}, fetch))
        shows = {self.URL: {"anilist_id": 10}}
        self.assertEqual((None, None), self.find({"profile": "Show Season 3"}, shows, fetch))
        shows = {self.URL: {"anilist_id": 11}}                            # matched to season 2
        self.assertEqual((None, None), self.find({"profile": "Show"}, shows, fetch))
        no_mal = lambda q, v: {"Media": media(10, None, "Show")}           # noqa: E731
        self.assertEqual((None, None), self.find({}, {self.URL: {"anilist_id": 10}}, no_mal))


class Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aed_aniskip_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.folder = os.path.join(self.tmp, "Show")
        os.makedirs(self.folder)

    def episode(self, n, size=None):
        path = os.path.join(self.folder, f"Show Ep{n}.mp4")
        with open(path, "wb") as f:
            f.write(b"\0" * (size or 1000 + n))
        return path


class LibraryPartTests(Folder):
    def test_the_library_season_that_downloads_into_the_folder(self):
        from utils import watch_later as wl
        with mock.patch.object(wl, "FILE", os.path.join(self.tmp, "watch_later.json")):
            data = wl._load()
            data["entries"].append({"url": "u", "title": "Show", "parts": [
                {"profile": "Other"}, {"profile": "Show", "label": "Season 2"}]})
            wl._save(data)
            entry, part = aniskip.library_part(self.folder)
            self.assertEqual(("u", "Season 2"), (entry["url"], part["label"]))
            self.assertEqual((None, None), aniskip.library_part(os.path.join(self.tmp, "Nope")))


class FillFolderTests(Folder):
    ENTRY = ({"url": "u", "title": "Show"}, {"profile": "Show", "first_ep": 1})

    def setUp(self):
        super().setUp()
        p = mock.patch.object(aniskip, "library_part", return_value=self.ENTRY)
        p.start()
        self.addCleanup(p.stop)
        self.now = 1_000_000.0
        self.asked, self.finds = [], 0
        self.answers = {1: answer(), 2: answer(op=None)}

    def find(self, entry, part):
        self.finds += 1
        return 100, 12

    def answer(self, mal, ep):
        self.asked.append((mal, ep))
        return self.answers.get(ep, {"found": False})

    def fill(self, **kw):
        kw.setdefault("answer", self.answer)
        return aniskip.fill_folder(self.folder, find=kw.pop("find", self.find),
                                   duration=lambda p: LENGTH, now=lambda: self.now, gap=0, **kw)

    def saved(self):
        return skip_times.read_skip_file(self.folder)

    def test_fills_the_episodes_and_keeps_what_it_found(self):
        self.episode(1)
        self.episode(2)
        self.assertEqual(2, self.fill())
        eps = self.saved()["episodes"]
        self.assertEqual([90.0, 180.0], eps["Show Ep1.mp4"]["op"])
        self.assertEqual("aniskip", eps["Show Ep1.mp4"]["source"])
        self.assertIsNone(eps["Show Ep2.mp4"]["op"])
        self.assertEqual([1300.0, 1390.0], eps["Show Ep2.mp4"]["ed"])
        self.assertEqual({"mal_id": 100, "episodes": 12, "checked_at": self.now}, self.saved()["aniskip"])
        self.assertEqual((1, 2), skip_times.skip_counts(self.folder))
        # The next visit asks nothing: Ep 1 is done, Ep 2 was asked today.
        self.asked.clear()
        self.assertEqual(0, self.fill())
        self.assertEqual([], self.asked)
        # A day later, Ep 2 is asked again (submissions come in after airing) ...
        self.now += aniskip.RETRY_SECONDS
        self.answers[2] = answer()
        self.assertEqual(1, self.fill())
        self.assertEqual([(100, 2)], self.asked)
        self.assertEqual([90.0, 180.0], self.saved()["episodes"]["Show Ep2.mp4"]["op"])
        self.assertEqual(1, self.finds)                                    # the id was kept

    def test_gives_up_after_two_weeks_unless_asked_by_hand(self):
        self.episode(1)
        self.answers = {}
        self.fill()
        for _ in range(15):
            self.now += aniskip.RETRY_SECONDS
            self.fill()
        self.asked.clear()
        self.now += aniskip.RETRY_SECONDS
        self.assertEqual(0, self.fill())
        self.assertEqual([], self.asked)
        self.assertEqual(1, self.fill(force=True))                          # Library menu

    def test_a_replaced_file_is_asked_again(self):
        self.episode(1)
        self.fill()
        self.episode(1, size=5000)
        self.asked.clear()
        self.fill()
        self.assertEqual([(100, 1)], self.asked)

    def test_times_from_the_audio_are_never_replaced(self):
        path = self.episode(1)
        entry = dict(skip_times.stamp(path), op=None, ed=None, source="audio")
        with open(os.path.join(self.folder, skip_times.SKIP_FILE), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "episodes": {"Show Ep1.mp4": entry}}, f)
        self.assertEqual(0, self.fill(force=True))
        self.assertEqual([], self.asked)

    def test_offline_saves_nothing_for_that_episode(self):
        self.episode(1)
        self.episode(2)
        boom = mock.Mock(side_effect=aniskip.AniSkipError("offline"))
        self.assertEqual(-1, self.fill(answer=boom))
        self.assertEqual({}, self.saved().get("episodes"))
        self.assertEqual(2, self.fill())                                    # asked next time

    def test_anilist_unreachable_or_no_match(self):
        from utils.anime_news import NewsError
        self.episode(1)
        self.assertEqual(-1, self.fill(find=mock.Mock(side_effect=NewsError("down"))))
        self.assertEqual({}, self.saved())                                  # not saved
        self.assertEqual(0, self.fill(find=lambda e, p: (None, None)))
        self.assertEqual([], self.asked)
        self.assertEqual(None, self.saved()["aniskip"]["mal_id"])
        # "No match" is kept a week, then AniList is asked again.
        self.now += aniskip.MAL_MISSING_SECONDS
        self.fill()
        self.assertEqual([(100, 1)], self.asked)

    def test_a_folder_outside_the_library_is_not_looked_up(self):
        self.episode(1)
        with mock.patch.object(aniskip, "library_part", return_value=(None, None)):
            self.assertEqual(0, self.fill())
        self.assertEqual(0, self.finds)
        self.assertFalse(os.path.exists(os.path.join(self.folder, skip_times.SKIP_FILE)))

    def test_status_line_with_fewer_than_three_episodes(self):
        self.episode(1)
        self.episode(2)
        self.assertIn("needs 3 episodes", skip_times.skip_status(self.folder))
        self.answers = {}
        self.fill()
        self.assertIn("AniSkip has no times", skip_times.skip_status(self.folder))
        self.answers = {1: answer()}
        self.fill(force=True)
        line = skip_times.skip_status(self.folder)
        self.assertIn("ready for Ep 1, with times from AniSkip", line)
        self.assertIn("once there are 3 episodes (2 so far)", line)


class AudioTakesOverTests(Folder):
    def test_three_episodes_replace_aniskip_times_and_keep_its_cache(self):
        from utils import intro_detect
        paths = [self.episode(n) for n in (1, 2, 3)]
        eps = {os.path.basename(p): dict(skip_times.stamp(p), op=[1.0, 91.0], ed=None, source="aniskip")
               for p in paths[:2]}
        cache = {"mal_id": 100, "episodes": 12, "checked_at": 1}
        with open(os.path.join(self.folder, skip_times.SKIP_FILE), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "episodes": eps, "aniskip": cache}, f)
        found = {p: {"op": [5.0, 95.0], "ed": None} for p in paths}
        with mock.patch.object(intro_detect, "fingerprint", return_value=None), \
                mock.patch.object(intro_detect, "detect", return_value=found):
            self.assertEqual(3, intro_detect.detect_folder(
                self.folder, decoder=lambda p, s, n: None, duration=lambda p: 1420.0))
        data = skip_times.read_skip_file(self.folder)
        for p in paths:
            entry = data["episodes"][os.path.basename(p)]
            self.assertEqual(([5.0, 95.0], "audio"), (entry["op"], entry["source"]))
        self.assertEqual(cache, data["aniskip"])


class QueueTests(unittest.TestCase):
    def test_aniskip_fills_in_only_when_the_audio_couldnt_run(self):
        import threading
        from utils import intro_detect
        tmp = tempfile.mkdtemp(prefix="aed_aniskipq_")
        self.addCleanup(shutil.rmtree, tmp, True)
        folders = [os.path.join(tmp, n) for n in ("few", "many")]
        for f in folders:
            os.makedirs(f)
        results = {folders[0]: -1, folders[1]: 3}
        filled, done = [], threading.Event()

        def detect(folder, force=False, should_stop=None):
            if folder == folders[1]:
                done.set()
            return results[folder]
        with mock.patch.object(intro_detect, "detect_folder", side_effect=detect), \
                mock.patch.object(aniskip, "fill_folder",
                                  side_effect=lambda f, force=False, should_stop=None: filled.append((f, force))):
            skip_times.queue_folder(folders[0], force=True)
            skip_times.queue_folder(folders[1])
            self.assertTrue(done.wait(10))
            for _ in range(100):
                if skip_times._worker is None:
                    break
                threading.Event().wait(0.05)
        self.assertEqual([(folders[0], True)], filled)


if __name__ == "__main__":
    unittest.main()
