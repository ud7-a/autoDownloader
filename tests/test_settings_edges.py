"""Edge cases of the Settings tab (audit, 2026-12-09): each test is a bug found
walking Downloads -> Subtitles -> Notifications (sound, volume, webhook, the
cloud switch) -> Websites -> Appearance, and what else writes those settings."""

import copy
import os
import shutil
import sys
import tempfile
import time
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


class _Settings(unittest.TestCase):
    KEYS = ()

    def setUp(self):
        _app()
        import utils.config as cfg
        self.cfg = cfg
        saved = {k: copy.deepcopy(cfg.app_settings[k]) for k in self.KEYS if k in cfg.app_settings}

        def restore():
            for k in self.KEYS:
                cfg.app_settings.pop(k, None)
            cfg.app_settings.update(saved)
        self.addCleanup(restore)


class CloudSwitchTests(_Settings):
    KEYS = ("cloud_notify_enabled", "cloud_subscriber_id", "discord_webhook", "watchlist")

    def answer_of(self, register):
        """_connect_cloud with `register` as the cloud call: what reached the UI."""
        from ui import watchlist_tab as wt
        self.cfg.app_settings.update(cloud_notify_enabled=False, cloud_subscriber_id="", watchlist=[])
        w = wt.WatchlistWidget()
        self.addCleanup(w.deleteLater)
        got = []
        with mock.patch.object(wt, "cloud_register_and_sync", side_effect=register), \
                mock.patch.object(w, "_on_reg_success", side_effect=lambda m: got.append(("ok", m))), \
                mock.patch.object(w, "_on_reg_failed", side_effect=lambda m: got.append(("failed", m))):
            # The slot was connected before the patch: it looks the handlers up when it runs.
            w._connect_cloud("https://cloud.test", "https://discord.test/hook")
            app, end = _app(), time.time() + 3
            while not got and time.time() < end:
                app.processEvents()
                time.sleep(0.01)
        return got

    def test_a_failed_registration_turns_the_switch_back_off(self):
        # The answer was handed over with QTimer.singleShot from the registering
        # thread, which has no event loop: it never ran. "Registering with cloud
        # service..." stayed, and the switch stayed on.
        self.assertEqual([("failed", "Webhook rejected")], self.answer_of(lambda s, h: (False, "Webhook rejected")))

    def test_a_registration_that_worked_is_told(self):
        # ...and on success the watcher for Discord clicks was never started.
        self.assertEqual([("ok", "Registered")], self.answer_of(lambda s, h: (True, "Registered")))

    def test_an_unexpected_error_is_an_answer_too(self):
        def boom(s, h):
            raise ValueError("bad json")
        got = self.answer_of(boom)
        self.assertEqual("failed", got[0][0])
        self.assertIn("ValueError", got[0][1])


class ResumeKeepsSettingsTests(_Settings):
    KEYS = ("unfinished_session", "discord_webhook", "headless", "volume", "concurrency", "selected_sound")

    def resume(self, session):
        import ui.downloader_tab as dt

        class Yes:
            def __init__(self, *a, **k):
                self.yesButton, self.cancelButton = mock.Mock(), mock.Mock()

            def exec(self):
                return True
        threads = []
        combo = SimpleNamespace(count=lambda: 0, itemText=lambda i: "", setCurrentText=lambda t: None)
        fake = SimpleNamespace(_download_started_this_launch=False, _session_at_launch=session,
                               window=lambda: None, combo_site=combo, txt_dir=mock.Mock(),
                               chk_headless=mock.Mock(), txt_webhook=mock.Mock(),
                               spin_concurrency=mock.Mock(), slider_vol=mock.Mock(),
                               _warn=mock.Mock())
        self.cfg.app_settings["unfinished_session"] = session

        class FakeThread:
            def __init__(self, target=None, args=(), kwargs=None, daemon=None):
                threads.append((target, args, kwargs or {}))

            def start(self):
                pass
        with mock.patch("qfluentwidgets.MessageBox", Yes), mock.patch.object(dt, "sites_data", {"Show": {"url": "u"}}), \
                mock.patch.object(dt, "save_config"), mock.patch.object(dt.threading, "Thread", FakeThread), \
                mock.patch.object(dt.signals, "task_started"), mock.patch.object(dt.signals, "update_buttons"):
            dt.DownloaderWidget.check_and_prompt_resume(fake)
        return fake, threads

    def test_resuming_doesnt_put_the_sessions_preferences_back_into_settings(self):
        # The webhook removed in Settings since came back (and was saved), and so
        # did the old volume and browser choice; the folder field took the
        # session's folder, so every later download went there.
        tmp = tempfile.mkdtemp(prefix="aed_settings_")
        self.addCleanup(shutil.rmtree, tmp, True)
        self.cfg.app_settings.update(discord_webhook="", headless=False, volume=40, concurrency=2,
                                     selected_sound="__none__")
        session = {"site": "Show", "episodes": [3], "target_dir": tmp, "source": "site",
                   "headless": True, "webhook": "https://discord.test/old", "selected_sound": "ding.wav",
                   "volume": 90, "concurrency": 5}
        fake, threads = self.resume(session)
        for field in (fake.txt_dir, fake.txt_webhook):
            field.setText.assert_not_called()
        for control in (fake.chk_headless.setChecked, fake.spin_concurrency.setValue, fake.slider_vol.setValue):
            control.assert_not_called()
        _target, args, _kw = threads[0]
        # (site, episodes, folder, headless, webhook, sound, volume, concurrency, ...)
        self.assertEqual(("Show", [3], tmp, False, "", "__none__", 40, 2), tuple(args[:8]))

    def test_a_torrent_resume_too(self):
        tmp = tempfile.mkdtemp(prefix="aed_settings_")
        self.addCleanup(shutil.rmtree, tmp, True)
        self.cfg.app_settings.update(discord_webhook="https://discord.test/new", volume=40,
                                     selected_sound="__none__")
        session = {"site": "Show", "episodes": [3], "target_dir": tmp, "source": "torrent",
                   "webhook": "https://discord.test/old", "volume": 90}
        _fake, threads = self.resume(session)
        _target, args, _kw = threads[0]
        self.assertEqual(("Show", [3], tmp, "https://discord.test/new", "__none__", 40), tuple(args))


class SoundTests(_Settings):
    KEYS = ("custom_sounds", "selected_sound")

    def pick(self, path):
        import ui.downloader_tab as dt
        fake = SimpleNamespace(refresh_sound_dropdown=mock.Mock())
        with mock.patch.object(dt.QFileDialog, "getOpenFileName", return_value=(path, "")), \
                mock.patch.object(dt, "save_config"):
            dt.DownloaderWidget.browse_custom_sound(fake)
        return fake

    def test_picking_a_sound_already_in_the_list_chooses_it(self):
        # It did nothing: the sound stayed on whatever was chosen before.
        mine = os.path.normpath(r"C:\Sounds\ding.wav")
        self.cfg.app_settings.update(custom_sounds=[mine], selected_sound="__none__")
        fake = self.pick(mine)
        self.assertEqual(mine, self.cfg.app_settings["selected_sound"])
        fake.refresh_sound_dropdown.assert_called_once_with()
        # The same file spelt in other case isn't added twice.
        self.pick(r"c:\sounds\DING.wav")
        self.assertEqual([mine], self.cfg.app_settings["custom_sounds"])
        self.assertEqual(mine, self.cfg.app_settings["selected_sound"])

    def test_a_new_sound_is_added_and_chosen(self):
        self.cfg.app_settings.update(custom_sounds=[], selected_sound="__none__")
        self.pick(r"C:\Sounds\new.mp3")
        new = os.path.normpath(r"C:\Sounds\new.mp3")
        self.assertEqual([new], self.cfg.app_settings["custom_sounds"])
        self.assertEqual(new, self.cfg.app_settings["selected_sound"])


class VolumeTests(unittest.TestCase):
    def test_a_volume_over_100_typed_shows_100(self):
        # The box accepts "150" while typing (QIntValidator(0, 100)): it showed
        # 150 beside a volume of 100.
        _app()
        import ui.downloader_tab as dt
        from PyQt6.QtGui import QIntValidator
        from PyQt6.QtWidgets import QLineEdit, QSlider
        fake = SimpleNamespace(txt_vol=QLineEdit(), slider_vol=QSlider())
        fake.slider_vol.setRange(0, 100)
        fake.slider_vol.setValue(100)
        fake.txt_vol.setValidator(QIntValidator(0, 100))
        fake.txt_vol.textChanged.connect(lambda text: dt.DownloaderWidget.on_volume_typed(fake, text))
        from PyQt6.QtTest import QTest
        fake.txt_vol.clear()
        QTest.keyClicks(fake.txt_vol, "150")
        self.assertEqual("100", fake.txt_vol.text())
        self.assertEqual(100, fake.slider_vol.value())
        fake.txt_vol.clear()
        QTest.keyClicks(fake.txt_vol, "35")
        self.assertEqual(35, fake.slider_vol.value())


if __name__ == "__main__":
    unittest.main()
