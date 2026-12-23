"""Finished shows with thinly seeded episodes: season packs on Nyaa
(core/packs.py), the ranking that prefers well-seeded releases, Kitsu's other
names, Arabic subtitles borrowed from other releases (core/animetosho.py), and
the engine's extra trackers and switch away from a crawling download.

Run with: py -m unittest discover -s tests
"""

import itertools
import json
import lzma
import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")

from core import animetosho, packs, seadex, torrent, torrentio  # noqa: E402

KAGUYA = ["Kaguya-sama wa Kokurasetai", "Kaguya-sama: Love is War",
          "Kaguya-sama wa Kokurasetai: Tensai-tachi no Renai Zunousen"]


def bencode(v):
    if isinstance(v, int):
        return b"i%de" % v
    if isinstance(v, str):
        v = v.encode()
    if isinstance(v, bytes):
        return b"%d:%s" % (len(v), v)
    if isinstance(v, list):
        return b"l" + b"".join(bencode(x) for x in v) + b"e"
    return b"d" + b"".join(bencode(k) + bencode(v[k]) for k in sorted(v)) + b"e"


def rss(*items):
    """A Nyaa RSS feed: items are (title, seeders, id)."""
    body = "".join(
        f"<item><title>{t}</title><link>https://nyaa.si/download/{i}.torrent</link>"
        f"<guid isPermaLink=\"true\">https://nyaa.si/view/{i}</guid>"
        f"<nyaa:seeders>{s}</nyaa:seeders><nyaa:infoHash>{i:040x}</nyaa:infoHash>"
        f"<nyaa:categoryId>1_2</nyaa:categoryId><nyaa:size>12 GiB</nyaa:size></item>" for t, s, i in items)
    return (f'<rss xmlns:nyaa="https://nyaa.si/xmlns/nyaa" version="2.0"><channel>{body}'
            "</channel></rss>").encode()


def torrent_of(*paths):
    return bencode({"info": {"name": "Pack", "files": [{"path": list(p), "length": 1000 + n}
                                                       for n, p in enumerate(paths)]}})


class PackTitleTests(unittest.TestCase):
    def test_the_seasons_a_title_names(self):
        for title, want in (("Show (S01+S02+S03+OVA+PV) [BD]", {1, 2, 3}),
                            ("Show (Season 1+2+Movie+OVA)", {1, 2}),
                            ("Show S01-S03 [1080p]", {1, 2, 3}),
                            ("Show (2022) (Season 2 | Part 02) [1080p]", {2}),
                            ("Show 2nd Season [BD]", {2}),
                            ("Show [BD 1080p x265 10bit]", set()),
                            ("Mob Psycho 100 [BD]", set())):
            self.assertEqual(want, packs.seasons_in(title), title)

    def test_a_pack_must_be_the_show_and_hold_the_season(self):
        self.assertEqual("multi", packs.covers(
            "[Anime Time] Kaguya Sama - Love Is War (S01+S02+S03+OVA+PV) [BD][1080p]", KAGUYA, 1))
        mtbb = "[MTBB] Kaguya-sama: Love is War S1 (BD 1080p) | Kaguya-sama wa Kokurasetai"
        self.assertEqual("single", packs.covers(mtbb, KAGUYA, 1))
        self.assertIsNone(packs.covers(mtbb, KAGUYA, 2))
        # A season numbered after the name, not in season words: season 3.
        ultra = "[Ñ] Kaguya-sama wa Kokurasetai - Tensai-tachi no Renai Zunousen 3 -Ultra Romantic- [BD 1080p]"
        self.assertIsNone(packs.covers(ultra, KAGUYA, 1))
        self.assertEqual("single", packs.covers(ultra, KAGUYA, 3))
        # The films and another show are never the show.
        self.assertIsNone(packs.covers("[X] Kaguya-sama wa Kokurasetai - Otona e no Kaidan [1080p]", KAGUYA, 1))
        self.assertIsNone(packs.covers("[Y] Princess Principal - Crown Handler (Movies)", ["Princess Principal"], 1))
        self.assertIsNone(packs.covers("[Z] One Piece (001-100)", KAGUYA, 1))

    def test_episode_ranges(self):
        self.assertTrue(packs.in_range("[HorribleSubs] Show (01-12) [1080p] (Batch)", 5))
        self.assertFalse(packs.in_range("[HorribleSubs] Show (01-12) [1080p] (Batch)", 13))
        self.assertTrue(packs.in_range("[Erai-raws] Show - 01 ~ 13 [1080p]", 13))
        self.assertFalse(packs.in_range("[Erai-raws] Show S2 - 13 ~ 24 [1080p]", 1))
        self.assertTrue(packs.in_range("[DB] Show [BD 1920x1080 x265-Group]", 5))        # no range given

    def test_what_counts_as_a_pack(self):
        self.assertTrue(packs.is_pack("[SubsPlease] Show (01-12) (1080p) [Batch]"))
        self.assertTrue(packs.is_pack("[MTBB] Show S1 (BD 1080p)"))
        self.assertFalse(packs.is_pack("[SubsPlease] Show - 05 (1080p) [ABCD].mkv"))

    def test_resolution_in_any_spelling(self):
        self.assertEqual(["1080p", "1080p", "720p", ""],
                         [packs.resolution(t) for t in ("[DB] Show [BD1080p]", "Show [1920x1080]",
                                                        "Show (720p)", "Show [BD]")])


class PackFileTests(unittest.TestCase):
    def test_episode_numbers_in_file_names(self):
        for name, ep in (("S01E05-Kaguya Wants to Handle It [6EFA1683].mkv", 5),
                         ("Kaguya-sama.Love.Is.War.S01E05.1080p.CR.WEB-DL.mkv", 5),
                         ("[MTBB] Kaguya-sama ~Love is War~ - 05v2 (BD 1080p) [35EE32C0].mkv", 5),
                         ("(Project_Angel)_Kotoura-san_-_05_(BD_1080p).mkv", 5),
                         ("[Hatsuyuki]_Kotoura-san_-_05_[BD][1920x1080][D174CBEC].mkv", 5),
                         ("[DB]Tsuredure Children_-_05_(Dual Audio_10bit_BD1080p_x265).mkv", 5),
                         ("[Erai-raws] One Piece - 1150 [1080p].mkv", 1150)):
            self.assertEqual(ep, packs.file_episode(name)[1], name)
        self.assertEqual((1, 5), packs.file_episode("Show.S01E05.1080p.mkv"))

    def test_a_pack_of_several_seasons_needs_the_files_season(self):
        """[Anime Time]'s S01+S02+S03 pack: season 1 sits in a folder named just
        after the show, beside "... Season 02"."""
        files = [(0, ["[AT] Kaguya Sama - Love Is War Season 02", "[AT] Kaguya Sama - Love Is War Season 2 - 05.mkv"], 1),
                 (1, ["[Anime Time] Kaguya Sama - Love Is War", "[Anime Time] Kaguya Sama - Love Is War - 05.mkv"], 1),
                 (2, ["[Anime Time] Kaguya Sama - Love Is War", "Extras", "Kaguya - 05.mkv"], 1),
                 (3, ["[AT] Kaguya Sama - Love Is War Season 3 PV.mkv"], 1)]
        self.assertEqual(1, packs.episode_file(files, 1, 5, multi=True, names=KAGUYA)[0])
        self.assertEqual(0, packs.episode_file(files, 2, 5, multi=True, names=KAGUYA)[0])
        self.assertIsNone(packs.episode_file(files, 3, 5, multi=True, names=KAGUYA))
        self.assertIsNone(packs.episode_file(files, 1, 5, multi=True))     # never guessed

    def test_specials_and_other_seasons_are_not_the_episode(self):
        files = [(0, ["Specials", "Show - 05.mkv"], 1), (1, ["Show - OVA 05.mkv"], 1),
                 (2, ["Show - NCOP 05.mkv"], 1), (3, ["Show S02E05.mkv"], 1),
                 (4, ["Show - 05.ass"], 1), (5, ["Show - 05 [BD].mkv"], 1)]
        self.assertEqual(5, packs.episode_file(files, 1, 5)[0])
        self.assertEqual(3, packs.episode_file(files, 2, 5)[0])


class PackSearchTests(unittest.TestCase):
    PACK = "[MTBB] Show S1 (BD 1080p)"

    def fake(self, torrents, feed=None):
        calls = []

        def get(url, timeout=None):
            calls.append(url)
            if "kitsu" in url:
                raise torrent.TorrentError("Kitsu couldn't be reached")        # its names are a bonus
            if "page=rss" in url:
                return feed if feed is not None else rss(
                    (self.PACK, 50, 1), ("[HorribleSubs] Show - 05 [1080p].mkv", 6, 2),
                    ("[Dead] Show (01-12) [Batch]", 0, 3), ("[X] Other Show (01-12) [Batch]", 90, 4))
            if url in torrents:
                return torrents[url]
            raise torrent.TorrentError("Nyaa couldn't be reached")
        return get, calls

    def test_the_episodes_file_in_a_season_pack(self):
        data = torrent_of(["Show - 04 (BD 1080p).mkv"], ["Show - 05 (BD 1080p).mkv"], ["Extras", "NCOP.mkv"])
        get, calls = self.fake({"https://nyaa.si/download/1.torrent": data})
        before = dict(packs._SHOWS)
        [r] = packs.releases(["Show"], 1, 5, get, gap=0)
        self.assertEqual(("Show - 05 (BD 1080p).mkv", 1, "pack", self.PACK, 50, "1080p", "MTBB"),
                         (r["filename"], r["file_index"], r["source"], r["pack"], r["seeders"], r["res"],
                          r["group"]))
        self.assertTrue(any("s=seeders" in c for c in calls))                # most seeded first
        self.assertNotIn("https://nyaa.si/download/3.torrent", calls)          # nobody seeds it
        self.assertNotIn("https://nyaa.si/download/4.torrent", calls)          # another show
        self.assertEqual([], packs.releases(["Show"], 1, 13, get, gap=0))      # not in the pack
        self.assertEqual(before, packs._SHOWS)                                 # a test's answers aren't kept

    def test_an_unreadable_pack_is_skipped(self):
        get, _calls = self.fake({})
        self.assertEqual([], packs.releases(["Show"], 1, 5, get, gap=0))
        get, _calls = self.fake({}, feed=b"<html>busy</html>")
        self.assertEqual([], packs.releases(["Show"], 1, 5, get, gap=0))


class RankingTests(unittest.TestCase):
    def rel(self, group, seeders, **kw):
        r = {"group": group, "name": "Show", "season": 1, "ep": 5, "res": "1080p", "codec": "", "seeders": seeders,
             "cat": "1_2", "hash": group.lower() * 4, "multisub": False, "arabic_title": False}
        r.update(kw)
        return r

    def test_a_season_pack_beats_an_old_single_episode(self):
        old = self.rel("HorribleSubs", 6)
        pack = self.rel("Anime Time", 143, source="pack")
        self.assertEqual("Anime Time", torrent.candidates([old, pack], ["Show"], 1, 5)[0]["group"])
        picked = torrent.candidates([old, pack], ["Show"], 1, 5, prefer={"group": "HorribleSubs", "res": "1080p"})
        self.assertEqual("HorribleSubs", picked[0]["group"])                   # picked by hand: kept

    def test_trust_gives_way_only_to_thin_seeding(self):
        erai = self.rel("Erai-raws", 12)
        pack = self.rel("neoDESU", 55, source="pack")
        self.assertEqual("neoDESU", torrent.candidates([erai, pack], ["Show"], 1, 5)[0]["group"])
        weekly = [self.rel("SubsPlease", 1000), self.rel("Erai-raws", 300)]   # a weekly episode: as before
        self.assertEqual("Erai-raws", torrent.candidates(weekly, ["Show"], 1, 5)[0]["group"])
        self.assertTrue(torrent.weak(self.rel("A", 4), 4))                    # under 5: always thin
        self.assertFalse(torrent.weak(self.rel("A", 12), 40))                 # not 4x fewer
        self.assertFalse(torrent.weak(self.rel("A", 10, source="seadex", seadex="best"), 500))

    def test_a_thin_arabic_release_doesnt_beat_a_seeded_pack(self):
        """Its Arabic is borrowed after the download instead (core/animetosho.py)."""
        arabic = self.rel("Erai-raws", 3, arabic_title=True)
        pack = self.rel("Anime Time", 140, source="pack")
        with mock.patch.object(torrent, "_all_releases", return_value=[arabic, pack]):
            got = torrent.find_release(["Show"], 1, 5, get=None, gap=0)
        self.assertEqual(("Anime Time", False), (got["group"], got["arabic"]))
        seeded = self.rel("Erai-raws", 120, arabic_title=True)
        with mock.patch.object(torrent, "_all_releases", return_value=[seeded, pack]):
            self.assertEqual("Erai-raws", torrent.find_release(["Show"], 1, 5, get=None, gap=0)["group"])


def kitsu_item(kid, canonical, date, subtype="TV", **titles):
    return {"id": kid, "attributes": {"subtype": subtype, "canonicalTitle": canonical, "startDate": date,
                                      "titles": titles, "abbreviatedTitles": []}}


class KitsuNamesTests(unittest.TestCase):
    def setUp(self):
        for cache in (torrentio._IDS, torrentio._TITLES, seadex._ANIDB):
            cache.clear()
            self.addCleanup(cache.clear)

    def get(self, items):
        return lambda url, timeout=None: json.dumps({"data": items}).encode()

    def test_a_longer_title_starting_with_the_name_is_the_first_season(self):
        items = [kitsu_item("3", "Kaguya-sama wa Kokurasetai: Ultra Romantic", "2022-04-09",
                            en="Kaguya-sama: Love Is War - Ultra Romantic"),
                 kitsu_item("1", "Kaguya-sama wa Kokurasetai: Tensai-tachi no Renai Zunousen", "2019-01-12",
                            en="Kaguya-sama: Love Is War", ja_jp="かぐや様は告らせたい")]
        get = self.get(items)
        self.assertEqual("1", torrentio.kitsu_id(["Kaguya-sama wa Kokurasetai"], 1, get))
        names = torrentio.kitsu_names(["Kaguya-sama wa Kokurasetai"], 1, get)
        self.assertIn("Kaguya-sama: Love Is War", names)
        self.assertNotIn("かぐや様は告らせたい", names)                          # Nyaa names are Latin

    def test_a_short_name_never_matches_by_its_start(self):
        get = self.get([kitsu_item("1", "Kaguya-sama wa Kokurasetai: Tensai-tachi", "2019-01-12")])
        self.assertIsNone(torrentio.kitsu_id(["Kaguya"], 1, get))


class BorrowedArabicTests(unittest.TestCase):
    ASS = "[Events]\nDialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,مرحبا\n"

    def setUp(self):
        for cache in (torrentio._IDS, torrentio._TITLES, seadex._ANIDB):
            cache.clear()
            self.addCleanup(cache.clear)

    def fake(self, anidb=True):
        files = {"files": [
            {"filename": "[Erai-raws] Kaguya - 05 [1080p].mkv", "size": 9, "attachments": [
                {"type": "subtitle", "info": {"language_code": "eng", "format": "ASS"}, "url": "https://s/eng.xz"},
                {"type": "subtitle", "info": {"language_code": "ara", "format": "ASS"}, "url": "https://s/ara.xz"}]},
            {"filename": "[Erai-raws] Kaguya - 06 [1080p].mkv", "size": 9, "attachments": []}]}
        shows = [{"id": 9, "title": "[Erai-raws] Kaguya - 01 ~ 12 [1080p][BATCH][Multiple Subtitle] [ENG][ARA]"},
                 {"id": 8, "title": "[BlackRabbit] Kaguya-sama - Love Is War - S01 [Bluray-1080p]"}]
        calls = []

        def get(url, timeout=None):
            calls.append(url)
            if "kitsu.io/api/edge/anime?" in url:
                return json.dumps({"data": [kitsu_item("41373", "Kaguya-sama wa Kokurasetai", "2019-01-12")]}).encode()
            if "/mappings" in url:
                data = [{"attributes": {"externalSite": "anidb", "externalId": "14111"}}] if anidb else []
                return json.dumps({"data": data}).encode()
            if "aid=14111" in url:
                return json.dumps(shows).encode()
            if "q=" in url:
                return json.dumps([dict(shows[0], title="[Erai-raws] Kaguya-sama wa Kokurasetai - 01 ~ 12 "
                                                        "[1080p][BATCH][ENG][ARA]"),
                                   {"id": 5, "title": "[Erai-raws] One Piece - 01 ~ 12 [ARA]"}]).encode()
            if "show=torrent&id=9" in url:
                return json.dumps(files).encode()
            if url == "https://s/ara.xz":
                return lzma.compress(self.ASS.encode("utf-8"))
            raise torrent.TorrentError("unexpected " + url)
        return get, calls

    def test_the_arabic_track_of_another_release(self):
        get, calls = self.fake()
        self.assertEqual([(self.ASS, ".ass")], animetosho.arabic_subtitles(["Kaguya-sama wa Kokurasetai"], 1, 5, get))
        self.assertFalse(any("id=8" in c for c in calls))                      # says no subtitles: not read
        self.assertNotIn("https://s/eng.xz", calls)
        self.assertEqual([], animetosho.arabic_subtitles(["Kaguya-sama wa Kokurasetai"], 1, 6, get))

    def test_without_an_anidb_id_the_show_is_searched_by_name(self):
        get, calls = self.fake(anidb=False)
        self.assertEqual([(self.ASS, ".ass")], animetosho.arabic_subtitles(["Kaguya-sama wa Kokurasetai"], 1, 5, get))
        self.assertTrue(any("q=" in c for c in calls))
        self.assertFalse(any("id=5" in c for c in calls))                      # One Piece: not the show

    def test_the_release_seen_with_arabic_is_asked_for_by_hash_first(self):
        """A release picked without Arabic: the one the list showed with it lends
        its track, looked up by info hash; one AnimeTosho doesn't know (404) is
        skipped, and a release read by hash isn't read again in the search."""
        get, calls = self.fake()
        files = {"id": 9, "files": [
            {"filename": "[Erai-raws] Kaguya - 05 [1080p].mkv", "size": 9, "attachments": [
                {"type": "subtitle", "info": {"language_code": "ara", "format": "ASS"}, "url": "https://s/ara.xz"}]}]}

        def by_hash(url, timeout=None):
            if "btih=" + "aa" * 20 in url:
                calls.append(url)
                raise torrent.TorrentError("HTTP 404")
            if "btih=" + "bb" * 20 in url:
                calls.append(url)
                return json.dumps(files).encode()
            return get(url, timeout)
        donors = [("AA" * 20, "[Gone] Kaguya - 05 [ARA]"),
                  ("bb" * 20, "[Erai-raws] Kaguya - 01 ~ 12 [1080p][BATCH][ENG][ARA]")]
        got = animetosho.arabic_subtitles(["Kaguya-sama wa Kokurasetai"], 1, 5, by_hash, donors=donors)
        self.assertEqual([(self.ASS, ".ass")], got)
        asked = list(dict.fromkeys(c.split("&")[-1] for c in calls if "btih=" in c))   # (both mirrors on a 404)
        self.assertEqual(["btih=" + "aa" * 20, "btih=" + "bb" * 20], asked)
        self.assertFalse(any("show=torrent&id=9" in c for c in calls))          # not read twice

    def test_a_single_files_tracks_listed_on_the_release(self):
        """AnimeTosho's answer for a release of one file lists its tracks on the
        release, not the file (Erai-raws' Black Clover S2 12, 2026-12-19: Gemini
        translated though CR_Arabic was there). A pack's stay on each file."""
        ara = {"type": "subtitle", "info": {"language_code": "ara", "format": "ASS"}, "url": "https://s/ara.xz"}
        eng = {"type": "subtitle", "info": {"language_code": "eng", "format": "ASS"}, "url": "https://s/eng.xz"}
        answers = {
            "id=1": {"id": 1, "primary_file_id": 11, "attachments": [eng, ara],
                     "files": [{"id": 11, "filename": "[Erai-raws] Kaguya - 05 [1080p][MultiSub].mkv"}]},
            "id=2": {"id": 2, "attachments": [ara],                  # no primary named: its only video
                     "files": [{"id": 21, "filename": "Kaguya.S01E05.1080p-VARYG.mkv"},
                               {"id": 22, "filename": "info.nfo"}]},
            "id=3": {"id": 3, "attachments": [ara],                  # two videos, none primary: whose?
                     "files": [{"id": 31, "filename": "a - 05.mkv"}, {"id": 32, "filename": "a - 06.mkv"}]},
            "id=4": {"id": 4, "attachments": [eng],                  # a pack's own, per file, win
                     "files": [{"id": 41, "filename": "a - 05.mkv", "attachments": [ara]}]}}

        def get(url, timeout=None):
            return json.dumps(answers[url.split("&")[-1]]).encode()
        tracks = lambda q: [animetosho.arabic_tracks(f) for f in animetosho._release_files(q, get)[1]]  # noqa: E731
        self.assertEqual([[("https://s/ara.xz", ".ass")]], tracks("id=1"))
        self.assertEqual([[("https://s/ara.xz", ".ass")], []], tracks("id=2"))
        self.assertEqual([[], []], tracks("id=3"))
        self.assertEqual([[("https://s/ara.xz", ".ass")]], tracks("id=4"))
        self.assertTrue(animetosho._extracted(animetosho._release_files("id=1", get)[1]))

    def test_answers_are_reused_for_an_hour_and_unextracted_ones_never(self):
        """Episodes waiting for Arabic are checked again in the same run: a
        release whose tracks AnimeTosho hasn't pulled out yet isn't kept, and
        anything kept is asked again after FRESH_SECONDS."""
        cache, made = {}, []

        def make(value):
            return lambda: made.append(value) or value
        bare = (1, [{"filename": "a.mkv", "attachments": []}])
        done = (1, [{"filename": "a.mkv", "attachments": [{"type": "subtitle"}]}])
        keep = lambda v: animetosho._extracted(v[1])                       # noqa: E731
        animetosho._cached(cache, "k", make(bare), keep, now=0)
        self.assertEqual(done, animetosho._cached(cache, "k", make(done), keep, now=1))   # asked again
        self.assertEqual(done, animetosho._cached(cache, "k", make(bare), keep, now=2))   # kept
        self.assertEqual(bare, animetosho._cached(cache, "k", make(bare), keep,
                                                  now=1 + animetosho.FRESH_SECONDS))      # stale: asked again
        self.assertEqual([bare, done, bare], made)

    def test_nothing_reachable_is_no_error(self):
        def down(url, timeout=None):
            raise torrent.TorrentError("offline")
        self.assertEqual([], animetosho.arabic_subtitles(["Show"], 1, 5, down))


class EngineTests(unittest.TestCase):
    def test_extra_trackers_are_asked_for_peers(self):
        from core import torrent_engine as te
        cmd = te.aria2_command("x.torrent", "tmp")
        tracker = next(a for a in cmd if a.startswith("--bt-tracker="))
        self.assertIn("http://nyaa.tracker.wf:7777/announce", tracker)
        self.assertIn("udp://tracker.opentrackr.org:1337/announce", tracker)

    def test_when_a_download_counts_as_crawling(self):
        from core import torrent_engine as te
        gib = 1024 ** 3
        self.assertTrue(te.too_slow(10 * 1024 ** 2, gib, 1, 200))         # 50 KB/s: hours to go
        self.assertFalse(te.too_slow(10 * 1024 ** 2, gib, 1, 100))        # too early to judge
        self.assertFalse(te.too_slow(gib // 2 + 1, gib, 60, 200))         # past half: finish it
        self.assertFalse(te.too_slow(gib // 2 - 1, gib, 49, 200))         # 2.5 MB/s: minutes to go
        self.assertTrue(te.too_slow(0, gib, 0, 200))                       # nothing at all

    def test_a_better_seeded_release_is_waiting(self):
        from core import torrent_engine as te
        release = {"seeders": 6}
        self.assertIsNone(te._better_waiting(["Show"], 1, 5, "1080p", None, None, release, ["a", "b", "c"]))
        better = te._better_waiting(["Show"], 1, 5, "1080p", None, None, release, ["a"])
        with mock.patch.object(te.torrent, "find_release", return_value={"seeders": 143}):
            self.assertTrue(better())
        with mock.patch.object(te.torrent, "find_release", return_value={"seeders": 8}):
            self.assertFalse(better())
        with mock.patch.object(te.torrent, "find_release", side_effect=torrent.TorrentError("x")):
            self.assertFalse(better())

    def test_a_crawling_download_stops_for_a_better_release(self):
        from core import selenium_engine as se
        from core import torrent_engine as te
        se.CURRENT_TASK_ID += 1
        task = se.CURRENT_TASK_ID
        se.cancel_event.clear()
        se.pause_event.clear()
        se.ep_pause_events[5] = threading.Event()
        se.ep_cancel_events[5] = threading.Event()
        self.addCleanup(se.ep_pause_events.pop, 5, None)
        self.addCleanup(se.ep_cancel_events.pop, 5, None)
        line = "[#1a2b3c 10MiB/1.0GiB(1%) CN:3 SD:1 DL:50KiB ETA:5h]\n"
        proc = mock.Mock(stdout=iter([line] * 3))
        proc.wait.return_value = 0
        give_up = mock.Mock(return_value=True)
        with mock.patch.object(te.subprocess, "Popen", return_value=proc), \
                mock.patch.object(te.time, "monotonic", side_effect=itertools.chain([0], itertools.repeat(200))):
            self.assertFalse(te.download_torrent(5, "x.torrent", "tmp", task, give_up=give_up))
        give_up.assert_called_once_with()
        proc.kill.assert_called_once_with()
        keep = mock.Mock(return_value=False)                                  # nothing better: carry on
        proc = mock.Mock(stdout=iter([line] * 3))
        proc.wait.return_value = 0
        with mock.patch.object(te.subprocess, "Popen", return_value=proc), \
                mock.patch.object(te.time, "monotonic", side_effect=itertools.chain([0], itertools.repeat(200))):
            self.assertTrue(te.download_torrent(5, "x.torrent", "tmp", task, give_up=keep))
        keep.assert_called_once_with()                                        # asked once, not every line

    def test_a_torrent_that_goes_quiet_partway_is_started_again(self):
        """It was dropped with all it had, for another release, after a minute
        without data: new peers often have the rest."""
        import threading
        from core import selenium_engine as se
        from core import torrent_engine as te
        se.cancel_event.clear()
        se.pause_event.clear()
        se.ep_pause_events[5] = threading.Event()
        se.ep_cancel_events[5] = threading.Event()
        self.addCleanup(se.ep_pause_events.pop, 5, None)
        self.addCleanup(se.ep_cancel_events.pop, 5, None)

        def run(*pcts):
            """One aria2 run that shows these percentages, and ends well at 100."""
            proc = mock.Mock(stdout=iter([f"[#1a2b3c {p}MiB/100MiB({p}%) CN:3 SD:1 DL:2.0MiB]\n" for p in pcts]))
            proc.wait.return_value = 0 if pcts and pcts[-1] == 100 else 7
            return proc

        def download(*runs):
            with mock.patch.object(te.subprocess, "Popen", side_effect=runs) as popen, \
                    mock.patch.object(te, "note_speed"):
                return te.download_torrent(5, "x.torrent", "tmp", se.CURRENT_TASK_ID), popen.call_count
        self.assertEqual((True, 2), download(run(0, 60), run(60, 100)))
        self.assertEqual((False, 2), download(run(0, 60), run(60, 60)))           # nobody has the rest
        self.assertEqual((False, 1), download(run(0, 0)))                         # dead from the start
        self.assertEqual((False, 4), download(*[run(p, p + 10) for p in (0, 10, 20, 30, 40)]))

    def test_speeds_of_the_torrents_downloaded_before(self):
        """From the episodes' files, once: begun when the file was made, done when
        last written. Not one replaced since, or missing."""
        import datetime
        import shutil
        import tempfile
        import time
        from core import torrent_engine as te
        folder = tempfile.mkdtemp(prefix="aed_speeds_")
        self.addCleanup(shutil.rmtree, folder, True)
        os.makedirs(os.path.join(folder, "Show"))
        for ep, seconds in ((1, 20), (2, 40), (4, 3 * 86400)):               # 4: written again days later
            path = os.path.join(folder, "Show", f"Show Ep{ep}.mkv")
            with open(path, "wb") as f:
                f.write(b"x" * 4000)
            os.utime(path, (time.time() + seconds,) * 2)
        now = datetime.datetime.now()
        with mock.patch.dict(te.app_settings, {"torrent_speeds": [], "download_dir": folder}), \
                mock.patch.object(te, "SPEED_MIN_BYTES", 1000), \
                mock.patch("utils.config.save_config") as save, \
                mock.patch("utils.database.recent_torrents", return_value=[("Show", "2-4", now), ("Show", "1", now)]) as past:
            te.learn_speeds()
            old, new = te.app_settings["torrent_speeds"]                     # oldest first
            self.assertAlmostEqual(200, old, delta=20)
            self.assertAlmostEqual(100, new, delta=10)
            te.learn_speeds()
            past.assert_called_once_with()                                   # known now
            save.assert_called_once_with()

    def test_a_finished_torrent_leaves_its_speed(self):
        """Measured on the episode's bytes: not the magnet's description, nor what
        an earlier run (before a pause) had already brought."""
        from core import selenium_engine as se
        from core import torrent_engine as te
        se.CURRENT_TASK_ID += 1
        se.cancel_event.clear()
        se.pause_event.clear()
        se.ep_pause_events[5] = threading.Event()
        se.ep_cancel_events[5] = threading.Event()
        self.addCleanup(se.ep_pause_events.pop, 5, None)
        self.addCleanup(se.ep_cancel_events.pop, 5, None)
        lines = ["[#1a2b3c 16KiB/32KiB(50%) CN:3 SD:1 DL:50KiB]\n",
                 "[#1a2b3c 100MiB/500MiB(20%) CN:3 SD:1 DL:2.0MiB]\n",
                 "[#1a2b3c 500MiB/500MiB(100%) CN:3 SD:1 DL:2.0MiB]\n"]
        clock = itertools.chain([0, 5, 100, 300], itertools.repeat(300))     # start, then one per line
        with mock.patch.dict(te.app_settings, {"torrent_speeds": list(range(1, 9))}), \
                mock.patch("utils.config.save_config") as save, \
                mock.patch.object(te.time, "monotonic", side_effect=clock):
            for code in (1, 0):                                              # a failed one says nothing
                proc = mock.Mock(stdout=iter(lines))
                proc.wait.return_value = code
                if code == 0:
                    te.time.monotonic.side_effect = itertools.chain([0, 5, 100, 300], itertools.repeat(300))
                with mock.patch.object(te.subprocess, "Popen", return_value=proc):
                    self.assertEqual(code == 0, te.download_torrent(5, "x", "tmp", se.CURRENT_TASK_ID))
            self.assertEqual([2, 3, 4, 5, 6, 7, 8, 2 * 1024 ** 2], te.app_settings["torrent_speeds"])
            save.assert_called_once_with()
            te.note_speed(1024 ** 2, 60)                                      # too small to tell
            save.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
