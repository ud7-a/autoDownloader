"""A website's download servers (core/site_servers.py) and the Website downloads
page that edits them (ui/manager_tab.py): one list for every show on a website,
though each profile holds its own copy.

Run with: py -m unittest discover -s tests
"""

import copy
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")

from core import site_servers as ss
from core.site_flows import DEFAULT_SITE_FLOWS

APPS = DEFAULT_SITE_FLOWS["witanime.site"]["step_paths"]
URL = "https://witanime.site/watch/{}/{{x}}"


def show(name, paths=APPS, **extra):
    return {"url": URL.format(name), "next_btn_xpath": "n", "step_paths": copy.deepcopy(paths),
            "last_episodes": "1", **extra}


def reordered():
    names = list(APPS)
    return {n: copy.deepcopy(APPS[n]) for n in [names[1], names[0], *names[2:]]}


class SharedServersTests(unittest.TestCase):
    def test_shows_are_grouped_by_website(self):
        profiles = {"A": show("a"), "T": {"url": "", "step_paths": {}},
                    "B": {"url": "https://eta.animerco.org/episodes/b-{x}"}, "C": show("c"),
                    "once": show("once", _transient=3)}
        self.assertEqual([("witanime", "witanime.site", ["A", "C"]), ("animerco", "eta.animerco.org", ["B"]),
                          ("", "", ["T"])], ss.groups(profiles))

    def test_the_list_most_shows_have_is_the_websites(self):
        profiles = {"A": show("a", reordered()), "B": show("b"), "C": show("c")}
        self.assertEqual(list(APPS), list(ss.shared(profiles, URL)))
        self.assertEqual([True, False, False], [ss.has_own(profiles, n) for n in profiles])
        self.assertEqual(["B", "C"], ss.sharing(profiles, URL))
        del profiles["C"]                                       # one each: the app's own
        self.assertTrue(ss.has_own(profiles, "A"))
        profiles["C"] = show("c", reordered())
        self.assertEqual(list(reordered()), list(ss.shared(profiles, URL)))

    def test_a_show_without_servers_uses_the_websites(self):
        profiles = {"A": show("a", {}), "T": {"url": "", "step_paths": {}}}
        self.assertFalse(ss.has_own(profiles, "A"))
        self.assertFalse(ss.has_own(profiles, "T"))
        self.assertEqual(dict(APPS), ss.shared(profiles, URL))
        self.assertEqual({}, ss.shared(profiles, "https://nowhere.invalid/{x}"))
        self.assertEqual({}, ss.shared(profiles, ""))

    def test_broken_profiles_dont_stop_it(self):
        profiles = {"A": show("a"), "B": {"url": URL, "step_paths": ["x"]}, "C": "nonsense",
                    "D": {"url": None, "step_paths": None}, "E": {"url": URL, "step_paths": {"x": "y"}}}
        self.assertEqual(["A", "B", "E"], ss.on_site(profiles, "witanime"))
        self.assertEqual(dict(APPS), ss.shared(profiles, URL))

    def test_whose_a_server_is(self):
        steps = copy.deepcopy(APPS["FHD - Mediafire"])
        self.assertEqual(ss.APP, ss.whose("FHD - Mediafire", steps, URL))
        steps[0]["delay"] = 1                                   # 1 and 1.0: the same
        self.assertEqual(ss.APP, ss.whose("FHD - Mediafire", steps, URL))
        steps[0]["delay"] = 8
        self.assertEqual(ss.EDITED, ss.whose("FHD - Mediafire", steps, URL))
        self.assertEqual(ss.ADDED, ss.whose("Mine", steps, URL))
        self.assertIsNone(ss.whose("Mine", steps, "https://nowhere.invalid/{x}"))


class WordsTests(unittest.TestCase):
    def test_every_shipped_step_has_words_of_its_own(self):
        for site, flow in DEFAULT_SITE_FLOWS.items():
            for name, steps in flow["step_paths"].items():
                for step in steps:
                    self.assertNotIn("element of the page", ss.say(step), (site, name))

    def test_sentences(self):
        for xpath, words in (
                ("Download", "Press “Download”"),
                ("Download#last", "Press the last “Download”"),
                ("Download#2", "Press “Download”, number 2 on the page"),
                ("//a[text()='Get it']", "Press “Get it”"),
                ('//*[@id="downloadButton"]', "Press the download button"),
                # What isn't known isn't guessed: a class is not the button's text.
                ("//a[contains(@class,'labeled')]", "Press an element of the page"),
                ("/html/body/div[3]/a[1]", "Press an element of the page"),
                ("", "Nothing chosen yet")):
            self.assertEqual(words, ss.say({"xpath": xpath}), xpath)
        self.assertEqual("Run a page script", ss.say({"script": "return 1;"}))
        self.assertEqual("then wait 2.5 s", ss.wait_words({"delay": 2.5}))

    def test_names(self):
        self.assertEqual(["Google Drive", "Mediafire", "gofile", "FHD"],
                         [ss.display_name(n) for n in ("FHD - Google", "mediafire", "FHD - gofile", "FHD")])


class PageTests(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        type(self)._app = QApplication.instance() or QApplication([])
        import ui.manager_tab as mt
        self.mt = mt
        self.sites = {"A": show("a", episode_bounds=[1, 12]), "B": show("b"), "C": show("c", reordered())}
        self.settings = {"changed_sites": []}
        for name, value in (("sites_data", self.sites), ("app_settings", self.settings)):
            p = mock.patch.object(mt, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(mt, "save_config")
        self.saved = p.start()
        self.addCleanup(p.stop)
        self.w = mt.SiteManagerWidget()
        self.addCleanup(self.w.deleteLater)
        self.w.load_profile("A")

    def server(self, name):
        return next(s for s in self.w._servers if s.name == name)

    def names(self, profile):
        return list(self.sites[profile]["step_paths"])

    def test_opening_a_show_changes_nothing(self):
        before = copy.deepcopy(self.sites)
        for name in self.sites:
            self.w.load_profile(name)
            self.assertFalse(self.w.is_dirty(), name)
            self.assertTrue(self.w.save_bar.isHidden())
        self.assertEqual(before, self.sites)
        self.saved.assert_not_called()

    def test_a_change_to_the_servers_reaches_every_show_that_shares_them(self):
        w = self.w
        w._move(self.server("FHD - wtsrv"), -1)
        self.assertEqual("Save for 2 shows", w.btn_save.text())
        self.assertIn("order", w.save_text.text())
        self.assertTrue(w.save_profile())
        self.assertEqual(["FHD - Google", "FHD - wtsrv", "FHD - Mediafire"], self.names("A")[:3])
        self.assertEqual(self.names("A"), self.names("B"))
        self.assertEqual(list(reordered()), self.names("C"))          # its own stay its own
        self.assertIsNot(self.sites["A"]["step_paths"], self.sites["B"]["step_paths"])
        self.assertEqual([1, 12], self.sites["A"]["episode_bounds"])
        self.assertEqual(URL.format("b"), self.sites["B"]["url"])
        self.assertFalse(w.is_dirty())

    def test_moving_back_leaves_nothing_to_save(self):
        self.w._move(self.server("FHD - wtsrv"), -1)
        self.assertTrue(self.w.is_dirty())
        self.w._move(self.server("FHD - wtsrv"), 1)
        self.assertFalse(self.w.is_dirty())
        self.assertTrue(self.w.save_bar.isHidden())

    def test_a_show_with_its_own_servers(self):
        w = self.w
        w.load_profile("C")
        self.assertFalse(w.btn_use_site.isHidden())
        w._remove(self.server("FHD - gofile"))
        self.assertEqual("Save for this show", w.btn_save.text())
        w.save_profile()
        self.assertNotIn("FHD - gofile", self.names("C"))
        self.assertEqual(list(APPS), self.names("A"))
        self.assertEqual([], self.settings["changed_sites"])          # not the website's list
        w.use_website_servers()
        self.assertEqual("Save", w.btn_save.text())
        w.save_profile()
        self.assertEqual(list(APPS), self.names("C"))
        self.assertTrue(w.btn_use_site.isHidden())

    def test_an_edited_server_and_back_to_the_apps(self):
        w, mediafire = self.w, self.server("FHD - Mediafire")
        w._toggle(mediafire)
        w._edit_step(mediafire, 1)
        w._editor.wait.setText("8,5")                                  # a decimal comma, too
        w._step_done()
        self.assertEqual(8.5, mediafire.steps[1]["delay"])
        self.assertEqual("Edited by you", w.server_rows[1].note.text())
        self.assertIn("stops updating", w.save_text.text())
        w._use_apps(mediafire)
        self.assertFalse(w.is_dirty())

    def test_steps_added_and_left_empty(self):
        w, gofile = self.w, self.server("FHD - gofile")
        w._add_step(gofile)
        self.assertEqual(4, len(gofile.steps))
        self.assertFalse(w.is_dirty())                                 # nothing typed yet
        w._step_cancel()
        self.assertEqual(3, len(gofile.steps))
        w._add_step(gofile)
        w._editor.text.setText("Download now")
        w._edit_step(gofile, 0)                                        # another button: kept
        self.assertEqual("Download now", gofile.steps[3]["xpath"])
        w._step_remove()
        self.assertEqual(3, len(gofile.steps))

    def test_recorded_steps_go_to_the_server_they_were_asked_for(self):
        w, gofile = self.w, self.server("FHD - gofile")
        w._move(gofile, -1)                                            # moved while recording
        w._picked(gofile, "//a[1]")
        self.assertEqual({"xpath": "//a[1]", "delay": 5.0}, gofile.steps[-1])
        w.load_profile("B")
        w._picked(gofile, "//a[2]")                                    # that show was closed
        self.assertFalse(w.is_dirty())

    def test_not_while_a_download_runs(self):
        with mock.patch.object(self.mt, "launch_path_picker") as pick, \
                mock.patch.object(self.mt.InfoBar, "warning") as warned:
            self.w._download_running = True
            self.w._start_picker(self.w._servers[0])
        pick.assert_not_called()
        warned.assert_called_once()

    def test_an_address_on_another_website_brings_its_servers(self):
        w = self.w
        w.url_entry.setText("https://eta.animerco.org/episodes/a-7/")
        self.assertEqual("https://eta.animerco.org/episodes/a-{x}", w.url_entry.text())
        self.assertEqual(["google drive", "mediafire"], [s.name for s in w._servers])
        self.assertEqual("Save", w.btn_save.text())                    # the servers aren't changed
        w.url_entry.setText(URL.format("a"))
        self.assertFalse(w.is_dirty())                                 # back, as it was
        w.url_entry.setText("https://eta.animerco.org/episodes/a-7/")
        w.save_profile()
        self.assertEqual(["google drive", "mediafire"], self.names("A"))
        self.assertNotIn("episode_bounds", self.sites["A"])
        self.assertEqual(list(APPS), self.names("B"))

    def test_a_new_show(self):
        w = self.w
        w.add_show()
        self.assertFalse(w.is_dirty())
        w.url_entry.setText("https://witanime.site/watch/new/3")
        self.assertFalse(w.btn_save.isEnabled())                       # no name yet
        self.assertEqual(list(APPS), [s.name for s in w._servers])
        w.name_entry.setText("New")
        self.assertTrue(w.save_profile())
        self.assertEqual(show("new", next_btn_xpath=""), self.sites["New"])
        self.assertEqual("New", w.original_profile_name)

    def test_a_new_show_on_a_website_the_app_doesnt_know(self):
        w = self.w
        w.add_show()
        w.name_entry.setText("New")
        w.url_entry.setText("https://nowhere.invalid/new-1")
        self.assertEqual("unknown", w.blank.key)
        w._type_first()
        w._editor.text.setText("Download")
        w.save_profile()
        self.assertEqual({"Server 1": [{"xpath": "Download", "delay": 5.0}]}, self.sites["New"]["step_paths"])

    def test_unsaved_changes_are_asked_about_before_another_show_opens(self):
        w = self.w
        w.name_entry.setText("A two")
        with mock.patch.object(w, "_settled", return_value=False):
            w._pick("B")
        self.assertEqual("A", w.original_profile_name)
        w.show_profile("B")                                            # the Downloader's, meanwhile
        w.refresh_combo()                                              # Search made a profile, meanwhile
        self.assertEqual("A two", w.name_entry.text())
        w.discard_changes()
        w.show_profile("B")
        self.assertEqual("B", w.original_profile_name)

    def test_the_shows_own_buttons_are_there_for_a_saved_show(self):
        w = self.w
        self.assertFalse(w.show_actions.isHidden())
        w.name_entry.setText("A two")                                  # the save bar takes their place
        self.assertTrue(w.show_actions.isHidden())
        w.discard_changes()
        self.assertFalse(w.show_actions.isHidden())
        w.add_show()
        self.assertTrue(w.show_actions.isHidden())                     # nothing to delete yet

    def test_delete_and_undo(self):
        w, kept = self.w, copy.deepcopy(self.sites["A"])
        with mock.patch.object(self.mt, "MessageBox") as box, mock.patch("ui.styles.show_undo") as undo:
            box.return_value.exec.return_value = True
            w.delete_profile()
        self.assertNotIn("A", self.sites)
        self.assertEqual("B", w.original_profile_name)
        undo.call_args[0][2]()
        self.assertEqual(kept, self.sites["A"])

    def test_a_show_that_is_downloading_keeps_its_name(self):
        w = self.w
        w.profile_in_use = lambda name: name == "A"
        with mock.patch.object(self.mt.InfoBar, "warning"):
            w.name_entry.setText("A two")
            self.assertFalse(w.save_profile())
            w.name_entry.setText("A")
            w.delete_profile()
        self.assertIn("A", self.sites)

    def test_new_shows_get_the_list_the_user_changed(self):
        """Search used to give every new show the app's own servers, so a site's
        shows fell apart again after a change made here."""
        import ui.search_tab as st
        with mock.patch.object(st, "sites_data", self.sites), mock.patch.object(st, "app_settings", self.settings):
            self.assertEqual(list(APPS), list(st.resolve_site_flow("witanime.site")[0]))
            self.w._remove(self.server("FHD - gofile"))
            self.w.save_profile()
            self.assertEqual(["witanime"], self.settings["changed_sites"])
            self.assertNotIn("FHD - gofile", st.resolve_site_flow("witanime.site")[0])
            self.assertIn("google drive", st.resolve_site_flow("eta.animerco.org")[0])
            self.w.reset_servers()
            self.w.save_profile()
            self.assertEqual([], self.settings["changed_sites"])
            self.assertEqual(list(APPS), list(st.resolve_site_flow("witanime.site")[0]))


if __name__ == "__main__":
    unittest.main()
