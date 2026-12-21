"""The download queue (ui/download_queue.py): what waits, whose turn it is, the
questions, and using the app while a download runs.

Run with: py -m unittest tests.test_download_queue
"""

import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
__import__("tests")


_kept = []             # the application: collected, it takes every widget with it


def _app():
    from PyQt6.QtWidgets import QApplication
    if not _kept:
        _kept.append(QApplication.instance() or QApplication([]))
    return _kept[0]


def watch(show, eps="5", prefer=None):
    item = (show, f"https://witanime.site/watch/{show}/{{x}}", "witanime.site", 0, eps)
    return item + (prefer,) if prefer is not None else item


def params(site="Show", eps=(1,), **kw):
    return dict({"site": site, "episodes_list": list(eps), "target_dir": "C:\\x", "headless": True,
                 "webhook": "https://discord/secret", "selected_sound": "", "volume": 5,
                 "concurrency": 2}, **kw)


class FakeDownloader:
    """DownloaderWidget as the queue sees it."""

    def __init__(self):
        self.busy, self.cant, self.started, self.last_download_params = False, set(), [], None

    def engine_busy(self):
        return self.busy

    def _begin(self, title, args):
        if title in self.cant:
            return False
        self.started.append(args)
        self.last_download_params = {"site": title, "episodes_list": [1]}
        from core.signals import signals
        signals.task_started.emit()
        return True

    def start_watch_download(self, *args):
        return self._begin(args[0], args)

    def begin_queued(self, p):
        return self._begin(p["site"], p)


class QueueCase(unittest.TestCase):
    def setUp(self):
        from ui import download_queue as dq
        self.app, self.dq = _app(), dq
        self.settings = {}
        for p in (mock.patch.object(dq, "app_settings", self.settings), mock.patch.object(dq, "save_config")):
            p.start()
            self.addCleanup(p.stop)
        from core.signals import WorkerSignals
        # Signals of its own: other tests' widgets listen to the app's.
        own = WorkerSignals()
        for target in ("ui.download_queue.signals", "core.signals.signals"):
            p = mock.patch(target, own)
            p.start()
            self.addCleanup(p.stop)
        self.signals = own
        self.dl = FakeDownloader()
        self.q = dq.DownloadQueue(self.dl)
        self.q.BUSY_MS = self.q.SETTLE_MS = 5
        self.addCleanup(self.q.deleteLater)

    def settle(self, ms=60):
        from PyQt6.QtTest import QTest
        QTest.qWait(ms)

    def titles(self):
        return [self.dq.title_of(i) for i in self.q.items]


class Turns(QueueCase):
    def test_one_after_the_other(self):
        self.q.add([watch("a"), watch("b"), watch("c")])
        self.q.start_next()
        self.settle()
        self.assertEqual(["a"], [s[0] for s in self.dl.started])
        self.assertEqual(["b", "c"], self.titles())
        self.signals.task_finished.emit([])
        self.settle()
        self.assertEqual(["a", "b"], [s[0] for s in self.dl.started])

    def test_a_show_that_cant_start_doesnt_stall_the_rest(self):
        # It sends no task_finished: the others once waited for ever (2026-12-09).
        self.dl.cant = {"broken"}
        self.q.add([watch("broken"), watch("good"), watch("later")])
        self.q.start_next()
        self.settle()
        self.assertEqual(["good"], [s[0] for s in self.dl.started])
        self.assertEqual("good", self.q.running_item[0])
        self.assertEqual(["later"], self.titles())

    def test_none_can_start(self):
        dry = []
        self.q.ran_dry.connect(lambda: dry.append(1))
        self.dl.cant = {"a", "b"}
        self.q.add([watch("a"), watch("b")])
        self.q.start_next()
        self.settle()
        self.assertEqual(([1], [], False), (dry, self.q.items, self.q.running))

    def test_the_next_waits_for_the_engine_to_end(self):
        # A cancelled engine winds down for seconds; a run started on top of it
        # clears its cancel event, and both feed one page.
        self.q.add([watch("a"), watch("b")])
        self.q.start_next()
        self.settle()
        self.dl.busy = True
        self.signals.task_cancelled.emit()           # the page's, 2 s after the click
        self.settle()
        self.assertEqual(1, len(self.dl.started))
        self.signals.task_cancelled.emit()           # the engine's own, as it ends
        self.dl.busy = False
        self.settle()
        self.assertEqual(["a", "b"], [s[0] for s in self.dl.started])
        self.assertEqual([], self.q.items)

    def test_an_engine_that_never_ends_doesnt_hold_the_queue(self):
        self.q.GIVE_UP_MS = 20
        self.dl.busy = True
        self.q.add([watch("a")])
        self.q.start_next()
        self.settle(150)
        self.assertEqual(1, len(self.dl.started))

    def test_a_late_cancel_signal_leaves_downloads_queued_since(self):
        self.q.add([watch("a"), watch("b")])
        self.q.start_next()
        self.settle()
        self.q.clear()                               # "Cancel this and the queue"
        self.dl.busy = True
        self.signals.task_cancelled.emit()
        self.q.add([watch("new")])
        self.signals.task_cancelled.emit()
        self.assertEqual(["new"], self.titles())

    def test_the_users_own_start_goes_before_the_queue(self):
        self.dl.last_download_params = params("Mine", (3,))
        self.signals.task_started.emit()             # Start on the Downloader
        self.q.add([watch("a")])
        self.q.start_next()
        self.settle()
        self.assertEqual("Mine, Ep 3", self.dq.label(self.q.running_item))
        self.assertEqual([], self.dl.started)

    def test_the_release_picked_goes_with_it(self):
        prefer = {"res": "1080p", "group": "G", "codec": ""}
        self.q.add([watch("a", "5-6", prefer)])
        self.q.start_next()
        self.settle()
        self.assertEqual(("5-6", prefer), self.dl.started[0][3:])


class Waiting(QueueCase):
    def test_the_same_download_isnt_taken_twice(self):
        self.assertEqual(1, len(self.q.add([watch("a"), watch("a")])))
        self.assertEqual([], self.q.add([watch("a")]))
        # The Watchlist's and the Downloader's request for it are the same one.
        self.assertEqual([], self.q.add([self.dq.manual_item(params("a", (5,)))]))
        self.assertEqual(1, len(self.q.add([watch("a", "6")])))
        self.q.start_next()
        self.settle()
        self.assertEqual([], self.q.add([watch("a")]))        # running now

    def test_a_trailing_slash_isnt_a_different_download(self):
        a = ("t", "https://x/watch/s/{x}/", "d", 0, "3")
        b = ("another name", "https://x/watch/s/{x}", "d", 0, " 3 ")
        self.assertTrue(self.dq.same_download(a, b))

    def test_moving_and_removing(self):
        self.q.add([watch("a"), watch("b"), watch("c")])
        self.q.move(2, -1)
        self.assertEqual(["a", "c", "b"], self.titles())
        self.q.move(0, -1)
        self.q.move(2, 1)
        self.q.remove(9)
        self.assertEqual(["a", "c", "b"], self.titles())
        self.q.remove(1)
        self.assertEqual(["a", "b"], self.titles())
        self.q.put_first(watch("b"))
        self.assertEqual(["b", "a"], self.titles())

    def test_undo_puts_it_back_where_it_was(self):
        a, b, c = watch("a"), watch("b"), watch("c")
        self.q.running_item = watch("now")
        self.q.add([a, b, c])
        self.q.remove(1)
        self.q.put_back([b], 1)
        self.assertEqual(["a", "b", "c"], self.titles())
        self.q.clear()
        self.q.add([watch("new"), watch("b")])          # asked for again since
        self.q.put_back([a, b, c], 0)
        self.assertEqual(["a", "c", "new", "b"], self.titles())
        self.q.running_item = None                      # it ended meanwhile: they go on
        self.q.clear()
        self.q.put_back([a], 0)
        self.settle()
        self.assertEqual("a", self.q.running_item[0])

    def test_kept_in_the_settings_and_read_back(self):
        import json
        prefer = {"res": "1080p"}
        items = [watch("a", "5-6", prefer), self.dq.manual_item(params("Mine", (9, 10), prefer=prefer))]
        self.q.add(items)
        text = json.dumps(self.settings["download_queue"])
        self.assertNotIn("secret", text)             # the webhook, in the clear
        self.assertEqual(items, self.dq.from_saved(json.loads(text)))
        self.assertEqual([], self.dq.from_saved([None, {}, ["x"], {"params": {}}, 4]))
        self.assertEqual([], self.dq.from_saved(None))

    def test_the_setting_survives_a_restart(self):
        from utils import config
        self.assertIn(self.dq.SETTING, config.app_settings)    # load_config reads only listed keys

    def test_labels(self):
        self.assertEqual("a, Ep 5", self.dq.label(watch("a")))
        self.assertEqual("a, Ep 9 to 12", self.dq.label(watch("a", "9-12")))
        self.assertEqual("a, Ep 1-3, 7", self.dq.label(watch("a", "1-3,7")))
        self.assertEqual("a, Ep 5 and 2 more", self.dq.waiting_words([watch("a"), watch("b"), watch("c")]))

    def test_which_profiles_are_in_use(self):
        self.q.add([watch("a"), self.dq.manual_item(params("Mine"))])
        self.q.start_next()
        self.settle()
        self.assertTrue(self.q.uses_profile("a"))
        self.assertTrue(self.q.uses_profile("Mine"))
        self.assertFalse(self.q.uses_profile("Other"))


class StartWhileRunning(unittest.TestCase):
    def launch(self, running, alive=False, answer=None):
        from ui.downloader_tab import DownloaderWidget
        _app()
        fake = SimpleNamespace(_task_running=running, _engine_alive=lambda: alive, window=lambda: None,
                               last_download_params=params("Running"), _begin_download=mock.Mock(),
                               queue_requested=mock.Mock())
        with mock.patch("ui.download_queue.ask_busy_start", return_value=answer) as ask:
            DownloaderWidget._launch(fake, params())
        return fake, ask

    def test_idle_starts_without_asking(self):
        fake, ask = self.launch(False)
        fake._begin_download.assert_called_once()
        ask.assert_not_called()

    def test_running_does_what_was_answered(self):
        for answer in ("queue", "replace"):
            fake, _ask = self.launch(True, answer=answer)
            fake._begin_download.assert_not_called()
            fake.queue_requested.emit.assert_called_once_with(params(), answer)
        fake, _ask = self.launch(True, answer=None)
        fake.queue_requested.emit.assert_not_called()

    def test_a_cancelled_run_still_ending_is_waited_for(self):
        fake, ask = self.launch(False, alive=True)
        ask.assert_not_called()
        fake._begin_download.assert_not_called()
        fake.queue_requested.emit.assert_called_once_with(params(), "queue")

    def test_a_queued_one_uses_todays_settings(self):
        import tempfile
        import ui.downloader_tab as dt
        fake = SimpleNamespace(chk_headless=SimpleNamespace(isChecked=lambda: False),
                               txt_webhook=SimpleNamespace(text=lambda: " hook "),
                               _begin_download=mock.Mock(), _warn=mock.Mock())
        queued = {"site": "Show", "episodes_list": [1], "target_dir": tempfile.gettempdir(),
                  "site_fallback": {"headless": True, "concurrency": 9, "ask_hd": False}}
        with mock.patch.object(dt, "sites_data", {"Show": {}}), \
                mock.patch.dict(dt.app_settings, {"concurrency": 4}):
            self.assertTrue(dt.DownloaderWidget.begin_queued(fake, queued))
            got = fake._begin_download.call_args.args[0]
            self.assertEqual((False, "hook", 4), (got["headless"], got["webhook"], got["concurrency"]))
            self.assertEqual({"headless": False, "concurrency": 4, "ask_hd": False}, got["site_fallback"])
            # The folder's drive unplugged, or the profile deleted: said, and skipped.
            self.assertFalse(dt.DownloaderWidget.begin_queued(fake, dict(queued, target_dir="Z:\\nowhere")))
            self.assertFalse(dt.DownloaderWidget.begin_queued(fake, dict(queued, site="Gone")))
            self.assertEqual(2, fake._warn.call_count)


class CancelWithAQueue(unittest.TestCase):
    def cancel(self, answer, items=("next",), ends_meanwhile=False):
        from ui.progress_tab import ProgressTab
        _app()
        queue = SimpleNamespace(items=list(items), running_item="now", running=True)
        queue.clear = lambda: queue.items.clear()
        tab = SimpleNamespace(queue=queue, cancel_now=mock.Mock(), window=lambda: None)

        def ask(*_a):
            if ends_meanwhile:
                queue.running_item = "next"
            return answer
        with mock.patch("ui.download_queue.ask_cancel", side_effect=ask) as asked:
            ProgressTab.cancel_task(tab)
        return tab.cancel_now.called, queue.items, asked.called

    def test_the_answers(self):
        self.assertEqual((True, ["next"], True), self.cancel("one"))
        self.assertEqual((True, [], True), self.cancel("all"))
        self.assertEqual((False, ["next"], True), self.cancel(None))

    def test_nothing_waiting_asks_nothing(self):
        self.assertEqual((True, [], False), self.cancel("one", items=()))

    def test_the_next_download_isnt_cancelled_for_the_one_that_ended(self):
        self.assertFalse(self.cancel("one", ends_meanwhile=True)[0])
        self.assertTrue(self.cancel("all", ends_meanwhile=True)[0])


class ResumeWithAQueue(unittest.TestCase):
    def prompt(self, session, queue, yes=True, started=False, resumed="started"):
        import ui.downloader_tab as dt
        _app()
        shown = []

        class Box:
            def __init__(self, title, content, _parent):
                shown.append((title, content))
                self.yesButton = self.cancelButton = mock.Mock()

            def exec(self):
                return yes
        fake = SimpleNamespace(_download_started_this_launch=started, _session_at_launch=session,
                               _queue_at_launch=queue, window=lambda: None, queue_restored=mock.Mock())
        with mock.patch("qfluentwidgets.MessageBox", Box), mock.patch.object(dt, "save_config"), \
                mock.patch.dict(dt.app_settings), \
                mock.patch.object(dt.DownloaderWidget, "_resume_session", return_value=resumed) as go:
            dt.DownloaderWidget.check_and_prompt_resume(fake)
        return shown, go.called, fake.queue_restored.emit

    SESSION = {"site": "Show", "episodes": [3, 4]}

    def test_both_are_offered_and_come_back(self):
        shown, resumed, restored = self.prompt(self.SESSION, [list(watch("a"))])
        self.assertIn("Show: 2 episodes left", shown[0][1])
        self.assertIn("a, Ep 5", shown[0][1])
        self.assertTrue(resumed)
        restored.assert_called_once_with([watch("a")])

    def test_discard_drops_both(self):
        _shown, resumed, restored = self.prompt(self.SESSION, [list(watch("a"))], yes=False)
        self.assertFalse(resumed)
        restored.assert_called_once_with([])

    def test_only_a_queue(self):
        shown, resumed, restored = self.prompt(None, [list(watch("a"))])
        self.assertEqual(1, len(shown))
        self.assertFalse(resumed)
        restored.assert_called_once_with([watch("a")])

    def test_a_download_from_discord_replaces_the_session_not_the_queue(self):
        shown, resumed, restored = self.prompt(self.SESSION, [list(watch("a"))], started=True)
        self.assertNotIn("Show", shown[0][1])
        self.assertFalse(resumed)
        restored.assert_called_once_with([watch("a")])

    def test_drive_unplugged_keeps_both(self):
        _shown, _resumed, restored = self.prompt(self.SESSION, [list(watch("a"))], resumed="no folder")
        restored.assert_not_called()


class LookupBrowsers(unittest.TestCase):
    """A queued download starting while Search works closed Search's browser."""

    def test_the_sweep_leaves_a_working_search_alone(self):
        from core import selenium_engine as eng

        def proc(pid):
            return SimpleNamespace(info={"pid": pid, "name": "chrome.exe", "cmdline": ["--headless=new"],
                                         "create_time": 1}, kill=mock.Mock())
        search, leftover = proc(11), proc(12)
        with mock.patch("psutil.process_iter", return_value=[search, leftover]):
            eng._sweep_browsers(None, {11})
        search.kill.assert_not_called()
        leftover.kill.assert_called_once()

    def test_listed_only_while_its_driver_runs(self):
        from core import selenium_engine as eng
        alive = [None]
        process = SimpleNamespace(pid=4242, poll=lambda: alive[0])
        driver = SimpleNamespace(service=SimpleNamespace(process=process))
        child = SimpleNamespace(pid=4243)
        with mock.patch.object(eng, "_LOOKUP_DRIVERS", []), \
                mock.patch("psutil.Process", return_value=SimpleNamespace(children=lambda recursive: [child])):
            self.assertIs(driver, eng.open_lookup_browser(lambda: driver))
            self.assertEqual({4242, 4243}, eng._lookup_pids())
            alive[0] = 0
            self.assertEqual(set(), eng._lookup_pids())
            with self.assertRaises(OSError):
                eng.open_lookup_browser(mock.Mock(side_effect=OSError("no browser")))
            self.assertEqual(0, eng._lookups_opening)


class WindowWhileDownloading(unittest.TestCase):
    """The real window: every page stays usable, and the window stays put."""

    def setUp(self):
        self.app = _app()
        from core.signals import signals
        from ui.app_window import AppWindow
        import shutil
        import tempfile
        from tests import dispose_window
        from utils import watch_later as wl
        tmp = tempfile.mkdtemp(prefix="aed_queue_")
        self.addCleanup(shutil.rmtree, tmp, True)
        for p in (mock.patch.object(wl, "FILE", os.path.join(tmp, "watch_later.json")),
                  mock.patch("ui.app_window.get_watchlist", return_value=[])):
            p.start()
            self.addCleanup(p.stop)
        self.signals = signals
        self.w = AppWindow()
        self.w.raise_to_front = lambda: None       # no real window here to bring forward
        self.addCleanup(dispose_window, self.w)
        self.addCleanup(signals.task_cancelled.emit)
        self.addCleanup(self.w.queue.clear)
        self.w._build_tabs()
        self.dl = self.w.downloader_interface
        self.dl.last_download_params = params("Show", (1,))

    def test_the_sidebar_stays_on_and_start_opens_active_tasks(self):
        self.signals.task_started.emit()
        self.assertIs(self.w.progress_interface, self.w.stackedWidget.currentWidget())
        self.assertTrue(self.w.navigationInterface.isEnabled())
        self.w.open_tab("news_interface")
        self.assertTrue(self.w.progress_added)              # leaving it doesn't close it
        self.w.show_library()
        self.assertIs(self.w.watch_later_interface, self.w.stackedWidget.currentWidget())

    def test_active_tasks_names_the_run_and_lists_the_queue(self):
        self.signals.task_started.emit()
        tab = self.w.progress_interface
        self.assertEqual("Show", tab.run_panel.title.full_text)
        self.assertEqual("Episode 1.", tab.run_panel.detail.full_text)
        view = tab.queue_list
        self.w.queue.add([watch("a"), watch("b"), watch("c")])
        view.rows[2].btn_up.click()
        self.assertEqual(["a", "c", "b"], [r.title.full_text for r in view.rows])
        view.rows[0].btn_remove.click()
        self.assertEqual(["c", "b"], [i[0] for i in self.w.queue.items])
        view.btn_clear.click()
        self.assertEqual([], view.rows)
        self.assertFalse(view.lbl_empty.isHidden())

    def test_a_followed_animes_cover_is_found_by_its_name(self):
        entry = {"title": "Show: Two", "url": "https://x/2", "cover": __file__}
        with mock.patch("ui.app_window.get_watchlist", return_value=[entry]):
            self.assertEqual([__file__, ""], self.w._covers_of(["Show: Two", "Unknown"]))
    def test_a_queued_start_leaves_the_page(self):
        self.w.open_tab("news_interface")
        with mock.patch.object(self.dl, "start_watch_download",
                               side_effect=lambda *a: self.signals.task_started.emit() or True):
            self.w.on_watch_download_all([watch("a")])
            self.app.processEvents()
        self.assertIs(self.w.news_interface, self.w.stackedWidget.currentWidget())
        self.assertTrue(self.w.progress_added)

    def test_replace_cancels_and_goes_first(self):
        self.signals.task_started.emit()
        self.w.queue.add([watch("a")])
        with mock.patch.object(self.w.progress_interface, "cancel_now") as cancel:
            self.w._on_queue_requested(params("Mine", (3,)), "replace")
        cancel.assert_called_once()
        self.assertEqual("Mine", self.w.queue.items[0]["title"])
        self.assertEqual(2, len(self.w.queue.items))


if __name__ == "__main__":
    unittest.main()
