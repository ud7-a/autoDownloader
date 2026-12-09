"""Skip filler by the anime, not by its download site (2026-12-09): animefillerlist.com
first, the site only for an anime that list hasn't got."""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Cut from the real pages (www.animefillerlist.com/shows and /shows/bleach).
SHOWS = (
    '<li><a href="/shows/86-eighty-six">86 EIGHTY-SIX</a></li>'
    '<li><a href="/shows/bleach">Bleach</a></li>'
    '<li><a href="/shows/blue-exorcist">Blue Exorcist (Ao no Exorcist)</a></li>'
    '<li><a href="/shows/naruto-shippuden">Naruto: Shippuden</a></li>'
    '<li><a href="/shows/boruto-naruto-next-generations">Boruto: Naruto Next Generations</a></li>'
    '<li><a href="/shows/boruto-naruto-next-generations-definitive-filler-list">'
    'Boruto: Naruto Next Generations (Definitive)</a></li>'
    '<li><a href="/shows/hunter-x-hunter-2011">Hunter x Hunter (2011)</a></li>'
    '<li><a href="/shows/hunter-x-hunter">Hunter x Hunter</a></li>'
    '<li><a href="/shows/one-pace">One Pace (One Piece)</a></li>'
    '<li><a href="/shows/one-piece">One Piece</a></li>')
BLEACH = (
    '<tr class="mixed_canon/filler even" id="eps-32"><td class="Number">32</td>'
    '<td class="Type"><span>Mixed Canon/Filler</span></td></tr>'
    '<tr class="filler odd" id="eps-33"><td class="Number">33</td>'
    '<td class="Type"><span>Filler</span></td></tr>'
    '<tr class="manga_canon even" id="eps-34"><td class="Number">34</td></tr>'
    '<tr class="filler even" id="eps-50"><td class="Number">50</td></tr>'
    '<tr class="anime_canon odd" id="eps-51"><td class="Number">51</td></tr>'
    '<tr class="filler even" id="eps-64"><td class="Number">64</td></tr>')


class FillerListParseTests(unittest.TestCase):
    def test_the_index_gives_each_name_of_a_show(self):
        from core.filler import parse_fillerlist_shows
        shows = parse_fillerlist_shows(SHOWS)
        titles = [(s["title"], s["link"].rsplit("/", 1)[-1]) for s in shows]
        self.assertIn(("Blue Exorcist", "blue-exorcist"), titles)
        self.assertIn(("Ao no Exorcist", "blue-exorcist"), titles)
        self.assertIn(("Bleach", "bleach"), titles)
        self.assertTrue(all(s["link"].startswith("https://www.animefillerlist.com/shows/") for s in shows))

    def test_only_filler_rows_count_not_mixed_canon(self):
        from core.filler import parse_fillerlist_episodes
        self.assertEqual([33, 50, 64], parse_fillerlist_episodes(BLEACH))
        self.assertEqual([], parse_fillerlist_episodes(""))
        self.assertEqual([], parse_fillerlist_episodes(None))


class FillerListLookupTests(unittest.TestCase):
    def get(self, pages):
        asked = []

        def get(url):
            asked.append(url)
            return pages[url]
        return get, asked

    def test_found_by_any_of_its_names(self):
        from core.filler import FILLER_LIST, fillerlist_filler
        get, asked = self.get({FILLER_LIST + "/shows": SHOWS,
                               FILLER_LIST + "/shows/blue-exorcist": BLEACH})
        # The profile's name the site's way, then its AniList names.
        got = fillerlist_filler(["Ao no Exorcist", "Blue Exorcist"], get=get)
        self.assertEqual(([33, 50, 64], FILLER_LIST + "/shows/blue-exorcist"), got)
        self.assertEqual(2, len(asked))

    def test_a_show_it_hasnt_got_is_none_and_never_a_near_name(self):
        from core.filler import FILLER_LIST, fillerlist_filler
        get, asked = self.get({FILLER_LIST + "/shows": SHOWS})
        self.assertIsNone(fillerlist_filler(["Bleach: Thousand-Year Blood War"], get=get))
        self.assertIsNone(fillerlist_filler(["Naruto"], get=get))         # not Naruto: Shippuden
        self.assertIsNone(fillerlist_filler([], get=get))
        self.assertEqual([FILLER_LIST + "/shows"] * 2, asked)            # no names: nothing asked

    def test_written_differently_still_found(self):
        from core.filler import FILLER_LIST, fillerlist_filler
        get, _ = self.get({FILLER_LIST + "/shows": SHOWS,
                           FILLER_LIST + "/shows/naruto-shippuden": BLEACH})
        got = fillerlist_filler(["Naruto Shippuuden"], get=get)
        self.assertEqual(FILLER_LIST + "/shows/naruto-shippuden", got[1])

    def test_a_main_name_wins_over_one_in_brackets(self):
        # "One Pace (One Piece)" made One Piece two answers, so none (2026-12-09).
        from core.filler import FILLER_LIST, fillerlist_filler
        get, _ = self.get({FILLER_LIST + "/shows": SHOWS,
                           FILLER_LIST + "/shows/one-piece": BLEACH,
                           FILLER_LIST + "/shows/blue-exorcist": BLEACH})
        self.assertEqual(FILLER_LIST + "/shows/one-piece", fillerlist_filler(["One Piece"], get=get)[1])
        # A name only in brackets is still found.
        self.assertEqual(FILLER_LIST + "/shows/blue-exorcist",
                         fillerlist_filler(["Ao no Exorcist"], get=get)[1])

    def test_unreachable_raises_for_the_caller(self):
        from core.filler import fillerlist_filler

        def get(url):
            raise OSError("timed out")
        with self.assertRaises(OSError):
            fillerlist_filler(["Bleach"], get=get)


class FillerThreadOrderTests(unittest.TestCase):
    def run_thread(self, template, listed, sites=([], "", "")):
        from ui.downloader_tab import FillerLookupThread
        th = FillerLookupThread(template, "Bleach", names=["BLEACH"])
        got = []
        th.done.connect(lambda e, err, src: got.append((e, err, src)))
        with mock.patch("core.filler.fillerlist_filler", side_effect=listed) as lst, \
                mock.patch.object(FillerLookupThread, "_from_sites",
                                  side_effect=lambda url: th.done.emit(*sites)) as site:
            th.run()                                     # here, not in a thread
        return got, lst, site

    def test_the_list_answers_whatever_the_site(self):
        got, lst, site = self.run_thread("https://witanime.site/episode/bleach-{x}/",
                                         lambda names: ([33, 50], "https://x/bleach"))
        self.assertEqual([([33, 50], "", "animefillerlist.com")], got)
        lst.assert_called_once_with(["Bleach", "BLEACH"])
        site.assert_not_called()

    def test_a_show_the_list_hasnt_got_asks_its_site(self):
        got, _lst, site = self.run_thread("https://witanime.site/episode/x-{x}/", lambda names: None,
                                          sites=([7], "", "Witanime"))
        site.assert_called_once_with("https://witanime.site/episode/x-1/")
        self.assertEqual([([7], "", "Witanime")], got)

    def test_a_torrent_show_needs_no_site(self):
        for template in ("https://anilist.co/anime/269", ""):
            got, _lst, site = self.run_thread(template, lambda names: None)
            site.assert_not_called()
            self.assertEqual([([], "", "animefillerlist.com")], got)      # none marked

    def test_list_unreachable_and_no_site_is_an_error(self):
        def down(names):
            raise OSError("timed out")
        got, _lst, site = self.run_thread("https://anilist.co/anime/269", down)
        site.assert_not_called()
        self.assertIn("couldn't be reached", got[0][1])
        got, _lst, site = self.run_thread("https://witanime.site/episode/x-{x}/", down,
                                          sites=([5], "", "Witanime"))
        site.assert_called_once()                         # the site still answers
        self.assertEqual([5], got[0][0])


if __name__ == "__main__":
    unittest.main()
