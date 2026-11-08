"""A new episode only out in HD so far (core/hd_choice.py): Watchlist and Discord
downloads ask whether to take it or wait for FHD; downloads started by hand take
HD as before. No browser, no real waiting: time and the page are faked.

Run with: py -m unittest discover -s tests
"""

import os
import sys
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

    def run_choice(self, ask=True, setting="ask", ask_user=None, answer_seconds=600):
        return self.h.RunChoice(ask, setting, ask_user, answer_seconds=answer_seconds,
                                wait_seconds=600, now=self.clock.now)

    def test_started_by_hand_takes_hd_without_asking(self):
        asked = mock.Mock()
        self.assertEqual(("hd", 0.0), self.run_choice(ask=False, ask_user=asked).poll("S", 1))
        asked.assert_not_called()

    def test_a_saved_choice_answers_without_asking(self):
        asked = mock.Mock()
        self.assertEqual(("hd", 0.0), self.run_choice(setting="hd", ask_user=asked).poll("S", 1))
        self.assertEqual(("wait", 1600.0), self.run_choice(setting="wait", ask_user=asked).poll("S", 1))
        asked.assert_not_called()

    def test_asked_once_per_run_and_never_waits(self):
        requests = []
        rc = self.run_choice(ask_user=requests.append)
        start = time.monotonic()
        self.assertIsNone(rc.poll("Show", 5))                          # asked; no answer yet
        self.assertIsNone(rc.poll("Show", 6))                          # another episode: same question
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertEqual(1, len(requests))
        self.assertEqual(("Show", 5), (requests[0].profile, requests[0].episode))
        self.assertTrue(rc.pending())
        self.clock.sleep(60)
        requests[0].reply("wait", remember=True)
        self.assertFalse(rc.pending())
        self.assertEqual(("wait", 1660.0), rc.poll("Show", 6))         # 10 min from the answer
        self.assertEqual(("wait", 1660.0), rc.poll("Show", 7))         # later ones too, unasked
        self.assertEqual(1, len(requests))
        self.assertTrue(requests[0].remember)

    def test_hd_answer(self):
        rc = self.run_choice(ask_user=lambda r: r.reply("hd"))
        self.assertEqual(("hd", 0.0), rc.poll("S", 1))

    def test_nobody_answers(self):
        # A Discord download with nobody at the PC: counts as having waited, so
        # the deadline is now (the page is looked at once more).
        rc = self.run_choice(ask_user=lambda r: None, answer_seconds=600)
        self.assertIsNone(rc.poll("S", 1))
        self.clock.sleep(599)
        self.assertIsNone(rc.poll("S", 1))
        self.clock.sleep(1)
        self.assertEqual(("wait", 1600.0), rc.poll("S", 1))
        self.assertFalse(rc.pending())

    def test_the_dialog_giving_up_counts_as_waited(self):
        requests = []
        rc = self.run_choice(ask_user=requests.append)
        rc.poll("S", 1)
        requests[0].reply(None)                                        # closed itself, no answer
        self.assertEqual(("wait", 1000.0), rc.poll("S", 1))

    def test_nothing_asked_nothing_pending(self):
        self.assertFalse(self.run_choice().pending())

    def test_a_bad_reply_is_no_answer(self):
        r = self.h.Request("S", 1)
        r.reply("maybe", remember=True)
        self.assertIsNone(r.answer)
        self.assertFalse(r.remember)
        self.assertTrue(r.answered)


class SettleTests(unittest.TestCase):
    """The engine's one call (core/selenium_engine.py, after available_paths). It
    never waits: (paths to try, found map, retry_at)."""

    def setUp(self):
        from core import hd_choice
        self.h = hd_choice
        self.clock = Clock()

    def settle(self, rc, found):
        status = []
        to_try = [n for n, v in found.items() if v]
        result = self.h.settle(rc, "Show", 5, to_try, found, HD_TWINS,
                               status=lambda t, c: status.append(t), now=self.clock.now,
                               recheck_seconds=120)
        return result, status

    def rc(self, ask=True, setting="ask", reply=None, ask_user=None):
        return self.h.RunChoice(ask, setting, ask_user or ((lambda r: r.reply(reply)) if reply else None),
                                answer_seconds=600, wait_seconds=600, now=self.clock.now)

    def test_nothing_to_do(self):
        for rc, found in ((self.rc(ask=False), FHD), (self.rc(), WITH_FHD)):
            (to_try, got, retry_at), status = self.settle(rc, found)
            self.assertIs(found, got)
            self.assertIsNone(retry_at)
            self.assertEqual([], status)

    def test_hd_now(self):
        (to_try, found, retry_at), status = self.settle(self.rc(reply="hd"), FHD)
        self.assertEqual((["HD - Google"], None), (to_try, retry_at))

    def test_the_question_open_sets_the_episode_aside(self):
        requests = []
        rc = self.rc(ask_user=requests.append)
        (_t, _f, retry_at), status = self.settle(rc, FHD)
        self.assertEqual(1000 + self.h.QUESTION_RECHECK_SECONDS, retry_at)
        self.assertIn("waiting for your answer", status[-1])
        self.assertIn("The other episodes carry on", status[-1])

    def test_wait_sets_it_aside_until_fhd_comes_out(self):
        rc = self.rc(reply="wait")
        (_t, _f, retry_at), status = self.settle(rc, FHD)
        self.assertEqual(1120, retry_at)                               # 2 min
        self.assertIn("looking again in 2 min (waiting 10 min more at most)", status[-1])
        self.clock.t = retry_at
        (_t, _f, retry_at), _s = self.settle(rc, FHD)                 # still no FHD
        self.assertEqual(1240, retry_at)
        self.clock.t = retry_at
        (to_try, found, retry_at), status = self.settle(rc, WITH_FHD)  # out now: an
        self.assertIsNone(retry_at)                                    # ordinary FHD page
        self.assertIn("FHD - Google", to_try)
        self.assertEqual([], status)

    def test_the_last_look_lands_on_the_deadline_then_hd(self):
        rc = self.rc(setting="wait")
        looks = []
        while True:
            (to_try, _f, retry_at), status = self.settle(rc, FHD)
            if retry_at is None:
                break
            looks.append(round(retry_at))
            self.clock.t = retry_at
        self.assertEqual([1120, 1240, 1360, 1480, 1600], looks)        # 2, 4, 6, 8, 10 min
        self.assertEqual(["HD - Google"], to_try)
        self.assertEqual("Ep 5: still no FHD, downloading HD.", status[-1])

    def test_nobody_answering_looks_once_more(self):
        rc = self.rc(ask_user=lambda r: None)
        self.settle(rc, FHD)
        self.clock.sleep(600)
        (to_try, _f, retry_at), status = self.settle(rc, WITH_FHD)    # FHD out meanwhile
        self.assertIsNone(retry_at)
        self.assertIn("FHD - Google", to_try)
        rc2 = self.rc(ask_user=lambda r: None)
        self.settle(rc2, FHD)
        self.clock.sleep(600)
        (to_try, _f, retry_at), status = self.settle(rc2, FHD)        # still not: HD
        self.assertEqual((["HD - Google"], None), (to_try, retry_at))


class QueueTests(unittest.TestCase):
    """The engine's queue (selenium_engine.next_episode) with set-aside episodes:
    a waiting episode no longer holds up the others."""

    def setUp(self):
        import collections
        import core.selenium_engine as eng
        self.eng, self.deque = eng, collections.deque
        self.clock = Clock()

    def nxt(self, work, set_aside, running=False, retry=()):
        return self.eng.next_episode(self.deque(retry), work, lambda: running, set_aside, now=self.clock.now)

    def test_the_others_go_first_while_one_waits(self):
        work = self.deque([6, 7])
        set_aside = [(1120, 5)]                                        # Ep 5: FHD at 2 min
        self.assertEqual(("ep", 6), self.nxt(work, set_aside))
        self.assertEqual(("ep", 7), self.nxt(work, set_aside))
        self.assertEqual(("wait", None), self.nxt(work, set_aside))    # nothing else: wait for it
        self.clock.t = 1120
        self.assertEqual(("ep", 5), self.nxt(work, set_aside))
        self.assertEqual([], set_aside)
        self.assertEqual(("done", None), self.nxt(work, set_aside))

    def test_a_due_episode_comes_before_the_rest(self):
        work = self.deque([8, 9])
        set_aside = [(1200, 6), (900, 5)]
        self.assertEqual(("ep", 5), self.nxt(work, set_aside))         # the earliest due one
        self.assertEqual(("ep", 8), self.nxt(work, set_aside))         # Ep 6 isn't due yet
        self.assertEqual([(1200, 6)], set_aside)

    def test_without_set_aside_episodes_nothing_changed(self):
        work = self.deque([1])
        self.assertEqual(("ep", 1), self.eng.next_episode(self.deque(), work, lambda: False))
        self.assertEqual(("done", None), self.eng.next_episode(self.deque(), work, lambda: False))
        self.assertEqual(("wait", None), self.eng.next_episode(self.deque(), work, lambda: True))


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
        # Set aside, not slept on; not counted as failed; no page loads while the
        # question is open.
        self.assertIn("set_aside.append((retry_at, x))", src)
        self.assertIn("if not path_success and not was_set_aside:", src)
        self.assertIn("if run_choice.pending():", src)
        self.assertNotIn("wait_for_fhd", src)


if __name__ == "__main__":
    unittest.main()
