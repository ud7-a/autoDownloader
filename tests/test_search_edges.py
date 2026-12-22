"""Edge cases of the Search tab (audit, 2026-12-09): each test is a bug found
walking search -> pick (AniList) -> torrent check / site lookup -> site results
-> seasons -> profile."""

import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


_APP = []


def _app():
    """The QApplication, kept referenced: collected, it takes the process down."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication
    if not _APP:
        _APP.append(QApplication.instance() or QApplication([]))
    return _APP[0]


class ProfileNameTests(unittest.TestCase):
    def create(self, profiles, name, **kw):
        import ui.search_tab as st
        with mock.patch.object(st, "sites_data", profiles), mock.patch.object(st, "save_config"), \
                mock.patch.object(st, "resolve_site_flow", return_value=({}, "")):
            return st.create_profile(name, "https://witanime.site/episode/x-{ep}/", 12, "witanime.site", **kw)

    def test_a_name_that_lands_in_another_profiles_folder_gets_its_own(self):
        # "Gintama." (the 2017 season) beside "Gintama": Windows drops the dot, so
        # both downloaded into one folder, a torrent's Ep 1 replacing the other's.
        self.assertEqual("Gintama. (2)", self.create({"Gintama": {}}, "Gintama."))
        # Folder names ignore case too.
        self.assertEqual("gintama (2)", self.create({"Gintama": {}}, "gintama"))
        self.assertEqual("Frieren", self.create({"Gintama": {}}, "Frieren"))

    def test_a_name_with_no_folder_name_at_all(self):
        # "..." left no folder name: its episodes went into the download folder itself.
        self.assertEqual("Anime", self.create({}, "..."))
        self.assertEqual("Anime", self.create({}, ':?"'))

    def test_the_torrent_profile_too(self):
        import ui.search_tab as st
        profiles = {"Gintama": {"url": "u"}}
        with mock.patch.object(st, "sites_data", profiles), mock.patch.object(st, "save_config"):
            name, created, _r = st.open_or_create_torrent_profile("Gintama.", ["Gintama."], 999, 12)
        self.assertEqual(("Gintama. (2)", True), (name, created))

    def test_a_profile_picked_from_anilist_keeps_its_show(self):
        # Without it, picking the show again found no profile ("Sousou no Frieren"
        # isn't one of the season's AniList names) and made a torrent profile in a
        # second folder.
        profiles = {}
        name = self.create(profiles, "Frieren S2", anilist_id=182255)
        self.assertEqual(182255, profiles[name]["anilist_id"])
        import ui.search_tab as st
        self.assertEqual(name, st.profile_for_anilist(profiles, 182255, ["Frieren: Beyond Journey's End"]))
        name = self.create(profiles, "Other")
        self.assertNotIn("anilist_id", profiles[name])


class OpenOrCreateTests(unittest.TestCase):
    def fake(self):
        import ui.search_tab as st
        w = SimpleNamespace(_site_domain="witanime.site", _go_to_profile=mock.Mock())
        w._create_profile = lambda *a, **k: st.AnimeSearchWidget._create_profile(w, *a, **k)
        return w

    def test_the_new_profile_gets_the_picked_shows_id(self):
        import ui.search_tab as st
        profiles = {}
        w = self.fake()
        with mock.patch.object(st, "sites_data", profiles), mock.patch.object(st, "save_config"), \
                mock.patch.object(st, "resolve_site_flow", return_value=({}, "")):
            name = st.AnimeSearchWidget._open_or_create_profile(
                w, "Frieren S2", "https://witanime.site/episode/f2-{ep}/", 10, anilist_id=182255)
        self.assertEqual(182255, profiles[name]["anilist_id"])

    def test_an_existing_profile_gets_it_when_it_had_none(self):
        import ui.search_tab as st
        profiles = {"Frieren S2": {"url": "https://witanime.site/episode/f2-{ep}/", "last_episodes": "1-10"}}
        w = self.fake()
        with mock.patch.object(st, "sites_data", profiles), mock.patch.object(st, "save_config"):
            st.AnimeSearchWidget._open_or_create_profile(
                w, "Frieren S2", "https://witanime.site/episode/f2-{ep}/", 10, anilist_id=182255)
        self.assertEqual(182255, profiles["Frieren S2"]["anilist_id"])
        # One it has already is left alone.
        profiles["Frieren S2"]["anilist_id"] = 1
        with mock.patch.object(st, "sites_data", profiles), mock.patch.object(st, "save_config"):
            st.AnimeSearchWidget._open_or_create_profile(
                w, "Frieren S2", "https://witanime.site/episode/f2-{ep}/", 10, anilist_id=182255)
        self.assertEqual(1, profiles["Frieren S2"]["anilist_id"])


class SiteResultsPickTests(unittest.TestCase):
    def test_a_show_picked_from_a_sites_own_results_keeps_its_anilist_id(self):
        # No certain match on the site: its results are listed for the AniList pick.
        # The one clicked loaded with no AniList id.
        _app()
        from ui.search_tab import AnimeSearchWidget
        w = AnimeSearchWidget()
        self.addCleanup(w.deleteLater)
        w._current_page, w._query = 1, "frieren"
        w._site_search = ("witanime.site", "frieren")
        w._torrent_for = {"id": 182255, "title": "Frieren", "link": "https://anilist.co/anime/182255"}
        site = [{"title": "Sousou no Frieren 2nd Season", "link": "https://witanime.site/anime/f2/",
                 "cover": ""}]
        with mock.patch("utils.config.get_watchlist", return_value=[]):
            w.on_search_finished(site)
        with mock.patch.object(w, "on_result_selected") as load:
            w._cards["https://witanime.site/anime/f2/"].btn_load.click()
        self.assertEqual(182255, load.call_args.kwargs["anilist_id"])

    def test_a_plain_site_search_has_none(self):
        _app()
        from ui.search_tab import AnimeSearchWidget
        w = AnimeSearchWidget()
        self.addCleanup(w.deleteLater)
        w._current_page, w._query, w._torrent_for = 1, "x", {"id": 5}
        w._site_search = None
        site = [{"title": "X", "link": "https://witanime.site/anime/x/", "cover": ""}]
        with mock.patch("utils.config.get_watchlist", return_value=[]):
            w.on_search_finished(site)
        with mock.patch.object(w, "on_result_selected") as load:
            w._cards["https://witanime.site/anime/x/"].btn_load.click()
        self.assertIsNone(load.call_args.kwargs["anilist_id"])


class TorrentCheckTests(unittest.TestCase):
    def test_an_unexpected_error_is_still_an_answer(self):
        # Only TorrentError was answered: anything else left Download's
        # "Finding…" spinning for ever and a heart doing nothing.
        _app()
        from ui.search_tab import TorrentCheckThread
        th = TorrentCheckThread(["Show"], check=lambda n, s: {}["missing"])
        got = []
        th.answered.connect(lambda seeded, problem: got.append((seeded, problem)))
        th.run()
        self.assertEqual(1, len(got))
        self.assertFalse(got[0][0])
        self.assertIn("KeyError", got[0][1])

    def test_one_sources_odd_answer_doesnt_stop_the_others(self):
        # SeaDex laid out differently ended the look-up before Nyaa was asked.
        from core import film, right_show, torrent
        asked = []

        def nyaa(*a, **k):
            asked.append("nyaa")
            return [{"title": "x"}]
        with mock.patch.object(torrent, "_seadex_releases", side_effect=KeyError("releases")), \
                mock.patch.object(film, "film_of", return_value=None), \
                mock.patch.object(right_show, "unproven", return_value=False), \
                mock.patch.object(torrent, "_episode_releases", side_effect=nyaa), \
                mock.patch.object(torrent, "candidates", side_effect=lambda found, *a, **k: found):
            self.assertTrue(torrent.has_releases(["Show"], 1, 1, gap=0))
        self.assertEqual(["nyaa"], asked)


if __name__ == "__main__":
    unittest.main()
