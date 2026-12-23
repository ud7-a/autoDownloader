"""The Downloader's Torrent source: Nyaa releases (core/torrent.py), the run
(core/torrent_engine.py) and Arabic subtitles (utils/arabic_subs.py).

Run with: py -m unittest discover -s tests
"""

import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import zipfile
from unittest import mock

from PyQt6.QtCore import Qt

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")

from core import torrent  # noqa: E402
from utils import arabic_subs as subs  # noqa: E402

FRIEREN_10 = "[Erai-raws] Sousou no Frieren 2nd Season - 10 [1080p CR WEB-DL AVC AAC][MultiSub][5A357DEE]"
SP_10 = "[SubsPlease] Sousou no Frieren S2 - 10 (1080p) [7D35515E].mkv"


def rss(*items):
    """A Nyaa RSS feed: items are (title, seeders, id)."""
    body = "".join(
        f"<item><title>{t}</title><link>https://nyaa.si/download/{i}.torrent</link>"
        f"<guid isPermaLink=\"true\">https://nyaa.si/view/{i}</guid>"
        f"<nyaa:seeders>{s}</nyaa:seeders><nyaa:infoHash>{i:040x}</nyaa:infoHash>"
        f"<nyaa:size>1.4 GiB</nyaa:size></item>" for t, s, i in items)
    return (f'<rss xmlns:nyaa="https://nyaa.si/xmlns/nyaa" version="2.0"><channel>{body}'
            "</channel></rss>").encode()


def gemini_reply(data, translate=lambda text: "أهلا", drop=()):
    """A Gemini answer to a request body: each numbered line translated, `drop`
    left out (as Gemini sometimes does)."""
    prompt = json.loads(data.decode("utf-8"))["contents"][0]["parts"][0]["text"]
    items = [line.split(": ", 1) for line in json.loads(prompt[prompt.index('["'):])]
    out = [f"{n}: {translate(text)}" for n, text in items if int(n) not in drop]
    text = json.dumps(out, ensure_ascii=False)
    return json.dumps({"candidates": [{"content": {"parts": [{"text": text}]}}]}).encode("utf-8")


class ParseTitleTests(unittest.TestCase):
    def test_the_groups_patterns(self):
        sp = torrent.parse_title(SP_10)
        self.assertEqual(("SubsPlease", "Sousou no Frieren S2", 2, 10, "1080p", False),
                         (sp["group"], sp["name"], sp["season"], sp["ep"], sp["res"], sp["multisub"]))
        er = torrent.parse_title(FRIEREN_10)
        self.assertEqual(("Erai-raws", 2, 10, True), (er["group"], er["season"], er["ep"], er["multisub"]))
        old = torrent.parse_title("[Erai-raws] Sousou no Frieren - 05 [1080p][Multiple Subtitle] "
                                  "[ENG][POR-BR][ARA][FRE]")
        self.assertEqual((1, 5, True, True), (old["season"], old["ep"], old["multisub"], old["arabic_title"]))
        self.assertEqual(1150, torrent.parse_title("[Erai-raws] One Piece - 1150 [1080p]")["ep"])
        self.assertEqual(3, torrent.parse_title("[SubsPlease] Show - 03v2 (720p) [AB].mkv")["ep"])

    def test_the_scene_style_with_its_season_and_group(self):
        cases = {
            "[Feibanyama] Black Clover S02E01 [IQIYI WebRip 2160p H265 Veryslow AAC Multi-Subs]":
                ("Feibanyama", "Black Clover", 2, 1, "2160p", "HEVC", True),
            "Black Clover S02E01 The Battle Begins 1080p CR WEB-DL MULTi AAC2.0 H.264-VARYG "
            "(Black Clover 2nd Season, Multi-Audio, Multi-Subs)":
                ("VARYG", "Black Clover", 2, 1, "1080p", "AVC", True),
            "Black.Clover.S02E06.VOSTFR.1080p.WEBRiP.x265-KAF": ("KAF", "Black Clover", 2, 6, "1080p", "HEVC", False),
            "[Anime Time] Black Clover - S02E01 [1080p][HEVC 10bit x265][AAC][Dual-Audio] [Multi Sub] [Weekly]":
                ("Anime Time", "Black Clover", 2, 1, "1080p", "HEVC", True),
            "[Feibanyama] Black Clover S02E01 [BILIBILI WebRip 4320p H265 Veryslow AAC Multi-Subs]":
                ("Feibanyama", "Black Clover", 2, 1, "4320p", "HEVC", True),
        }
        for title, want in cases.items():
            r = torrent.parse_title(title)
            self.assertEqual(want, (r["group"], r["name"], r["season"], r["ep"], r["res"], r["codec"],
                                    r["multisub"]), title)

    def test_batches_and_unreadable_names_are_left_out(self):
        self.assertIsNone(torrent.parse_title("[SubsPlease] Sousou no Frieren S2 (01-10) (1080p) [Batch]"))
        self.assertIsNone(torrent.parse_title("Sousou no Frieren complete"))

    def test_same_show_ignores_season_words(self):
        self.assertTrue(torrent.same_show("Sousou no Frieren S2", ["Sousou no Frieren 2nd Season"]))
        self.assertFalse(torrent.same_show("Sousou no Frieren", ["One Piece"]))


class FindReleaseTests(unittest.TestCase):
    NAMES = ["Sousou no Frieren 2nd Season"]

    def fake(self, feed, pages=None):
        calls = []

        def get(url, timeout=None):
            calls.append(url)
            if "page=rss" in url:
                return feed
            return (pages or {}).get(url, b"")
        return get, calls

    def test_ranks_quality_then_group_then_seeders_and_skips_the_rest(self):
        releases = torrent.search("x", self.fake(rss(
            (SP_10, 600, 1), (FRIEREN_10, 500, 2),
            ("[Erai-raws] Sousou no Frieren 2nd Season - 10 [720p][MultiSub]", 900, 3),
            ("[Other] Sousou no Frieren S2 - 10 (1080p)", 2000, 4),
            ("[SubsPlease] Sousou no Frieren S2 - 09 (1080p)", 700, 5),       # another episode
            ("[SubsPlease] Sousou no Frieren - 10 (1080p)", 700, 6),          # season 1
            ("[SubsPlease] One Piece - 10 (1080p)", 700, 7),                   # another show
            ("[Erai-raws] Sousou no Frieren 2nd Season - 10 [1080p] dead", 0, 8)))[0])
        ranked = torrent.candidates(releases, self.NAMES, 2, 10)
        self.assertEqual([2, 1, 4, 3], [int(r["torrent"].split("/")[-1].split(".")[0]) for r in ranked])

    def test_a_bilibili_encode_goes_after_crunchyrolls(self):
        """Black Clover S2 Ep 12 (2026-12-19): the remembered group (Doomdos)
        reposts ToonsHub's 3 Mbps Bilibili encode; Erai-raws' Crunchyroll one is
        three times the bitrate. The picked group still wins among the rest, a
        thin Crunchyroll release doesn't beat a well-seeded Bilibili one, and
        with nothing else a Bilibili release is still taken."""
        names = ["Black Clover 2nd Season", "Black Clover Season 2"]
        doom = "[Doomdos] - Black Clover - S02E12 [1080p BILIBILI INTERNATIONAL WEB-DL]"
        toons = "[ToonsHub] Black Clover S02E12 1080p BILI WEB-DL AAC2.0 H.265 (Multi-Subs)"
        erai = "[Erai-raws] Black Clover 2nd Season - 12 [1080p CR WEB-DL AVC AAC][MultiSub][35286525]"
        doom_amzn = "[Doomdos] - Black Clover - S02E12 [1080p AMZN WEB-DL]"

        def rel(title, seeders):
            r = torrent.parse_title(title)
            self.assertIsNotNone(r, title)
            return dict(r, title=title, seeders=seeders)
        ranked = lambda rs, prefer=None: [r["title"] for r in torrent.candidates(rs, names, 2, 12, prefer=prefer)]  # noqa: E731
        doomdos = {"res": "1080p", "group": "Doomdos", "codec": ""}
        self.assertEqual([erai, doom, toons], ranked([rel(doom, 2648), rel(toons, 4), rel(erai, 128)], doomdos)[:1]
                         + [t for t in ranked([rel(doom, 2648), rel(toons, 40), rel(erai, 128)], doomdos)[1:]])
        self.assertEqual(doom_amzn, ranked([rel(doom, 2648), rel(erai, 128), rel(doom_amzn, 50)], doomdos)[0])
        self.assertEqual(doom, ranked([rel(doom, 2648), rel(erai, 2)], doomdos)[0])     # thin CR: not over it
        self.assertEqual([doom, toons], ranked([rel(doom, 2648), rel(toons, 40)], doomdos))
        self.assertTrue(torrent.low_bitrate_stream({"title": "[Feibanyama] Black Clover S02E11 [IQIYI WebRip]"}))
        self.assertFalse(torrent.low_bitrate_stream({"title": erai}))
        from core import release_names
        self.assertEqual(("Bilibili stream", "Bilibili stream"),
                         (release_names.source_words(doom), release_names.source_words(toons)))

    def test_a_release_with_an_arabic_track_wins(self):
        page = b'<div id="torrent-description">**English** (CR), ASS **Arabic** (CR), ASS</div>'
        get, calls = self.fake(rss((SP_10, 900, 1), (FRIEREN_10, 500, 2)),
                               {"https://nyaa.si/view/2": page})
        r = torrent.find_release(self.NAMES, 2, 10, get=get, gap=0)
        self.assertEqual((FRIEREN_10, True), (r["title"], r["arabic"]))
        self.assertEqual("https://nyaa.si/download/2.torrent", r["torrent"])

    def test_no_arabic_track_takes_the_best_and_nothing_found_is_none(self):
        get, _ = self.fake(rss((SP_10, 900, 1), (FRIEREN_10, 500, 2)),
                           {"https://nyaa.si/view/2": b'<div id="torrent-description">English</div>'})
        r = torrent.find_release(self.NAMES, 2, 10, get=get, gap=0)
        self.assertEqual((FRIEREN_10, False), (r["title"], r["arabic"]))        # Erai first anyway
        get, calls = self.fake(rss())
        self.assertIsNone(torrent.find_release(self.NAMES + ["Frieren"], 2, 10, get=get, gap=0))
        nyaa = [c for c in calls if "nyaa.si" in c and "s=seeders" not in c]
        self.assertEqual(4, len(nyaa))                     # each name, in both naming styles
        packs = [c for c in calls if "s=seeders" in c]
        self.assertEqual(2, len(packs))                    # and each name once for season packs
        self.assertTrue(any("kitsu" in c for c in calls))  # then Torrentio's turn
        self.assertTrue(any("S02E10" in c for c in calls))

    def test_the_watchlist_learns_of_episodes_out_on_torrent(self):
        """The groups release before the website: the Watchlist counts the next
        episodes once someone seeds them (core/torrent.newest_on_torrent)."""
        feed = rss((FRIEREN_10, 500, 2),
                   ("[SubsPlease] Sousou no Frieren S2 - 11 (1080p)", 300, 3),
                   ("[SubsPlease] Sousou no Frieren S2 - 12 (1080p)", 0, 4),         # nobody seeds it
                   ("[SubsPlease] Sousou no Frieren - 13 (1080p)", 300, 5))          # season 1
        get, _ = self.fake(feed)
        self.assertEqual(11, torrent.newest_on_torrent(self.NAMES, 2, 9, get=get, gap=0))
        self.assertEqual(11, torrent.newest_on_torrent(self.NAMES, 2, 11, get=get, gap=0))   # nothing new
        self.assertEqual(10, torrent.newest_on_torrent(self.NAMES, 2, 9, get=get, gap=0, most=1))

        def down(url, timeout=None):
            raise torrent.TorrentError("offline")
        self.assertEqual(9, torrent.newest_on_torrent(self.NAMES, 2, 9, get=down, gap=0))

    def test_both_styles_are_searched_and_raws_left_out(self):
        feed_dash = rss((FRIEREN_10, 500, 2))
        feibanyama = "[Feibanyama] Sousou no Frieren S02E10 [IQIYI WebRip 2160p H265 Veryslow AAC Multi-Subs]"
        feed_sxe = rss((feibanyama, 170, 3), (FRIEREN_10, 500, 2)).replace(
            b"<nyaa:seeders>500", b"<nyaa:categoryId>1_2</nyaa:categoryId><nyaa:seeders>500")
        raw = rss(("[shincaps] Sousou no Frieren 2nd Season - 10 (BS-TX 1440x1080 MPEG2).ts", 4, 9)).replace(
            b"<nyaa:seeders>", b"<nyaa:categoryId>1_4</nyaa:categoryId><nyaa:seeders>")

        def get(url, timeout=None):
            return feed_sxe if "S02E10" in url else (raw if "raw" in url else feed_dash)
        listed = torrent.list_releases(self.NAMES, 2, 10, get=get, gap=0)
        self.assertEqual({FRIEREN_10, feibanyama}, {r["title"] for r in listed})   # once each
        self.assertEqual([], torrent.search("raw", get))
        pick = torrent.find_release(self.NAMES, 2, 10, quality="2160p", get=get, gap=0)
        self.assertEqual(feibanyama, pick["title"])

    def test_codec_size_and_a_picked_release_win(self):
        self.assertEqual("HEVC", torrent.parse_title("[Judas] Show - 06 [1080p][HEVC x265 10bit]")["codec"])
        self.assertEqual("AVC", torrent.parse_title(FRIEREN_10)["codec"])
        self.assertEqual(int(821.51 * 1024 ** 2), torrent.size_bytes("821.51 MiB"))
        self.assertEqual(0, torrent.size_bytes("?"))
        hevc = "[Erai-raws] Sousou no Frieren 2nd Season - 10 [1080p CR WEBRip HEVC AAC][MultiSub]"
        get, _ = self.fake(rss((FRIEREN_10, 900, 1), (hevc, 100, 2), (SP_10, 2000, 3),
                               ("[SubsPlease] Sousou no Frieren S2 - 10 (720p)", 50, 4)))
        pick = {"res": "1080p", "group": "Erai-raws", "codec": "HEVC"}
        self.assertEqual(hevc, torrent.find_release(self.NAMES, 2, 10, get=get, gap=0, prefer=pick)["title"])
        pick = {"res": "720p", "group": "SubsPlease", "codec": ""}
        self.assertIn("(720p)", torrent.find_release(self.NAMES, 2, 10, get=get, gap=0, prefer=pick)["title"])
        self.assertEqual(pick, torrent.preference({"res": "720p", "group": "SubsPlease", "codec": ""}))

    def test_a_picked_release_without_arabic_names_the_ones_with_it(self):
        """Picked by hand without Arabic: the episode's releases with Arabic go
        along (arabic_donors), to borrow their track after the download."""
        ara = "[Erai-raws] Sousou no Frieren 2nd Season - 10 [720p][ARA]"
        get, _ = self.fake(rss((SP_10, 2000, 1), (FRIEREN_10, 900, 2), (ara, 40, 3)))
        pick = {"res": "1080p", "group": "SubsPlease", "codec": ""}
        r = torrent.find_release(self.NAMES, 2, 10, get=get, gap=0, prefer=pick)
        self.assertEqual((SP_10, False), (r["title"], r["arabic"]))
        # Named [ARA] first, then MultiSub; never itself.
        self.assertEqual([(f"{3:040x}", ara), (f"{2:040x}", FRIEREN_10)], torrent.arabic_donors(r))
        picked_ara = torrent.find_release(self.NAMES, 2, 10, get=get, gap=0,
                                          prefer={"res": "720p", "group": "Erai-raws", "codec": ""})
        self.assertEqual((ara, True), (picked_ara["title"], picked_ara["arabic"]))
        self.assertEqual([], torrent.arabic_donors(picked_ara))             # its own track: nothing to borrow
        wrong = {"title": "Frieren Beyond Journeys End S01E01 1080p-VARYG (Multi-Subs)", "multisub": True,
                 "hash": "cc" * 20, "seeders": 999}
        self.assertNotIn("cc" * 20, [h for h, _ in torrent.arabic_donors(dict(r, others=r["others"] + [wrong]))])

    def test_the_list_to_choose_from(self):
        page = b'<div id="torrent-description">**Arabic** (CR), ASS</div>'
        get, _ = self.fake(rss((SP_10, 2000, 1), (FRIEREN_10, 900, 2),
                               ("[Erai-raws] Sousou no Frieren 2nd Season - 10 [720p][ARA]", 5, 3)),
                           {"https://nyaa.si/view/2": page})
        listed = torrent.list_releases(self.NAMES, 2, 10, get=get, gap=0)
        self.assertEqual([(SP_10, False), (FRIEREN_10, True)], [(r["title"], r["arabic"]) for r in listed[:2]])
        self.assertTrue(listed[2]["arabic"])                                   # named in the title

    def test_unreachable_or_unreadable_raises(self):
        with self.assertRaises(torrent.TorrentError):
            torrent.search("x", lambda url, timeout=None: b"<html>not rss")
        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")):
            with self.assertRaises(torrent.TorrentError):
                torrent._get("https://nyaa.si/?page=rss")

    def test_show_names_from_the_library(self):
        from utils import watch_later as wl
        tmp = tempfile.mkdtemp(prefix="aed_tor_")
        self.addCleanup(shutil.rmtree, tmp, True)
        with mock.patch.object(wl, "FILE", os.path.join(tmp, "wl.json")):
            data = wl._load()
            data["entries"].append({"url": "u", "title": "Frieren", "parts": [
                {"profile": "Sousou no Frieren S2", "label": "Season 2"}]})
            wl._save(data)
            self.assertEqual((["Sousou no Frieren S2", "Frieren"], 2),
                             torrent.show_names("Sousou no Frieren S2"))
            self.assertEqual((["Other 3rd Season"], 3), torrent.show_names("Other 3rd Season"))


# ------------------------------------------------------------------ Torrentio

BC_NAMES = ["Black Clover 2nd Season"]
KITSU = json.dumps({"data": [
    {"id": "13209", "attributes": {"subtype": "TV", "canonicalTitle": "Black Clover",
                                   "titles": {"en": "Black Clover"}}},
    {"id": "44242", "attributes": {"subtype": "movie", "canonicalTitle": "Black Clover 2nd Season Movie"}},
    {"id": "50024", "attributes": {"subtype": "TV", "canonicalTitle": "Black Clover 2nd Season",
                                   "titles": {"en": "Black Clover Season 2", "ja_jp": "ブラッククローバー 第2期"}}},
]}).encode()
FEIBANYAMA = "[Feibanyama] Black Clover S02E01 [IQIYI WebRip 2160p H265 Veryslow AAC Multi-Subs]"
ERAI_BC = "[Erai-raws] Black Clover 2nd Season - 01 [1080p CR WEB-DL AVC AAC][MultiSub][1A53D5EB]"


def stream(title, info, langs, hash_, name="Torrentio\n4k", file_idx=0, filename=None, trackers=True):
    s = {"name": name, "title": "\n".join(p for p in (title, info, langs) if p), "infoHash": hash_,
         "fileIdx": file_idx, "behaviorHints": {"bingeGroup": "torrentio|4k|Feibanyama",
                                                "filename": filename or title + ".mkv"}}
    if trackers:
        s["sources"] = ["tracker:udp://tracker.opentrackr.org:1337/announce", "dht:" + hash_]
    return s


def streams(*items):
    return json.dumps({"streams": list(items)}).encode()


class TorrentioTests(unittest.TestCase):
    def setUp(self):
        from core import torrentio
        self.tio = torrentio
        torrentio._IDS.clear()
        self.addCleanup(torrentio._IDS.clear)

    def fake(self, feed=None, stream_json=b'{"streams": []}', kitsu=KITSU):
        calls = []

        def get(url, timeout=None):
            calls.append(url)
            if "nyaa.si" in url:
                return feed if feed is not None else rss()
            if "kitsu.io" in url:
                return kitsu
            if "torrentio" in url:
                return stream_json
            raise AssertionError(url)
        return get, calls

    def test_the_seasons_kitsu_id(self):
        get, calls = self.fake()
        self.assertEqual("50024", self.tio.kitsu_id(BC_NAMES, 2, get))
        self.assertEqual("50024", self.tio.kitsu_id(BC_NAMES, 2, get))       # asked once
        self.assertEqual(1, len(calls))
        self.assertEqual("13209", self.tio.kitsu_id(["Black Clover"], 1, get))
        self.assertIsNone(self.tio.kitsu_id(["One Piece"], 1, get))

    def test_a_stream_becomes_a_release(self):
        r = self.tio.parse_stream(stream(
            FEIBANYAMA, "\U0001F464 98 \U0001F4BE 2.86 GB \u2699\uFE0F NyaaSi",
            "Multi Subs / \U0001F1EC\U0001F1E7 / \U0001F1F8\U0001F1E6", "8A" * 20), 2, 1)
        self.assertEqual(("Feibanyama", "2160p", "HEVC", 98, "2.86 GB", "NyaaSi"),
                         (r["group"], r["res"], r["codec"], r["seeders"], r["size"], r["tracker"]))
        self.assertEqual((2, 1, True, True, "1_2", "torrentio", 0),
                         (r["season"], r["ep"], r["arabic_title"], r["multisub"], r["cat"], r["source"],
                          r["file_index"]))
        self.assertTrue(r["magnet"].startswith("magnet:?xt=urn:btih:" + "8a" * 20))
        self.assertIn("&tr=udp%3A%2F%2Ftracker.opentrackr.org", r["magnet"])
        self.assertEqual("", r["torrent"])
        # Resolution from the stream's name, French-only subtitles, nobody seeding.
        fr = self.tio.parse_stream(stream("Black Clover S02E01 SUBFRENCH CR WEB-DL", "\U0001F464 3 \U0001F4BE 1 GB",
                                          "\U0001F1EB\U0001F1F7", "47" * 20, name="Torrentio\n1080p"), 2, 1)
        self.assertEqual(("1080p", "1_3", False), (fr["res"], fr["cat"], fr["arabic_title"]))
        self.assertIsNone(self.tio.parse_stream(stream(FEIBANYAMA, "\U0001F464 0 \U0001F4BE 1 GB", "", "11" * 20), 2, 1))
        self.assertIsNone(self.tio.parse_stream({"title": FEIBANYAMA, "infoHash": "x"}, 2, 1))

    def test_another_show_with_a_similar_name_is_left_out(self):
        """Real names Torrentio lists for Monster (2004-2005), Attack on Titan, Bleach."""
        def other(title, filename, names=("MONSTER", "Monster"), ended=2005):
            return self.tio.other_show({"title": title, "filename": filename}, list(names), ended)
        self.assertTrue(other("[MuGi] Re:Monster Season 1 (BD 1080p HEVC 10-bit FLAC) | Re Monster",
                              "Re.Monster.S01E01.1080p.BluRay.FLAC2.0.x265-MuGi.mkv"))
        self.assertTrue(other("Monster.2026.S01E01-E08.MULTi.2160p.WEB-DL.H.265-OzW",
                              "Monster.2026.S01E01.Bloodbath.MULTi.2160p.NF.WEB-DL.mkv"))
        self.assertTrue(other("Monster (2017) S01 E01: 720p X264: NOR (ENG SUBS)", "Monster S01 E01- x264 .mp4"))
        for title, filename in (
                ("Monster.2004.S01.1080p.BluRay.FLAC.2.0.x264-Kitsune", "Monster.2004.S01E01.Herr.Dr.Tenma.1080p.mkv"),
                ("Naoki Urasawa's Monster (2004-2005) BD-Remux 1080P ENG", "Monster - S01E01 - Herr Dr. Tenma.mkv"),
                ("Монстр / Monster [TV+Special] [2004 BDRemux 1080p]", "Episode - 01.mkv")):
            self.assertFalse(other(title, filename), title)
        titan = dict(names=("Shingeki no Kyojin", "Attack on Titan"), ended=2013)
        self.assertFalse(other("L'attacco dei giganti - S01 (2013 1080p x265 Ita)", "L'attacco dei giganti - 1x01.mkv",
                               **titan))
        self.assertFalse(other("Lattacco dei giganti - Shingeki no kyojin (2013) [BluRay.1080p.x264]",
                               "L'attacco dei giganti - 1x01.mkv", **titan))
        self.assertFalse(other("Блич / Bleach [TV] [1-113 366] [2004 DVDRip]", "(SB-RAW)Bleach 01.mkv",
                               ("BLEACH",), 2012))
        self.assertFalse(other("Monster.2026.S01E01.1080p", "", ended=None))     # still airing: no year to go by

    def test_the_list_adds_what_nyaa_lacks_once(self):
        get, _ = self.fake(
            feed=rss((ERAI_BC, 339, 1)).replace(b"</nyaa:seeders>", b"</nyaa:seeders><nyaa:infoHash>"
                                                + b"26" * 20 + b"</nyaa:infoHash>"),
            stream_json=streams(
                stream(ERAI_BC, "\U0001F464 339 \U0001F4BE 1.68 GB \u2699\uFE0F nekoBT", "Multi Subs", "26" * 20),
                stream(FEIBANYAMA, "\U0001F464 98 \U0001F4BE 2.86 GB \u2699\uFE0F NyaaSi", "Multi Subs", "8a" * 20)))
        listed = torrent.list_releases(BC_NAMES, 2, 1, get=get, gap=0)
        self.assertEqual([ERAI_BC, FEIBANYAMA], [r["title"] for r in listed])
        self.assertNotIn("source", listed[0])                       # Nyaa's copy kept
        self.assertEqual("torrentio", listed[1]["source"])

    def test_torrentio_when_nyaa_has_nothing_or_is_down(self):
        tio = streams(stream(FEIBANYAMA, "\U0001F464 98 \U0001F4BE 2.86 GB", "Multi Subs", "8a" * 20))
        get, _ = self.fake(stream_json=tio)
        r = torrent.find_release(BC_NAMES, 2, 1, quality="2160p", get=get, gap=0)
        self.assertEqual((FEIBANYAMA, "torrentio"), (r["title"], r["source"]))

        def nyaa_down(url, timeout=None):
            if "nyaa.si" in url:
                raise torrent.TorrentError("Nyaa couldn't be reached (URLError)")
            return get(url)
        self.assertEqual(FEIBANYAMA, torrent.find_release(BC_NAMES, 2, 1, get=nyaa_down, gap=0)["title"])

        def all_down(url, timeout=None):
            raise torrent.TorrentError("down")
        with self.assertRaises(torrent.TorrentError):
            torrent.find_release(BC_NAMES, 2, 1, get=all_down, gap=0)
        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")):
            with self.assertRaisesRegex(torrent.TorrentError, "Torrentio couldn't"):
                torrent._get("https://torrentio.strem.fun/stream/series/kitsu:1:1.json")

    def test_both_sites_are_ranked_together(self):
        erai7 = ERAI_BC.replace(" - 01 ", " - 07 ")
        nyaa = rss((erai7, 2910, 1)).replace(b"</nyaa:seeders>", b"</nyaa:seeders><nyaa:infoHash>"
                                             + b"77" * 20 + b"</nyaa:infoHash>")
        # What Torrentio really listed as season 2's Ep 7: a Spanish Ep 207.
        cap = stream("Black Clover [HDTV 1080p][Cap.207]", "\U0001F464 6 \U0001F4BE 299.31 MB ⚙️ Wolfmax4k",
                     "\U0001F1EA\U0001F1F8", "99" * 20, name="Torrentio\n1080p")
        self.assertIsNone(self.tio.parse_stream(cap, 2, 7))
        self.assertEqual(207, self.tio.episode_in("Black Clover [HDTV 1080p][Cap.207]"))
        get, calls = self.fake(feed=nyaa, stream_json=streams(cap))
        # A Torrentio pick no longer means "whatever Torrentio has".
        pick = torrent.preference({"res": "1080p", "group": "Feibanyama", "codec": "HEVC", "source": "torrentio"})
        self.assertEqual("torrentio", pick["source"])
        self.assertEqual(erai7, torrent.find_release(BC_NAMES, 2, 7, get=get, gap=0, prefer=pick)["title"])
        # Same group and resolution on both: the picked site's copy wins.
        tio = streams(stream(FEIBANYAMA, "\U0001F464 98 \U0001F4BE 2.86 GB", "Multi Subs", "8a" * 20))
        feib_nyaa = rss((FEIBANYAMA.replace("2160p", "2160p "), 500, 2))
        get, _ = self.fake(feed=feib_nyaa, stream_json=tio)
        pick["res"] = "2160p"
        self.assertEqual("torrentio", torrent.find_release(BC_NAMES, 2, 1, get=get, gap=0, prefer=pick)["source"])
        # A release that failed is skipped.
        self.assertNotEqual("torrentio", torrent.find_release(BC_NAMES, 2, 1, get=get, gap=0, prefer=pick,
                                                             skip=["8A" * 20]).get("source"))

    def test_a_magnet_download_picks_the_episodes_file(self):
        from core import torrent_engine as te
        cmd = te.aria2_command("magnet:?xt=urn:btih:" + "8a" * 20, "C:/t", file_index=4)
        self.assertEqual("--select-file=5", cmd[-1])
        self.assertNotIn("--select-file", " ".join(te.aria2_command("r.torrent", "C:/t")))
        tmp = tempfile.mkdtemp(prefix="aed_tio_")
        self.addCleanup(shutil.rmtree, tmp, True)
        for name, size in (("Show - 01.mkv", 10), ("Show - 02.mkv", 500)):
            with open(os.path.join(tmp, name), "wb") as f:
                f.write(b"\0" * size)
        self.assertTrue(te.video_in(tmp, "Show - 01.mkv").endswith("Show - 01.mkv"))
        self.assertTrue(te.video_in(tmp).endswith("Show - 02.mkv"))


# ------------------------------------------------------------------ Matroska

def ebml(eid, payload):
    if isinstance(payload, int):
        payload = payload.to_bytes(max(1, (payload.bit_length() + 7) // 8), "big")
    if isinstance(payload, str):
        payload = payload.encode()
    return eid + b"\x01" + len(payload).to_bytes(7, "big") + payload


def block(track, rel, data):
    return bytes([0x80 | track]) + rel.to_bytes(2, "big", signed=True) + b"\x00" + data


ASS_HEADER = ("[Script Info]\nScriptType: v4.00+\n\n[V4+ Styles]\nFormat: Name, Fontname\n"
              "Style: Default,Arial\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, "
              "MarginR, MarginV, Effect, Text")


def make_mkv(path, arabic=False, lines=(("Hello", 1.0), ("{\\an8}Second\\Nline", 5.0))):
    track = lambda n, kind, codec, lang, private=b"": ebml(b"\xAE", (                 # noqa: E731
        ebml(b"\xD7", n) + ebml(b"\x83", kind) + ebml(b"\x86", codec) + ebml(b"\x22\xB5\x9C", lang)
        + (ebml(b"\x63\xA2", private) if private else b"")))
    tracks = track(1, 1, "V_MPEG4/ISO/AVC", "und") + track(2, 17, "S_TEXT/ASS", "eng", ASS_HEADER.encode())
    if arabic:
        tracks += track(3, 17, "S_TEXT/ASS", "ara", ASS_HEADER.encode())
    # Silent PCM audio: a stream a real player can decode, so it keeps the file open.
    import struct
    tracks += ebml(b"\xAE", ebml(b"\xD7", 9) + ebml(b"\x83", 2) + ebml(b"\x86", "A_PCM/INT/LIT")
                   + ebml(b"\xE1", ebml(b"\xB5", struct.pack(">d", 8000.0)) + ebml(b"\x9F", 1)
                          + ebml(b"\x62\x64", 16)))

    def group(i, text, rel):
        return ebml(b"\xA0", ebml(b"\xA1", block(2, rel, f"{i},0,Default,,0,0,0,,{text}".encode()))
                    + ebml(b"\x9B", 2000))
    # A block's time is 16 bits from its cluster's (32 s): later lines get a
    # cluster of their own.
    near = [(i, text, t) for i, (text, t) in enumerate(lines) if int(t * 1000) - 1000 < 32000]
    far = [(i, text, t) for i, (text, t) in enumerate(lines) if int(t * 1000) - 1000 >= 32000]
    groups = b"".join(group(i, text, int(t * 1000) - 1000) for i, text, t in near)
    audio = b"".join(ebml(b"\xA3", block(9, ms, b"\0" * 1600)) for ms in range(0, 10000, 100))
    cluster = ebml(b"\x1F\x43\xB6\x75", ebml(b"\xE7", 1000) + ebml(b"\xA3", block(1, 0, b"\0" * 5000))
                   + audio + groups)
    cluster += b"".join(ebml(b"\x1F\x43\xB6\x75", ebml(b"\xE7", int(t * 1000)) + group(i, text, 0))
                        for i, text, t in far)
    segment = (ebml(b"\x15\x49\xA9\x66", ebml(b"\x2A\xD7\xB1", 1_000_000))
               + ebml(b"\x16\x54\xAE\x6B", tracks) + cluster)
    with open(path, "wb") as f:
        f.write(ebml(b"\x1A\x45\xDF\xA3", ebml(b"\x42\x82", "matroska")) + ebml(b"\x18\x53\x80\x67", segment))


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aed_subs_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.video = os.path.join(self.tmp, "Show Ep10.mkv")


class MatroskaTests(Tmp):
    def test_subtitle_tracks_and_their_lines(self):
        make_mkv(self.video)
        tracks = subs.subtitle_tracks(self.video)
        self.assertEqual([(2, "S_TEXT/ASS", "eng")], [(t["number"], t["codec"], t["lang"]) for t in tracks])
        self.assertFalse(any(subs.is_arabic(t) for t in tracks))
        cues = subs.extract_track(self.video, 2)
        self.assertEqual([(1.0, 3.0), (5.0, 7.0)], [(round(s, 3), round(e, 3)) for s, e, _d in cues])
        ass = subs.track_to_ass(tracks[0], cues)
        self.assertIn("[V4+ Styles]", ass)
        self.assertIn("Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,Hello", ass)
        self.assertEqual([1.0, 5.0], subs.starts(ass))

    def test_the_english_track_is_translated_even_when_it_is_srt(self):
        # Hyouken no Majutsushi II Ep9: English as SRT, then Chinese ASS tracks.
        from unittest import mock
        tracks = [{"number": 3, "codec": "S_TEXT/UTF8", "lang": "en", "name": "", "private": b""},
                  {"number": 4, "codec": "S_TEXT/ASS", "lang": "zh", "name": "Simplified",
                   "private": ASS_HEADER.encode()}]
        cues = {3: [(5.99, 11.12, "We just have to pray that\r\nthe <i>world</i> will be at peace."),
                    (1.44, 4.94, "<font color=\"#fff\">Listen, okay?</font>"), (6.0, 7.0, "  ")],
                4: [(1.44, 4.94, "0,0,Default,,0,0,0,,听好了")]}
        with mock.patch.object(subs, "subtitle_tracks", return_value=tracks), \
                mock.patch.object(subs, "extract_track", side_effect=lambda _v, n: cues[n]):
            ass = subs.english_ass("x.mkv")
            self.assertNotIn("听好了", ass)
            self.assertIn("[V4+ Styles]", ass)
            self.assertEqual(["Dialogue: 0,0:00:01.44,0:00:04.94,Default,,0,0,0,,Listen, okay?",
                              "Dialogue: 0,0:00:05.99,0:00:11.12,Default,,0,0,0,,We just have to pray "
                              "that\\Nthe {\\i1}world{\\i0} will be at peace."],
                             [l for l in ass.splitlines() if l.startswith("Dialogue:")])
            self.assertEqual([1.44, 5.99], subs.starts(ass))
            # English ASS beats English SRT; only another language's track: nothing.
            eng_ass = dict(tracks[1], number=5, lang="eng")
            with mock.patch.object(subs, "subtitle_tracks", return_value=tracks + [eng_ass]):
                cues[5] = [(1.0, 2.0, "0,0,Default,,0,0,0,,Hello")]
                self.assertIn(",Hello", subs.english_ass("x.mkv"))
            with mock.patch.object(subs, "subtitle_tracks", return_value=tracks[1:]):
                self.assertIsNone(subs.english_ass("x.mkv"))

    def test_an_arabic_track_is_seen_and_other_files_have_none(self):
        make_mkv(self.video, arabic=True)
        self.assertTrue(any(subs.is_arabic(t) for t in subs.subtitle_tracks(self.video)))
        mp4 = os.path.join(self.tmp, "x.mp4")
        with open(mp4, "wb") as f:
            f.write(b"\0" * 100)
        self.assertEqual([], subs.subtitle_tracks(mp4))


SRT = "1\n00:00:03,000 --> 00:00:05,000\nمرحبا\n\n2\n00:00:07,000 --> 00:00:09,000\nسطر\n"


class TimingTests(unittest.TestCase):
    def test_offset_found_and_shifted(self):
        offset, share = subs.best_offset([1.0, 5.0, 9.0, 20.0], subs.starts(SRT))
        self.assertEqual((-2.0, 1.0), (offset, share))
        shifted = subs.shift(SRT, offset)
        self.assertIn("00:00:01,000 --> 00:00:03,000", shifted)
        self.assertEqual([1.0, 5.0], subs.starts(shifted))
        ass = "Dialogue: 0,0:00:10.00,0:00:12.50,Default,,0,0,0,,x"
        self.assertIn("0:00:08.50,0:00:11.00", subs.shift(ass, -1.5))

    def test_unrelated_timings_dont_agree(self):
        _offset, share = subs.best_offset([1.0, 50.0], [3.0, 7.0, 13.0, 31.0])
        self.assertLess(share, subs.ALIGN_NEEDED)
        self.assertEqual((0.0, 0.0), subs.best_offset([], [1.0]))

    def test_zip_with_the_season_picks_the_episode(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("Show - 09.srt", "x")
            z.writestr("Show - 10.srt", SRT.encode("cp1256"))
        text, ext = subs.subtitle_from_zip(buf.getvalue(), 10)
        self.assertEqual(".srt", ext)
        self.assertIn("مرحبا", text)                                       # cp1256 read right
        self.assertIsNone(subs.subtitle_from_zip(b"not a zip", 10))


class DirectionTests(unittest.TestCase):
    RLE, PDF = "‫", "‬"

    def test_arabic_ass_lines_become_right_to_left_once(self):
        ass = ("[Script Info]\nScriptType: v4.00+\n\n[Events]\n"
               "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
               "Dialogue: 0,0:13:54.50,0:13:56.92,Q0,,0,0,0,,درجة خطر B…\n"
               "Dialogue: 0,0:03:09.71,0:03:13.00,Q1,,0,0,0,,{\\pos(102,482)}{\\an7}الحلقة 1:\\Nثانٍ, ok\n"
               "Dialogue: 0,0:00:01.00,0:00:02.00,Q0,,0,0,0,,English only\n")
        fixed = subs.fix_direction(ass)
        lines = fixed.split("\n")
        self.assertTrue(lines[5].endswith(f",,{self.RLE}درجة خطر B…{self.PDF}"))
        self.assertTrue(lines[6].endswith(
            f"{{\\pos(102,482)}}{{\\an7}}{self.RLE}الحلقة 1:{self.PDF}\\N{self.RLE}ثانٍ, ok{self.PDF}"))
        self.assertTrue(lines[7].endswith(",,English only"))               # no Arabic: as it was
        self.assertEqual(fixed, subs.fix_direction(fixed))                  # a second run changes nothing

    def test_srt_text_lines_only(self):
        srt = "1\n00:00:01,000 --> 00:00:02,000\nأحمد: Hello يا صديقي\n- 3 يونيو\n\n2\n00:00:03,000 --> 00:00:04,000\nOK\n"
        lines = subs.fix_direction(srt).split("\n")
        self.assertEqual(["1", "00:00:01,000 --> 00:00:02,000"], lines[:2])
        self.assertEqual(f"{self.RLE}أحمد: Hello يا صديقي{self.PDF}", lines[2])
        self.assertEqual(f"{self.RLE}- 3 يونيو{self.PDF}", lines[3])
        self.assertEqual("OK", lines[7])

    def test_a_saved_file_is_fixed_in_place(self):
        tmp = tempfile.mkdtemp(prefix="aed_rtl_")
        self.addCleanup(shutil.rmtree, tmp, True)
        video = os.path.join(tmp, "Show Ep1.mkv")
        self.assertFalse(subs.fix_sidecar(video))                           # nothing beside it
        os.makedirs(os.path.dirname(subs.sidecar(video, ".srt")))
        with open(subs.sidecar(video, ".srt"), "wb") as f:
            f.write("1\r\n00:00:01,000 --> 00:00:02,000\r\nدرجة B\r\n".encode("utf-8-sig"))
        self.assertTrue(subs.fix_sidecar(video))
        self.assertFalse(subs.fix_sidecar(video))
        with open(subs.sidecar(video, ".srt"), encoding="utf-8-sig") as f:
            self.assertIn(f"{self.RLE}درجة B{self.PDF}", f.read())


class SubsFolderTests(unittest.TestCase):
    def test_files_go_in_the_subtitles_folder_and_old_ones_move_there(self):
        tmp = tempfile.mkdtemp(prefix="aed_subdir_")
        self.addCleanup(shutil.rmtree, tmp, True)
        video = os.path.join(tmp, "Show Ep2.mkv")
        self.assertEqual(os.path.join(tmp, "Subtitles", "Show Ep2.ar.ass"), subs.sidecar(video, ".ass"))
        old = os.path.join(tmp, "Show Ep2.ar.srt")
        with open(old, "w", encoding="utf-8") as f:
            f.write("1\n00:00:01,000 --> 00:00:02,000\nمرحبا\n")
        self.assertEqual(old, subs.existing_sidecar(video))
        self.assertTrue(subs.fix_sidecar(video))
        self.assertFalse(os.path.exists(old))
        self.assertEqual(subs.sidecar(video, ".srt"), subs.existing_sidecar(video))
        self.assertFalse(subs.fix_sidecar(video))                      # done: nothing more

    def test_subdl_is_searched_without_the_season_words_too(self):
        self.assertEqual(["Tensei Shitara Ken Deshita II", "Tensei Shitara Ken Deshita"],
                         subs.subdl_names(["Tensei Shitara Ken Deshita II"]))
        self.assertEqual(["Sousou no Frieren 2nd Season", "Frieren", "Sousou no Frieren"],
                         subs.subdl_names(["Sousou no Frieren 2nd Season", "Frieren"]))

    def test_the_stub_entry_doesnt_stop_the_search(self):
        tmp = tempfile.mkdtemp(prefix="aed_stub_")
        self.addCleanup(shutil.rmtree, tmp, True)
        video = os.path.join(tmp, "Tensei Shitara Ken Deshita II Ep2.mkv")
        asked = []
        with mock.patch.object(subs, "subtitle_tracks", return_value=[]), \
                mock.patch.object(subs, "subdl_search",
                                  side_effect=lambda k, name, s, ep, r: asked.append(name) or (
                                      [{"release": "[Mr-Shahers] Tensei Shitara Ken Deshita II - 02", "url": "u"}]
                                      if "II" not in name else [])), \
                mock.patch.object(subs, "subtitle_from_zip",
                                  return_value=("1\n00:00:01,000 --> 00:00:02,000\nمرحبا\n", ".srt")):
            got = subs.ensure_arabic(video, ["Tensei Shitara Ken Deshita II"], 2, 2, "key", "",
                                     "Mr-Shahers", request=lambda url: b"zip")
        self.assertEqual("subdl", got)
        self.assertEqual(["Tensei Shitara Ken Deshita II", "Tensei Shitara Ken Deshita"], asked)
        self.assertTrue(os.path.isfile(subs.sidecar(video, ".srt")))


class TranslateTests(unittest.TestCase):
    def test_lines_translated_with_their_position_tags(self):
        ass = ("[Events]\nDialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,{\\an8}Hello\\Nthere\n"
               "Dialogue: 0,0:00:04.00,0:00:05.00,Sign,,0,0,0,,{\\p1}m 0 0 l 10 10\n"
               "Dialogue: 0,0:00:06.00,0:00:07.00,Default,,0,0,0,,Bye, friend")
        seen = []

        def translate(lines):
            seen.extend(lines)
            return [f"AR({line})" for line in lines]
        out = subs.translate_ass(ass, translate)
        self.assertEqual(["Hello\nthere", "Bye, friend"], seen)
        self.assertIn(",,{\\an8}AR(Hello\\Nthere)", out)
        self.assertIn("{\\p1}m 0 0 l 10 10", out)                          # drawing untouched
        self.assertIn(",,AR(Bye, friend)", out)

    def test_deepl_free_key_host_and_batches(self):
        calls = []

        def request(url, data=None, headers=None):
            body = json.loads(data)
            calls.append((url, headers["Authorization"], len(body["text"]), body["target_lang"]))
            return json.dumps({"translations": [{"text": "ع"} for _ in body["text"]]}).encode()
        out = subs.deepl_translate("abc:fx", ["x"] * 120, request)
        self.assertEqual(120, len(out))
        self.assertEqual([50, 50, 20], [c[2] for c in calls])
        self.assertEqual(("https://api-free.deepl.com/v2/translate", "DeepL-Auth-Key abc:fx", "AR"),
                         (calls[0][0], calls[0][1], calls[0][3]))
        subs.deepl_translate("pro-key", ["x"], request)
        self.assertTrue(calls[-1][0].startswith("https://api.deepl.com/"))

    def test_subdl_search(self):
        seen = []

        def request(url, data=None, headers=None):
            seen.append(url)
            return json.dumps({"subtitles": [
                {"release_name": "[Erai-raws] Show - 10", "url": "/subtitle/1-2.zip", "episode": 10},
                {"release_name": "other ep", "url": "/subtitle/3.zip", "episode": 9},
                {"release_name": "season pack", "url": "/subtitle/4.zip", "episode": None}]}).encode()
        found = subs.subdl_search("KEY", "Show", 2, 10, request)
        self.assertEqual(["https://dl.subdl.com/subtitle/1-2.zip", "https://dl.subdl.com/subtitle/4.zip"],
                         [s["url"] for s in found])
        self.assertIn("languages=AR", seen[0])
        self.assertIn("season_number=2", seen[0])


class EnsureArabicTests(Tmp):
    def zip_of(self, text, name="Show - 10.srt"):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(name, text)
        return buf.getvalue()

    def request(self, srt, translated=None):
        calls = []

        def request(url, data=None, headers=None):
            calls.append(url)
            if "api.subdl.com" in url:
                return json.dumps({"subtitles": [{"release_name": "x", "url": "/s.zip", "episode": 10}]}).encode()
            if "dl.subdl.com" in url:
                return self.zip_of(srt)
            body = json.loads(data)
            return json.dumps({"translations": [{"text": "مترجم"} for _ in body["text"]]}).encode()
        return request, calls

    def test_a_video_with_an_arabic_track_needs_nothing(self):
        make_mkv(self.video, arabic=True)
        self.assertEqual("track", subs.ensure_arabic(self.video, ["Show"], 1, 10, "k", "k",
                                                     request=mock.Mock(side_effect=AssertionError)))

    def test_subdl_lined_up_with_the_release(self):
        make_mkv(self.video)                                           # English at 1 s and 5 s
        request, _calls = self.request(SRT)                            # Arabic at 3 s and 7 s
        self.assertEqual("subdl", subs.ensure_arabic(self.video, ["Show"], 1, 10, "KEY", "", request=request))
        with open(subs.sidecar(self.video, ".srt"), encoding="utf-8-sig") as f:
            self.assertEqual([1.0, 5.0], subs.starts(f.read()))
        self.assertEqual("file", subs.ensure_arabic(self.video, ["Show"], 1, 10, "KEY", "", request=request))

    def test_subdl_that_doesnt_line_up_falls_back_to_deepl(self):
        make_mkv(self.video)
        wrong = "1\n00:00:02,000 --> 00:00:03,000\nx\n\n2\n00:01:40,000 --> 00:01:41,000\ny\n"
        request, calls = self.request(wrong)
        self.assertEqual("deepl", subs.ensure_arabic(self.video, ["Show"], 1, 10, "KEY", "DL:fx",
                                                     request=request))
        with open(subs.sidecar(self.video, ".ass"), encoding="utf-8-sig") as f:
            out = f.read()
        self.assertIn("Default,,0,0,0,,‫مترجم‬", out)
        self.assertIn("{\\an8}‫مترجم‬", out)
        self.assertFalse(os.path.exists(subs.sidecar(self.video, ".srt")))

    # 30 English lines at irregular gaps (2-6.5 s, like dialogue), and SubDL's
    # Arabic for a release with a different cut: +2 s, then +8 s from line 15
    # on -- no single shift fits.
    LONG = tuple((f"line {n}", round(1.0 + sum(2 + (k * 37 % 10) / 2 for k in range(n)), 2))
                 for n in range(30))

    @staticmethod
    def srt_of(times):
        return "\n".join(f"{n}\n{subs._srt_time(t)} --> {subs._srt_time(t + 1.5)}\nسطر {n}\n"
                         for n, t in enumerate(times, 1))

    def cut_srt(self):
        return self.srt_of([t + (2 if n < 15 else 8) for n, (_x, t) in enumerate(self.LONG)])

    def test_coverage_counts_the_english_lines_matched(self):
        self.assertEqual(1.0, subs.coverage([1.0, 5.0], [1.2, 4.7, 9.0, 30.0]))   # extra lines: no harm
        self.assertEqual(0.5, subs.coverage([1.0, 5.0], [1.0]))
        self.assertEqual(0.0, subs.coverage([], [1.0]))

    def test_subdl_for_another_cut_is_retimed_by_alass(self):
        make_mkv(self.video, lines=self.LONG)
        request, _calls = self.request(self.cut_srt())
        asked = []

        def align(english, text, ext):
            asked.append((ext, len(subs.starts(english)), len(subs.starts(text))))
            return self.srt_of([t for _x, t in self.LONG])               # what alass gives back
        notes = []
        self.assertEqual("subdl", subs.ensure_arabic(self.video, ["Show"], 1, 10, "KEY", "", request=request,
                                                     align=align, status=notes.append, machine=False))
        self.assertEqual([(".srt", 30, 30)], asked)
        with open(subs.sidecar(self.video, ".srt"), encoding="utf-8-sig") as f:
            self.assertEqual([t for _x, t in self.LONG], subs.starts(f.read()))
        self.assertTrue(any("Re-timing" in n for n in notes))
        self.assertFalse(any(n.startswith("SubDL:") for n in notes))   # not reported as a SubDL error

    def test_an_alass_result_that_still_doesnt_fit_is_not_used(self):
        """alass always returns some timing: a wrong subtitle still covers ~1/4."""
        make_mkv(self.video, lines=self.LONG)
        request, _calls = self.request(self.cut_srt())
        wrong = self.srt_of([t + 1.1 * (n % 5) + 0.6 for n, (_x, t) in enumerate(self.LONG)])
        self.assertIsNone(subs.ensure_arabic(self.video, ["Show"], 1, 10, "KEY", "", request=request,
                                             align=lambda *a: wrong, machine=False))
        self.assertIsNone(subs.existing_sidecar(self.video))
        self.assertIsNone(subs.ensure_arabic(self.video, ["Show"], 1, 10, "KEY", "", request=request,
                                             align=lambda *a: None, machine=False))   # alass missing

    def test_another_releases_arabic_comes_before_subdl(self):
        """A Blu-ray pack without Arabic borrows another release's Arabic track
        (core/animetosho.py), shifted onto this release; SubDL isn't asked."""
        make_mkv(self.video)                                           # English at 1 s and 5 s
        request = mock.Mock(side_effect=AssertionError("SubDL asked"))
        notes = []
        got = subs.ensure_arabic(self.video, ["Show"], 1, 10, "KEY", "", request=request, machine=False,
                                 borrow=lambda: [(SRT, ".srt")], status=notes.append)   # Arabic at 3 s, 7 s
        self.assertEqual("release", got)
        with open(subs.sidecar(self.video, ".srt"), encoding="utf-8-sig") as f:
            self.assertEqual([1.0, 5.0], subs.starts(f.read()))
        self.assertTrue(any("other releases" in n for n in notes))

    def test_a_borrowed_subtitle_that_doesnt_fit_leaves_it_to_subdl(self):
        make_mkv(self.video)
        wrong = "1\n00:00:02,000 --> 00:00:03,000\nx\n\n2\n00:01:40,000 --> 00:01:41,000\ny\n"
        request, calls = self.request(SRT)
        self.assertEqual("subdl", subs.ensure_arabic(self.video, ["Show"], 1, 10, "KEY", "", request=request,
                                                     machine=False, borrow=lambda: [(wrong, ".srt")]))
        self.assertTrue(any("subdl" in c for c in calls))
        broken = mock.Mock(side_effect=RuntimeError("offline"))       # a failing borrow is no failure
        os.remove(subs.sidecar(self.video, ".srt"))
        self.assertEqual("subdl", subs.ensure_arabic(self.video, ["Show"], 1, 10, "KEY", "", request=request,
                                                     machine=False, borrow=broken))

    def test_short_tracks_are_not_retimed(self):
        make_mkv(self.video)                                            # 2 English lines
        request, _calls = self.request("1\n00:00:02,000 --> 00:00:03,000\nx\n\n2\n00:01:40,000 --> 00:01:41,000\ny\n")
        align = mock.Mock(return_value=None)
        subs.ensure_arabic(self.video, ["Show"], 1, 10, "KEY", "", request=request, align=align, machine=False)
        align.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "alass-cli.exe is the Windows build")
    def test_the_bundled_alass_finds_the_cut(self):
        """The real program, offline: a subtitle for another cut comes back fitting."""
        exe = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "alass-cli.exe")
        english = ASS_HEADER + "".join(
            f"Dialogue: 0,{subs._ass_time(t)},{subs._ass_time(t + 1.5)},Default,,0,0,0,,{x}\n" for x, t in self.LONG)
        cut = self.cut_srt()
        self.assertLess(subs.best_offset(subs.starts(english), subs.starts(cut))[1], subs.ALIGN_NEEDED)
        aligned = subs.alass_align(english, cut, ".srt", exe=exe)
        self.assertIsNotNone(aligned)
        self.assertGreaterEqual(subs.coverage(subs.starts(english), subs.starts(aligned)), 0.9)
        self.assertIn("سطر 1", aligned)                                  # the Arabic text kept
        self.assertIsNone(subs.alass_align(english, cut, ".srt", exe=os.path.join(self.tmp, "missing.exe")))

    def test_no_keys_or_services_down_leave_it_alone(self):
        make_mkv(self.video)
        offline = mock.Mock(side_effect=subs.SubsError("URLError"))
        self.assertIsNone(subs.ensure_arabic(self.video, ["Show"], 1, 10, request=offline))
        self.assertIsNone(subs.existing_sidecar(self.video))
        down = mock.Mock(side_effect=subs.SubsError("HTTP 403"))
        notes = []
        self.assertIsNone(subs.ensure_arabic(self.video, ["Show"], 1, 10, "KEY", "DL", request=down,
                                             status=notes.append))
        self.assertTrue(any("SubDL: HTTP 403" in n for n in notes))
        self.assertTrue(any("DeepL: HTTP 403" in n for n in notes))


# ------------------------------------------------------------------ the run

class SubtitleCheckTests(Tmp):
    """The Library's "Find Arabic subtitles" (SubDL for episodes still without)."""

    def test_needs_arabic(self):
        make_mkv(self.video)                                        # English track only
        self.assertTrue(subs.needs_arabic(self.video))
        subs._write(subs.sidecar(self.video, ".srt"), SRT)          # now has a file
        self.assertFalse(subs.needs_arabic(self.video))
        arabic = os.path.join(self.tmp, "Show Ep11.mkv")
        make_mkv(arabic, arabic=True)
        self.assertFalse(subs.needs_arabic(arabic))                 # Crunchyroll's track
        site = os.path.join(self.tmp, "Show Ep12.mp4")              # website: burned in
        with open(site, "wb") as f:
            f.write(b"\0" * 100)
        self.assertFalse(subs.needs_arabic(site))

    def test_check_subdl_adds_what_it_finds_and_stops_asking_after_an_error(self):
        videos = {8: "a", 9: "b", 10: "c"}
        found = {"a": "subdl", "b": "gemini", "c": None}
        with mock.patch.object(subs, "ensure_arabic", side_effect=lambda p, *a, **k: found[p]):
            self.assertEqual({"borrowed": [], "added": [8], "machine": [9], "kept": {}, "missing": [10],
                              "error": None, "translate_error": None},
                             subs.check_subdl(videos, ["Show"], 2, "k", gemini_key="g"))
        keys = []

        def refused(p, names, season, ep, key, *a, status=None, **k):
            keys.append(key)
            if key:
                status("SubDL: HTTP 403")
            return "gemini"
        with mock.patch.object(subs, "ensure_arabic", side_effect=refused):
            self.assertEqual({"borrowed": [], "added": [], "machine": [8, 9, 10], "kept": {}, "missing": [],
                              "error": "HTTP 403", "translate_error": None},
                             subs.check_subdl(videos, ["Show"], 2, "bad"))
        self.assertEqual(["bad", "", ""], keys)                      # SubDL asked once, not per episode

    def test_check_subdl_borrows_from_other_releases_first(self):
        """The Library's "Find Arabic subtitles" asks other releases of each
        episode too, as a download does (Black Clover S2 12, 2026-12-19: only a
        download did, so a Gemini-translated episode could never get the real
        one), each for its own episode."""
        asked, given = [], {}

        def ensure(p, names, season, ep, key, *a, borrow=None, **k):
            given[ep] = borrow
            return "release" if borrow and borrow() else "gemini"
        with mock.patch.object(subs, "ensure_arabic", side_effect=ensure):
            r = subs.check_subdl({8: "a", 9: "b"}, ["Show"], 2, "k", gemini_key="g",
                                 borrow=lambda ep: asked.append(ep) or ([("t", ".ass")] if ep == 8 else []))
            self.assertEqual(([8], [9]), (r["borrowed"], r["machine"]))
            self.assertEqual([8, 9], asked)
            subs.check_subdl({8: "a"}, ["Show"], 2, "k")             # no borrow given: none passed on
            self.assertIsNone(given[8])
        from ui.watch_later_tab import describe_subtitle_check
        kind, title, body = describe_subtitle_check([("Show", r)])
        self.assertEqual(("success", "Arabic subtitles added"), (kind, title))
        self.assertIn("From another release of the episode: Show Ep 8.", body)

    def test_no_gemini_key_means_no_machine_translation(self):
        """Google Translate is gone: without a Gemini key nothing is translated,
        and the episode waits for SubDL."""
        make_mkv(self.video)
        calls = []

        def request(url, data=None, headers=None, timeout=None):
            calls.append(url)
            return b'{"subtitles": []}'
        self.assertIsNone(subs.machine_translate(self.video, request))
        self.assertIsNone(subs.ensure_arabic(self.video, ["Show"], 1, 10, "k", request=request))
        self.assertTrue(all(c.startswith(subs.SUBDL_URL) for c in calls))   # only SubDL was asked
        self.assertIsNone(subs.existing_sidecar(self.video))
        self.assertFalse(hasattr(subs, "google_translate"))

    def test_no_subdl_subtitle_means_a_machine_translation_once(self):
        """SubDL has nothing for the episode: its English subtitles are translated
        (Gemini with a key); a later check keeps that file instead of translating again."""
        make_mkv(self.video)
        calls = []

        def request(url, data=None, headers=None, timeout=None):
            calls.append(url)
            if url.startswith(subs.SUBDL_URL):
                return b'{"subtitles": []}'                                # nothing on SubDL yet
            return gemini_reply(data)
        self.assertEqual("gemini", subs.ensure_arabic(self.video, ["Show II"], 2, 10, "k", request=request,
                                                      gemini_key="g"))
        self.assertTrue(subs.is_machine(subs.existing_sidecar(self.video)))
        calls.clear()
        self.assertIsNone(subs.ensure_arabic(self.video, ["Show II"], 2, 10, "k", request=request,
                                             gemini_key="g"))
        self.assertFalse(any("generativelanguage" in c for c in calls))   # not translated twice
        self.assertTrue(subs.is_machine(subs.existing_sidecar(self.video)))

    def test_a_google_translation_is_redone_by_gemini(self):
        """Hyouken II Ep 8 (2026-11-26): translated by Google while Gemini was busy.
        The Library button then said "no human Arabic subtitle" and left it --
        with a Gemini key it is translated again; if Gemini fails, Google's stays.
        Files like it are still on disk after Google Translate was removed."""
        make_mkv(self.video)
        path = subs.sidecar(self.video, ".ass")
        subs._write(path, "[Script Info]\n" + subs.MACHINE_MARK + "Google Translate): replaced when "
                    "SubDL has a human one.\n\n[Events]\n")
        self.assertEqual("google", subs.machine_engine(path))
        r = subs.check_subdl({10: self.video}, ["Show"], 1, "k", gemini_key="",
                             request=lambda url, **k: b'{"subtitles": []}')
        self.assertEqual({10: "google"}, r["kept"])                            # no key: it stays

        def busy(url, data=None, **k):
            if url.startswith(subs.SUBDL_URL):
                return b'{"subtitles": []}'
            raise subs.SubsError("HTTP 503")
        with mock.patch.object(subs.time, "sleep"):                           # its retries (test_gemini_retry)
            r = subs.check_subdl({10: self.video}, ["Show"], 1, "k", request=busy, gemini_key="g")
        self.assertEqual(({10: "google"}, []), (r["kept"], r["missing"]))      # Gemini busy: the old one stays
        self.assertIn("HTTP 503", r["translate_error"])
        self.assertEqual("google", subs.machine_engine(path))

        def gemini_ok(url, data=None, **k):
            return b'{"subtitles": []}' if url.startswith(subs.SUBDL_URL) else gemini_reply(data)
        r = subs.check_subdl({10: self.video}, ["Show"], 1, "k", request=gemini_ok, gemini_key="g")
        self.assertEqual(([10], {}), (r["machine"], r["kept"]))
        self.assertEqual("gemini", subs.machine_engine(path))
        r = subs.check_subdl({10: self.video}, ["Show"], 1, "k", request=gemini_ok, gemini_key="g")
        self.assertEqual(({10: "gemini"}, []), (r["kept"], r["machine"]))        # Gemini's: not redone

    def test_gemini_translates_the_episode_and_moves_on_when_busy(self):
        calls = []

        def request(url, data=None, headers=None, timeout=None):
            calls.append((url.split("/models/")[1].split(":")[0], timeout))
            self.assertEqual("k", headers["x-goog-api-key"])
            body = json.loads(data.decode("utf-8"))
            self.assertIn("Show II", body["contents"][0]["parts"][0]["text"])       # the title as context
            if len(calls) == 1:
                self.assertEqual({"thinkingBudget": subs.GEMINI_THINKING}, body["generationConfig"]["thinkingConfig"])
                raise subs.SubsError("TimeoutError")                                # too slow: the next
            self.assertEqual({"thinkingBudget": subs.GEMINI_THINKING}, body["generationConfig"]["thinkingConfig"])
            return gemini_reply(data, lambda text: f"ع {text}")
        self.assertEqual(["ع a", "ع b"], subs.gemini_translate("k", ["a", "b"], "Show II", request))
        self.assertEqual([(subs.GEMINI_MODELS[0][0], subs.GEMINI_TIMEOUT), (subs.GEMINI_MODELS[1][0], subs.GEMINI_TIMEOUT)],
                         calls)
        # Every model out of quota: a clear error (the episode then has no translation yet).
        with self.assertRaises(subs.SubsError) as e:
            subs.gemini_translate("k", ["a"], "", lambda *a, **k: (_ for _ in ()).throw(subs.SubsError("HTTP 429")))
        self.assertIn("free daily limit", str(e.exception))
        with self.assertRaises(subs.SubsError):                                     # a refused key: no retry
            subs.gemini_translate("k", ["a"], "", lambda *a, **k: (_ for _ in ()).throw(subs.SubsError("HTTP 400")))

    def test_gemini_models_are_named_exactly(self):
        """Google answered "gemini-2.5-flash" and the "-latest" names with other,
        overloaded models and every episode failed (2026-12-16): only exact,
        current names, each with the small thinking budget."""
        for model, thinking in subs.GEMINI_MODELS:
            self.assertFalse(model.endswith("-latest"), model)
            self.assertNotIn("2.5", model)
            self.assertEqual({"thinkingBudget": subs.GEMINI_THINKING}, thinking)

    def test_a_line_gemini_skips_is_filled_in_its_place(self):
        """Without thinking, Gemini once returned 355 of 356 lines (2026-11-26): by
        number, only that line is filled in, and the lines after it stay put."""
        lines = [f"line {n}" for n in range(1, 9)]
        filled = []

        def fill(missing):
            filled.extend(missing)
            return [f"GT {m}" for m in missing]
        got = subs.gemini_translate("k", lines, "", lambda *a, data=None, **k: gemini_reply(
            data, lambda text: f"ع {text}", drop={3}), fill=fill)
        self.assertEqual(["line 3"], filled)
        self.assertEqual(["ع line 1", "ع line 2", "GT line 3", "ع line 4"], got[:4])
        self.assertEqual("ع line 8", got[7])                               # nothing shifted
        with self.assertRaises(subs.SubsError):                            # most lines missing: not trusted
            subs.gemini_translate("k", lines, "", lambda *a, data=None, **k: gemini_reply(
                data, drop={1, 2, 3, 4, 5}), fill=fill)

    def test_by_default_gemini_is_asked_again_for_a_skipped_line(self):
        """No Google Translate to fill a skipped line: Gemini gets just that line
        again; skipped twice, it stays in English rather than leaving a gap."""
        lines = [f"line {n}" for n in range(1, 9)]
        asks = []

        def request(url, data=None, **k):
            asks.append(len(json.loads(data)["contents"][0]["parts"][0]["text"]))
            return gemini_reply(data, lambda text: f"ع {text}", drop={3} if len(asks) == 1 else ())
        got = subs.gemini_translate("k", lines, "", request)
        self.assertEqual(2, len(asks))                                     # the episode, then line 3 alone
        self.assertEqual(["ع line 2", "ع line 3", "ع line 4"], got[1:4])

        def skips_it_again(url, data=None, **k):
            return gemini_reply(data, lambda text: f"ع {text}", drop={3} if "line 4" in data.decode() else {1})
        got = subs.gemini_translate("k", lines, "", skips_it_again)
        self.assertEqual(["ع line 2", "line 3", "ع line 4"], got[1:4])

    def test_speaker_labels_are_dropped(self):
        """Gemini names who speaks to whom before each line (so the Arabic gets
        their gender right); only the Arabic is kept, each part's dash too."""
        labels = {"a": "Ray > Stella | ماذا ستفعلين؟",
                  "b\nc": "- Lydia > students | - يسعدني لقاؤكم.\nstudents > Lydia | - ليديا؟!",
                  "d\ne": "ستيلا...| Maria > Stella | ماريا!",            # run together (2026-11-27)
                  "f\ng": "Nate > Carol (f) | اخرسي!\n- عجوز!",
                  "h": "سعر > 5 | دولار"}
        got = subs.gemini_translate("k", list(labels), "", lambda *a, data=None, **k: gemini_reply(
            data, lambda text: labels[text]), fill=lambda m: m)
        self.assertEqual(["ماذا ستفعلين؟", "- يسعدني لقاؤكم.\n- ليديا؟!", "- ستيلا...\n- ماريا!",
                          "اخرسي!\n- عجوز!", "سعر > 5 | دولار"], got)
        self.assertIn("speaker > listener | Arabic", subs.GEMINI_PROMPT)

    def test_an_answer_out_of_step_goes_to_the_next_model(self):
        """An answer missing its last line has usually skipped one in the middle and
        numbered the rest one too low (2026-11-27): the next model is asked instead."""
        lines = [f"line {n}" for n in range(1, 6)]
        calls = []

        def request(url, data=None, **k):
            calls.append(url.split("/models/")[1].split(":")[0])
            return gemini_reply(data, lambda text: f"ع {text}", drop={5} if len(calls) == 1 else ())
        self.assertEqual([f"ع line {n}" for n in range(1, 6)], subs.gemini_translate("k", lines, "", request))
        self.assertEqual([m for m, _ in subs.GEMINI_MODELS[:2]], calls)
        with self.assertRaises(subs.SubsError) as e:                       # never in step: not trusted
            subs.gemini_translate("k", lines, "", lambda *a, data=None, **k: gemini_reply(data, drop={5}))
        self.assertIn("out of step", str(e.exception))

    def test_the_cast_and_their_gender_go_to_gemini(self):
        """English subtitles rarely say who speaks: AniList's characters and their
        gender go with the lines. "Show II" isn't on AniList; "Show" is."""
        asked = []
        cast = {"data": {"Media": {"characters": {"edges": [
            {"node": {"name": {"full": "Ray White", "alternative": ["Lily White"]}, "gender": "Male"}},
            {"node": {"name": {"full": "Carol Caroline", "alternative": []}, "gender": "Female"}},
            {"node": {"name": {"full": "Kinokon", "alternative": None}, "gender": None}}]}}}}

        def request(url, data=None, headers=None, timeout=None):
            if url == subs.ANILIST_URL:
                name = json.loads(data)["variables"]["s"]
                asked.append(name)
                if name == "Show II":
                    raise subs.SubsError("HTTP 404")
                return json.dumps(cast).encode()
            self.assertIn("Carol Caroline: female\n", json.loads(data)["contents"][0]["parts"][0]["text"])
            return gemini_reply(data)
        self.assertEqual(["Ray White: male (also Lily White)", "Carol Caroline: female"],
                         subs.anime_cast(["Show II"], request))
        self.assertEqual(["Show II", "Show"], asked)
        make_mkv(self.video)
        path, engine = subs.machine_translate(self.video, request, gemini_key="k", title="Show II")
        self.assertEqual("gemini", engine)
        down = mock.Mock(side_effect=subs.SubsError("URLError"))
        self.assertEqual([], subs.anime_cast(["Show II"], down))           # AniList down: translated anyway

    def test_machine_translate_marks_the_engine_and_writes_nothing_when_gemini_fails(self):
        make_mkv(self.video)

        def request(url, data=None, headers=None, timeout=None):
            raise subs.SubsError("HTTP 503")
        with self.assertRaises(subs.SubsError), mock.patch.object(subs.time, "sleep"):   # Gemini down: no fallback
            subs.machine_translate(self.video, request, gemini_key="k")
        self.assertIsNone(subs.existing_sidecar(self.video))
        path, engine = subs.machine_translate(self.video, lambda u, data=None, **k: gemini_reply(data),
                                              gemini_key="k")
        self.assertEqual("gemini", engine)
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
        self.assertIn(subs.MACHINE_MARK + "Gemini)", text)
        self.assertIn(subs.RLE + "أهلا" + subs.PDF, text)
        self.assertTrue(subs.is_machine(path))

    def test_machine_translation_is_marked_and_a_human_one_replaces_it(self):
        make_mkv(self.video)

        def request(url, data=None, headers=None, timeout=None):
            return gemini_reply(data, lambda text: "مرحبا")
        path, engine = subs.machine_translate(self.video, request, gemini_key="k")
        self.assertEqual((subs.sidecar(self.video, ".ass"), "gemini"), (path, engine))
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
        self.assertIn(subs.MACHINE_NOTE, text)
        self.assertIn(subs.RLE + "مرحبا" + subs.PDF, text)            # right to left
        self.assertNotIn(",Hello", text)
        self.assertTrue(subs.is_machine(path))
        self.assertTrue(subs.needs_arabic(self.video))                # SubDL is still wanted
        # SubDL now has a human one, lined up with the English track (1 s, 5 s).
        human = "1\n00:00:01,000 --> 00:00:03,000\nأهلا\n\n2\n00:00:05,000 --> 00:00:07,000\nسطر\n"

        def subdl(url, data=None, headers=None):
            if url.startswith(subs.SUBDL_URL):
                return json.dumps({"subtitles": [{"url": "/s/1.zip", "release_name": "x", "episode": 10}]}).encode()
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("ep10.srt", human)
            return buf.getvalue()
        self.assertEqual("subdl", subs.ensure_arabic(self.video, ["Show"], 1, 10, "k", request=subdl))
        self.assertEqual(subs.sidecar(self.video, ".srt"), subs.existing_sidecar(self.video))
        self.assertTrue(os.path.exists(os.path.splitext(path)[0] + ".machine.ass"))   # kept, not loaded
        self.assertFalse(subs.needs_arabic(self.video))

    def test_the_progress_popup(self):
        from PyQt6.QtWidgets import QApplication, QWidget
        from ui import watch_later_tab as wlt
        app = QApplication.instance() or QApplication([])
        from ui.library_subtitles import subtitle_step
        self.assertEqual((0.1, False), subtitle_step("Ep 8: Looking for Arabic subtitles on SubDL..."))
        self.assertEqual((0.2, True), subtitle_step("Translating the English subtitles to Arabic (Gemini)..."))
        win = QWidget()
        dlg = wlt.SubsProgressDialog("Show II", 2, win)
        self.addCleanup(win.deleteLater)
        dlg.set_status("Ep 8: Looking for Arabic subtitles on SubDL...")
        self.assertEqual(50, dlg.bar.value())                          # 10% of the first of two
        self.assertEqual("Ep 8: Looking for Arabic subtitles on SubDL…", dlg.lbl_status.text())
        self.assertEqual("Episode 1 of 2", dlg.lbl_count.text())
        dlg.episode_done(1)
        dlg.set_status("Ep 9: Translating the English subtitles to Arabic (Gemini)...")
        self.assertTrue(dlg._timer.isActive())                         # one long request: the bar creeps
        dlg._creep_start -= 600
        dlg._tick()
        self.assertAlmostEqual(950, dlg.bar.value(), delta=1)          # eases to 90% of the episode, no further
        dlg.set_status("Ep 9: Looking for Arabic subtitles on SubDL...")   # never moves backwards
        self.assertAlmostEqual(950, dlg.bar.value(), delta=1)
        dlg.finish("Arabic subtitles added", "From SubDL: Ep 8.")
        self.assertEqual((1000, "Done", "2 of 2 episodes checked"),
                         (dlg.bar.value(), dlg.yesButton.text(), dlg.lbl_count.text()))
        self.assertFalse(dlg._timer.isActive())
        app.processEvents()

    def test_the_library_jobs_and_the_message(self):
        from ui import watch_later_tab as wlt
        folder = os.path.join(self.tmp, "Show II")
        os.makedirs(folder)
        make_mkv(os.path.join(folder, "Show II Ep8.mkv"))
        make_mkv(os.path.join(folder, "Show II Ep9.mkv"))
        make_mkv(os.path.join(folder, "Show II Ep7.mkv"), arabic=True)
        entry = {"title": "Show", "parts": [{"profile": "Show II", "label": ""}]}
        with mock.patch.object(wlt, "_download_dir", return_value=self.tmp), \
                mock.patch("core.torrent.show_names", return_value=(["Show II", "Show"], 2)):
            jobs = wlt.subtitle_jobs(entry)
        self.assertEqual(1, len(jobs))
        label, names, season, videos = jobs[0]
        self.assertEqual(("", ["Show II", "Show"], 2, [8, 9]), (label, names, season, sorted(videos)))
        kind, title, body = wlt.describe_subtitle_check(
            [("", {"added": [8], "machine": [9], "missing": [10], "error": None})])
        self.assertEqual("success", kind)
        self.assertIn("From SubDL: Ep 8.", body)
        self.assertIn("Machine-translated now (SubDL has none yet): Ep 9.", body)
        self.assertIn("No Arabic for Ep 10: it has no English subtitles", body)
        # The screenshot case: an earlier machine translation kept, said so plainly.
        kind, title, body = wlt.describe_subtitle_check(
            [("", {"added": [], "machine": [], "kept": {8: "gemini"}, "missing": [], "error": None})])
        self.assertEqual(("info", "Ep 8 keeps its Gemini translation; SubDL has no human one yet."), (kind, body))
        kind, title, body = wlt.describe_subtitle_check(
            [("", {"added": [], "machine": [], "kept": {8: "google"}, "missing": [], "error": None,
                   "translate_error": "Gemini: HTTP 503: it is busy or too slow, try again later"})])
        self.assertEqual("warning", kind)
        self.assertIn("Ep 8 keeps its old Google Translate version -- Gemini couldn't redo it (HTTP 503", body)
        # Translation on but no Gemini key: says what to add, not "no English subtitles".
        kind, _t, body = wlt.describe_subtitle_check(
            [("", {"added": [], "machine": [], "missing": [9], "error": None})], gemini_missing=True)
        self.assertEqual("warning", kind)
        self.assertIn("No Arabic for Ep 9.", body)
        self.assertIn("Add a Gemini key in Settings > Subtitles", body)
        kind, _t, body = wlt.describe_subtitle_check(
            [("", {"added": [], "machine": [9], "missing": [], "error": "HTTP 403"})])
        self.assertEqual("warning", kind)
        self.assertIn("SubDL key in Settings", body)
        self.assertIn("Machine-translated", body)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aed_torrun_")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_seeding_stops_when_the_file_is_complete(self):
        from core import torrent_engine as te
        cmd = te.aria2_command("r.torrent", self.tmp)
        self.assertIn("--seed-time=0", cmd)
        self.assertIn("r.torrent", cmd)

    def test_the_biggest_video_in_the_torrent(self):
        from core import torrent_engine as te
        os.makedirs(os.path.join(self.tmp, "sub"))
        for name, size in (("a.mkv", 10), (os.path.join("sub", "b.mkv"), 50), ("c.txt", 99)):
            with open(os.path.join(self.tmp, name), "wb") as f:
                f.write(b"\0" * size)
        self.assertTrue(te.video_in(self.tmp).endswith("b.mkv"))

    def test_a_run_downloads_names_subtitles_and_reports(self):
        from core import selenium_engine as se
        from core import torrent_engine as te
        from core.signals import signals
        release = {"title": FRIEREN_10, "torrent": "https://nyaa.si/download/2.torrent", "hash": "ab" * 20,
                   "group": "Erai-raws", "arabic": True, "res": "1080p"}

        def fake_download(ep, torrent_file, temp_dir, task_id, file_index=None, give_up=None):
            order.append(ep)
            with open(os.path.join(temp_dir, f"[Erai-raws] Show - {ep:02d}.mkv"), "wb") as f:
                f.write(b"\0" * 100)
            return True
        finished, reports, history, statuses, order = [], [], [], [], []
        signals.task_finished.connect(finished.append)
        signals.run_report.connect(reports.append)
        def on_status(text, _color):
            statuses.append(text)
        # Direct: an episode's status comes from its download's own thread.
        signals.update_status.connect(on_status, Qt.ConnectionType.DirectConnection)
        self.addCleanup(signals.task_finished.disconnect, finished.append)
        self.addCleanup(signals.run_report.disconnect, reports.append)
        self.addCleanup(signals.update_status.disconnect, on_status)
        with mock.patch.object(te.torrent, "show_names", return_value=(["Show"], 1)), \
                mock.patch.object(te.torrent, "find_release",
                                  side_effect=lambda n, s, ep, q, g, prefer=None, skip=(): release if ep != 3 else None), \
                mock.patch.object(te, "download_torrent", side_effect=fake_download), \
                mock.patch("utils.arabic_subs.ensure_arabic", return_value="track"), \
                mock.patch("utils.database.log_history", side_effect=lambda *a: history.append(a)), \
                mock.patch("utils.watch_later.start_download",
                           side_effect=lambda p: order.append(("library", p))), \
                mock.patch("utils.watch_later.note_downloaded") as noted, \
                mock.patch("utils.skip_times.queue_folder"), \
                mock.patch.object(te, "ARIA2C_PATH", __file__), \
                mock.patch.object(te.time, "sleep"):
            te.run_torrent_task("Show", [1, 2, 3], self.tmp, "", "", 100,
                                get=lambda url, timeout=None: b"d8:announce0:e")
        folder = os.path.join(self.tmp, "Show")
        self.assertEqual(["Show Ep1.mkv", "Show Ep2.mkv"], sorted(os.listdir(folder)))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, te.TEMP_DIR)))   # cleaned up
        self.assertEqual([[3]], finished)
        self.assertEqual([1, 2, 3], reports[0]["episodes"])
        self.assertEqual(("Show", "1-3", "Partial"), history[0][:3])
        self.assertIn("torrent", history[0][3])
        noted.assert_called_once_with("Show", [1, 2])
        self.assertEqual([("library", "Show"), 1, 2], order)       # in the Library before any episode
        self.assertFalse(se.cancel_event.is_set())
        # The status line names the release in plain words, never its raw name.
        self.assertIn("Status: Ep 1: Crunchyroll stream by Erai-raws, 1080p", statuses)
        self.assertFalse(any(FRIEREN_10 in s for s in statuses))

    def test_finished_episodes_leave_the_resume_record(self):
        """Black Clover S2 Ep 10 (2026-12-05): downloaded by torrent, yet the next
        launch asked to continue it -- only the site engine dropped finished
        episodes from unfinished_session."""
        from core import torrent_engine as te

        def fake_download(ep, source, temp_dir, task_id, file_index=None, give_up=None):
            with open(os.path.join(temp_dir, "x.mkv"), "wb") as f:
                f.write(b"\0")
            return True
        release = {"title": FRIEREN_10, "torrent": "t", "hash": "ab" * 20, "group": "Erai-raws"}
        session = {"site": "Show", "episodes": [10, 11], "source": "torrent"}
        # No signals: a window another test left open would drop the record itself, as the
        # app does once a download has ended (ui/download_queue.py).
        with mock.patch.dict("utils.config.app_settings", {"unfinished_session": session}), \
                mock.patch("utils.config.save_config") as saved, mock.patch.object(te, "signals", mock.Mock()), \
                mock.patch.object(te.torrent, "show_names", return_value=(["Show"], 2)), \
                mock.patch.object(te.torrent, "find_release",
                                  side_effect=lambda n, s, ep, *a, **k: release if ep == 10 else None), \
                mock.patch.object(te, "download_torrent", side_effect=fake_download), \
                mock.patch("utils.arabic_subs.ensure_arabic", return_value="track"), \
                mock.patch("utils.database.log_history"), \
                mock.patch("utils.watch_later.note_downloaded"), \
                mock.patch("utils.skip_times.queue_folder"), \
                mock.patch.object(te, "ARIA2C_PATH", __file__), \
                mock.patch.object(te.time, "sleep"):
            from utils.config import app_settings
            te.run_torrent_task("Show", [10, 11], self.tmp, "", "", 100, get=lambda u, timeout=None: b"d8:e")
            self.assertEqual([11], app_settings["unfinished_session"]["episodes"])   # Ep 11 failed: kept
            te.run_torrent_task("Show", [11], self.tmp, "", "", 100, get=lambda u, timeout=None: b"d8:e")
            self.assertEqual([11], app_settings["unfinished_session"]["episodes"])
            release_for_11 = dict(release, hash="cd" * 20)
            with mock.patch.object(te.torrent, "find_release", return_value=release_for_11):
                te.run_torrent_task("Show", [11], self.tmp, "", "", 100, get=lambda u, timeout=None: b"d8:e")
            self.assertNotIn("unfinished_session", app_settings)                     # all done: no prompt
        self.assertTrue(saved.called)

    def test_a_dead_torrent_gives_way_to_the_next_release(self):
        from core import torrent_engine as te
        dead = {"title": "dead", "torrent": "", "magnet": "magnet:?xt=urn:btih:" + "99" * 20,
                "hash": "99" * 20, "group": "Wolfmax4k", "source": "torrentio"}
        good = {"title": FRIEREN_10, "torrent": "https://nyaa.si/download/2.torrent", "hash": "ab" * 20,
                "group": "Erai-raws"}
        skips, sources = [], []

        def find(n, s, ep, q, g, prefer=None, skip=()):
            skips.append(list(skip))
            return dead if not skip else good

        def fake_download(ep, source, temp_dir, task_id, file_index=None, give_up=None):
            sources.append(source)
            if source.startswith("magnet:"):
                return False                                   # never got its metadata
            with open(os.path.join(temp_dir, "x.mkv"), "wb") as f:
                f.write(b"\0")
            return True
        with mock.patch.object(te.torrent, "show_names", return_value=(["Show"], 1)), \
                mock.patch.object(te.torrent, "find_release", side_effect=find), \
                mock.patch.object(te, "download_torrent", side_effect=fake_download), \
                mock.patch("utils.arabic_subs.ensure_arabic", return_value="track"), \
                mock.patch("utils.database.log_history"), \
                mock.patch("utils.watch_later.note_downloaded"), \
                mock.patch("utils.skip_times.queue_folder"), \
                mock.patch.object(te, "ARIA2C_PATH", __file__), \
                mock.patch.object(te.time, "sleep"):
            te.run_torrent_task("Show", [1], self.tmp, "", "", 100, get=lambda u, timeout=None: b"d8:e")
        self.assertEqual([[], ["99" * 20]], skips)
        self.assertTrue(sources[0].startswith("magnet:"))
        self.assertEqual(["Show Ep1.mkv"], os.listdir(os.path.join(self.tmp, "Show")))

    def test_no_arabic_anywhere_still_takes_the_torrent_and_translates(self):
        """No Arabic track and nothing on SubDL (Hyouken II Ep 7, 2026-11-19): the
        torrent is downloaded anyway -- ensure_arabic machine-translates it -- and
        the website only gets episodes with no torrent at all."""
        from core import torrent_engine as te
        release = {"title": "[SubsPlease] Show S2 - 07 (1080p)", "torrent": "t", "hash": "ee" * 20,
                   "group": "SubsPlease", "arabic": False}
        downloads, keys = [], []

        def fake_download(ep, source, temp_dir, task_id, file_index=None, give_up=None):
            downloads.append(ep)
            with open(os.path.join(temp_dir, "x.mkv"), "wb") as f:
                f.write(b"\0")
            return True

        def ensure(*a, gemini_key="", **k):
            keys.append(gemini_key)
            return "gemini"
        fallback = {"headless": True, "concurrency": 2, "step_paths_override": None, "ask_hd": False}
        with mock.patch.dict("utils.config.app_settings", {"gemini_api_key": "g"}), \
                mock.patch.object(te.torrent, "show_names", return_value=(["Show"], 2)), \
                mock.patch.object(te.torrent, "find_release",
                                  side_effect=lambda n, s, ep, *a, **k: release if ep != 8 else None), \
                mock.patch.object(te, "download_torrent", side_effect=fake_download), \
                mock.patch("utils.arabic_subs.ensure_arabic", side_effect=ensure), \
                mock.patch("utils.database.log_history"), \
                mock.patch("utils.watch_later.note_downloaded"), \
                mock.patch("utils.skip_times.queue_folder"), \
                mock.patch.object(te.se, "run_selenium_task") as site, \
                mock.patch.object(te, "ARIA2C_PATH", __file__), \
                mock.patch.object(te.time, "sleep"):
            te.run_torrent_task("Show", [7, 8], self.tmp, "", "", 100, get=lambda u, timeout=None: b"d8:e",
                                site_fallback=fallback)
        self.assertEqual([7], downloads)                               # Ep 7: the torrent, no detour
        self.assertEqual(["g"], keys)                                  # translated with the Gemini key
        self.assertEqual([8], site.call_args.args[1])                  # Ep 8 has no torrent: the website
        self.assertIn("machine-translated by Gemini", te.subtitle_summary({7: "gemini"}))

    def test_torrent_source_lifts_the_websites_episode_limit(self):
        from types import SimpleNamespace
        from ui.downloader_tab import DownloaderWidget
        with mock.patch.dict("ui.downloader_tab.sites_data", {"Show": {"episode_bounds": [1, 8]}}):
            fake = SimpleNamespace(combo_episode_source=True, download_source=lambda: "site")
            self.assertEqual((1, 8), DownloaderWidget._profile_limits(fake, "Show"))
            fake.download_source = lambda: "torrent"
            self.assertIsNone(DownloaderWidget._profile_limits(fake, "Show"))

    def test_subdl_has(self):
        self.assertFalse(subs.subdl_has("", ["Show"], 2, 7))
        with mock.patch.object(subs, "subdl_search", side_effect=lambda k, n, s, e, r: [] if "II" in n else [1]):
            self.assertTrue(subs.subdl_has("k", ["Show II"], 2, 7))     # found under the plain name
        with mock.patch.object(subs, "subdl_search", side_effect=subs.SubsError("HTTP 503")):
            self.assertFalse(subs.subdl_has("k", ["Show"], 2, 7))

    def test_what_nobody_picks_follows_the_setting_or_the_last_pick(self):
        from core import torrent_engine as te
        pick = {"res": "2160p", "group": "Erai-raws", "codec": "HEVC"}
        self.assertEqual((pick, "2160p"), te.saved_preference({"torrent_pick": pick}))
        self.assertEqual((pick, "2160p"), te.saved_preference({"torrent_quality": "720p", "torrent_pick": pick}))
        self.assertEqual((None, "1080p"), te.saved_preference({"torrent_quality": "720p"}))   # old setting
        self.assertEqual((None, "1080p"), te.saved_preference({}))

    def test_episodes_nyaa_doesnt_have_come_from_the_site(self):
        from core import torrent_engine as te
        release = {"title": FRIEREN_10, "torrent": "t", "hash": "cd" * 20, "group": "Erai-raws", "arabic": True}

        def fake_download(ep, torrent_file, temp_dir, task_id, file_index=None, give_up=None):
            with open(os.path.join(temp_dir, "x.mkv"), "wb") as f:
                f.write(b"\0")
            return True
        history, prefs, sources = [], [], []
        te.signals.run_source.connect(sources.append)
        self.addCleanup(te.signals.run_source.disconnect, sources.append)
        fallback = {"headless": True, "concurrency": 2, "step_paths_override": {"a": []}, "ask_hd": True}
        with mock.patch.object(te.torrent, "show_names", return_value=(["Show"], 1)), \
                mock.patch.object(te.torrent, "find_release",
                                  side_effect=lambda n, s, ep, q, g, prefer=None, skip=():
                                  prefs.append((q, prefer)) or (release if ep == 1 else None)), \
                mock.patch.object(te, "download_torrent", side_effect=fake_download), \
                mock.patch("utils.arabic_subs.ensure_arabic", return_value="track"), \
                mock.patch("utils.database.log_history", side_effect=lambda *a: history.append(a)), \
                mock.patch("utils.watch_later.note_downloaded"), \
                mock.patch("utils.skip_times.queue_folder"), \
                mock.patch.object(te.se, "run_selenium_task") as site, \
                mock.patch.object(te, "ARIA2C_PATH", __file__), \
                mock.patch.object(te.time, "sleep"):
            te.run_torrent_task("Show", [1, 2, 3], self.tmp, "hook", "", 100, get=lambda u, timeout=None: b"x",
                                prefer={"res": "720p", "group": "SubsPlease", "codec": "AVC"},
                                site_fallback=fallback)
        site.assert_called_once_with("Show", [2, 3], self.tmp, True, "hook", "", 100, 2, {"a": []}, True)
        self.assertEqual([("Show", "1", "Success")], [h[:3] for h in history])    # the torrent's part
        none = "no torrent was found"                                             # Active Tasks says why
        self.assertEqual([{"source": "torrent"}, {"source": "website", "why": {2: none, 3: none},
                                                  "done": 1, "total": 3}], sources)
        self.assertEqual("720p", prefs[0][0])                                     # the pick's resolution
        self.assertEqual("SubsPlease", prefs[0][1]["group"])

    def test_subtitle_summary(self):
        from core import torrent_engine as te
        self.assertEqual("Arabic subtitles: in the video for Ep 1-2; translated by DeepL for Ep 3.",
                         te.subtitle_summary({1: "track", 2: "track", 3: "deepl"}))
        self.assertEqual("", te.subtitle_summary({}))


class DownloaderTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def test_one_source_setting_and_the_subtitles_panel(self):
        """Where episodes come from is one setting (both keys); the Downloader page
        doesn't ask. The subtitle keys show Set / Missing; the translation choice
        is saved."""
        from ui import downloader_tab as dt
        from utils.config import app_settings
        saved = {k: app_settings.get(k) for k in ("subdl_api_key", "gemini_api_key", "machine_translation",
                                                  "download_source", "watchlist_source")}
        self.addCleanup(app_settings.update, saved)
        with mock.patch.object(dt, "save_config"):
            tab = dt.DownloaderWidget()
            tab._save_timer.stop()
            self.addCleanup(tab.deleteLater)
            self.assertFalse(hasattr(tab, "combo_source"))           # no longer on the page
            tab.combo_episode_source.setCurrentIndex(1)
            self.assertEqual(("site", "site"), (app_settings["download_source"], app_settings["watchlist_source"]))
            tab.combo_episode_source.setCurrentIndex(0)
            self.assertEqual(("torrent", "torrent"), (app_settings["download_source"],
                                                      app_settings["watchlist_source"]))
            self.assertFalse(hasattr(tab, "txt_deepl_key"))         # removed: SubDL only
            self.assertFalse(hasattr(tab, "combo_torrent_quality"))  # removed: always the list
            tab.txt_subdl_key.setText("")
            self.assertEqual("Missing", tab.lbl_subdl_status.text())
            tab.txt_subdl_key.setText(" abc ")
            self.assertEqual("Set", tab.lbl_subdl_status.text())
            self.assertEqual(["auto", "off"], [v for v, _label in tab.TRANSLATE])   # no Google option
            tab.combo_translate.setCurrentIndex(1)                   # Don't translate
            tab._save_torrent_settings()
            self.assertEqual(("abc", "off"), (app_settings["subdl_api_key"], app_settings["machine_translation"]))
            from utils.arabic_subs import translation_choice
            self.assertEqual(("", False), translation_choice({"machine_translation": "off", "gemini_api_key": "g"}))
            # "google" (Google Translate, removed) counts as translating with Gemini.
            self.assertEqual(("g", True), translation_choice({"machine_translation": "google", "gemini_api_key": "g"}))
            self.assertEqual(("", False), translation_choice({"machine_translation": "auto", "gemini_api_key": ""}))
            self.assertEqual(("g", True), translation_choice({"gemini_api_key": "g"}))   # default: auto
            started = threading.Event()
            with mock.patch("core.torrent_engine.run_torrent_task",
                            side_effect=lambda *a, **k: started.set()) as run:
                tab._begin_download({"site": "Show", "episodes_list": [1], "target_dir": self.tmp_dir(),
                                     "headless": True, "webhook": "", "selected_sound": "", "volume": 100,
                                     "concurrency": 1, "source": "torrent"})
                self.assertTrue(started.wait(5))
            self.assertEqual("Show", run.call_args[0][0])
            self.assertEqual("torrent", app_settings["unfinished_session"]["source"])
            app_settings.pop("unfinished_session", None)

    def test_watchlist_downloads_try_the_torrent_first(self):
        from ui import downloader_tab as dt
        from utils.config import app_settings
        with mock.patch.object(dt, "save_config"):
            tab = dt.DownloaderWidget()
            tab._save_timer.stop()
            self.addCleanup(tab.deleteLater)
            begun = []
            tab._begin_download = begun.append
            tab.txt_dir.setText(self.tmp_dir())
            tab.combo_episode_source.setCurrentIndex(0)
            tab.start_watch_download("Show1", "https://witanime.site/watch/show/{x}", "witanime.site", "1")
            p = begun[-1]
            self.assertEqual("torrent", p["source"])
            self.assertEqual({"headless", "concurrency", "step_paths_override", "ask_hd"}, set(p["site_fallback"]))
            self.assertTrue(p["site_fallback"]["ask_hd"])
            tab.combo_episode_source.setCurrentIndex(1)                   # "The website only"
            self.assertEqual("site", app_settings["watchlist_source"])
            tab.start_watch_download("Show1", "https://witanime.site/watch/show/{x}", "witanime.site", "1")
            self.assertNotIn("source", begun[-1])
            tab.combo_episode_source.setCurrentIndex(0)

    def test_choosing_from_the_list_saves_the_pick(self):
        from ui import downloader_tab as dt
        from utils.config import app_settings
        pick = {"res": "2160p", "group": "Erai-raws", "codec": "HEVC", "title": "t"}
        with mock.patch.object(dt, "save_config"):
            tab = dt.DownloaderWidget()
            tab._save_timer.stop()
            self.addCleanup(tab.deleteLater)
            begun = []
            tab._begin_download = begun.append
            tab._confirm_disk_space = lambda p: True
            tab.selected_episodes = lambda: ([6, 7], "", [])
            tab.txt_dir.setText(self.tmp_dir())
            tab._pick_release = lambda site, ep: pick
            with mock.patch.dict(dt.sites_data, {"Show": {"url": "https://site/ep-{x}"}}):
                tab._start_torrent("Show")
            self.assertEqual({"res": "2160p", "group": "Erai-raws", "codec": "HEVC"}, begun[-1]["prefer"])
            self.assertEqual(begun[-1]["prefer"], app_settings["torrent_pick"])
            # The website backs the torrent up: what no torrent has comes from it.
            self.assertEqual({"headless", "concurrency", "step_paths_override", "ask_hd"},
                             set(begun[-1]["site_fallback"]))
            self.assertFalse(begun[-1]["site_fallback"]["ask_hd"])          # started by hand: no asking
            with mock.patch.dict(dt.sites_data, {"Show": {}}, clear=True):
                tab._start_torrent("Show")
            self.assertNotIn("site_fallback", begun[-1])                    # no website to fall back on
            tab._pick_release = lambda site, ep: None                         # cancelled
            tab._start_torrent("Show")
            self.assertEqual(2, len(begun))
            tab._pick_release = lambda site, ep: "website"                    # nothing seeded: the site
            with mock.patch.object(tab, "start_task") as start:
                tab._start_torrent("Show")
            start.assert_called_once_with(from_website=True)
            app_settings["torrent_pick"] = None

    def tmp_dir(self):
        d = tempfile.mkdtemp(prefix="aed_tab_")
        self.addCleanup(shutil.rmtree, d, True)
        return d


class PickerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    RELEASES = [
        dict(torrent.parse_title(SP_10), title=SP_10, seeders=2000, size="1.4 GiB", arabic=False),
        dict(torrent.parse_title(FRIEREN_10), title=FRIEREN_10, seeders=900, size="821.5 MiB", arabic=True),
        dict(torrent.parse_title("[Judas] Sousou no Frieren S2 - 10 [2160p][HEVC x265][Multi-Subs]"),
             title="[Judas] ... 2160p", seeders=50, size="2 GiB", arabic=None),
    ]

    def dialog(self, **kw):
        from ui import release_picker as rp
        p = mock.patch.object(rp.ReleasePickerDialog, "_search", lambda self: None)
        p.start()
        self.addCleanup(p.stop)
        from PyQt6.QtWidgets import QWidget
        window = QWidget()
        window.resize(1000, 800)
        self.addCleanup(window.deleteLater)
        d = rp.ReleasePickerDialog("Show", ["Show"], 2, 10, window, **kw)
        return rp, d

    def test_it_says_the_choice_is_for_every_episode(self):
        for eps, title, button in (((10,), "Choose a release for Ep 10", "Download"),
                                   ((10, 11), "Choose one release for both episodes", "Download both episodes"),
                                   ((10, 11, 12), "Choose one release for all 3 episodes", "Download all 3 episodes")):
            _rp, d = self.dialog(episodes=eps)
            self.assertEqual((title, button), (d.title.text(), d.yesButton.text()))
        self.assertIn("Show, Episodes 10 to 12.", d.hint.text())
        self.assertNotIn("website", d.hint.text())                         # no site to fall back on
        self.assertEqual("From a season pack. Only the episodes you chose are downloaded.",
                         _rp.seadex_line({"pack": "[Cleo] Monster"}, several=True))

    def test_changing_the_release_of_one_that_downloads(self):
        now = dict(self.RELEASES[0])
        rp, d = self.dialog(changing=True, current=now)
        self.assertEqual(("Change the release of Ep 10", "Change release"), (d.title.text(), d.yesButton.text()))
        d._found(self.RELEASES)
        [here] = [r for r in d.rows if r.now]
        self.assertTrue(rp.same_release(here.release, now))
        if d.chosen is not None:
            self.assertFalse(rp.same_release(d.chosen, now))
        d._confirm(here)                                    # the one it has: nothing to change to
        self.assertEqual((None, False, 0), (d.chosen, d.yesButton.isEnabled(), d.result()))
        d._pick(next(r for r in d.rows if not r.now))
        self.assertTrue(d.yesButton.isEnabled())

    def test_rows_filters_and_the_preselected_arabic_release(self):
        rp, d = self.dialog()
        self.assertFalse(d.yesButton.isEnabled())                          # nothing yet
        d._found(self.RELEASES)
        self.assertEqual("1080p", d.combo_res.currentText())               # the last pick's resolution
        # "Recommended" (Arabic in the file) above "All releases".
        self.assertEqual([FRIEREN_10, SP_10], [r.release["title"] for r in d.rows])
        from PyQt6.QtWidgets import QLabel
        headings = [w.text() for w in d.list.findChildren(QLabel) if w.text() in ("Recommended", "All releases")]
        self.assertEqual(["Recommended", "All releases"], headings)
        self.assertEqual(FRIEREN_10, d.chosen["title"])                    # Arabic in the file first
        self.assertTrue(d.yesButton.isEnabled())
        self.assertEqual("1080p, AVC, 900 people sharing", rp.meta_line(d.chosen))
        self.assertEqual(("Good quality, fast", "821.5 MB"), rp.numbers(d.chosen))   # no torrent measured yet
        self.assertEqual(("Good quality, fast", "About 9 min, 821.5 MB"), rp.numbers(d.chosen, 1.5 * 1024 ** 2))
        few = dict(d.chosen, seeders=4)                      # their speed, not this PC's: no time
        self.assertEqual(("Good quality, slow", "821.5 MB"), rp.numbers(few, 1.5 * 1024 ** 2))
        self.assertEqual("Found through Torrentio (NyaaSi). Listed with other-language subtitles.",
                         rp.found_line({"source": "torrentio", "tracker": "NyaaSi", "cat": "1_3"}))
        self.assertEqual("Crunchyroll stream by Erai-raws", rp.readable_title(d.chosen))
        self.assertEqual(rp.readable_title(d.chosen), d.rows[0].findChildren(QLabel)[0].text())
        self.assertEqual(FRIEREN_10, d.rows[0].findChildren(QLabel)[0].toolTip())   # its own name on hover
        d.combo_res.setCurrentIndex(0)
        d.combo_codec.setCurrentIndex(2)                                   # HEVC
        self.assertEqual(["[Judas] ... 2160p"], [r.release["title"] for r in d.rows])
        self.assertEqual(("Several subtitle languages inside; Arabic not checked", False),
                         rp.arabic_line(d.rows[0].release))
        # One without Arabic, when another in the list has it, takes that one's.
        self.assertEqual(("No Arabic subtitles inside. They're taken from a release that has them.", False),
                         rp.arabic_line({"arabic": False}, lender=True))
        self.assertEqual(("No Arabic subtitles inside. They're added after the download.", False),
                         rp.arabic_line({"arabic": False}))
        d.combo_res.setCurrentIndex(1 + rp.RESOLUTIONS.index("720p"))      # none
        self.assertEqual([], d.rows)
        self.assertIsNone(d.chosen)
        self.assertFalse(d.yesButton.isEnabled())

    def test_the_time_a_release_takes(self):
        from core.release_names import time_words, usual_speed
        gb, mb = 1024 ** 3, 1024 ** 2
        self.assertEqual(["Under a minute", "About 3 min", "About 25 min", "About 55 min", "About 1 h",
                          "About 1 h 20 min", "About 3 h"],
                         [time_words(n * 60 * mb, mb) for n in (0.5, 3, 26, 57, 58, 81, 178)])
        self.assertEqual(["", ""], [time_words(gb, 0), time_words(0, mb)])    # nothing measured; size not given
        self.assertEqual(3, usual_speed([1, 9, 3]))
        self.assertEqual([0, 0, 0], [usual_speed(x) for x in (None, [], ["x", -1])])

    def test_a_thinly_seeded_arabic_release_gives_way_to_the_most_seeded(self):
        """11 people sharing the one with Arabic, 122 another: that one, which
        takes the Arabic from it. Well seeded, the one with Arabic stays first."""
        def r(group, seeders, arabic=False, **kw):
            return dict(group=group, seeders=seeders, arabic=arabic, res="1080p", codec="AVC", size="1 GB",
                        title=f"[{group}] Show - 01", hash=group * 8, **kw)
        few, lots, pack = r("Few", 11, True), r("Lots", 122), r("Pack", 87)
        self.assertEqual([lots], torrent.recommended([lots, pack, few]))
        many = r("Many", 60, True)
        self.assertEqual([many], torrent.recommended([lots, many]))
        bili = dict(lots, title="Show S01E01 [BILIBILI WebRip]")
        self.assertEqual([pack], torrent.recommended([bili, pack]))
        self.assertEqual([], torrent.recommended([]))
        _rp, d = self.dialog()
        d._found([lots, pack, few])
        self.assertEqual("Lots", d.chosen["group"])
        self.assertEqual(["Lots", "Pack", "Few"], [row.release["group"] for row in d.rows])

    def test_picking_a_row_and_the_empty_and_failed_states(self):
        _rp, d = self.dialog()
        d._found(self.RELEASES)
        d._pick(d.rows[1])
        self.assertEqual(SP_10, d.chosen["title"])
        self.assertTrue(d.rows[1].selected and not d.rows[0].selected)
        d._found([])
        self.assertIn("No torrent of Ep 10 has seeders yet", d.state_text.text())
        self.assertFalse(d.retry.isHidden())
        self.assertTrue(d.btn_website.isHidden())                          # no website for this profile
        d._failed("Nyaa couldn't be reached (URLError)")
        self.assertIn("Check your connection", d.state_text.text())

    def test_nothing_seeded_offers_the_website(self):
        _rp, d = self.dialog(website_backup=True)
        d._found([])
        self.assertIn("Download it from the website", d.state_text.text())
        self.assertFalse(d.btn_website.isHidden())
        # accept() itself not run: its fade-out animation outliving the deleted
        # window crashed a later test (0xC0000005) when the event loop next ran.
        with mock.patch.object(d, "accept") as accepted:
            d.btn_website.click()
        accepted.assert_called_once_with()
        self.assertTrue(d.use_website and d.validate())


if __name__ == "__main__":
    unittest.main()
