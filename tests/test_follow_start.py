"""Following a later season offers the first one: core/watch_order.skipped, the Watch
order window's question (ui/watch_order.py) and what its answers do (ui/follow_start.py)."""
import copy
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication, QDialog, QWidget
from qfluentwidgets.components.dialog_box.mask_dialog_base import MaskDialogBase

from core import watch_order as wo
from tests.test_watch_order import entry
from tests.test_watch_order_ui import FakeThread, said

LINK = "https://anilist.co/anime/{}"


def steps_of(*versions):
    return [{"versions": v if isinstance(v[0], list) else [v], "before": None} for v in versions]


class SkippedTests(unittest.TestCase):
    """1, film 2, 3 and 4 in a row: which seasons are missing before the one followed."""

    def setUp(self):
        self.steps = steps_of([entry(1)], [entry(2, "MOVIE", 2020, 1)], [entry(3, year=2021)], [entry(4, year=2022)])

    def missing(self, aid, have=(), **states):
        its = {i: said() for i in (1, 2, 3, 4)}
        its.update({int(k[1:]): v for k, v in states.items()})
        return [[m["id"] for m in v] for v in wo.skipped(self.steps, its, aid, have)]

    def test_the_seasons_before_it_and_no_film(self):
        self.assertEqual([[1], [3]], self.missing(4))
        self.assertEqual([[1]], self.missing(3))
        self.assertEqual([], self.missing(1))
        self.assertEqual([], self.missing(99))                       # not in AniList's order

    def test_it_stops_at_the_last_one_watched(self):
        self.assertEqual([[3]], self.missing(4, s1=said(wo.WATCHED)))
        self.assertEqual([], self.missing(4, s3=said(wo.WATCHED)))   # season 1: seen somewhere else

    def test_nothing_when_an_earlier_season_is_there_already(self):
        for its in (said(wo.GOING, seen=3), said(wo.READY), said(wo.BUSY), said(url="library"), said(seen=2)):
            self.assertEqual([], self.missing(4, s1=its))
        self.assertEqual([], self.missing(4, have={1}))
        self.assertEqual([[1], [3]], self.missing(4, have={4, 50}))

    def test_a_season_told_twice_and_a_one_episode_ona(self):
        self.steps = steps_of([[entry(2, "MOVIE", 2020, 1)], [entry(1)]], [entry(3, "ONA", 2021, 1)], [entry(4, year=2022)])
        self.assertEqual([[1]], self.missing(4))
        self.assertEqual([], self.missing(4, s2=said(wo.WATCHED)))   # the other version was watched


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self):
        import utils.config as cfg
        from utils import anime_news, watch_later as wl
        self.cfg, self.wl = cfg, wl
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        saved = copy.deepcopy(cfg.app_settings), copy.deepcopy(cfg.sites_data)

        def restore():
            for live, was in zip((cfg.app_settings, cfg.sites_data), saved):
                live.clear()
                live.update(was)
        self.addCleanup(restore)
        cfg.app_settings["watchlist"] = []
        cfg.sites_data.clear()
        # A dialog closes at once, not after its 100 ms fade: one collected while
        # still fading crashed the event loop of a later test.
        for p in (mock.patch.object(MaskDialogBase, "done", lambda dlg, code: QDialog.done(dlg, code)),
                  mock.patch.object(cfg, "save_config"), mock.patch.object(cfg, "_trigger_bg_cloud_sync"),
                  mock.patch.object(wl, "FILE", os.path.join(folder.name, "wl.json")),
                  mock.patch.object(anime_news, "followed", return_value=[])):
            p.start()
            self.addCleanup(p.stop)
        self.window = QWidget()
        self.window.resize(1200, 800)
        self.addCleanup(self.window.deleteLater)


class WindowTests(Base):
    def dialog(self, following=3):
        from ui.watch_order import WatchOrderDialog
        th = FakeThread()
        dlg = WatchOrderDialog({"title": "Show 3"}, "", self.window, thread=lambda: th, following=following)
        steps = steps_of([entry(1)], [entry(2, year=2021)], [entry(3, year=2022)])
        th.found.emit(steps, wo.states(steps, [], ""))
        return dlg

    def test_it_asks_and_answers(self):
        dlg = self.dialog()
        self.assertEqual("Start from the first season?", dlg.heading.text())
        self.assertEqual("You're following Show 3. The 2 seasons before it aren't marked as watched.", dlg.lead.text())
        dlg.instead_button.click()
        self.assertEqual((1, [], None), (dlg.instead["id"], dlg.seen, dlg.chosen))
        dlg = self.dialog()
        dlg.seen_button.click()
        self.assertEqual((None, [1, 2]), (dlg.instead, [m["id"] for m in dlg.seen]))
        dlg = self.dialog()
        dlg.keep_button.click()
        self.assertEqual((None, []), (dlg.instead, dlg.seen))

    def test_ticking_a_season_moves_the_question_on(self):
        dlg = self.dialog()
        dlg.rows[0].lines[0].mark.click()
        self.assertEqual(("Start from an earlier season?", "Follow the earlier season instead", "I've watched it"),
                         (dlg.heading.text(), dlg.instead_button.text(), dlg.seen_button.text()))
        dlg.rows[1].lines[0].mark.click()
        self.assertEqual(("You're all set", "Done", True),
                         (dlg.heading.text(), dlg.instead_button.text(), dlg.seen_button.isHidden()))
        dlg.instead_button.click()
        self.assertEqual((None, [], {1, 2}), (dlg.instead, dlg.seen, self.wl.seen_elsewhere()))

    def test_opened_from_the_menu_it_asks_nothing(self):
        dlg = self.dialog(following=None)
        self.assertEqual("Watch order, 0 of 3 watched", dlg.lead.text())
        self.assertFalse(hasattr(dlg, "foot"))


class AnswerTests(Base):
    """The Watchlist and the answers, with Search's part (finding the show) left out."""

    def setUp(self):
        super().setUp()
        from ui import watchlist_tab as wt
        from ui.follow_start import FollowStart
        self.wt = wt
        for name in ("WatchlistCheckThread", "ScheduleThread", "InfoBar", "show_undo"):
            p = mock.patch.object(wt, name)
            p.start()
            self.addCleanup(p.stop)
        self.window.watchlist_interface = self.tab = wt.WatchlistWidget()
        self.addCleanup(self.tab.deleteLater)
        self.window.search_interface = mock.Mock()
        self.window.switchTo = mock.Mock()
        self.starts = self.window.follow_start = FollowStart(self.window)

    def follow(self, i, url=None, replaces=""):
        from ui.app_window import AppWindow
        AppWindow.on_follow_anime(self.window, f"Show {i}", url or LINK.format(i), "anilist.co", "", replaces)

    def followed(self):
        return [w["url"] for w in self.cfg.app_settings["watchlist"]]

    def test_the_first_season_takes_the_place_of_the_later_one(self):
        with mock.patch.object(self.starts, "look") as look:
            self.follow(3)
            self.assertEqual(LINK.format(3), look.call_args.args[0]["url"])
            look.reset_mock()
            later = dict(self.cfg.app_settings["watchlist"][0])
            self.starts.take_instead(entry(1), later, 3)
            self.assertEqual("follow", self.window.search_interface.take_anilist.call_args.args[1])
            self.assertEqual([LINK.format(3)], self.followed())      # until the first one is found
            self.follow(1, "https://witanime.site/anime/one/", LINK.format(1))
            self.assertEqual(["https://witanime.site/anime/one/"], self.followed())
            look.assert_not_called()
            self.window.search_interface.unmark_followed.assert_called_once_with(3)
        first = self.cfg.app_settings["watchlist"][0]
        self.assertEqual((0, 12, True), (first["seen_max"], first["notified_max"], first["from_start"]))
        # Asked for once: a third show followed now is followed for itself.
        with mock.patch.object(self.starts, "look"):
            self.follow(5)
        self.assertIsNone(self.cfg.app_settings["watchlist"][1]["seen_max"])

    def test_the_later_one_goes_after_its_site_was_found(self):
        with mock.patch.object(self.starts, "look"):
            self.follow(3)
            later = dict(self.cfg.app_settings["watchlist"][0])
            self.follow(3, "https://witanime.site/anime/three/", LINK.format(3))
            self.starts.take_instead(entry(1), later, 3)
            self.follow(1)
        self.assertEqual([LINK.format(1)], self.followed())

    def test_its_episodes_wait_to_be_downloaded_and_are_not_news(self):
        self.tab.follow("Show 1", LINK.format(1), "anilist.co", from_start=12)
        w = self.cfg.app_settings["watchlist"][0]
        self.assertTrue(self.wt.waiting_from_start(w))
        self.tab._on_entry_info(w["url"], {"finished": True, "release_day": ""})
        self.cfg.app_settings["discord_webhook"] = "https://discord.invalid/x"
        with mock.patch("utils.discord_notify.send") as send, mock.patch.object(self.wt, "acknowledge_downloaded"):
            self.tab._on_entry_done(w["url"], 13, 13, w["url"], False, 13)        # one more than AniList said
        send.assert_not_called()
        self.assertEqual((13, 13, False), (w["new_count"], w["notified_max"], self.wt.waiting_from_start(w)))
        self.assertEqual("1-13", self.wt.pending_download(w)[4])
        self.assertEqual("13 episodes to download", self.wt.status_words(w)[0])
        w.update(seen_max=3, new_count=10)
        self.assertEqual("10 episodes left to download, up to episode 13", self.wt.status_words(w)[0])

    def test_marked_as_watched_and_taken_back(self):
        with mock.patch("ui.styles.show_undo") as undo:
            self.starts.mark_watched([entry(1), entry(2)], {})
        self.assertEqual({1, 2}, self.wl.seen_elsewhere())
        undo.call_args.args[2]()
        self.assertEqual(set(), self.wl.seen_elsewhere())

    def test_it_asks_only_while_the_show_is_followed_and_waits_for_other_windows(self):
        steps = steps_of([entry(1)], [entry(3, year=2021)])
        its, later = {1: said(), 3: said()}, {"url": LINK.format(3), "title": "Show 3"}
        with mock.patch.object(self.starts, "ask") as ask, mock.patch.object(self.starts, "busy", return_value=False):
            self.starts._found(later, 3, steps, its)
            ask.assert_not_called()                                  # not followed (anymore)
            self.cfg.app_settings["watchlist"].append(dict(later))
            self.starts._found(later, 3, steps, its)
            ask.assert_called_once()
            self.cfg.sites_data["Show 1"] = {"anilist_id": 1}        # the first is in the Downloader
            self.starts._found(later, 3, steps, its)
            ask.assert_called_once()
            self.cfg.sites_data.clear()
            self.starts.busy.return_value = True
            with mock.patch("ui.follow_start.QTimer") as timer:
                self.starts._found(later, 3, steps, its)
                ask.assert_called_once()
                self.starts.busy.return_value = False
                timer.singleShot.call_args.args[1]()
                self.assertEqual(2, ask.call_count)


def part(aid, **more):
    return dict({"label": f"Season {aid}", "template": "", "max_ep": 12, "first_ep": 1, "anilist_id": aid,
                 "season": aid, "names": [f"Show {aid}"]}, **more)


class LibraryTests(Base):
    """Added to the Library: an AniList show's entry lists all its seasons."""

    def setUp(self):
        super().setUp()
        self.steps = steps_of([entry(1)], [entry(2, year=2021)], [entry(3, year=2022)])
        self.wl.add("Show 3", LINK.format(3), "anilist.co")

    def states(self):
        return wo.states(self.steps, self.wl.entries(), "", elsewhere=self.wl.seen_elsewhere())

    def dialog(self):
        from ui.watch_order import WatchOrderDialog
        th = FakeThread()
        dlg = WatchOrderDialog(self.wl.find(LINK.format(3)), "", self.window, thread=lambda: th, following=3, action="later")
        th.found.emit(self.steps, self.states())
        return dlg

    def next(self):
        i, ep = self.wl.next_episode(self.wl.find(LINK.format(3)), "")[:2]
        return i + 1, ep

    def test_the_seasons_its_own_entry_lists_are_asked_about(self):
        self.wl.set_parts(LINK.format(3), [part(1), part(2), part(3)])
        self.assertEqual([], wo.skipped(self.steps, self.states(), 3))                  # as another entry's
        self.assertEqual(2, len(wo.skipped(self.steps, self.states(), 3, own=LINK.format(3))))
        self.wl.change_watched(LINK.format(3), 0, added=[1])                            # begun: nothing to ask
        self.assertEqual([], wo.skipped(self.steps, self.states(), 3, own=LINK.format(3)))

    def test_watched_ones_are_ticked_and_it_goes_on_from_the_one_added(self):
        from ui.watch_order import mark_seen
        self.wl.set_parts(LINK.format(3), [part(1), part(2), part(3)])
        self.assertEqual((1, 1), self.next())
        dlg = self.dialog()
        self.assertEqual(("Show 3 is in your Library. The 2 seasons before it aren't marked as watched.",
                          "Add the first season instead"), (dlg.lead.text(), dlg.instead_button.text()))
        dlg.seen_button.click()
        mark_seen(dlg.seen, dlg.states())
        e = self.wl.find(LINK.format(3))
        self.assertEqual(((3, 1), self.wl.LATER, set()), (self.next(), e["status"], self.wl.seen_elsewhere()))
        mark_seen(dlg.seen, dlg.states(), False)
        self.assertEqual((1, 1), self.next())

    def test_taking_back_a_mark_leaves_what_the_library_counted(self):
        from ui.watch_order import mark_seen
        self.wl.set_parts(LINK.format(3), [part(1), part(3)])
        self.wl.change_watched(LINK.format(3), 0, added=[1, 2])
        self.wl.mark_seen_elsewhere(1)
        said = self.states()
        self.assertEqual((wo.WATCHED, False), (said[1]["state"], said[1]["mark"]))
        mark_seen([entry(1)], said, False)
        self.assertEqual(([1, 2], set()), (self.wl.find(LINK.format(3))["parts"][0]["watched"], self.wl.seen_elsewhere()))

    def test_ticking_one_of_its_seasons_in_the_window_and_back(self):
        self.wl.set_parts(LINK.format(3), [part(1), part(2), part(3)])
        dlg = self.dialog()
        self.assertIsNone(dlg.rows[2].lines[0].mark)                  # the one added isn't asked about
        dlg.rows[0].lines[0].mark.click()
        self.assertEqual(((2, 1), "Add the earlier season instead"), (self.next(), dlg.instead_button.text()))
        dlg.rows[0].lines[0].mark.click()
        self.assertEqual(((1, 1), "Add the first season instead"), (self.next(), dlg.instead_button.text()))

    def test_marked_before_its_seasons_were_read(self):
        self.wl.mark_seen_elsewhere(1)
        self.wl.mark_seen_elsewhere(2)
        self.wl.set_parts(LINK.format(3), [part(1), part(2), part(3)])
        self.assertEqual((3, 1), self.next())
        self.wl.change_watched(LINK.format(3), 0, removed=range(1, 13))     # taken back in the Library: it stays so
        self.wl.set_parts(LINK.format(3), [part(1), part(2), part(3)])
        self.assertEqual([], self.wl.find(LINK.format(3))["parts"][0]["watched"])

    def test_they_stay_ticked_when_its_site_page_has_only_its_own_season(self):
        self.wl.set_parts(LINK.format(3), [part(1), part(2), part(3)])
        for i in (1, 2):
            self.wl.mark_season(LINK.format(3), i - 1, i)
        site = "https://witanime.site/anime/three/"
        self.wl.move_to_site(LINK.format(3), site, "witanime.site")
        self.wl.set_parts(site, [{"label": "", "template": site + "ep-[EP]", "max_ep": 12, "first_ep": 1}])
        said = self.states()
        self.assertEqual([wo.WATCHED, wo.WATCHED, wo.GET], [said[i]["state"] for i in (1, 2, 3)])

    def test_the_first_season_takes_the_place_of_the_later_one(self):
        from ui.app_window import AppWindow
        from ui.follow_start import FollowStart
        library = self.window.watch_later_interface = mock.Mock(_threads=[])
        library.add.side_effect = lambda title, url, domain, cover, replaces: (
            self.wl.find(url) if self.wl.add(title, url, domain) else None)
        library.on_remove.side_effect = self.wl.remove
        self.window.search_interface, self.window.switchTo = mock.Mock(), mock.Mock()
        starts = self.window.follow_start = FollowStart(self.window)
        with mock.patch.object(starts, "look") as look:
            AppWindow.on_watch_later_add(self.window, "Show 2", LINK.format(2), "anilist.co", "")
            self.assertEqual((LINK.format(2), "later"), (look.call_args.args[0]["url"], look.call_args.args[1]))
            starts.take_instead(entry(1), self.wl.find(LINK.format(3)), 3, "later")
            self.assertEqual("later", self.window.search_interface.take_anilist.call_args.args[1])
            self.assertIsNone(starts.episodes_waiting(LINK.format(1)))         # not a follow
            AppWindow.on_watch_later_add(self.window, "Show 1", LINK.format(1), "anilist.co", "")
            look.assert_called_once()
        self.assertEqual([LINK.format(2), LINK.format(1)], [e["url"] for e in self.wl.entries()])

    def test_it_waits_for_the_seasons_to_be_read(self):
        from ui.follow_start import FollowStart
        library = self.window.watch_later_interface = mock.Mock(_threads=["reading"])
        starts = FollowStart(self.window)
        with mock.patch.object(starts, "ask") as ask, mock.patch.object(starts, "busy", return_value=False), \
                mock.patch("ui.follow_start.QTimer") as timer:
            starts._found(self.wl.find(LINK.format(3)), 3, self.steps, self.states(), "later")
            ask.assert_not_called()
            library._threads = []
            timer.singleShot.call_args.args[1]()
            self.assertEqual("later", ask.call_args.args[3])
            # AniList slow to answer: asked without them after a few seconds.
            library._threads = ["reading"]
            starts._offer(self.wl.find(LINK.format(3)), 3, self.steps, "later")
            for _ in range(8):
                ask.assert_called_once()
                timer.singleShot.call_args.args[1]()
            self.assertEqual(2, ask.call_count)

    def test_its_seasons_come_while_the_window_is_open(self):
        dlg = self.dialog()
        self.wl.set_parts(LINK.format(3), [part(1), part(2), part(3)])
        dlg.rows[0].lines[0].mark.click()
        self.assertEqual((2, 1), self.next())


class DownloadTests(Base):
    """Download on a later season's result: it is a show in the Downloader."""

    def setUp(self):
        super().setUp()
        from ui.follow_start import FollowStart
        self.steps = steps_of([entry(1)], [entry(2, year=2021)], [entry(3, year=2022)])
        self.window.profile_in_use = mock.Mock(return_value=False)
        self.window.open_tab, self.window.search_interface = mock.Mock(), mock.Mock()
        self.window.manager_interface = mock.Mock()
        self.window.manager_interface.remove_profile.side_effect = lambda name, _said: self.cfg.sites_data.pop(name)
        self.starts = self.window.follow_start = FollowStart(self.window)

    def opened(self, i, asks=True):
        from ui.app_window import AppWindow
        self.cfg.sites_data.setdefault(f"Show {i}", {"anilist_id": i, "url": ""})
        AppWindow.on_search_download(self.window, f"Show {i}", asks)

    def test_the_first_season_takes_the_place_of_the_later_one(self):
        with mock.patch.object(self.starts, "look") as look:
            self.opened(3)
            later, action = look.call_args.args
            self.assertEqual(("Show 3", 3, "download"), (later["title"], later["anilist_id"], action))
            self.starts.take_instead(entry(1), later, 3, "download")
            self.window.search_interface.download_anilist.assert_called_once_with(entry(1))
            self.assertEqual(["Show 3"], list(self.cfg.sites_data))      # until the first one is found
            self.opened(1, asks=False)
            self.assertEqual(["Show 1"], list(self.cfg.sites_data))
            self.opened(5, asks=False)                                   # one it had already, or the next season
            look.assert_called_once()

    def test_a_download_begun_meanwhile_stays_and_isnt_asked_about(self):
        with mock.patch.object(self.starts, "look") as look:
            self.opened(3)
        later = look.call_args.args[0]
        its = wo.states(self.steps, [], "")
        with mock.patch.object(self.starts, "ask") as ask, mock.patch.object(self.starts, "busy", return_value=False):
            self.starts._found(later, 3, self.steps, its, "download")
            ask.assert_called_once()
            self.window.profile_in_use.return_value = True
            self.starts._found(later, 3, self.steps, its, "download")
            ask.assert_called_once()
        self.starts.take_instead(entry(1), later, 3, "download")
        self.opened(1, asks=False)
        self.assertEqual({"Show 1", "Show 3"}, set(self.cfg.sites_data))

    def test_what_the_window_says(self):
        from ui.watch_order import WatchOrderDialog
        th = FakeThread()
        dlg = WatchOrderDialog({"title": "Show 3"}, "", self.window, thread=lambda: th, following=3, action="download")
        th.found.emit(self.steps, wo.states(self.steps, [], ""))
        self.assertEqual(("Show 3 is ready to download. The 2 seasons before it aren't marked as watched.",
                          "Download the first season instead"), (dlg.lead.text(), dlg.instead_button.text()))


class CheckTests(Base):
    def test_a_first_season_s_first_check_is_no_news(self):
        from ui.watchlist_tab import WatchlistCheckThread
        for from_start, news in ((True, 0), (False, 12)):
            w = {"url": LINK.format(1), "title": "Show 1", "seen_max": 0, "from_start": from_start, "checked": 0}
            th = WatchlistCheckThread([w], torrent_check=lambda _w: (12, {"finished": True}))
            got, total = [], []
            th.entry_done.connect(lambda *a: got.append(a))
            th.all_done.connect(total.append)
            th.run()
            self.assertEqual((12, [news]), (got[0][2], total))

    def test_the_cloud_is_told_they_are_known(self):
        import json
        self.cfg.app_settings.update(cloud_service_url="https://cloud.invalid", cloud_subscriber_id="1", cloud_token="t")
        self.cfg.app_settings["watchlist"] = [
            {"url": "https://witanime.site/anime/a/", "seen_max": 0, "notified_max": 12, "from_start": True},
            {"url": "https://witanime.site/anime/b/", "seen_max": 4, "notified_max": 9}]
        with mock.patch("urllib.request.urlopen") as call:
            call.return_value.__enter__.return_value.read.return_value = b"{}"
            self.cfg.cloud_sync_watchlist()
        items = json.loads(call.call_args.args[0].data)["items"]
        self.assertEqual([12, 4], [i["seen_max"] for i in items])

    def test_a_show_taken_out_is_not_brought_back_by_its_site(self):
        from ui.search_tab import still_kept
        self.assertFalse(still_kept(LINK.format(3), "follow"))
        self.cfg.app_settings["watchlist"] = [{"url": LINK.format(3)}]
        self.assertTrue(still_kept(LINK.format(3), "follow"))
        self.assertFalse(still_kept(LINK.format(3), "later"))
        self.wl.add("Show 3", LINK.format(3), "anilist.co")
        self.assertTrue(still_kept(LINK.format(3), "later"))


if __name__ == "__main__":
    unittest.main()
