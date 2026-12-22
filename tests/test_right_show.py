"""core/right_show.py: is a release really the anime, season and episode chosen?"""
import json
import tempfile
import unittest
from unittest import mock

from core import animetosho, anilist_search, packs, right_show, seadex, torrent, torrentio
from core.right_show import SURE, UNSURE, WRONG


def show(i, romaji, english="", episodes=12, year=2020, fmt="TV", status="FINISHED", synonyms=(), end=None, **rel):
    """An AniList entry; rel: prequel=, sequel=, alternative= -> an entry or a list of them."""
    edges = []
    for kind, nodes in rel.items():
        for n in nodes if isinstance(nodes, list) else [nodes]:
            edges.append({"relationType": kind.upper(), "node": dict(n, type="ANIME")})
    return {"id": i, "format": fmt, "episodes": episodes, "status": status, "startDate": {"year": year},
            "endDate": {"year": end or year}, "title": {"romaji": romaji, "english": english},
            "synonyms": list(synonyms), "relations": {"edges": edges}}


def said(s, name, ep=2, by_id=False, title="", **more):
    """The verdict on a release: `name` is its file when `title` (the torrent's) is given."""
    r = dict(more, title=title or name, filename=name if title else "")
    return right_show.verdict(s, r, ep, by_id)


HXH_2011 = show(11061, "HUNTER×HUNTER (2011)", "Hunter x Hunter (2011)", 148, 2011, end=2014)
HXH_1999 = show(136, "HUNTER×HUNTER", "Hunter x Hunter", 62, 1999, end=2001)


class NamesakeTests(unittest.TestCase):
    def test_a_remake_with_the_same_name(self):
        old, new = right_show.Show(HXH_1999, [HXH_2011]), right_show.Show(HXH_2011, [HXH_1999])
        self.assertEqual(WRONG, said(old, "[Judas] Hunter x Hunter (2011) - S01E02.mkv"))
        self.assertEqual(SURE, said(new, "[Judas] Hunter x Hunter (2011) - S01E02.mkv"))
        self.assertEqual(SURE, said(old, "[Judas] Hunter x Hunter (1999) - S01E02.mkv"))
        # No year: the batch's episode count says which one it is, or nothing does.
        batch = "[Erai-raws] Hunter X Hunter - 01 ~ 148 [1080p]"
        self.assertEqual(SURE, said(new, "[Erai-raws] Hunter X Hunter - 002 [1080p].mkv", title=batch, by_id=True))
        self.assertEqual(WRONG, said(old, "[Erai-raws] Hunter X Hunter - 002 [1080p].mkv", title=batch, by_id=True))
        self.assertEqual(UNSURE, said(old, "[DP] Hunter x Hunter - 002 [82E0105C].mkv"))

    def test_a_picture_size_is_not_a_year(self):
        new = right_show.Show(show(11111, "Another", year=2012), [])
        self.assertEqual(SURE, said(new, "[Coalgirls]_Another_02_(1920x1080_Blu-Ray_FLAC)_[1BA3461F].mkv"))

    def test_the_upload_date_tells_a_weekly_release_from_a_remake(self):
        old, new = right_show.Show(HXH_1999, [HXH_2011]), right_show.Show(HXH_2011, [HXH_1999])
        name = "[HorribleSubs] Hunter X Hunter - 02 [1080p].mkv"
        self.assertEqual(SURE, said(new, name, year=2011))
        self.assertEqual(UNSURE, said(old, name, year=2011))
        self.assertEqual(SURE, said(old, name, year=2005))            # there was no remake yet

    def test_a_longer_name_is_another_show(self):
        z = show(813, "Dragon Ball Z", episodes=291, year=1989, end=1996)
        ball = right_show.Show(show(223, "Dragon Ball", episodes=153, year=1986, end=1989, sequel=z), [z])
        self.assertEqual(SURE, said(ball, "[X] Dragon Ball - 02 [1080p].mkv"))
        self.assertEqual(WRONG, said(ball, "[X] Dragon Ball Z - 02 [1080p].mkv"))
        fma = right_show.Show(show(121, "Hagane no Renkinjutsushi", "Fullmetal Alchemist", 51, 2003, end=2004),
                              [show(5114, "Hagane no Renkinjutsushi: FULLMETAL ALCHEMIST",
                                    "Fullmetal Alchemist: Brotherhood", 64, 2009, end=2010)])
        self.assertEqual(WRONG, said(fma, "[McBalls] Fullmetal Alchemist Brotherhood - S01E02 (BD 1080p).mkv"))
        self.assertEqual(SURE, said(fma, "[Anime Time] Fullmetal Alchemist - 002 - Body Of The Sanctioned.mkv"))

    def test_fan_cuts_and_extras_are_not_the_episodes(self):
        s = right_show.Show(show(20, "NARUTO", "Naruto", 220, 2002, end=2007), [])
        for name in ("Naruto Kai Dub Ep 02.mp4", "Naruto OVA 02 - The Waterfall Village.mkv", "Special #2 - Face.m4v"):
            self.assertEqual(WRONG, said(s, name, title="Naruto Complete [1080p]", by_id=True), name)
        self.assertEqual(SURE, said(s, "[Anime Time] Naruto - 002 - Konohamaru!.mkv",
                                    title="[Anime Time] Naruto Complete (001-220 + Movies)", by_id=True))

    def test_a_stranger_in_the_shows_batch(self):
        s = right_show.Show(show(21, "ONE PIECE", "ONE PIECE", None, 1999, status="RELEASING"), [])
        self.assertEqual(UNSURE, said(s, "[Erai-raws] Barto no Himitsu no Heya! - 02 [1080p].mkv",
                                      title="[Erai-raws] One Piece - 0892 ~ 1089 [1080p][BATCH]", by_id=True))
        self.assertEqual(WRONG, said(s, "[A&C] One Piece S08E02 (0230) (WEB 1080p).mkv"))
        self.assertEqual(WRONG, said(s, "ONE PIECE 2023 S01E02 1080p NF WEB-DL.mkv", by_id=True))   # live action


SPY = show(140960, "SPY×FAMILY", year=2022)
SPY_3 = show(158927, "SPY×FAMILY Season 2", year=2023)
SPY_2 = show(142838, "SPY×FAMILY Part 2", "SPY x FAMILY Cour 2", 13, 2022, prequel=SPY, sequel=SPY_3)


class SeasonTests(unittest.TestCase):
    def test_the_second_half_of_a_season(self):
        s = right_show.Show(SPY_2, [SPY, SPY_3])
        self.assertEqual((1, 12), (s.season, s.offset))
        self.assertEqual(SURE, said(s, "SPY.x.FAMILY.S01E14.1080p.BluRay.mkv"))
        self.assertEqual(SURE, said(s, "[Erai-raws] Spy x Family Part 2 - 02 [1080p].mkv"))
        self.assertEqual(SURE, said(s, "[SubsPlease] Spy x Family - 14 (1080p).mkv"))
        self.assertEqual(WRONG, said(s, "SPY.x.FAMILY.S02E02.1080p.WEBRip.mkv"))
        self.assertEqual(WRONG, said(s, "SPY.x.FAMILY.S01E02.1080p.WEBRip.mkv"))
        self.assertEqual(WRONG, said(s, "[Erai-raws] Spy x Family - 02 [1080p].mkv"))

    def test_a_season_its_title_doesnt_number(self):
        one = show(101921, "Kaguya-sama wa Kokurasetai", "Kaguya-sama: Love is War", 12, 2019)
        two = show(112641, "Kaguya-sama wa Kokurasetai?", "Kaguya-sama: Love is War?", 12, 2020, prequel=one)
        s = right_show.Show(show(125367, "Kaguya-sama wa Kokurasetai: Ultra Romantic",
                                 "Kaguya-sama: Love is War -Ultra Romantic-", 13, 2022, prequel=two), [one, two])
        self.assertEqual(3, s.season)
        for name in ("Kaguya-sama Love is War S03E02 1080p.mkv", "[X] Kaguya-sama wa Kokurasetai - Ultra Romantic - 02.mkv",
                     "[X] Kaguya-sama wa Kokurasetai S3 - 02 (1080p).mkv", "[X] Kaguya-sama wa Kokurasetai - 26.mkv"):
            self.assertEqual(SURE, said(s, name), name)
        self.assertEqual(WRONG, said(s, "Kaguya-sama Love is War S01E02 1080p.mkv"))
        self.assertEqual(WRONG, said(s, "[X] Kaguya-sama wa Kokurasetai - 02 (1080p).mkv"))

    def test_a_counted_season_over_a_short_one_proves_nothing(self):
        one = show(101922, "Kimetsu no Yaiba", "Demon Slayer: Kimetsu no Yaiba", 26, 2019)
        train = show(129874, "Kimetsu no Yaiba: Mugen Ressha-hen (TV)", "", 7, 2021, prequel=one)
        s = right_show.Show(show(142329, "Kimetsu no Yaiba: Yuukaku-hen", "", 11, 2021, prequel=train), [one, train])
        self.assertEqual(UNSURE, said(s, "[X] Demon Slayer - S03E02 (BD 1080p).mkv"))     # Swordsmith Village to some
        self.assertEqual(SURE, said(s, "[X] Kimetsu no Yaiba - Yuukaku-hen - 02 (1080p).mkv"))
        self.assertEqual(WRONG, said(s, "[X] Demon Slayer - S01E02 (BD 1080p).mkv"))

    def test_the_running_count_is_not_the_shows_own_number(self):
        naruto = show(20, "NARUTO", "Naruto", 220, 2002)
        s = right_show.Show(show(1735, "NARUTO: Shippuuden", "Naruto Shippuden", 500, 2007, prequel=naruto), [naruto])
        self.assertEqual(SURE, said(s, "[Erai-raws] Naruto Shippuuden - 002 [1080p].mkv"))
        self.assertEqual(WRONG, said(s, "[Erai-raws] Naruto Shippuuden - 222 [1080p].mkv"))
        self.assertEqual(SURE, said(s, "[Erai-raws] Naruto Shippuuden - 222 [1080p].mkv", ep=222))

    def test_seasons_anilist_left_out_are_asked_for(self):
        first = show(1, "Boku no Hero Academia", episodes=13, year=2016)
        second = show(2, "Boku no Hero Academia 2", episodes=25, year=2017)          # its relations cut off
        third = show(3, "Boku no Hero Academia 3", episodes=25, year=2018, prequel=second)
        more = mock.Mock(return_value=dict(second, relations=show(0, "", prequel=first)["relations"]))
        s = right_show.Show(third, [], (), more)
        self.assertEqual([1, 2], [n["id"] for n, _s, _o in s.before])
        self.assertEqual(38, s.total)
        self.assertEqual(2, more.call_args_list[0].args[0])


class IdentityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        p = mock.patch.object(right_show, "FOLDER", folder.name)
        p.start()
        self.addCleanup(p.stop)
        for cache in (right_show._SHOWS, right_show._FAILED, right_show._LISTED, torrentio._IDS, torrentio._MAPPED, torrentio._TITLES,
                      seadex._ANIDB, seadex._ANILIST):
            cache.clear()
            self.addCleanup(cache.clear)

    def test_names_carry_the_id(self):
        names = right_show.with_id(["Show"], "19")
        self.assertEqual(["Show"], names)
        self.assertEqual(19, right_show.id_of(names))
        names += ["Other"]
        self.assertEqual(19, right_show.id_of(names))
        self.assertIsNone(right_show.id_of(["Show"]))
        self.assertNotEqual(right_show.key(names, 1), right_show.key(right_show.with_id(names, 20), 1))

    def test_the_kitsu_entry_is_the_one_linked_to_the_id(self):
        asked = []

        def get(url, timeout=None):
            asked.append(url)
            return json.dumps({"data": [], "included": [
                {"type": "anime", "id": "115", "attributes": {"canonicalTitle": "Hunter x Hunter"}}]}).encode()
        names = right_show.with_id(["HUNTER×HUNTER"], 136)
        self.assertEqual("115", torrentio.kitsu_id(names, 1, get))
        self.assertEqual("115", torrentio.kitsu_id(names, 1, get))
        self.assertEqual(1, len(asked))
        self.assertIn("filter[externalId]=136", asked[0])
        self.assertEqual(136, seadex.anilist_id(names, 1, get))                   # nobody asked

    def test_animetosho_settles_the_unsure_ones(self):
        s = right_show.Show(HXH_1999, [HXH_2011])
        rows = [{"hash": "A" * 40, "sure": False}, {"hash": "b" * 40, "sure": False}, {"hash": "c" * 40, "sure": False},
                {"hash": "d" * 40, "sure": True}]
        ids = {136: 1, 11061: 2}
        lists = {"aid=1": [{"info_hash": "a" * 40}], "aid=2": [{"info_hash": "b" * 40}]}
        feed = mock.Mock(side_effect=lambda q, get: lists[q])
        with mock.patch.object(seadex, "anidb_of", lambda aid, get: ids[aid]), \
                mock.patch.object(animetosho, "_feed", feed):
            out = right_show.settle(s, rows, None)
            right_show.settle(s, rows, None)
        self.assertEqual([("a", True), ("c", False), ("d", True)], [(r["hash"][0].lower(), r["sure"]) for r in out])
        self.assertEqual(2, feed.call_count)                                      # a list a show, once
        with mock.patch.object(seadex, "anidb_of", side_effect=torrent.TorrentError("429")):
            self.assertEqual(rows, right_show.settle(s, rows, None))              # no answer changes nothing

    def test_an_unsure_release_is_never_taken_by_itself(self):
        def r(group, seeders, sure):
            return {"title": group, "group": group, "name": "Show", "season": 1, "ep": 2, "res": "1080p", "codec": "",
                    "seeders": seeders, "source": "torrentio", "sure": sure, "arabic": None}
        rows = [r("Maybe", 900, False), r("Right", 20, True)]
        self.assertEqual(["Right"], [x["group"] for x in torrent.candidates(rows, ["Show"], 1, 2)])
        self.assertEqual(["Right"], [x["group"] for x in torrent.recommended(rows)])
        self.assertEqual([], torrent.candidates(rows[:1], ["Show"], 1, 2))
        self.assertEqual([], torrent.recommended(rows[:1]))
        # Picked by hand in the list: its group is followed for the next episodes.
        self.assertEqual("Maybe", torrent.candidates(rows, ["Show"], 1, 2, prefer=torrent.preference(rows[0]))[0]["group"])

    def test_while_anilist_is_down(self):
        names = right_show.with_id(["HUNTER×HUNTER"], 136)
        row = {"title": "[X] Hunter x Hunter - 02", "group": "X", "name": "Hunter x Hunter", "season": 1, "ep": 2,
               "res": "1080p", "codec": "", "seeders": 50, "hash": "a" * 40, "arabic": None}
        down = mock.Mock(side_effect=anilist_search.SearchError("HTTP 500"))
        with mock.patch.object(anilist_search, "family", down), \
                mock.patch.object(torrent, "search", return_value=[row]), \
                mock.patch.object(torrent, "_torrentio_releases", return_value=[]), \
                mock.patch.object(torrent, "_seadex_releases", return_value=[]), \
                mock.patch.object(torrent, "_pack_releases", return_value=[]):
            found = torrent._all_releases(names, 1, 2, torrent._get, 0)
            self.assertEqual([False], [r["sure"] for r in found])             # by name only: could be the remake
            self.assertEqual([], torrent.candidates(found, names, 1, 2))
            self.assertTrue(torrent.has_releases(names, 1, 2, torrent._get, 0))   # Search: there is one
            self.assertEqual(1, down.call_count)                               # not once a source
        # Once told, the answer is kept for the next time.
        right_show._FAILED.clear()
        with mock.patch.object(anilist_search, "family", return_value=(HXH_1999, [HXH_2011])):
            self.assertEqual(136, right_show.show_of(names).id)
        right_show._SHOWS.clear()
        with mock.patch.object(anilist_search, "family", down):
            again = right_show.show_of(names)
        self.assertEqual(WRONG, said(again, "[Judas] Hunter x Hunter (2011) - S01E02.mkv"))

    def test_a_missing_earlier_season_is_no_answer(self):
        second = show(2, "Boku no Hero Academia 2", episodes=25, year=2017)      # its relations cut off
        third = show(3, "Boku no Hero Academia 3", episodes=25, year=2018, prequel=second)

        def family(i, query):
            if i == 3:
                return third, []
            raise anilist_search.SearchError("HTTP 429")
        with mock.patch.object(anilist_search, "family", family):
            self.assertIsNone(right_show.show_of(right_show.with_id(["Boku no Hero Academia 3"], 3)))
        self.assertEqual({}, right_show._SHOWS)            # not kept with a wrong episode count

    def test_the_file_in_a_pack(self):
        s = right_show.Show(SPY_2, [SPY, SPY_3])
        files = [{"name": f"SPY.x.FAMILY.S0{n}E{e:02d}.1080p.mkv"} for n, e in ((1, 2), (1, 14), (2, 2))]
        self.assertEqual(1, seadex.file_of(s, files, 2)[0])
        self.assertIsNone(seadex.file_of(s, [files[0], files[2]], 2))
        pack = {"title": "[X] SPY x FAMILY (Season 1 + 2) [1080p]", "kind": "multi", "names": ["SPY x FAMILY"]}
        listed = [(i, [f["name"]], 1) for i, f in enumerate(files)]
        self.assertEqual(1, packs.file_of(s, pack, listed, 2)[0])
        self.assertEqual("multi", packs.holds_show(pack["title"], s))
        self.assertIsNone(packs.holds_show("[X] SPY x FAMILY Season 2 [1080p]", s))

    def test_the_family_question(self):
        answer = {"data": {"Media": HXH_1999, "Page": {"media": [HXH_2011, None]}}}
        request = mock.Mock(return_value=json.dumps(answer).encode())
        media, others = anilist_search.family(136, "HUNTER×HUNTER", request)
        self.assertEqual((136, [11061]), (media["id"], [m["id"] for m in others]))
        self.assertEqual({"id": 136, "q": "HUNTER×HUNTER"}, json.loads(request.call_args.kwargs["data"])["variables"])
        with self.assertRaises(anilist_search.SearchError):
            anilist_search.family(136, "x", mock.Mock(return_value=b"{}"))


if __name__ == "__main__":
    unittest.main()
