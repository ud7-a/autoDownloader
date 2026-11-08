"""A new episode only out in HD so far (core/hd_choice.py): Watchlist and Discord
downloads ask whether to take it or wait for FHD; downloads started by hand take
HD as before. No browser, no real waiting: time and the page are faked.

Run with: py -m unittest discover -s tests
"""

import os
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")

FHD = {"FHD - Google": False, "FHD - Mediafire": False, "HD - Google": True, "HD - Mediafire": False}
HD_TWINS = {"HD - Google", "HD - Mediafire"}
WITH_FHD = {"FHD - Google": True, "FHD - Mediafire": False, "HD - Google": True, "HD - Mediafire": False}


class Clock:
    """time.time / sleep that only move when slept on."""

    def __init__(self, start=1000.0):
        self.t = start

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s


class PageTests(unittest.TestCase):
    def setUp(self):
        from core import hd_choice
        self.h = hd_choice

    def test_only_hd_on_the_page(self):
        self.assertTrue(self.h.fhd_missing(FHD, HD_TWINS))
        self.assertFalse(self.h.fhd_missing(WITH_FHD, HD_TWINS))            # FHD is there
        none = {"FHD - Google": False, "HD - Google": False}
        self.assertFalse(self.h.fhd_missing(none, HD_TWINS))                 # nothing at all
        blind = {"FHD - Google": None, "HD - Google": None}
        self.assertFalse(self.h.fhd_missing(blind, HD_TWINS))                # couldn't tell
        animerco = {"Path 1": True}                                          # no FHD/HD groups
        self.assertFalse(self.h.fhd_missing(animerco, set()))

    def test_the_saved_setting(self):
        for value, expected in (("hd", "hd"), ("wait", "wait"), ("ask", "ask"), ("junk", "ask"),
                                (None, "ask")):
            self.assertEqual(expected, self.h.saved({self.h.SETTING: value}), value)
        self.assertEqual("ask", self.h.saved({}))
        self.assertEqual("ask", self.h.saved(None))

    def test_the_default_is_listed_so_it_is_saved(self):
        # load_config reads back only the keys in the defaults.
        from utils.config import app_settings
        self.assertIn(self.h.SETTING, app_settings)


class RunChoiceTests(unittest.TestCase):
    def setUp(self):
        from core import hd_choice
        self.h = hd_choice
        self.clock = Clock()

    def run_choice(self, ask=True, setting="ask", ask_user=None, answer_seconds=5):
        return self.h.RunChoice(ask, setting, ask_user, answer_seconds=answer_seconds,
                                wait_seconds=600, now=self.clock.now)

    def test_started_by_hand_takes_hd_without_asking(self):
        asked = mock.Mock()
        self.assertEqual(("hd", 0.0), self.run_choice(ask=False, ask_user=asked).decide("S", 1))
        asked.assert_not_called()

    def test_a_saved_choice_answers_without_asking(self):
        asked = mock.Mock()
        self.assertEqual(("hd", 0.0), self.run_choice(setting="hd", ask_user=asked).decide("S", 1))
        self.assertEqual(("wait", 1600.0), self.run_choice(setting="wait", ask_user=asked).decide("S", 1))
        asked.assert_not_called()

    def test_asked_once_per_run(self):
        requests = []
        rc = self.run_choice(ask_user=requests.append)
        got = []

        def episode(n):
            got.append(rc.decide("Show", n))
        first = threading.Thread(target=episode, args=(5,))
        first.start()
        while not requests:
            time.sleep(0.01)
        second = threading.Thread(target=episode, args=(6,))       # needs it meanwhile
        second.start()
        time.sleep(0.05)
        self.assertEqual(1, len(requests))
        self.assertEqual(("Show", 5), (requests[0].profile, requests[0].episode))
        requests[0].reply("wait", remember=True)
        first.join(2)
        second.join(2)
        self.assertEqual([("wait", 1600.0)] * 2, got)
        self.assertEqual(("wait", 1600.0), rc.decide("Show", 7))  # later ones too, unasked
        self.assertEqual(1, len(requests))
        self.assertTrue(requests[0].remember)

    def test_hd_answer(self):
        rc = self.run_choice(ask_user=lambda r: r.reply("hd"))
        self.assertEqual(("hd", 0.0), rc.decide("S", 1))

    def test_nobody_answers(self):
        # A Discord download with nobody at the PC: counts as having waited, so
        # the deadline is now (the page is looked at once more).
        rc = self.run_choice(ask_user=lambda r: None, answer_seconds=0.2)
        self.assertEqual(("wait", 1000.0), rc.decide("S", 1))

    def test_cancelled_while_asking(self):
        rc = self.run_choice(ask_user=lambda r: None, answer_seconds=5)
        start = time.monotonic()
        self.assertEqual(("hd", 0.0), rc.decide("S", 1, stop=lambda: True))
        self.assertLess(time.monotonic() - start, 2)

    def test_a_bad_reply_is_no_answer(self):
        r = self.h.Request("S", 1)
        r.reply("maybe", remember=True)
        self.assertIsNone(r.answer)
        self.assertFalse(r.remember)
        self.assertTrue(r.answered)


class WaitTests(unittest.TestCase):
    def setUp(self):
        from core import hd_choice
        self.h = hd_choice
        self.clock = Clock()

    def wait(self, pages, deadline, stop=lambda: False):
        looks = []

        def recheck():
            looks.append(self.clock.now())
            found = pages[min(len(looks), len(pages)) - 1]
            return [n for n, v in found.items() if v], found
        status = []
        result = self.h.wait_for_fhd(recheck, FHD, HD_TWINS, deadline, stop, status=status.append,
                                     recheck_seconds=120, sleep=self.clock.sleep, now=self.clock.now)
        return result, looks, status

    def test_fhd_comes_out_while_waiting(self):
        (to_try, found), looks, status = self.wait([FHD, WITH_FHD], deadline=1600)
        self.assertEqual([1120, 1240], [round(t) for t in looks])           # every 2 min
        self.assertIn("FHD - Google", to_try)
        self.assertFalse(self.h.fhd_missing(found, HD_TWINS))
        self.assertIn("Looking again in 2 min (waiting 10 more min at most)", status[0])

    def test_never_comes_out(self):
        (to_try, found), looks, _status = self.wait([FHD], deadline=1600)
        self.assertEqual(5, len(looks))                                     # 2, 4, 6, 8, 10 min
        self.assertEqual(1600, round(self.clock.now()))
        self.assertTrue(self.h.fhd_missing(found, HD_TWINS))                # so: HD
        self.assertEqual(["HD - Google"], to_try)

    def test_a_deadline_already_passed_looks_once(self):
        (_t, found), looks, status = self.wait([WITH_FHD], deadline=1000)
        self.assertEqual([1000], looks)
        self.assertEqual([], status)
        self.assertFalse(self.h.fhd_missing(found, HD_TWINS))

    def test_cancelled_while_waiting(self):
        stops = iter([False, False, True])
        (to_try, found), looks, _s = self.wait([FHD], deadline=1600, stop=lambda: next(stops, True))
        self.assertIsNone(to_try)
        self.assertEqual([], looks)
        self.assertIs(FHD, found)


class SettleTests(unittest.TestCase):
    """The engine's one call (core/selenium_engine.py, after available_paths)."""

    def setUp(self):
        from core import hd_choice
        self.h = hd_choice
        self.clock = Clock()

    def settle(self, rc, found, pages=(WITH_FHD,), answer_delay=0):
        looks, status = [], []

        def recheck():
            looks.append(self.clock.now())
            page = pages[min(len(looks), len(pages)) - 1]
            return [n for n, v in page.items() if v], page
        orig = rc.decide

        def decide(*a, **k):
            self.clock.sleep(answer_delay)
            return orig(*a, **k)
        rc.decide = decide
        to_try = [n for n, v in found.items() if v]
        result = self.h.settle(rc, "Show", 5, to_try, found, HD_TWINS, recheck,
                               status=lambda t, c: status.append(t), now=self.clock.now,
                               sleep=self.clock.sleep, recheck_seconds=120)
        return result, looks, status

    def rc(self, ask=True, setting="ask", reply=None):
        return self.h.RunChoice(ask, setting, (lambda r: r.reply(reply)) if reply else None,
                                answer_seconds=1, wait_seconds=600, now=self.clock.now)

    def test_nothing_to_do(self):
        for rc, found in ((self.rc(ask=False), FHD), (self.rc(), WITH_FHD)):
            (to_try, got), looks, status = self.settle(rc, found)
            self.assertIs(found, got)
            self.assertEqual(([], []), (looks, status))

    def test_hd_now(self):
        (to_try, found), looks, status = self.settle(self.rc(reply="hd"), FHD)
        self.assertEqual(["HD - Google"], to_try)
        self.assertEqual([], looks)
        self.assertEqual(["Ep 5 is only out in HD so far..."], status)

    def test_wait_and_fhd_comes_out(self):
        (to_try, found), looks, status = self.settle(self.rc(reply="wait"), FHD, pages=(FHD, WITH_FHD))
        self.assertIn("FHD - Google", to_try)
        self.assertEqual(2, len(looks))
        self.assertEqual("Ep 5: FHD is out, downloading it.", status[-1])

    def test_wait_and_it_never_comes(self):
        (to_try, found), looks, status = self.settle(self.rc(setting="wait"), FHD, pages=(FHD,))
        self.assertEqual(["HD - Google"], to_try)
        self.assertEqual("Ep 5: still no FHD, downloading HD.", status[-1])
        self.assertTrue(any("isn't out in FHD yet" in s for s in status))

    def test_a_question_answered_late_looks_again_first(self):
        # Answered "wait" after 3 minutes: FHD came out while the question was open.
        (to_try, found), looks, status = self.settle(self.rc(reply="wait"), FHD, answer_delay=180)
        self.assertEqual(1, len(looks))
        self.assertIn("FHD - Google", to_try)


class DownloaderTests(unittest.TestCase):
    """Which downloads ask: the Watchlist's and Discord's (start_watch_download),
    not the ones started by hand."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def widget(self):
        import ui.downloader_tab as dt
        p = mock.patch.object(dt, "save_config", lambda: None)
        p.start()
        self.addCleanup(p.stop)
        w = dt.DownloaderWidget()
        w._save_timer.stop()
        self.addCleanup(w.deleteLater)
        return dt, w

    def test_watchlist_and_discord_downloads_ask(self):
        _dt, w = self.widget()
        begun = []
        w._begin_download = begun.append
        w.txt_dir.setText(os.getcwd())
        w.start_watch_download("Show1", "https://witanime.site/watch/show/{x}", "witanime.site", "1")
        self.assertTrue(begun[-1]["ask_hd"])

    def test_the_engine_gets_it_and_by_hand_it_stays_off(self):
        from utils.config import app_settings
        dt, w = self.widget()
        base = {"site": "S", "episodes_list": [1], "target_dir": os.getcwd(), "headless": True,
                "webhook": "", "selected_sound": "", "volume": 0, "concurrency": 1}
        for params, expected in ((dict(base, ask_hd=True), True), (base, False)):
            with mock.patch.object(dt.threading, "Thread") as thread, \
                    mock.patch.dict(app_settings), \
                    mock.patch.object(dt.signals, "task_started"), \
                    mock.patch.object(dt.signals, "update_buttons"):
                w._begin_download(params)
            self.assertIs(expected, thread.call_args.kwargs["args"][-1])

    def test_the_setting_menu(self):
        from core import hd_choice
        from utils.config import app_settings
        with mock.patch.dict(app_settings, {hd_choice.SETTING: "wait"}):
            _dt, w = self.widget()
            self.assertEqual(2, w.combo_hd.currentIndex())
            w.combo_hd.setCurrentIndex(1)
            self.assertEqual("hd", app_settings[hd_choice.SETTING])
            app_settings[hd_choice.SETTING] = "ask"                      # set by the question
            w.sync_hd_choice()
            self.assertEqual(0, w.combo_hd.currentIndex())


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def dialog(self, **kw):
        from PyQt6.QtWidgets import QWidget
        from ui.app_window import HdChoiceDialog
        host = QWidget()
        host.resize(900, 700)
        self.addCleanup(host.deleteLater)
        from PyQt6.QtWidgets import QDialog
        dlg = HdChoiceDialog("Frieren", 12, host, **kw)
        # Never closed for real: done()'s fade-out outlives a deleted dialog, and a
        # Mock in place of a method Qt calls from C++ crashes the process.
        p = mock.patch.object(dlg, "accept")
        self.accept = p.start()
        self.addCleanup(p.stop)
        self.closed = []
        p = mock.patch.object(QDialog, "reject", lambda d: self.closed.append(d))
        p.start()
        self.addCleanup(p.stop)
        return dlg

    def test_the_question(self):
        from PyQt6.QtWidgets import QLabel
        dlg = self.dialog()
        texts = " ".join(w.text() for w in dlg.findChildren(QLabel))
        self.assertIn("Ep 12 isn't out in FHD yet", texts)
        self.assertIn("Frieren Ep 12 is only on the site in HD", texts)
        self.assertEqual("Wait for FHD (up to 10 min)", dlg.yesButton.text())
        self.assertEqual("Download HD now", dlg.cancelButton.text())
        self.assertIn("Downloader tab", dlg.check_always.text())

    def test_each_button_answers(self):
        for button, expected in (("cancelButton", "hd"), ("yesButton", "wait")):
            dlg = self.dialog()
            dlg.check_always.setChecked(True)
            getattr(dlg, button).click()
            self.assertEqual(expected, dlg.choice, button)
            self.assertTrue(dlg.remember)
            self.accept.assert_called_once()                             # and it closed
            self.assertEqual([], self.closed)

    def test_escape_waits_and_nobody_answering_gives_up(self):
        dlg = self.dialog()
        dlg.reject()
        self.assertEqual(("wait", [dlg]), (dlg.choice, self.closed))
        self.assertFalse(dlg.remember)                                   # not ticked
        dlg = self.dialog(timeout_ms=60000)
        self.assertTrue(dlg._timer.isActive())
        dlg.check_always.setChecked(True)
        dlg._timer.timeout.emit()                                        # 10 minutes later
        self.assertEqual([dlg], self.closed)
        self.assertIsNone(dlg.choice)
        self.assertFalse(dlg.remember)                                   # nothing to remember

    def test_the_window_asks_and_saves_every_time(self):
        from core import hd_choice
        from ui.app_window import AppWindow
        from utils.config import app_settings
        request = hd_choice.Request("Frieren", 12)
        window = mock.Mock()
        with mock.patch("ui.app_window.HdChoiceDialog") as dialog, \
                mock.patch("utils.config.save_config") as save, \
                mock.patch.dict(app_settings, {hd_choice.SETTING: "ask"}):
            dialog.return_value.choice = "hd"
            dialog.return_value.remember = True
            AppWindow._ask_hd_choice(window, request)
            self.assertEqual("hd", app_settings[hd_choice.SETTING])
        save.assert_called_once()
        window.notifier.notify.assert_called_once()
        window.downloader_interface.sync_hd_choice.assert_called_once()
        self.assertEqual(("hd", True), (request.answer, request.remember))
        self.assertEqual(hd_choice.ANSWER_SECONDS * 1000, dialog.call_args.kwargs["timeout_ms"])

    def test_answered_already_asks_nothing(self):
        from core import hd_choice
        from ui.app_window import AppWindow
        request = hd_choice.Request("S", 1)
        request.reply("hd")
        window = mock.Mock()
        with mock.patch("ui.app_window.HdChoiceDialog") as dialog:
            AppWindow._ask_hd_choice(window, request)
        dialog.assert_not_called()


class EngineTests(unittest.TestCase):
    def test_the_engine_takes_the_flag_and_settles_each_page(self):
        import inspect
        import core.selenium_engine as eng
        self.assertIn("ask_hd", inspect.signature(eng.run_selenium_task).parameters)
        self.assertFalse(inspect.signature(eng.run_selenium_task).parameters["ask_hd"].default)
        src = inspect.getsource(eng.run_selenium_task)
        self.assertIn("hd_choice.settle(", src)
        self.assertIn("ask_user=signals.hd_choice_needed.emit", src)


if __name__ == "__main__":
    unittest.main()
