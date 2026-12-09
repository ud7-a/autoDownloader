"""Settings and Video player as tabs (ui/theme.SectionTabs), and the accent
colour of Settings > Appearance (ui/theme.set_accent).

Run with: py -m unittest discover -s tests
"""

import copy
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])


class Accent(Base):
    def setUp(self):
        from ui import theme as t
        self.addCleanup(t.set_accent, t.DEFAULT_ACCENT, False)

    def test_the_default_gives_the_designs_colours(self):
        from ui import theme as t
        self.assertEqual({"ACCENT": "#f7a1c4", "ACCENT_HOVER": "#f8b0cd", "ON_ACCENT": "#3b2933",
                          "ACCENT_SOFT": "rgba(247, 161, 196, 41)"}, t.accents(t.DEFAULT_ACCENT))

    def test_set_accent_changes_the_tokens_and_bad_values_mean_the_default(self):
        from ui import theme as t
        self.assertEqual("#7fc8f8", t.set_accent("#7FC8F8", restyle_now=False))
        self.assertEqual("#7fc8f8", t.ACCENT)
        for bad in ("", None, "not a colour"):
            self.assertEqual(t.DEFAULT_ACCENT, t.set_accent(bad, restyle_now=False))

    def test_a_dark_accent_is_flagged(self):
        from ui import theme as t
        self.assertFalse(t.is_dim_accent(t.DEFAULT_ACCENT))
        self.assertTrue(t.is_dim_accent("#2b3a8f"))

    def test_the_picker_saves_the_choice_and_the_default_as_empty(self):
        import utils.config as cfg
        from ui.settings_tab import AccentPicker
        saved = copy.deepcopy(cfg.app_settings)
        self.addCleanup(lambda: (cfg.app_settings.clear(), cfg.app_settings.update(saved)))
        picker = AccentPicker()
        self.addCleanup(picker.deleteLater)
        with mock.patch.object(cfg, "save_config") as save:
            picker.apply("#c6a8ff")
            self.assertEqual("#c6a8ff", cfg.app_settings["accent_color"])
            picker.apply("#f7a1c4")
            self.assertEqual("", cfg.app_settings["accent_color"])
        self.assertEqual(2, save.call_count)


class Tabs(Base):
    def make(self):
        from PyQt6.QtWidgets import QLabel
        from ui import theme as t
        tabs = t.SectionTabs()
        tabs.setWindowTitle("tabs")
        for key in ("a", "b", "c"):
            tabs.add(key, key.upper(), f"About {key}", QLabel(key))
        tabs.show()
        self.addCleanup(tabs.deleteLater)
        self.addCleanup(tabs.close)
        self._app.processEvents()
        return tabs

    def shown(self, tabs):
        return [k for k, page in tabs.pages.items() if page.isVisible()]

    def test_one_section_at_a_time(self):
        tabs = self.make()
        self.assertEqual(["a"], self.shown(tabs))
        tabs.show_section("c")
        self.assertEqual(["c"], self.shown(tabs))
        tabs.show_section("nope")                   # unknown: stays
        self.assertEqual("c", tabs.current())

    def test_click_and_arrow_keys(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        tabs = self.make()
        strip = tabs.strip
        QTest.mouseClick(strip, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         strip._rects()["b"].center().toPoint())
        self.assertEqual(["b"], self.shown(tabs))
        strip.setFocus()
        QTest.keyClick(strip, Qt.Key.Key_Right)
        QTest.keyClick(strip, Qt.Key.Key_Right)     # wraps round
        self.assertEqual(["a"], self.shown(tabs))

    def test_settings_marks_subtitles_while_a_key_is_missing(self):
        import utils.config as cfg
        from ui.downloader_tab import DownloaderWidget
        from ui.settings_tab import SettingsWidget
        saved = copy.deepcopy(cfg.app_settings)
        self.addCleanup(lambda: (cfg.app_settings.clear(), cfg.app_settings.update(saved)))
        p = mock.patch("ui.downloader_tab.save_config", lambda: None)
        p.start()
        self.addCleanup(p.stop)
        d = DownloaderWidget()
        self.addCleanup(d.deleteLater)
        page = SettingsWidget(d)
        self.addCleanup(page.deleteLater)
        d.txt_subdl_key.setText("")
        self.assertIn("subtitles", page.sections.strip.attention)
        d.txt_subdl_key.setText("x")
        d.txt_gemini_key.setText("y")
        self.assertNotIn("subtitles", page.sections.strip.attention)


class CloudSwitchUsesThePagesWebhook(Base):
    """Discord notifications while the PC is off: no dialog with a second webhook
    field; the switch sends to the Discord webhook row (ui/watchlist_tab.py)."""

    def fake(self, registered="https://old"):
        w = mock.Mock()
        w._cloud_webhook = registered
        w.switch_cloud.isChecked.return_value = True
        return w

    def settings(self, **values):
        import utils.config as cfg
        saved = copy.deepcopy(cfg.app_settings)
        self.addCleanup(lambda: (cfg.app_settings.clear(), cfg.app_settings.update(saved)))
        cfg.app_settings.update(values)

    def test_turning_it_on_without_a_webhook_asks_for_the_field(self):
        from ui import watchlist_tab as wt
        self.settings(discord_webhook="")
        w = self.fake()
        with mock.patch.object(wt.InfoBar, "warning") as warn:
            wt.WatchlistWidget._on_cloud_toggle(w, True)
        w.ask_webhook.assert_called_once_with()
        w.switch_cloud.setChecked.assert_called_once_with(False)       # stays off
        w._open_cloud_config.assert_not_called()
        self.assertIn("Discord webhook", warn.call_args.args[1])

    def test_editing_the_webhook_moves_an_active_registration(self):
        from ui import watchlist_tab as wt
        self.settings(cloud_notify_enabled=True, cloud_service_url="https://svc")
        w = self.fake()
        wt.WatchlistWidget.webhook_edited(w, " https://new ")
        w._connect_cloud.assert_called_once_with("https://svc", "https://new")
        for url in ("https://old", "", None):                          # same one, or emptied
            w = self.fake()
            wt.WatchlistWidget.webhook_edited(w, url)
            w._connect_cloud.assert_not_called()
        self.settings(cloud_notify_enabled=False)                      # off: nothing to move
        w = self.fake()
        wt.WatchlistWidget.webhook_edited(w, "https://new")
        w._connect_cloud.assert_not_called()

    def test_turning_it_off_stays_off_while_the_server_is_told(self):
        # The switch was set back on from the old setting while cloud_unsubscribe()
        # was still on its request: a pink track with the knob on the left.
        import utils.config as cfg
        from ui import watchlist_tab as wt
        self.settings(cloud_notify_enabled=True, cloud_subscriber_id="sid")
        w = self.fake()
        w._update_cloud_ui = lambda: wt.WatchlistWidget._update_cloud_ui(w)
        with mock.patch("threading.Thread") as thread, mock.patch.object(wt.InfoBar, "info"):
            wt.WatchlistWidget._on_cloud_toggle(w, False)
        thread.return_value.start.assert_called_once_with()          # the request, in the background
        self.assertFalse(cfg.app_settings["cloud_notify_enabled"])
        w.switch_cloud.setChecked.assert_called_once_with(False)

    def test_emptying_the_webhook_turns_cloud_notifications_off(self):
        from ui import watchlist_tab as wt
        self.settings(cloud_notify_enabled=True)
        w = self.fake()
        wt.WatchlistWidget.webhook_edited(w, "  ")
        w.switch_cloud.setChecked.assert_called_once_with(False)
        w._on_cloud_toggle.assert_called_once_with(False)
        self.settings(cloud_notify_enabled=False)                      # already off: nothing to do
        w = self.fake()
        w.switch_cloud.isChecked.return_value = False
        wt.WatchlistWidget.webhook_edited(w, "")
        w._on_cloud_toggle.assert_not_called()

    def test_a_missing_webhook_is_marked_and_the_switch_waits_for_one(self):
        from PyQt6.QtWidgets import QWidget
        from qfluentwidgets import SwitchButton
        from ui.downloader_tab import DownloaderWidget
        from ui.settings_tab import SettingsWidget
        self.settings(discord_webhook="", cloud_notify_enabled=False)
        p = mock.patch("ui.downloader_tab.save_config", lambda: None)
        p.start()
        self.addCleanup(p.stop)
        d = DownloaderWidget()
        self.addCleanup(d.deleteLater)
        d.txt_webhook.setText("")
        watchlist = mock.Mock()
        watchlist.cloud_card = QWidget()
        watchlist.switch_cloud = SwitchButton()
        page = SettingsWidget(d, watchlist)
        self.addCleanup(page.deleteLater)
        self.assertIn("notifications", page.sections.strip.attention)
        self.assertEqual("Missing", page.lbl_webhook_status.text())
        self.assertFalse(watchlist.switch_cloud.isEnabled())
        d.txt_webhook.setText("https://discord.com/api/webhooks/1/x")
        self.assertNotIn("notifications", page.sections.strip.attention)
        self.assertEqual("Set", page.lbl_webhook_status.text())
        self.assertTrue(watchlist.switch_cloud.isEnabled())
        watchlist.webhook_edited.assert_called_once_with("")          # startup: none left registered

    def test_the_dialogs_button_has_no_shortcut_mark(self):
        from ui.watchlist_tab import CloudSettingsDialog
        from PyQt6.QtWidgets import QWidget
        host = QWidget()
        self.addCleanup(host.deleteLater)
        dlg = CloudSettingsDialog(host)
        self.addCleanup(dlg.deleteLater)
        self.assertNotIn("&", dlg.yesButton.text().replace("&&", ""))


if __name__ == "__main__":
    unittest.main()
