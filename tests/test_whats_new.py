""""What's new" after an update: reading the bundled CHANGELOG.md
(utils/changelog.py), choosing what to show (whats_new), the window
(ui/whats_new.py), when the app shows it (AppWindow._maybe_show_whats_new) and the
settings it keeps.

Run with: py -m unittest discover -s tests
"""

import copy
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")

LOG = """# Changelog

Intro text.

## Unreleased

### 📰 New: Anime news tab
- A new **Anime news** tab, see `news_tab.py`.
- Two lines that
  wrap onto a second.

## 5.2.0 — 2026-11-03

### 🔁 witanime: Google Drive first
<!-- app: Downloads try **Google** first. -->
<!-- page: 1 witanime from Google Drive -->
<!-- picture: x.jpg -->
<!-- also: Downloads: Google **first**, too. -->
- Google **first**.

## 5.1.0 — 2026-10-30

- A loose point before any feature.

### ⏭️ New: skip openings and endings
<!-- picture: y.jpg -->
- Find openings.
  - A sub-point.

### Fixes without an emoji
- One <b>fix</b> & [a link](https://example.com/x).

## 5.0.0 — 2026-10-01

### 🧹 Old feature
- Old.

## 4.9.0

## 4.8.2 — 2026-09-01
### ✨ Ancient
- Ancient.
"""


class ChangelogTests(unittest.TestCase):
    def setUp(self):
        from utils import changelog
        self.c = changelog

    def test_versions_and_dates(self):
        vk, sd = self.c.version_key, self.c.section_date
        self.assertEqual((5, 2, 0), vk("5.2.0 — 2026-11-03"))
        self.assertEqual((5, 10), vk("v5.10"))
        self.assertLess(vk("5.9.0"), vk("5.10.0"))                  # numbers, not text
        self.assertIsNone(vk("Unreleased"))
        self.assertIsNone(vk(None))
        self.assertEqual("2026-11-03", sd("5.2.0 — 2026-11-03"))
        self.assertEqual("", sd("4.9.0"))

    def test_features(self):
        body = dict(self.c.sections(LOG))["5.1.0 — 2026-10-30"]
        feats = self.c.features(body)
        self.assertEqual([("", ""), ("⏭️", "New: skip openings and endings"), ("", "Fixes without an emoji")],
                         [(f["emoji"], f["title"]) for f in feats])
        self.assertEqual(["A loose point before any feature."], feats[0]["points"])
        self.assertEqual(["Find openings.", "A sub-point."], feats[1]["points"])
        self.assertEqual(['One &lt;b&gt;fix&lt;/b&gt; &amp; <a href="https://example.com/x">a link</a>.'],
                         feats[2]["points"])                         # escaped, link kept

    def test_the_short_version(self):
        """The window shows each feature's "app:" line; notes from before there was
        one get their first sentence, as plain text."""
        feats = self.c.features(dict(self.c.sections(LOG))["5.2.0 — 2026-11-03"])
        self.assertEqual("Downloads try <b>Google</b> first.", feats[0]["summary"])
        self.assertEqual(["Google <b>first</b>."], feats[0]["points"])    # not a point itself
        old = self.c.features(dict(self.c.sections(LOG))["5.1.0 — 2026-10-30"])
        self.assertEqual("A loose point before any feature.", old[0]["summary"])
        self.assertEqual("One &lt;b&gt;fix&lt;/b&gt; &amp; a link.", old[2]["summary"])   # plain, escaped
        two = self.c.features("### X\n- First one. Second one.\n- Other.")[0]
        self.assertEqual("First one.", two["summary"])
        none = self.c.features("### Only a title\n")[0]
        self.assertEqual(("", []), (none["summary"], none["points"]))
        self.assertEqual("x", self.c.features("### Y\n<!--app:x-->\n- p")[0]["summary"])

    def test_inline_markup_and_wrapping(self):
        feats = self.c.features(dict(self.c.sections(LOG))["Unreleased"])
        self.assertEqual(["A new <b>Anime news</b> tab, see <code>news_tab.py</code>.",
                          "Two lines that wrap onto a second."], feats[0]["points"])
        self.assertEqual("📰", feats[0]["emoji"])
        self.assertEqual([], self.c.features(""))
        self.assertEqual([], self.c.features(None))
        more = self.c.features("### X\n- The **⋯** menu.")[0]["points"][0]
        self.assertEqual("The <b>···</b> menu.", more)            # a glyph Segoe UI has

    def test_changes_since(self):
        since = self.c.changes_since
        self.assertEqual(["5.2.0", "5.1.0"], [v for v, _d, _f in since(LOG, "5.0.0", "5.2.0")])
        self.assertEqual("2026-11-03", since(LOG, "5.1.0", "5.2.0")[0][1])
        # A build from source: the version has no section yet, Unreleased is it.
        got = since(LOG, "5.2.0", "5.3.0")
        self.assertEqual([("5.3.0", "")], [(v, d) for v, d, _f in got])
        self.assertEqual("New: Anime news tab", got[0][2][0]["title"])
        # Sections without points (4.9.0) and later than the app are left out.
        self.assertEqual(["5.0.0", "4.8.2"], [v for v, _d, _f in since(LOG, "4.0", "5.0.0")])
        self.assertEqual([], since(LOG, "5.0.0", "not a version"))

    def test_what_to_show(self):
        wn = self.c.whats_new
        self.assertEqual([], wn(LOG, "5.2.0", "5.2.0"))              # seen
        self.assertEqual([], wn(LOG, "5.2.0 ", "5.2.0"))
        self.assertEqual([], wn(LOG, "5.3.0", "5.2.0"))              # downgraded
        self.assertEqual(["5.2.0"], [v for v, _d, _f in wn(LOG, "", "5.2.0")])   # never shown: this one only
        self.assertEqual(["5.2.0"], [v for v, _d, _f in wn(LOG, "garbage", "5.2.0")])
        self.assertEqual(["5.2.0", "5.1.0", "5.0.0"], [v for v, _d, _f in wn(LOG, "4.0.0", "5.2.0")])  # capped
        self.assertEqual([], wn("", "5.0.0", "5.2.0"))               # no changelog bundled

    def test_the_bundled_file(self):
        with mock.patch.object(self.c.sys, "_MEIPASS", r"C:\App\_internal", create=True):
            self.assertEqual(os.path.join(r"C:\App\_internal", "CHANGELOG.md"), self.c.bundled_path())
        with mock.patch.object(self.c, "bundled_path", return_value=os.path.join(tempfile.gettempdir(), "no-such.md")):
            self.assertEqual("", self.c.read_bundled())

    def test_the_shipped_changelog(self):
        """Every version's notes read as features, and this version has some: a
        release without notes would show nothing after the update."""
        from utils.config import APP_VERSION
        text = self.c.read_bundled()
        self.assertTrue(text)
        for title, body in self.c.sections(text):
            for f in self.c.features(body):
                self.assertTrue(f["points"], f"{title}: {f['title']} has no points")
                self.assertTrue(f["summary"], f"{title}: {f['title']} has nothing short to say")
        # The versions the window can show have a short version written for users.
        from utils.changelog import MAX_VERSIONS
        for _v, _d, feats in self.c.changes_since(text, "0", APP_VERSION)[:MAX_VERSIONS]:
            for f in feats:
                self.assertLess(len(f["summary"]), 160, f["title"])
        self.assertTrue(self.c.changes_since(text, "0", APP_VERSION))

    def test_the_picture_line(self):
        """A "picture:" comment names the feature's picture; it is no point, no
        summary, and a feature without one has none."""
        f = self.c.features("### X\n<!-- app: Short. -->\n<!-- picture: x.jpg -->\n- Point.")[0]
        self.assertEqual(("x.jpg", "Short.", ["Point."]), (f["picture"], f["summary"], f["points"]))
        two = self.c.features("### Y\n<!-- picture:\n  y.jpg -->\n- P.")[0]
        self.assertEqual("y.jpg", two["picture"])                    # over two lines
        self.assertEqual("", self.c.features("### Z\n- P.")[0]["picture"])

    def test_the_page_and_also_lines(self):
        f = self.c.features("### X\n<!-- page: 2 Its: title -->\n<!-- also: Look: A **b**: c. -->\n"
                            "<!-- also: Look: Two\n  lines. -->\n- P.")[0]
        self.assertEqual((2, "Its: title"), f["page"])
        self.assertEqual([("Look", "A <b>b</b>: c."), ("Look", "Two lines.")], f["also"])
        self.assertEqual(["P."], f["points"])
        plain = self.c.features("### Z\n- P.")[0]
        self.assertEqual((None, []), (plain["page"], plain["also"]))

    def tour(self, *versions, missing=()):
        found = [(v, "", self.c.features(body)) for v, body in versions]
        return self.c.tour(found, lambda name: bool(name) and name not in missing)

    @staticmethod
    def page(n, title, picture="p.jpg"):
        return f"### F{n}\n<!-- app: S{title}. -->\n<!-- page: {n} {title} -->\n<!-- picture: {picture} -->\n- p.\n"

    def test_pages_in_the_order_marked_and_five_at_most(self):
        body = "".join(self.page(n, f"T{n}") for n in (3, 1, 2, 7, 5, 4, 6))
        pages, groups = self.tour(("5.3.0", body + "### Only in the notes\n- n.\n"))
        self.assertEqual(["T1", "T2", "T3", "T4", "T5"], [p["title"] for p in pages])
        self.assertEqual([("", ["ST6.", "ST7."])], groups)             # no page left: a line

    def test_no_page_without_its_picture(self):
        pages, groups = self.tour(("5.3.0", self.page(1, "A", "gone.jpg") + self.page(2, "B")),
                                  missing=("gone.jpg",))
        self.assertEqual((["B"], [("", ["SA."])]), ([p["title"] for p in pages], groups))

    def test_groups_are_shared_and_twelve_lines_at_most(self):
        also = lambda group, n: "".join(f"<!-- also: {group}: {group}{i}. -->\n" for i in range(n))  # noqa: E731
        pages, groups = self.tour(("5.3.0", "### X\n" + also("A", 5) + also("B", 4) + "- p.\n"),
                                  ("5.2.0", "### Y\n" + also("A", 2) + also("C", 4) + "- p.\n"))
        self.assertEqual([], pages)
        self.assertEqual([("A", 7), ("B", 4), ("C", 1)], [(g, len(lines)) for g, lines in groups])

    def test_versions_without_markers(self):
        """From before there were any: a page where there is a picture, after the
        marked ones; the rest are lines under their version's name."""
        old = "### ✨ New: old one\n<!-- app: Old. -->\n<!-- picture: o.jpg -->\n- p.\n### Bare\n- Bare it is.\n"
        pages, groups = self.tour(("5.3.0", self.page(1, "Marked")), ("5.2.0", old))
        self.assertEqual(["Marked", "Old one"], [p["title"] for p in pages])
        self.assertEqual([("Version 5.2.0", ["Bare it is."])], groups)
        self.assertEqual([("", ["Bare it is."])], self.tour(("5.2.0", old))[1])   # alone: no name

    def test_the_shipped_tour_fits(self):
        """What the next release shows: nothing marked is cut, and every main
        feature has its picture and a button."""
        from ui.whats_new import picture_path, target_for
        for title, body in self.c.sections(self.c.read_bundled()):
            feats = self.c.features(body)
            marked = [f for f in feats if f["page"]]
            self.assertLessEqual(len(marked), self.c.MAX_PAGES, title)
            self.assertLessEqual(sum(len(f["also"]) for f in feats), self.c.MAX_LINES, title)
            places = [f["page"][0] for f in marked]
            self.assertEqual(len(set(places)), len(places), title)
            for f in marked:
                self.assertTrue(picture_path(f["picture"]), f["title"])
                self.assertTrue(target_for(f["page"][1]), f["page"][1])

    def test_every_picture_named_is_shipped(self):
        """A misspelt "picture:" line would quietly make its page a line."""
        from ui.whats_new import picture_path
        named = [f["picture"] for _t, body in self.c.sections(self.c.read_bundled())
                 for f in self.c.features(body) if f["picture"]]
        self.assertTrue(named)
        self.assertEqual([], [n for n in named if picture_path(n) is None])

    def test_the_release_tool_reads_sections_the_same_way(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
        import release_notes
        self.assertIs(self.c.sections, release_notes._sections)
        self.assertIn("Google **first**", release_notes.notes_for(LOG, "5.2.0"))


class Qt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def versions(self, seen="5.0.0", current="5.2.0"):
        from utils import changelog
        return changelog.whats_new(LOG, seen, current)

    def setUp(self):
        # Every picture the sample changelog names is there.
        p = mock.patch("ui.whats_new.picture_path", side_effect=lambda name: name or None)
        p.start()
        self.addCleanup(p.stop)

    def dialog(self, versions):
        """Never closed for real: done() starts a fade-out whose callback outlives
        the deleted dialog and crashes a later test."""
        from PyQt6.QtWidgets import QWidget
        from ui.whats_new import WhatsNewDialog
        host = QWidget()
        self.addCleanup(host.deleteLater)
        dlg = WhatsNewDialog(versions, host)
        p = mock.patch.object(dlg, "accept")
        self.accept = p.start()
        self.addCleanup(p.stop)
        return dlg


class WindowTests(Qt):
    def test_targets(self):
        from ui.whats_new import target_for
        self.assertEqual("news_interface", target_for("New: Anime news tab")[0])
        self.assertEqual("player_interface", target_for("New: skip openings and endings")[0])
        self.assertEqual("watch_later_interface", target_for("New: free up space")[0])
        self.assertEqual("manager_interface", target_for("witanime: Google Drive first")[0])
        self.assertEqual("player_interface", target_for("Video Player")[0])
        self.assertEqual("manager_interface", target_for("Website downloads, redesigned")[0])   # not the Downloader
        self.assertEqual("watch_later_interface", target_for("Find the right watch order")[0])
        self.assertIsNone(target_for("Fixes without an emoji"))
        self.assertIsNone(target_for(None))

    def test_pages_titles_and_buttons(self):
        dlg = self.dialog(self.versions())
        titles = [p.title.text() for p in dlg.pages]
        # The marked feature, an unmarked version's one with a picture, the rest.
        self.assertEqual(["witanime from Google Drive", "Skip openings and endings", "Also new"], titles)
        self.assertEqual("Open Website downloads", dlg.pages[0].button.text())
        self.assertEqual("Downloads try <b>Google</b> first.", dlg.pages[0].summary.text())
        last = dlg.pages[-1]
        self.assertEqual(["Downloads", "Version 5.1.0"], [h.text() for h in last.headings])
        self.assertEqual(["Google <b>first</b>, too.", "A loose point before any feature.",
                          "One &lt;b&gt;fix&lt;/b&gt; &amp; a link."], [n.text() for n in last.lines])
        self.assertEqual(("1 of 3", "Next"), (dlg.counter.text(), dlg.yesButton.text()))

    def test_the_full_notes_and_back(self):
        dlg = self.dialog(self.versions())
        dlg.go(2)
        self.assertIsNone(dlg.notes)                                 # made when asked for
        dlg.notes_button.click()
        self.assertTrue(dlg.in_notes)
        self.assertIn('One &lt;b&gt;fix&lt;/b&gt; &amp; <a href="https://example.com/x">a link</a>.',
                      " ".join(p.text() for p in dlg.notes.texts))
        self.assertTrue(dlg.notes.texts[-1].openExternalLinks())
        self.assertFalse(dlg.backButton.isVisibleTo(dlg))
        self.assertEqual("Back to summary", dlg.notes.back_button.text())
        dlg.notes.back_button.click()
        self.assertEqual((False, 2), (dlg.in_notes, dlg.current))    # the page they came from
        self.assertIs(dlg.pages[2], dlg.stack.currentWidget())
        self.assertTrue(dlg.backButton.isVisibleTo(dlg))
        dlg.show_notes()
        self.assertTrue(dlg.validate())                              # Done closes from there too

    def test_the_x_is_on_every_page_and_back_after_the_first(self):
        dlg = self.dialog(self.versions())
        self.assertFalse(dlg.cancelButton.isVisibleTo(dlg))
        self.assertFalse(dlg.backButton.isVisibleTo(dlg))
        for page in range(3):
            dlg.go(page)
            self.assertTrue(dlg.close_button.isVisibleTo(dlg))
            self.assertEqual(page > 0, dlg.backButton.isVisibleTo(dlg))
        dlg.backButton.click()
        self.assertEqual(1, dlg.current)
        with mock.patch("ui.whats_new.WhatsNewDialog.done", return_value=None) as done:
            dlg.close_button.click()
        done.assert_called_once()

    def test_next_turns_pages_until_the_last(self):
        dlg = self.dialog(self.versions())
        for i in range(2):
            self.assertFalse(dlg.validate())                         # Next: stays open
            self.assertEqual(i + 1, dlg.stack.currentIndex())
        self.assertEqual(("Done", "3 of 3"), (dlg.yesButton.text(), dlg.counter.text()))
        self.assertTrue(dlg.validate())                              # Done: closes

    def test_arrow_keys_and_bounds(self):
        from PyQt6.QtCore import Qt as Q
        from PyQt6.QtGui import QKeyEvent
        from PyQt6.QtCore import QEvent
        dlg = self.dialog(self.versions())
        press = lambda k: dlg.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, k, Q.KeyboardModifier.NoModifier))  # noqa: E731
        press(Q.Key.Key_Left)
        self.assertEqual(0, dlg.stack.currentIndex())                # not before the first
        press(Q.Key.Key_Right)
        press(Q.Key.Key_PageDown)
        self.assertEqual(2, dlg.stack.currentIndex())
        press(Q.Key.Key_Right)
        self.assertEqual(2, dlg.stack.currentIndex())                # not past the last
        dlg.show_notes()
        press(Q.Key.Key_Right)
        self.assertTrue(dlg.in_notes)
        press(Q.Key.Key_Left)
        self.assertEqual((False, 2), (dlg.in_notes, dlg.current))    # out of the notes first
        press(Q.Key.Key_PageUp)
        self.assertEqual(1, dlg.stack.currentIndex())

    def test_show_me_closes_on_its_tab(self):
        dlg = self.dialog(self.versions())
        dlg.pages[0].button.click()
        self.assertEqual("manager_interface", dlg.opened)
        self.accept.assert_called_once()
        self.assertTrue(dlg.validate())                              # closes from any page

    def test_one_version(self):
        dlg = self.dialog(self.versions("5.1.0", "5.2.0"))
        self.assertEqual("Also in this version", dlg.pages[-1].title.text())
        self.assertEqual("What's new in 5.2.0", dlg.heading.text())
        dlg.show_notes()
        self.assertEqual(["Version 5.2.0, 3 November 2026"], [h.text() for h in dlg.notes.headings])

    def test_several_versions_say_since_when(self):
        from utils.config import app_settings
        with mock.patch.dict(app_settings, {"whats_new_seen": "5.0.0"}):
            dlg = self.dialog(self.versions())
        self.assertEqual("What's new since 5.0.0", dlg.heading.text())


class ShowAndSeenTests(Qt):
    def setUp(self):
        super().setUp()
        from utils.config import app_settings
        p = mock.patch.dict(app_settings, {"whats_new_seen": "5.0.0"})
        p.start()
        self.addCleanup(p.stop)
        s = mock.patch("ui.whats_new.save_config")
        self.save = s.start()
        self.addCleanup(s.stop)

    def run_show(self, opened=None, versions=None):
        from PyQt6.QtWidgets import QWidget
        from ui import whats_new
        host = QWidget()
        self.addCleanup(host.deleteLater)
        opened_tabs = []

        def fake_exec(dlg):
            dlg.opened = opened
            return 1
        with mock.patch.object(whats_new.WhatsNewDialog, "exec", fake_exec):
            whats_new.show(host, self.versions() if versions is None else versions, opened_tabs.append)
        return opened_tabs

    def test_shown_means_seen_and_show_me_opens_the_tab(self):
        from utils.config import APP_VERSION, app_settings
        self.assertEqual(["news_interface"], self.run_show(opened="news_interface"))
        self.assertEqual(APP_VERSION, app_settings["whats_new_seen"])
        self.save.assert_called()

    def test_closed_without_show_me(self):
        self.assertEqual([], self.run_show(opened=None))

    def run_show_from(self, page, opened):
        """show() where the user presses a page's tab button on `page`."""
        from PyQt6.QtWidgets import QWidget
        from ui import whats_new
        host = QWidget()
        self.addCleanup(host.deleteLater)
        opened_tabs = []

        def fake_exec(dlg):
            dlg.go(page)
            dlg.opened = opened
            return 1
        with mock.patch.object(whats_new.WhatsNewDialog, "exec", fake_exec), \
                mock.patch.object(whats_new, "offer_to_continue") as offer:
            whats_new.show(host, self.versions(), opened_tabs.append)
        return host, opened_tabs, offer

    def test_a_tab_button_leaves_a_way_back_to_the_rest(self):
        """Opening a tab from a page used to end the tour there: the pages after it
        couldn't be seen any more."""
        host, opened, offer = self.run_show_from(0, "manager_interface")
        self.assertEqual(["manager_interface"], opened)
        offer.assert_called_once()
        self.assertEqual((host, 1, 3), (offer.call_args.args[0], offer.call_args.args[3],
                                        offer.call_args.args[4]))      # next page, of 3

    def test_from_the_last_page_there_is_nothing_to_continue(self):
        _host, opened, offer = self.run_show_from(2, "player_interface")
        self.assertEqual(["player_interface"], opened)
        offer.assert_not_called()
        _host, _opened, offer = self.run_show_from(0, None)            # Close / Done
        offer.assert_not_called()

    def test_continue_picks_up_at_the_next_page(self):
        from PyQt6.QtWidgets import QWidget
        from ui import whats_new
        import qfluentwidgets
        host = QWidget()
        self.addCleanup(host.deleteLater)
        bar = mock.Mock()
        versions, open_tab = self.versions(), mock.Mock()
        with mock.patch.object(qfluentwidgets.InfoBar, "info", return_value=bar) as info, \
                mock.patch.object(whats_new, "show") as again:
            whats_new.offer_to_continue(host, versions, open_tab, 1, 4)
            self.assertEqual("3 more to see.", info.call_args.args[1])
            self.assertEqual(-1, info.call_args.kwargs["duration"])      # stays until used
            button = bar.addWidget.call_args.args[0]
            self.assertEqual("Continue", button.text())
            button.click()
        bar.close.assert_called_once()
        again.assert_called_once_with(host, versions, open_tab, 1, None)

    def test_the_window_can_open_on_any_page(self):
        from PyQt6.QtWidgets import QWidget
        from ui.whats_new import WhatsNewDialog
        host = QWidget()
        self.addCleanup(host.deleteLater)
        dlg = WhatsNewDialog(self.versions(), host, start=2)
        self.assertEqual((2, 2, "3 of 3"), (dlg.current, dlg.stack.currentIndex(), dlg.counter.text()))
        last = WhatsNewDialog(self.versions(), host, start=99)          # past the end: the last
        self.assertEqual((2, "Done"), (last.current, last.yesButton.text()))

    def test_nothing_to_show_shows_nothing(self):
        from utils.config import app_settings
        self.assertEqual([], self.run_show(versions=[]))
        self.assertEqual("5.0.0", app_settings["whats_new_seen"])


class AppWindowTests(unittest.TestCase):
    def window(self, **state):
        base = dict(_download_running=False, _update_busy=False, _remote_start=False,
                    open_tab=mock.Mock(), isVisible=lambda: True)
        base.update(state)
        return types.SimpleNamespace(**base)

    def call(self, window, pending, seen="5.0.0"):
        from ui import whats_new
        from ui.app_window import AppWindow
        from utils.config import app_settings
        with mock.patch.object(whats_new, "pending", return_value=pending), \
                mock.patch.object(whats_new, "show") as show, \
                mock.patch.object(whats_new, "mark_seen") as mark, \
                mock.patch.dict(app_settings, {"whats_new_seen": seen}):
            AppWindow._maybe_show_whats_new(window)
        return show, mark

    def test_shown_after_an_update(self):
        w = self.window()
        show, mark = self.call(w, ["v"])
        show.assert_called_once_with(w, ["v"], w.open_tab)
        mark.assert_not_called()

    def test_not_over_a_download_an_update_prompt_a_remote_start_or_off_screen(self):
        for state in ({"_download_running": True}, {"_update_busy": True}, {"_remote_start": True},
                      {"isVisible": lambda: False}):
            show, mark = self.call(self.window(**state), ["v"])
            show.assert_not_called()
            mark.assert_not_called()                                 # still unseen: next launch

    def test_nothing_to_tell_is_marked_seen_quietly(self):
        from utils.config import APP_VERSION
        show, mark = self.call(self.window(), [])
        show.assert_not_called()
        mark.assert_called_once()
        _show, mark = self.call(self.window(), [], seen=APP_VERSION)
        mark.assert_not_called()

    def test_the_up_to_date_notice_offers_it_again(self):
        from ui.app_window import AppWindow
        import qfluentwidgets
        bar = mock.Mock()
        w = types.SimpleNamespace(show_whats_new=mock.Mock())
        with mock.patch.object(qfluentwidgets.InfoBar, "success", return_value=bar), \
                mock.patch.object(qfluentwidgets, "PushButton") as button:
            AppWindow._show_update_check_result(w, "success", "You're up to date.")
            bar.addWidget.assert_called_once_with(button.return_value)
            clicked = button.return_value.clicked.connect.call_args.args[0]
            clicked()
        w.show_whats_new.assert_called_once()
        bar.close.assert_called_once()
        with mock.patch.object(qfluentwidgets.InfoBar, "error", return_value=bar):
            bar.reset_mock()
            AppWindow._show_update_check_result(w, "error", "Couldn't check")
            bar.addWidget.assert_not_called()

    def test_it_waits_for_the_tabs(self):
        from ui.app_window import AppWindow
        self.assertGreater(AppWindow.WHATS_NEW_DELAY_MS, 0)

    def test_start_up_timers_die_with_the_window(self):
        """A bare QTimer.singleShot fired into a window the tests had already
        deleted and crashed a later test (0xC0000409): the timers are the window's."""
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtCore import QTimer
        from PyQt6.QtWidgets import QApplication, QWidget
        from ui.app_window import AppWindow
        app = type(self)._app = QApplication.instance() or QApplication([])   # outlives the test
        owner = QWidget()
        fired = []
        timer = AppWindow._later(owner, 50, lambda: fired.append(1))
        self.assertIs(owner, timer.parent())
        self.assertTrue(timer.isSingleShot())
        from PyQt6 import sip
        sip.delete(owner)                                            # the window goes now
        QTimer.singleShot(150, app.quit)                             # well past the 50 ms
        app.exec()
        self.assertEqual([], fired)
        kept = QWidget()
        self.addCleanup(kept.deleteLater)
        AppWindow._later(kept, 10, lambda: fired.append(2))
        QTimer.singleShot(150, app.quit)
        app.exec()
        self.assertEqual([2], fired)                                 # and fires while it stays


class SettingsTests(unittest.TestCase):
    """Settings are read back on start only if app_settings lists them: news_notify
    wasn't, so turning Anime news' notifications off lasted until a restart."""

    def setUp(self):
        import utils.config as cfg
        self.cfg = cfg
        self.tmp = tempfile.mkdtemp(prefix="aed_settings_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.file = os.path.join(self.tmp, "sites_config.json")
        for name, value in (("APP_DIR", self.tmp), ("CONFIG_FILE", self.file)):
            p = mock.patch.object(cfg, name, value)
            p.start()
            self.addCleanup(p.stop)
        saved = copy.deepcopy(cfg.app_settings)
        self.addCleanup(lambda: (cfg.app_settings.clear(), cfg.app_settings.update(saved)))

    def test_news_notify_and_whats_new_seen_survive_a_restart(self):
        with open(self.file, "w", encoding="utf-8") as f:
            json.dump({"sites": {}, "settings": {"news_notify": False, "whats_new_seen": "5.1.0"}}, f)
        self.cfg.load_config()
        self.assertFalse(self.cfg.app_settings["news_notify"])
        self.assertEqual("5.1.0", self.cfg.app_settings["whats_new_seen"])

    def test_a_fresh_install_has_nothing_new(self):
        self.cfg.load_config()                                       # no file yet
        with open(self.file, encoding="utf-8") as f:
            self.assertEqual(self.cfg.APP_VERSION, json.load(f)["settings"]["whats_new_seen"])

    def test_an_install_from_before_the_window_sees_it_once(self):
        with open(self.file, "w", encoding="utf-8") as f:
            json.dump({"sites": {}, "settings": {"download_dir": "D:\\Anime"}}, f)
        self.cfg.app_settings["whats_new_seen"] = ""                 # the default, as on a real start
        self.cfg.load_config()
        self.assertEqual("", self.cfg.app_settings["whats_new_seen"])


if __name__ == "__main__":
    unittest.main()
