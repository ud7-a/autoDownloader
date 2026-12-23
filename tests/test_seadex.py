"""core/seadex.py: SeaDex's best releases of finished shows, in the Torrent source."""
import json
import os
import unittest
from unittest import mock

from core import seadex, torrent

FILES = [{"name": "NCED 01 (BD Remux 1080p AVC FLAC) [PMR].mkv", "length": 1},
         {"name": "Show - S01E01 (BD Remux 1080p AVC FLAC AAC) [Dual Audio] [PMR].mkv", "length": 3 * 2 ** 30},
         {"name": "Show - S01E02 (BD Remux 1080p AVC FLAC AAC) [Dual Audio] [PMR].mkv", "length": 3 * 2 ** 30},
         {"name": "Show - S01E02.ass", "length": 10}]
ENTRY = {"items": [{"notes": "PMR is the BD remux", "incomplete": False, "expand": {"trs": [
    {"tracker": "AB", "url": "/torrents.php?id=1", "isBest": True, "releaseGroup": "PMR", "files": FILES,
     "infoHash": "a" * 40},
    {"tracker": "Nyaa", "url": "https://nyaa.si/view/111", "isBest": False, "releaseGroup": "Alt",
     "dualAudio": False, "infoHash": "B" * 40,
     "files": [{"name": "[Alt] Show - 02v2 (BD 1080p) [AB12CD34].mkv", "length": 2 ** 30}]},
    {"tracker": "Nyaa", "url": "https://nyaa.si/view/222", "isBest": True, "releaseGroup": "PMR",
     "dualAudio": True, "infoHash": "c" * 40, "files": FILES}]}}]}
MAPPINGS = {"data": [{"attributes": {"externalSite": "myanimelist/anime", "externalId": "1"}},
                     {"attributes": {"externalSite": "anilist/anime", "externalId": "139587"}}]}


def page(seeders):
    return (f'<div class="col-md-1">Seeders:</div><div class="col-md-5"><span style="color: green;">'
            f'{seeders}</span></div>').encode()


def fake_get(calls=None):
    def get(url, timeout=None):
        if calls is not None:
            calls.append(url)
        if "mappings" in url:
            return json.dumps(MAPPINGS).encode()
        if "releases.moe" in url:
            return json.dumps(ENTRY).encode()
        if url == "https://nyaa.si/view/111":
            return page(40)
        if url == "https://nyaa.si/view/222":
            return page(12)
        raise AssertionError(url)
    return get


def bencode(v):
    if isinstance(v, int):
        return b"i%de" % v
    if isinstance(v, (bytes, str)):
        v = v.encode() if isinstance(v, str) else v
        return b"%d:%s" % (len(v), v)
    if isinstance(v, list):
        return b"l" + b"".join(bencode(x) for x in v) + b"e"
    return b"d" + b"".join(bencode(k) + bencode(v[k]) for k in sorted(v)) + b"e"


class SeaDexTests(unittest.TestCase):
    def setUp(self):
        for cache in (seadex._ANILIST, seadex._ENTRIES, seadex._SEEDS):
            cache.clear()
            self.addCleanup(cache.clear)
        p = mock.patch("core.torrentio.kitsu_id", return_value="45242")
        p.start()
        self.addCleanup(p.stop)

    def test_the_episode_file_in_a_season_pack(self):
        self.assertEqual(2, seadex.episode_file(FILES, 1, 2)[0])       # not the .ass, not NCED 01
        self.assertIsNone(seadex.episode_file(FILES, 1, 7))
        self.assertIsNone(seadex.episode_file([FILES[0]], 1, 1))        # an extra is never episode 1
        pack = [{"name": "Show S03E02 [1080p].mkv"}, {"name": "Show S02E02 [1080p].mkv"}]
        self.assertEqual(1, seadex.episode_file(pack, 2, 2)[0])         # this season's file wins
        self.assertEqual(0, seadex.episode_file(pack, 4, 2)[0])         # else another season's
        long = [{"name": "[A&C] One Piece S10E01 (0337) (WEB HEVC 1080p) [F161A3B0].mkv"}]
        self.assertEqual(0, seadex.episode_file(long, 1, 337)[0])       # by its absolute number
        self.assertEqual("Made.in.Abyss.S01E05.1080p.BluRay-Flugel.mkv", seadex.episode_file(
            [{"name": "Made in Abyss/Made.in.Abyss.S01E05.1080p.BluRay-Flugel.mkv"}], 1, 5)[1]["name"])

    def test_releases_come_from_the_seasons_anilist_entry(self):
        calls = []
        rows = seadex.releases(["Show"], 1, 2, fake_get(calls))
        self.assertEqual(["PMR", "Alt"], [r["group"] for r in rows])     # best first; the AB one skipped
        best = rows[0]
        self.assertEqual(("seadex", "best", 12, "1080p", "3.00 GiB"),
                         (best["source"], best["seadex"], best["seeders"], best["res"], best["size"]))
        self.assertNotIn("dual_audio", best)          # never mentioned: the player starts on Japanese anyway
        self.assertEqual("https://nyaa.si/download/222.torrent", best["torrent"])
        self.assertEqual(FILES[2]["name"], best["filename"])
        self.assertEqual("b" * 40, rows[1]["hash"])                      # lower-case, like Nyaa's
        self.assertTrue(any("filter=alID=139587" in c for c in calls))
        calls.clear()
        seadex.releases(["Show"], 1, 1, fake_get(calls))
        self.assertFalse(any("releases.moe" in c or "nyaa.si/view" in c for c in calls))   # cached

    def test_a_show_seadex_doesnt_know(self):
        def get(url, timeout=None):
            return json.dumps({"items": []} if "releases.moe" in url else MAPPINGS).encode()
        self.assertEqual([], seadex.releases(["Show"], 1, 2, get))
        with mock.patch("core.torrentio.kitsu_id", return_value=None):
            seadex._ANILIST.clear()
            self.assertEqual([], seadex.releases(["Show"], 1, 2, mock.Mock(side_effect=AssertionError)))

    def test_the_file_index_aria2c_selects(self):
        multi = bencode({"info": {"name": "Show S1", "files": [
            {"path": ["Extras", "NCED 01.mkv"], "length": 1},
            {"path": ["Show - S01E01.mkv"], "length": 2},
            {"path": ["Show - S01E02.mkv"], "path.utf-8": ["Show - S01E02.mkv"], "length": 3}]}})
        self.assertEqual(2, seadex.file_index(multi, "Show - S01E02.mkv"))
        self.assertEqual(1, seadex.file_index(multi, "Show - S01E01.mkv"))
        self.assertIsNone(seadex.file_index(multi, "Show - S01E05.mkv"))
        single = bencode({"info": {"name": "Show - S01E01.mkv", "length": 5}})
        self.assertEqual(0, seadex.file_index(single, "Show - S01E01.mkv"))
        self.assertIsNone(seadex.file_index(b"<html>not a torrent</html>", "x"))


class RankingTests(unittest.TestCase):
    def rel(self, group, **kw):
        r = {"group": group, "name": "Show", "season": 1, "ep": 2, "res": "1080p", "codec": "", "seeders": 50,
             "cat": "1_2", "hash": group.lower() * 4, "multisub": False, "arabic_title": False}
        r.update(kw)
        return r

    def test_seadex_best_beats_the_weekly_groups_but_not_a_picked_one(self):
        rows = [self.rel("SubsPlease", seeders=900), self.rel("PMR", source="seadex", seadex="best", seeders=66),
                self.rel("Alt", source="seadex", seadex="alt", seeders=110)]
        self.assertEqual(["PMR", "Alt", "SubsPlease"], [r["group"] for r in torrent.candidates(rows, ["Show"], 1, 2)])
        picked = torrent.candidates(rows, ["Show"], 1, 2, prefer={"group": "SubsPlease", "res": "1080p"})
        self.assertEqual("SubsPlease", picked[0]["group"])
        self.assertEqual("PMR", torrent.candidates(rows, ["Show"], 1, 2,
                                                   prefer=torrent.preference(rows[1]))[0]["group"])

    def test_a_thinly_seeded_pick_gives_way(self):
        """Under SEADEX_MIN_SEEDERS a 1-3 GB Blu-ray file can crawl: a well-seeded
        SeaDex alternative goes first, else the usual ranking (trusted groups)."""
        weak_best = self.rel("PMR", source="seadex", seadex="best", seeders=torrent.SEADEX_MIN_SEEDERS - 1)
        strong_alt = self.rel("Alt", source="seadex", seadex="alt", seeders=40)
        weak_alt = self.rel("Alt", source="seadex", seadex="alt", seeders=3)
        sp = self.rel("SubsPlease", seeders=900)
        self.assertEqual(["Alt", "SubsPlease", "PMR"],
                         [r["group"] for r in torrent.candidates([weak_best, strong_alt, sp], ["Show"], 1, 2)])
        self.assertEqual("SubsPlease", torrent.candidates([weak_best, weak_alt, sp], ["Show"], 1, 2)[0]["group"])
        at_floor = dict(weak_best, seeders=torrent.SEADEX_MIN_SEEDERS)
        self.assertEqual("PMR", torrent.candidates([at_floor, strong_alt, sp], ["Show"], 1, 2)[0]["group"])
        self.assertEqual([0, 1, 2, 2], [torrent.seadex_tier(r) for r in (at_floor, strong_alt, weak_best, sp)])

    @mock.patch("core.film.film_of", return_value=None)          # asked Kitsu for the name
    def test_sources_are_merged_and_errors_judged(self, _film):
        sd = [self.rel("PMR", source="seadex", seadex="best", hash="c" * 40)]
        nyaa = [self.rel("SubsPlease")]
        tio = [self.rel("PMR", source="torrentio", hash="c" * 40), self.rel("Other", source="torrentio")]
        pack = [self.rel("MTBB", source="pack", hash="d" * 40),
                self.rel("Other", source="pack", hash="e" * 40)]
        tio = [self.rel("PMR", source="torrentio", hash="c" * 40), self.rel("Other", source="torrentio",
                                                                             hash="e" * 40)]
        with mock.patch.object(torrent, "_seadex_releases", return_value=sd), \
                mock.patch.object(torrent, "_episode_releases", return_value=nyaa), \
                mock.patch.object(torrent, "_pack_releases", return_value=pack), \
                mock.patch.object(torrent, "_torrentio_releases", return_value=tio):
            got = torrent._all_releases(["Show"], 1, 2, None, 0)
        self.assertEqual([("PMR", "seadex"), ("SubsPlease", None), ("MTBB", "pack"), ("Other", "pack")],
                         [(r["group"], r.get("source")) for r in got])           # same hash once
        down = mock.Mock(side_effect=torrent.TorrentError("Nyaa couldn't be reached"))
        for helps in ({"_seadex_releases": sd, "_pack_releases": []},           # SeaDex still helps
                      {"_seadex_releases": [], "_pack_releases": pack}):        # so does a pack
            with mock.patch.object(torrent, "_seadex_releases", return_value=helps["_seadex_releases"]), \
                    mock.patch.object(torrent, "_pack_releases", return_value=helps["_pack_releases"]), \
                    mock.patch.object(torrent, "_episode_releases", down), \
                    mock.patch.object(torrent, "_torrentio_releases", down):
                self.assertEqual(helps["_seadex_releases"] or helps["_pack_releases"],
                                 torrent._all_releases(["Show"], 1, 2, None, 0))
        with mock.patch.object(torrent, "_seadex_releases", return_value=[]), \
                mock.patch.object(torrent, "_pack_releases", return_value=[]), \
                mock.patch.object(torrent, "_episode_releases", down), \
                mock.patch.object(torrent, "_torrentio_releases", down):
            with self.assertRaises(torrent.TorrentError):
                torrent._all_releases(["Show"], 1, 2, None, 0)


class PickerTests(unittest.TestCase):
    def test_seadex_rows_say_so(self):
        from ui.release_picker import seadex_line
        self.assertEqual("The anime community's top pick (SeaDex). Only this episode is downloaded from the "
                         "season pack.", seadex_line({"seadex": "best", "dual_audio": True}))   # no audio talk
        self.assertEqual("From a pack of seasons 1 to 3. Only this episode is downloaded.",
                         seadex_line({"pack": "[Anime Time] Kaguya Sama - Love Is War (S01+S02+S03) [BD][Dual Audio]"}))
        self.assertEqual("From a pack of seasons 1 and 3. Only this episode is downloaded.",
                         seadex_line({"pack": "[X] Show (S01+S03) [BD]"}))
        self.assertEqual("From a season pack. Only this episode is downloaded.",
                         seadex_line({"pack": "[DB] Tsurezure Children [Dual Audio 10bit BD1080p][HEVC-x265]"}))
        from ui.release_picker import without_audio
        self.assertEqual("[Flugel] Show - S01E05v2 (BD 1080p HEVC) [28A996D7].mkv",
                         without_audio("[Flugel] Show - S01E05v2 (BD 1080p HEVC) [Multi Audio] [28A996D7].mkv"))
        self.assertEqual("Show.S01.1080p.BluRay.10-Bit.FLAC5.1.x265-YURASUKA",
                         without_audio("Show.S01.1080p.BluRay.10-Bit.Dual-Audio.FLAC5.1.x265-YURASUKA"))
        self.assertTrue(seadex_line({"seadex": "alt"}).startswith("A community-approved alternative (SeaDex)."))
        self.assertEqual("", seadex_line({"group": "SubsPlease"}))

    def test_release_names_in_plain_words(self):
        from core.release_names import readable_title, speed_words
        for title, group, pack, want in (
                ("[Flugel] Kaguya-sama - S01E05v2 (BD 1080p HEVC) [28A996D7].mkv", "Flugel", "",
                 "Blu-ray by Flugel, fixed version"),
                ("[Moxie] Kotoura-san - 05 (BD Remux 1080p FLAC) [21CD42B6].mkv", "Moxie", "",
                 "Untouched Blu-ray by Moxie"),
                ("[DB]Tsuredure Children_-_05_(10bit_BD1080p_x265).mkv", "DB", "", "Blu-ray by DB"),
                ("Kaguya-sama.Love.Is.War.S01E05.1080p.CR.WEB-DL.H.264-snk.mkv", "snk", "",
                 "Crunchyroll stream by snk"),
                ("Show.S01E05.1080p.AMZN.WEB-DL-VARYG", "VARYG", "", "Amazon stream by VARYG"),
                ("[SubsPlease] Show - 05 (1080p) [7D35515E].mkv", "SubsPlease", "", "Streaming copy by SubsPlease"),
                ("[Anime Time] Kaguya Sama - Love Is War - 05.mkv", "Anime Time",
                 "[Anime Time] Kaguya Sama - Love Is War (S01+S02+S03) [BD][1080p]", "Blu-ray by Anime Time"),
                ("[Judas] Show - 05 [1080p][Uncensored].mkv", "Judas", "", "Release by Judas, uncensored"),
                ("Show - 05.mkv", "", "", "Unnamed release")):
            self.assertEqual(want, readable_title({"title": title, "group": group, "pack": pack}), title)
        self.assertEqual(["Fast download", "Good speed", "Slow download", "Very slow download"],
                         [speed_words(n) for n in (143, 12, 6, 1)])


class EngineTests(unittest.TestCase):
    def test_a_seadex_episode_downloads_only_its_file(self):
        """The season's .torrent is fetched, and aria2c gets that episode's file index."""
        import shutil
        import tempfile
        from core import torrent_engine as te
        tmp = tempfile.mkdtemp(prefix="aed_seadex_")
        self.addCleanup(shutil.rmtree, tmp, True)
        data = bencode({"info": {"name": "Pack", "files": [{"path": ["Show - S01E01.mkv"], "length": 1},
                                                           {"path": ["Show - S01E02.mkv"], "length": 1}]}})
        release = {"title": "Show - S01E02.mkv", "group": "PMR", "hash": "c" * 40, "source": "seadex",
                   "torrent": "https://nyaa.si/download/222.torrent", "filename": "Show - S01E02.mkv",
                   "file_index": None, "seeders": 5}
        seen = {}

        def download(ep, source, temp_dir, task_id, file_index=None, give_up=None):
            seen["file_index"], seen["source"] = file_index, source
            with open(os.path.join(temp_dir, "Show - S01E02.mkv"), "wb") as f:
                f.write(b"video")
            return True
        with mock.patch.object(te.torrent, "find_release", return_value=release), \
                mock.patch.object(te.torrent, "show_names", return_value=(["Show"], 1)), \
                mock.patch.object(te, "download_torrent", side_effect=download), \
                mock.patch.object(te.os.path, "exists", side_effect=lambda p: True if p == te.ARIA2C_PATH
                                  else os.path.lexists(p)), \
                mock.patch("utils.arabic_subs.ensure_arabic", return_value=None), \
                mock.patch.object(te, "_finish"), mock.patch.object(te, "_finish_alerts"):
            te.run_torrent_task("Show", [2], tmp, "", "", 0, get=lambda url: data)
        self.assertEqual(1, seen["file_index"])                       # the 2nd file: --select-file=2
        self.assertTrue(seen["source"].endswith("release.torrent"))
        self.assertTrue(os.path.isfile(os.path.join(tmp, "Show", "Show Ep2.mkv")))


if __name__ == "__main__":
    unittest.main()
