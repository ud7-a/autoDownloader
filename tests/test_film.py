"""core/film.py: a film's torrent is the film, never an episode of its series."""
import json
import unittest

from unittest import mock

from core import animetosho, film, right_show, torrent
from tests.test_right_show import show

DEMON = show(101922, "Kimetsu no Yaiba", "Demon Slayer: Kimetsu no Yaiba", 26, 2019)
TRAIN_TV = show(129874, "Kimetsu no Yaiba: Mugen Ressha-hen (TV)",
                "Demon Slayer: Kimetsu no Yaiba Mugen Train Arc", 7, 2021)
TRAIN = show(112151, "Kimetsu no Yaiba: Mugen Ressha-hen", "Demon Slayer -Kimetsu no Yaiba- The Movie: Mugen Train",
             1, 2020, "MOVIE", prequel=DEMON, alternative=TRAIN_TV)
JJK = show(113415, "Jujutsu Kaisen", "JUJUTSU KAISEN", 24, 2020)
ZERO = show(131573, "Jujutsu Kaisen 0", "JUJUTSU KAISEN 0", 1, 2021, "MOVIE", sequel=JJK)
VIOLET = show(21827, "Violet Evergarden", "Violet Evergarden", 13, 2018)
DOLL = show(109190, "Violet Evergarden Gaiden: Eien to Jidou Shuki Ningyou",
            "Violet Evergarden: Eternity and the Auto Memory Doll", 1, 2019, "MOVIE")
VIOLET_FILM = show(103047, "Violet Evergarden Movie", "Violet Evergarden: the Movie", 1, 2020, "MOVIE",
                   prequel=[VIOLET, DOLL])


def the(media, *others):
    return film.Film(right_show.Show(media, list(others)))


class FilmTests(unittest.TestCase):
    def check(self, f, yes=(), no=()):
        for r in yes:
            self.assertTrue(f.is_its(*r) if isinstance(r, tuple) else f.is_its(r), r)
        for r in no:
            self.assertFalse(f.is_its(*r) if isinstance(r, tuple) else f.is_its(r), r)

    def test_a_film_also_told_as_episodes(self):
        self.check(the(TRAIN, TRAIN_TV), yes=[
            "[OZR] Demon Slayer the Movie: Mugen Train (BD 1080p HEVC Opus) [Dual-Audio]",
            "[Erai-raws] Kimetsu no Yaiba - Mugen Ressha Hen - Movie [BD][1080p][HEVC][Multiple Subtitle][39141AED].mkv",
            ("Demon Slayer (S01+S02+Mugen Train Arc+Movie) [Batch]", "Demon Slayer - The Movie Mugen Train.mkv"),
        ], no=[
            "Demon Slayer Kimetsu no Yaiba S02E01 MULTi 1080p WEB x264 AAC -Tsundere-Raws (CR).mkv",
            "[SubsPlease] Kimetsu no Yaiba - Mugen Ressha-hen - 05 (1080p) [2FBC516E].mkv",
            "[OZR] Demon Slayer Mugen Train Arc (BD 1080p HEVC Opus) [Dual-Audio]",
            "[Judas] Gekijouban Kimetsu no Yaiba Mugen-jou Hen (Demon Slayer Infinity Castle) [1080p] (Movie)",
            "Demon Slayer : To the Hashira Training [2024] COMPLETE 2160p UHD BDRip",
        ])

    def test_a_film_that_is_a_number_after_its_series_name(self):
        self.check(the(ZERO), yes=[
            "[SubsPlease] Jujutsu Kaisen 0 (1080p) [B4C12414].mkv",
            "[Judas] Jujutsu Kaisen - Movie 01 - Jujutsu Kaisen 0 [BD 1080p][HEVC x265 10bit] (Movie)",
        ], no=[
            "[SubsPlease] Jujutsu Kaisen - 56 (1080p) [0F106B43].mkv",
            "Jujutsu Kaisen S01E01 1080p WEBDL x265 iTA JAP MultiSubs - iDN_CreW.mkv",
            "[X] Jujutsu Kaisen [1080p DDP 2.0]",                     # the sound's 0, not the film's
            ("[VCB-Studio] Jujutsu Kaisen [S1 S2 MOVIE]", "Gekijouban Jujutsu Kaisen 0 [Stage Greeting][1080p].mkv"),
        ])

    def test_a_film_with_no_words_of_its_own(self):
        self.check(the(VIOLET_FILM), yes=[
            "[DucksterPS] Violet Evergarden - The Movie (2020) [1080p] [Multi-Audio] [Multi-Subs]",
            ("[Sokudo] Violet Evergarden S1+OVA+Movies", "[Sokudo] Violet Evergarden the Movie [1080p BD][AV1].mkv"),
        ], no=[
            ("[Sokudo] Violet Evergarden S1+OVA+Movies", "[Sokudo] Violet Evergarden - 14 [1080p BD][AV1].mkv"),
            "[TTGA] Violet Evergarden: Eternity and the Auto Memory Doll - Movie (2019) [1080p]",
            "[GST] Violet Evergarden: Recollections (2021) (Movie) [1080p] [Dual-Audio]",
            "[EMBER] Violet Evergarden (2018-2020) (Season 1 + OVA + Movies) (Complete) (Batch)",
        ])

    def test_its_arabic_is_the_films_own(self):
        f = the(VIOLET_FILM)
        files = [{"filename": n, "size": s} for n, s in (("Violet Evergarden - 01.mkv", 9), ("Violet Evergarden the Movie.mkv", 5),
                                                         ("Violet Evergarden - Eternity and the Auto Memory Doll.mkv", 7))]
        self.assertEqual("Violet Evergarden the Movie.mkv", animetosho.film_video(files, "Violet Evergarden S1+OVA+Movies", f)["filename"])
        self.assertIsNone(animetosho.film_video(files[:1], "Violet Evergarden S1+OVA+Movies", f))
        self.assertEqual("a.mkv", animetosho.film_video([{"filename": "a.mkv"}], "Violet Evergarden The Movie (2020)", f)["filename"])

    def test_subdl_is_asked_for_a_film(self):
        from utils import arabic_subs
        asked = []

        def request(url, **_k):
            asked.append(url)
            return b'{"subtitles": [{"url": "/s.zip", "release_name": "JJK 0"}]}'
        self.addCleanup(right_show._SHOWS.pop, 131573, None)
        right_show._SHOWS[131573] = right_show.Show(ZERO, [JJK])
        self.assertTrue(arabic_subs.subdl_has("k", right_show.with_id(["Jujutsu Kaisen 0"], 131573), 1, 1, request))
        self.assertIn("type=movie", asked[0])
        self.assertNotIn("episode_number", asked[0])
        with mock.patch.object(right_show, "show_of", side_effect=AssertionError):       # no id: nobody is asked
            self.assertFalse(film.is_one(["Some Show"]))

    def test_a_watched_film_is_finished(self):
        from utils import watch_later as wl
        entry = {"url": "https://anilist.co/anime/131573", "title": "Jujutsu Kaisen 0", "parts": [{"max_ep": 1, "watched": [1]}]}
        with mock.patch.object(right_show, "kept_media", return_value=dict(ZERO, status="FINISHED")) as kept:
            self.assertTrue(wl.is_finished(entry, None, None))
            kept.return_value = dict(ZERO, status="RELEASING")
            self.assertFalse(wl.is_finished(entry, None, None))
            kept.return_value = dict(JJK, episodes=24)                   # more of it than is known here
            self.assertFalse(wl.is_finished(entry, None, None))

    def test_a_downloaded_film_keeps_its_anilist_id(self):
        import os
        import tempfile
        from core import next_season
        from utils import library_scan, watch_later as wl
        profile = {"url": "https://witanime.site/watch/movie/zero", "anilist_id": 131573, "episode_bounds": [1, 1]}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(wl, "FILE", os.path.join(d, "wl.json")):
            entry = library_scan.entry_for_profile("Zero", profile, d, [])
            self.assertEqual(131573, next_season.own_id(entry))
            del entry["parts"][0]["anilist_id"]                       # one added by an older version
            wl.add_imported([entry])
            self.assertTrue(wl.resolve_profiles({"Zero": profile}))
            self.assertEqual(131573, next_season.own_id(wl.entries()[0]))
            self.assertFalse(wl.resolve_profiles({"Zero": profile}))

    def test_a_profile_for_one_film(self):
        from utils import config
        profiles = {"Zero": {"anilist_id": 131573, "film": 0}, "New": {"anilist_id": 7, "film": 95},
                    "Show": {"anilist_id": 113415}, "Site": {"url": "https://x/{x}"}}
        kept = {131573: dict(ZERO, duration=105), 113415: dict(JJK, duration=24)}
        with mock.patch.dict(config.sites_data, profiles, clear=True), \
                mock.patch.object(right_show, "kept_media", side_effect=kept.get), \
                mock.patch("utils.watch_later.entries", return_value=[
                    {"parts": [{"profile": "Site", "anilist_id": 131573}]}]):
            self.assertEqual([105, 95, None, 105, None], [film.length(p) for p in ("Zero", "New", "Show", "Site", "?")])
        self.assertFalse(film.is_single(dict(ZERO, episodes=3)))          # several films under one entry

    def test_the_search_never_falls_back_to_episodes_of_the_series(self):
        names = right_show.with_id(["Jujutsu Kaisen 0"], 131573)
        rss = ('<rss xmlns:nyaa="https://nyaa.si/xmlns/nyaa"><channel><item><title>[SubsPlease] Jujutsu Kaisen - 01 '
               '(1080p) [AAAA0000].mkv</title><link>https://nyaa.si/1.torrent</link><nyaa:seeders>90</nyaa:seeders>'
               '<nyaa:categoryId>1_2</nyaa:categoryId><nyaa:infoHash>aa</nyaa:infoHash><nyaa:size>1.3 GiB</nyaa:size>'
               '</item>%s</channel></rss>')
        zero = ('<item><title>[SubsPlease] Jujutsu Kaisen 0 (1080p) [B4C12414].mkv</title>'
                '<link>https://nyaa.si/2.torrent</link><nyaa:seeders>32</nyaa:seeders>'
                '<nyaa:categoryId>1_2</nyaa:categoryId><nyaa:infoHash>bb</nyaa:infoHash><nyaa:size>5.9 GiB</nyaa:size></item>')
        self.addCleanup(right_show._SHOWS.pop, 131573, None)
        right_show._SHOWS[131573] = right_show.Show(ZERO, [JJK])

        def web(body):
            return lambda url, *a, **k: body.encode() if "nyaa.si" in url else json.dumps({}).encode()
        found = torrent.find_release(names, 1, 1, "1080p", web(rss % zero), 0)
        self.assertEqual("bb", found["hash"])
        self.assertIsNone(torrent.find_release(names, 1, 1, "1080p", web(rss % ""), 0))


if __name__ == "__main__":
    unittest.main()
