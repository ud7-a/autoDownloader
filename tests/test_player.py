"""Video Player: the bundled mpv.net config and scripts, skip openings and endings, and shortcuts on non-Latin keyboard layouts.

Run with: py -m unittest discover -s tests
"""

import json
import os
import shutil
import sys
import tempfile
import unittest

# The app's data, shortcut and mpv.net state folders point at a temp folder
# (tests/__init__.py) BEFORE any app module is imported. `discover -s tests`
# imports this file on its own, so the package is imported here explicitly.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")


class MpvnetTests(unittest.TestCase):
    """The Video Player tab's mpv.net helpers (utils/mpvnet.py)."""

    def setUp(self):
        from utils import mpvnet
        self.mpvnet = mpvnet
        self.cfg = tempfile.mkdtemp(prefix="aed_mpvcfg_")
        # mpv.net config copies land here; left behind, 2,449 of these folders
        # had piled up to 139 MB in %TEMP%.
        self.addCleanup(shutil.rmtree, self.cfg, True)

    def test_bundle_is_complete(self):
        base = self.mpvnet.bundle_dir()
        for name in self.mpvnet.BUNDLE_FILES:
            self.assertTrue(os.path.isfile(os.path.join(base, name)), name)
        shaders = self.mpvnet.bundled_shaders()
        self.assertIn("Anime4K_Upscale_CNN_x2_VL.glsl", shaders)
        # Every shader the bundled mpv.conf loads is actually shipped.
        with open(os.path.join(base, "mpv.conf"), encoding="utf-8") as f:
            conf = f.read()
        import re
        for ref in re.findall(r"~~/shaders/([^;\"]+\.glsl)", conf):
            self.assertIn(ref.lower(), [s.lower() for s in shaders], ref)
        self.assertNotIn(r"C:\Users", conf)

    def test_anime_folder_name(self):
        name = self.mpvnet.anime_folder_name
        self.assertEqual("animes", name(r"C:\Users\x\Desktop\animes"))
        self.assertEqual("my anime", name("C:\\Users\\x\\My Anime\\"))
        self.assertEqual("animes", name("D:\\"))
        self.assertEqual("animes", name(""))
        self.assertEqual("أنمي", name(r"C:\أنمي"))

    def test_render_points_profiles_at_download_folder(self):
        with open(os.path.join(self.mpvnet.bundle_dir(), "mpv.conf"), encoding="utf-8") as f:
            conf = f.read()
        self.assertEqual(conf, self.mpvnet.render_mpv_conf(conf, r"C:\x\animes"))
        out = self.mpvnet.render_mpv_conf(conf, r"C:\x\Anime-Downloads (1)")
        conds = [l for l in out.splitlines() if l.startswith("profile-cond=")]
        self.assertEqual(3, len(conds))
        for line in conds:
            # Lua pattern magic characters are escaped with %.
            self.assertIn(r'"[\\/]anime%-downloads %(1%)[\\/]"', line)
        self.assertNotIn("[\\\\/]animes[\\\\/]", out)

    def test_clean_winget_line(self):
        clean = self.mpvnet.clean_winget_line
        self.assertEqual("", clean("   -\r   \\\r   |"))
        self.assertEqual("Successfully installed", clean("  -\r  Successfully installed  "))
        self.assertEqual("██ 10 MB / 30 MB", clean("█ 5 MB / 30 MB\r██ 10 MB / 30 MB"))

    def test_apply_backs_up_only_what_changes(self):
        os.makedirs(os.path.join(self.cfg, "Shaders"))
        with open(os.path.join(self.cfg, "mpv.conf"), "w") as f:
            f.write("vo=gpu\n")
        with open(os.path.join(self.cfg, "Shaders", "mine.glsl"), "w") as f:
            f.write("// mine\n")
        self.assertFalse(self.mpvnet.shaders_applied(self.cfg))

        backup = self.mpvnet.apply_config(self.cfg, r"C:\x\animes")
        self.assertEqual(["mpv.conf"], os.listdir(backup))
        with open(os.path.join(backup, "mpv.conf")) as f:
            self.assertEqual("vo=gpu\n", f.read())
        # The user's own shader is left alone, the bundled ones and script-opts land.
        self.assertTrue(os.path.isfile(os.path.join(self.cfg, "Shaders", "mine.glsl")))
        self.assertTrue(os.path.isdir(os.path.join(self.cfg, "script-opts")))
        self.assertTrue(os.path.isfile(os.path.join(self.cfg, "scripts", "shader-toggle.lua")))
        # Smooth timing is global, so the guard that drops back to audio sync when
        # a profile is too heavy for the GPU (F3 stuttered on an RTX 3050) ships too.
        self.assertTrue(os.path.isfile(os.path.join(self.cfg, "scripts", "sync-guard.lua")))
        self.assertTrue(self.mpvnet.shaders_applied(self.cfg))

        # Re-applying the same thing has nothing to back up.
        self.assertIsNone(self.mpvnet.apply_config(self.cfg, r"C:\x\animes"))

    def test_shaders_applied_needs_conf_to_load_them(self):
        self.mpvnet.apply_config(self.cfg)
        with open(os.path.join(self.cfg, "mpv.conf"), "w") as f:
            f.write("vo=gpu-next\n")
        self.assertFalse(self.mpvnet.shaders_applied(self.cfg))

    def test_profiles_parsed_and_described(self):
        from ui.player_tab import SHADER_INFO, PROFILE_TITLES
        profiles = dict(self.mpvnet.bundled_profiles())
        # The former F3 "best" chain became the anime profile; anime-large swaps
        # its shaders for files taller than the screen.
        self.assertEqual(["anime", "anime-large", "series"], list(profiles))
        # Soft Restore UL (no over-sharpened outlines), no Thin, no SSimDownscaler
        # -- and no KrigBilateral: it painted colour fringes beside black line art.
        # The de-halo comes first: it moves the shifted red and blue pictures back on
        # the source frame, before Restore and Upscale sharpen the edges. Upscale VL, not UL: the same sharpness, and
        # UL (40 ms) dropped frames even with audio sync.
        self.assertEqual(["Anime_Chroma_Dehalo", "Anime4K_Clamp_Highlights", "Anime4K_Restore_CNN_Soft_UL",
                          "Anime4K_Upscale_CNN_x2_VL"], profiles["anime"])
        # 4K on a 1440p screen: Restore (no //!WHEN) ran on the 4K frame, 85 ms.
        self.assertEqual(["Anime_Chroma_Dehalo"], profiles["anime-large"])
        # Nothing shipped that no profile loads (shaders_applied checks them all).
        used = {s for stems in profiles.values() for s in stems}
        self.assertEqual(used, {os.path.splitext(s)[0] for s in self.mpvnet.bundled_shaders()})
        # Series: FSRCNNX 8 then a light sharpen. KrigBilateral and SSimDownscaler
        # scored worse on live action, and full-strength sharpening painted skin
        # like oil paint, so the bundled copy is turned down to 0.2.
        self.assertEqual(["FSRCNNX_x2_8-0-4-1", "adaptive-sharpen"], profiles["series"])
        with open(os.path.join(self.mpvnet.bundle_dir(), "Shaders", "adaptive-sharpen.glsl"),
                  encoding="utf-8") as f:
            self.assertRegex(f.read(), r"(?m)^#define curve_height\s+0\.2\b")
        for name, stems in profiles.items():
            self.assertIn(name, PROFILE_TITLES)
            for stem in stems:
                self.assertIn(stem, SHADER_INFO, f"{stem} has no friendly name in the tab")

    def test_two_profiles_one_per_key(self):
        """The former F3 "best" chain is the anime profile (F1); F3 is gone. Both
        profiles set the same options, so switching never leaks one into the other."""
        import re
        base = self.mpvnet.bundle_dir()
        with open(os.path.join(base, "mpv.conf"), encoding="utf-8") as f:
            conf = f.read()
        blocks = dict(re.findall(r"^\[([^\]]+)\]\n(.*?)(?=^\[|\Z)", conf, re.M | re.S))
        self.assertEqual(["anime", "anime-large", "series"], sorted(blocks))
        # anime-large rides on top of anime (same folder rule plus the size test)
        # and only swaps the shaders; profile-restore hands the anime chain back
        # when the next file is smaller.
        large = blocks.pop("anime-large")
        self.assertEqual({"profile-desc", "profile-cond", "profile-restore", "glsl-shaders"},
                         {line.split("=", 1)[0] for line in large.splitlines()
                          if "=" in line and not line.startswith("#")})
        self.assertIn("profile-restore=copy-equal\n", large)
        anime_cond = re.search(r"(?m)^profile-cond=(.*)$", blocks["anime"]).group(1)
        self.assertTrue(re.search(r"(?m)^profile-cond=(.*)$", large).group(1).startswith(anime_cond + " and "))

        def keys(block):
            return {line.split("=", 1)[0] for line in block.splitlines()
                    if "=" in line and not line.startswith("#")}
        anime = blocks["anime"]
        self.assertEqual(keys(anime), keys(blocks["series"]))
        # ewa_lanczos: high quality without the sharpening of its -sharp variant,
        # for chroma too (KrigBilateral fringed lines); downscaled in gamma light.
        for line in ("dscale=ewa_lanczos", "cscale=ewa_lanczos", "linear-downscaling=no"):
            self.assertIn(line + "\n", anime)
        # Even pacing (display sync + oversample, no invented frames) by default,
        # but the anime chain can't hold display sync on a mid-range GPU (~240
        # dropped frames in 30 s at 300 Hz), so anime sets audio sync and series
        # sets display sync back. Interpolation settings stay global.
        for key in ("video-sync=display-resample", "interpolation=yes", "tscale=oversample"):
            self.assertRegex(conf, rf"(?m)^{key}$")
        self.assertIn("video-sync=audio\n", anime)
        self.assertIn("video-sync=display-resample\n", blocks["series"])
        for name, block in blocks.items():
            self.assertNotRegex(block, r"(?m)^(interpolation|tscale)=", name)
        with open(os.path.join(base, "input.conf"), encoding="utf-8") as f:
            keys_conf = f.read()
        self.assertRegex(keys_conf, r"(?m)^F1\s+apply-profile anime\s")
        self.assertRegex(keys_conf, r"(?m)^F2\s+apply-profile series\s")
        # F3 bound to nothing, rather than left to mpv.net's own default.
        self.assertRegex(keys_conf, r"(?m)^F3\s+ignore\s*$")
        self.assertNotIn("anime-best", keys_conf + conf)

    def test_default_player_detection(self):
        is_mpv = self.mpvnet.is_mpvnet_progid
        self.assertTrue(is_mpv(r"Applications\mpvnet.exe"))      # picked via "Open with"
        self.assertTrue(is_mpv("mpv.net.mkv"))
        self.assertFalse(is_mpv("AppXqj98qxeaynz6dv4459ayz6bnqxbyaqcs"))
        self.assertFalse(is_mpv(""))

    def test_registration_must_point_at_the_installed_exe(self):
        from unittest import mock
        m = self.mpvnet
        new = r"C:\Users\x\AppData\Local\Programs\mpv.net\mpvnet.exe"
        with mock.patch("winreg.OpenKey"), mock.patch("winreg.QueryValueEx"), \
                mock.patch.object(m, "_registered_command",
                                  return_value=r'"C:\Program Files\mpv.net\mpvnet.exe" "%1"'):
            self.assertTrue(m.is_registered())            # types are there
            self.assertFalse(m.is_registered(new))        # but for an old install
        with mock.patch("winreg.OpenKey"), mock.patch("winreg.QueryValueEx"), \
                mock.patch.object(m, "_registered_command", return_value=f'"{new}" "%1"'):
            self.assertTrue(m.is_registered(new))
        with mock.patch("winreg.OpenKey", side_effect=OSError):   # the ".video"-only case
            self.assertFalse(m.is_registered(new))

    def test_open_videos_queues_the_session_in_mpvnet(self):
        from unittest import mock
        m = self.mpvnet
        a = os.path.join(self.cfg, "Show Ep5.mp4")
        b = os.path.join(self.cfg, "Show Ep6.mp4")
        for p in (a, b):
            open(p, "wb").close()
        with mock.patch.object(m, "find_mpvnet", return_value=(r"C:\mpv\mpvnet.exe", "7")), \
                mock.patch.object(m, "play_in_mpvnet_enabled", return_value=True), \
                mock.patch.object(m.subprocess, "Popen") as popen, \
                mock.patch.object(m.os, "startfile", create=True) as startfile:
            self.assertEqual("mpvnet", m.open_videos([a, b]))
            popen.assert_called_once()
            self.assertEqual([r"C:\mpv\mpvnet.exe", a, b], popen.call_args[0][0])
            startfile.assert_not_called()
        # Switch off, or mpv.net missing -> Windows' default player gets the first.
        for enabled, found in ((False, r"C:\mpv\mpvnet.exe"), (True, None)):
            with mock.patch.object(m, "find_mpvnet", return_value=(found, None)), \
                    mock.patch.object(m, "play_in_mpvnet_enabled", return_value=enabled), \
                    mock.patch.object(m.subprocess, "Popen") as popen, \
                    mock.patch.object(m.os, "startfile", create=True) as startfile:
                self.assertEqual("default", m.open_videos([a, b]))
                startfile.assert_called_once_with(a)
                popen.assert_not_called()

    def test_policy_cleanup_only_removes_ours(self):
        m = self.mpvnet
        script = m.build_disable_script()
        self.assertIn(f"-eq '{m.policy_xml_path()}'", script)
        self.assertNotIn("Remove-Item -Path $key", script)     # never the whole key
        self.assertEqual("'O''Neil'", m._ps("O'Neil"))

    def test_policy_xml(self):
        import xml.etree.ElementTree as ET
        root = ET.fromstring(self.mpvnet.build_policy_xml())
        rows = {a.get("Identifier"): a.get("ProgId") for a in root.iter("Association")}
        self.assertEqual({".mp4": "mpvnet.mp4", ".mkv": "mpvnet.mkv"}, rows)

    def test_enable_script(self):
        m = self.mpvnet
        exe = r"C:\Users\O'Neil\mpv.net\mpvnet.exe"          # a quote in the path
        with_reg = m.build_enable_script(exe, True)
        without = m.build_enable_script(exe, False)
        self.assertIn("--register-file-associations", with_reg)
        self.assertNotIn("--register-file-associations", without)
        self.assertIn("'C:\\Users\\O''Neil\\mpv.net\\mpvnet.exe'", with_reg)
        # Never recreate an existing policy key (that would wipe its other values).
        self.assertIn("if (-not (Test-Path $key)) { New-Item -Path $key", without)
        self.assertNotIn("New-Item -Path $key -Force", without)
        self.assertIn(m.POLICY_VALUE, without)

    def test_register_args_list_the_extensions(self):
        args = self.mpvnet.register_video_args().split()
        self.assertEqual(["--register-file-associations", "video"], args[:2])
        for ext in ("mp4", "mkv"):
            self.assertIn(ext, args[2:])          # no leading dots; mpv.net adds them
        self.assertFalse(any(a.startswith(".") for a in args))

    def test_describe_default(self):
        from ui.player_tab import describe_default
        self.assertEqual("ok", describe_default({".mp4": True, ".mkv": True})[0])
        state, text = describe_default({".mp4": False, ".mkv": True})
        self.assertEqual("partial", state)
        self.assertIn(".mp4", text)
        self.assertEqual("no", describe_default({".mp4": False, ".mkv": False})[0])

    def test_winget_command(self):
        cmd = self.mpvnet.winget_install_command("winget")
        self.assertEqual(["winget", "install", "--id", "mpv.net", "--exact"], cmd[:5])
        self.assertIn("--accept-source-agreements", cmd)
        cmd = self.mpvnet.winget_upgrade_command("winget")
        self.assertEqual(["winget", "upgrade", "--id", "mpv.net", "--exact"], cmd[:5])
        self.assertIn("--silent", cmd)

    def _release(self, body):
        class Response:
            def __init__(self):
                self._body = json.dumps(body).encode()

            def read(self):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False
        return lambda req, timeout=None: Response()

    def test_mpvnet_update_check(self):
        m = self.mpvnet
        self.assertEqual((7, 1, 2), m.version_tuple("v7.1.2.0"))
        self.assertEqual(m.version_tuple("7.1.2"), m.version_tuple("7.1.2.0"))
        stable = {"tag_name": "v7.2.0.0", "html_url": "https://x/v7.2.0.0", "prerelease": False}
        self.assertEqual(("7.2.0.0", "https://x/v7.2.0.0"),
                         m.latest_release(opener=self._release(stable)))
        with self.assertRaises(ValueError):          # a beta is never offered
            m.latest_release(opener=self._release({"tag_name": "v7.3-beta", "prerelease": True}))
        fetch = lambda: ("7.2.0.0", "https://x")    # noqa: E731
        self.assertEqual("newer", m.check_update("7.1.2.0", fetch)["status"])
        self.assertEqual("current", m.check_update("7.2.0.0", fetch)["status"])
        self.assertEqual("current", m.check_update("7.2", fetch)["status"])
        self.assertEqual("current", m.check_update("8.0.0.0", fetch)["status"])  # ahead (a beta)
        self.assertEqual("unknown", m.check_update(None, fetch)["status"])

    def test_file_version_reads_the_exe_resource(self):
        if sys.platform != "win32":
            self.skipTest("Windows only")
        self.assertRegex(self.mpvnet.file_version(sys.executable) or "", r"^\d+\.\d+\.\d+\.\d+$")
        self.assertIsNone(self.mpvnet.file_version(os.path.join(self.cfg, "missing.exe")))
        self.assertIsNone(self.mpvnet.file_version(None))

    def _player_tab(self, version="7.1.2.0"):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from unittest import mock
        from PyQt6.QtWidgets import QApplication
        type(self)._app = QApplication.instance() or QApplication([])   # alive for the run
        m = self.mpvnet
        state = {"version": version}
        exe = os.path.join(self.cfg, "mpvnet.exe")
        for p in (mock.patch.object(m, "find_mpvnet", side_effect=lambda: (exe, state["version"])),
                  mock.patch.object(m, "winget_path", return_value="winget"),
                  mock.patch.object(m, "default_player_status", return_value={".mp4": True,
                                                                              ".mkv": True}),
                  mock.patch.object(m, "policy_active", return_value=False),
                  mock.patch.object(m, "config_dir", return_value=self.cfg),
                  mock.patch("ui.player_tab.InfoBar")):
            p.start()
            self.addCleanup(p.stop)
        from ui.player_tab import PlayerWidget
        w = PlayerWidget()
        self.addCleanup(w.deleteLater)
        w.refresh_status()
        return w, state

    def test_a_quiet_weekly_check_for_a_newer_mpvnet(self):
        from unittest import mock
        from ui import player_tab
        from utils.config import app_settings
        w, _state = self._player_tab("7.1.1.0")
        saved = app_settings.get("mpvnet_update_checked")
        self.addCleanup(lambda: app_settings.__setitem__("mpvnet_update_checked", saved or 0))
        started, found = [], []
        w.update_found.connect(lambda latest, have: found.append((latest, have)))

        class FakeThread:
            def __init__(self, installed, parent=None):
                started.append(installed)
                self.done = mock.Mock()

            def start(self):
                pass

            def deleteLater(self):
                pass
        with mock.patch.object(player_tab, "UpdateCheckThread", FakeThread), \
                mock.patch.object(player_tab, "save_config"):
            app_settings["mpvnet_update_checked"] = 1000.0
            self.assertFalse(w.check_quietly(now=1000.0 + 3600))            # checked an hour ago
            self.assertTrue(w.check_quietly(now=1000.0 + 8 * 24 * 3600))    # a week later: yes
            self.assertEqual(["7.1.1.0"], started)
            self.assertFalse(w.check_quietly(now=1000.0 + 8 * 24 * 3600 + 5))   # one at a time
            w._on_quiet_check({"status": "current", "latest": "7.1.1.0", "installed": "7.1.1.0"})
            self.assertEqual([], found)                                      # up to date: silent
            w._quiet_thread = FakeThread("7.1.1.0")
            w._on_quiet_check({"status": "newer", "latest": "7.2.0.0", "installed": "7.1.1.0"})
        self.assertEqual([("7.2.0.0", "7.1.1.0")], found)
        self.assertEqual("7.2.0.0", w._update["latest"])                   # the Update button's data

    def test_skip_card_saves_what_the_player_does(self):
        from utils import skip_times
        w, _state = self._player_tab()
        boxes = w.skip_boxes
        self.assertEqual(["Ask (press K)", "Off"],
                         [boxes["opening"].currentText(), boxes["ending"].currentText()])
        # The skip script is put in place without applying (overwriting) the config.
        self.assertTrue(os.path.isfile(os.path.join(self.cfg, "scripts", "aed-skip.lua")))
        self.assertFalse(os.path.exists(os.path.join(self.cfg, "mpv.conf")))
        self.assertEqual("On", w.skip_pill.text())
        boxes["opening"].setCurrentIndex(2)            # Skip automatically
        boxes["ending"].setCurrentIndex(1)             # Ask
        self.assertEqual({"opening": "auto", "ending": "ask", "up_next": True},
                         skip_times.read_settings(self.cfg))
        boxes["opening"].setCurrentIndex(0)
        boxes["ending"].setCurrentIndex(0)
        self.assertEqual("On", w.skip_pill.text())                     # Next episode is still on
        self.assertTrue(w.switch_up_next.isChecked())
        w.switch_up_next.setChecked(False)
        self.assertEqual("Off", w.skip_pill.text())
        self.assertFalse(skip_times.read_settings(self.cfg)["up_next"])
        with open(os.path.join(self.cfg, skip_times.SETTINGS_FILE), encoding="utf-8") as f:
            self.assertIn("\nup_next=no\n", f.read())
        # Re-reading the tab shows what's saved.
        w.refresh_status()
        self.assertEqual("Off", boxes["opening"].currentText())
        self.assertFalse(w.switch_up_next.isChecked())

    def test_the_preview_sizes_fonts_like_libass(self):
        """libass takes an ASS font size as the line's height (ascent + descent),
        Qt as the em: the preview drew text ~15-25% bigger than mpv.net did."""
        self._player_tab()                                              # a QApplication
        from PyQt6.QtGui import QFontMetricsF
        from ui import sub_style_card
        for size in (24, 52, 90):
            m = QFontMetricsF(sub_style_card.libass_font("Arial", size))
            self.assertAlmostEqual(size, m.ascent() + m.descent(), delta=size * 0.05 + 1)
        self.assertEqual(26, sub_style_card.DIALOGUE_SIZE)               # the episodes' dialogue style
        from unittest import mock
        with mock.patch.object(sub_style_card, "has_family", lambda f: False):
            self.assertEqual("Arial", sub_style_card.own_font())         # what libass shows without Roboto

    def test_the_font_list_leaves_out_bitmap_fonts(self):
        """Windows' .fon fonts (Fixedsys, Terminal...) can't be opened by DirectWrite
        -- nor by mpv.net's subtitles -- and measuring them printed a warning each."""
        from unittest import mock
        self._player_tab()                                              # a QApplication
        from PyQt6.QtGui import QFontDatabase
        from ui import sub_style_card
        measured = []
        real = sub_style_card.QFontMetrics
        with mock.patch.object(QFontDatabase, "families", return_value=["Fixedsys", "Segoe UI", "@Vertical"]), \
                mock.patch.object(QFontDatabase, "isSmoothlyScalable", side_effect=lambda f: f != "Fixedsys"), \
                mock.patch.object(sub_style_card, "QFontMetrics",
                                  side_effect=lambda font: measured.append(font.family()) or real(font)), \
                mock.patch.object(sub_style_card, "_has_letters", return_value=True):   # no real fonts here
            fonts = sub_style_card.usable_fonts()
        self.assertEqual(["Segoe UI"], [f for f, _arabic, _name in fonts])
        self.assertEqual(["Segoe UI"], measured)                        # never even measured

    def test_subtitle_style_card_saves_what_the_player_applies(self):
        from unittest import mock
        from utils import sub_style
        w, _state = self._player_tab()
        sec = w.sub_style
        self.assertTrue(sec.pill.isHidden())                            # mpv.net there: nothing to flag
        # Arabic subtitles and Japanese audio: always on, not asked.
        self.assertFalse(hasattr(sec, "arabic") or hasattr(sec, "japanese"))
        self.assertTrue(sec.settings()["arabic"] and sec.settings()["japanese"])
        self.assertFalse(sec.font_list.isEnabled())
        self.assertTrue(sec.body.isHidden())                            # off: collapsed to the switch
        self.assertTrue(sec.install_note.isHidden())
        from ui.sub_style_card import FONT_ROLE
        self.assertEqual("", sec.font_list.currentItem().data(FONT_ROLE))     # each subtitle's own font
        sec.switch.setChecked(True)
        self.assertFalse(sec.body.isHidden())
        sec.load(dict(sec.settings(), font="Georgia"))                 # not installed here: listed anyway
        sec.size.setValue(130)
        sec.look.setCurrentItem("box")
        sec.box_opacity.setValue(75)
        self.assertTrue(sec.save())
        saved = sub_style.read_settings(self.cfg)
        self.assertEqual((True, "Georgia", 130, "box", 75),
                         (saved["custom"], saved["font"], saved["scale"], saved["look"], saved["box_opacity"]))
        # Saved on for the player script, even when an older file had them off.
        self.assertEqual((True, True), (saved["arabic"], saved["japanese"]))
        sub_style.write_settings(self.cfg, dict(sec.settings(), japanese=False))
        w.refresh_status()
        self.assertTrue(sub_style.read_settings(self.cfg)["japanese"])
        self.assertFalse(sec.status.isHidden())                         # confirms, even with the style off
        self.assertTrue(os.path.isfile(os.path.join(self.cfg, "scripts", "aed-subs.lua")))
        self.assertFalse(os.path.exists(os.path.join(self.cfg, "mpv.conf")))   # mpv.conf untouched
        self.assertIn("no Arabic letters", sec.arabic_note.text())
        # One slider for outline and shadow: each look keeps its own value.
        sec.look.setCurrentItem("outline")
        sec.thickness.setValue(40)
        sec.look.setCurrentItem("shadow")
        sec.thickness.setValue(15)
        sec.look.setCurrentItem("outline")
        self.assertEqual(40, sec.thickness.value())
        s = sec.settings()
        self.assertEqual((4.0, 1.5), (s["outline"], s["shadow"]))
        # Re-reading the tab shows what's saved; Reset keeps the switch.
        sec.save()
        w.refresh_status()
        self.assertEqual((130, "outline"), (sec.size.value(), sec.look.currentRouteKey()))
        sec.reset()
        self.assertEqual((True, 100, ""), (sec.settings()["custom"], sec.size.value(), sec.settings()["font"]))
        # Try in mpv.net: the newest download, with the style saved first.
        video = os.path.join(self.cfg, "dl", "Show", "Show Ep1.mkv")
        os.makedirs(os.path.dirname(video))
        open(video, "wb").close()
        with mock.patch("ui.sub_style_card.app_settings", {"download_dir": os.path.join(self.cfg, "dl")}), \
                mock.patch.object(self.mpvnet, "open_videos") as opened:
            self.assertEqual(video, sec.try_in_player())
        opened.assert_called_once_with([video])
        self.assertEqual(100, sub_style.read_settings(self.cfg)["scale"])     # Reset was saved first

    def test_the_page_scrolls_like_every_other_tab(self):
        """One eased animation per wheel turn (SmoothScrollArea). ScrollArea moves
        the page from a 60 fps timer, which looked jerky on a 300 Hz screen."""
        import re
        from qfluentwidgets import SmoothScrollArea
        w, _state = self._player_tab()
        self.assertIsInstance(w.scroll, SmoothScrollArea)
        ui = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui")
        for name in os.listdir(ui):
            if name.endswith(".py"):
                with open(os.path.join(ui, name), encoding="utf-8") as f:
                    self.assertIsNone(re.search(r"(?<![A-Za-z])ScrollArea\(", f.read()), name)

    def test_check_button_offers_a_newer_mpvnet(self):
        from ui import player_tab
        w, _state = self._player_tab()
        self.assertEqual("Check for updates", w.btn_recheck.text())
        self.assertFalse(w.btn_update.isVisibleTo(w))
        w._on_update_checked({"status": "newer", "latest": "7.2.0.0", "url": "https://x",
                              "installed": "7.1.2.0"})
        self.assertTrue(w.btn_update.isVisibleTo(w))
        self.assertEqual("Update to 7.2.0.0", w.btn_update.text())
        self.assertEqual("7.2.0.0 available", w.player_pill.text())
        self.assertIn("you have 7.1.2.0", w.lbl_install_line.text())
        w._on_update_checked({"status": "current", "latest": "7.2.0.0", "url": "https://x",
                              "installed": "7.2.0.0"})
        self.assertFalse(w.btn_update.isVisibleTo(w))
        player_tab.InfoBar.success.assert_called_once()
        w._on_update_checked({"error": "offline"})
        self.assertIn("offline", player_tab.InfoBar.warning.call_args[0][1])

    def test_update_result_is_reported(self):
        from ui import player_tab
        w, state = self._player_tab()
        newer = {"status": "newer", "latest": "7.2.0.0", "url": "https://x/rel",
                 "installed": "7.1.2.0"}
        # winget's catalog hasn't got it yet -> the GitHub download page instead.
        w._on_update_checked(dict(newer))
        w._on_update_done(self.mpvnet.WINGET_NO_UPGRADE)
        self.assertIn("doesn't offer 7.2.0.0 yet", player_tab.InfoBar.warning.call_args[0][1])
        self.assertTrue(w.btn_update.isVisibleTo(w))                # still on offer
        # Not a winget install.
        w._on_update_done(self.mpvnet.WINGET_NOT_FOUND)
        self.assertIn("wasn't installed with winget", player_tab.InfoBar.warning.call_args[0][1])
        # Updated: the version read back is the new one.
        state["version"] = "7.2.0.0"
        w._on_update_done(0)
        self.assertFalse(w.btn_update.isVisibleTo(w))
        self.assertIn("7.2.0.0", player_tab.InfoBar.success.call_args[0][1])
        self.assertEqual("Installed 7.2.0.0", w.player_pill.text())

    def test_update_waits_for_mpvnet_to_close(self):
        from unittest import mock
        from ui import player_tab
        w, _state = self._player_tab()
        w._on_update_checked({"status": "newer", "latest": "7.2.0.0", "url": "https://x",
                              "installed": "7.1.2.0"})
        with mock.patch.object(self.mpvnet, "is_running", return_value=True), \
                mock.patch.object(player_tab, "WingetInstallThread") as thread:
            w.update_mpvnet()
        thread.assert_not_called()
        self.assertEqual("Close mpv.net first", player_tab.InfoBar.warning.call_args[0][0])


class KeyLayoutTests(unittest.TestCase):
    """mpv names a letter key by what the active layout types: on an Arabic layout
    K arrives as "ن" and no shortcut fired. scripts/key-layouts.lua presses the
    Latin key instead. Run against mpv.net's own libmpv when it is installed."""

    def test_non_latin_keys_reach_the_latin_bindings(self):
        import ctypes
        import time
        from utils import intro_detect, mpvnet
        dll = intro_detect.find_libmpv()
        if not dll:
            self.skipTest("mpv.net is not installed")
        lib = intro_detect._load(dll)
        lib.mpv_get_property_string.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lib.mpv_get_property_string.restype = ctypes.c_void_p
        lib.mpv_free.argtypes = [ctypes.c_void_p]
        tmp = tempfile.mkdtemp(prefix="aed_keys_")
        self.addCleanup(shutil.rmtree, tmp, True)
        conf = os.path.join(tmp, "input.conf")
        with open(conf, "w", encoding="utf-8") as f:
            f.write("k set user-data/hit k\nCtrl+s set user-data/hit ctrl-s\n"
                    "S set user-data/hit S\n; set user-data/hit semicolon\n"
                    "ق set user-data/hit own\n")
        script = os.path.join(mpvnet.bundle_dir(), "scripts", "key-layouts.lua")
        h = lib.mpv_create()
        self.assertTrue(h)
        self.addCleanup(lib.mpv_terminate_destroy, h)
        # config=no and load-scripts=no: nothing of the user's mpv.net is read.
        for k, v in {"config": "no", "load-scripts": "no", "scripts": script, "idle": "yes",
                     "input-default-bindings": "yes", "input-conf": conf, "terminal": "no",
                     "vo": "null", "ao": "null"}.items():
            lib.mpv_set_option_string(h, k.encode(), v.encode("utf-8"))
        self.assertEqual(0, lib.mpv_initialize(h))

        def command(*args):
            arr = (ctypes.c_char_p * (len(args) + 1))(*[a.encode("utf-8") for a in args], None)
            lib.mpv_command(h, arr)

        def press(key):
            command("set", "user-data/hit", "-")
            command("keypress", key)
            deadline = time.monotonic() + 2
            value = "-"
            while value == "-" and time.monotonic() < deadline:
                lib.mpv_wait_event(h, 0.05)
                p = lib.mpv_get_property_string(h, b"user-data/hit")
                value = ctypes.string_at(p).decode("utf-8").strip('"') if p else None
                if p:
                    lib.mpv_free(p)
            return value

        deadline = time.monotonic() + 10                  # the script loads in parallel
        while press("ن") != "k" and time.monotonic() < deadline:
            pass
        self.assertEqual("k", press("ن"))                 # Arabic K
        self.assertEqual("ctrl-s", press("Ctrl+س"))       # with a modifier
        self.assertEqual("S", press("ٍ"))                 # Shift layer
        self.assertEqual("semicolon", press("ك"))         # a key that needs quoting
        self.assertEqual("k", press("л"))                 # Russian
        self.assertEqual("k", press("ל"))                 # Hebrew
        self.assertEqual("own", press("ق"))               # input.conf still wins


class ArabicSubtitleTests(unittest.TestCase):
    """scripts/aed-subs.lua: a torrent episode whose default subtitle is English
    (Erai-raws marks CR_English) plays with its Arabic track. Run against mpv.net's
    own libmpv when it is installed."""

    def selected_sub(self, scripts, folder_file=False):
        import ctypes
        import time
        from tests.test_torrent import make_mkv
        from utils import arabic_subs, intro_detect
        dll = intro_detect.find_libmpv()
        if not dll:
            self.skipTest("mpv.net is not installed")
        lib = intro_detect._load(dll)
        lib.mpv_get_property_string.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lib.mpv_get_property_string.restype = ctypes.c_void_p
        lib.mpv_free.argtypes = [ctypes.c_void_p]
        tmp = tempfile.mkdtemp(prefix="aed_subs_mpv_")
        self.addCleanup(shutil.rmtree, tmp, True)
        video = os.path.join(tmp, "Show Ep6.mkv")
        make_mkv(video, arabic=not folder_file)      # English track first, Arabic after
        if folder_file:                              # English only; Arabic in Subtitles/
            arabic_subs._write(arabic_subs.sidecar(video, ".srt"),
                               "1\n00:00:01,000 --> 00:00:03,000\n‫مرحبا‬\n")
        h = lib.mpv_create()
        self.addCleanup(lib.mpv_terminate_destroy, h)
        for k, v in {"config": "no", "load-scripts": "no", "scripts": scripts, "idle": "yes",
                     # The test file's silent audio keeps it open: with no stream
                     # mpv can play, it drops the file before a script sees it.
                     "terminal": "no", "vo": "null", "ao": "null", "vid": "no", "pause": "yes"}.items():
            lib.mpv_set_option_string(h, k.encode(), v.encode("utf-8"))
        self.assertEqual(0, lib.mpv_initialize(h))
        arr = (ctypes.c_char_p * 3)(b"loadfile", video.encode("utf-8"), None)
        lib.mpv_command(h, arr)

        def lang():
            p = lib.mpv_get_property_string(h, b"current-tracks/sub/lang")
            value = ctypes.string_at(p).decode("utf-8") if p else None
            if p:
                lib.mpv_free(p)
            return value
        deadline, seen = time.monotonic() + 10, None
        while time.monotonic() < deadline:
            lib.mpv_wait_event(h, 0.05)
            seen = lang()
            if seen in ("ara", "ar") or (seen and not scripts and time.monotonic() > deadline - 8):
                break
        return seen

    def test_the_file_in_the_subtitles_folder_is_loaded_and_chosen(self):
        from utils import mpvnet
        script = os.path.join(mpvnet.bundle_dir(), "scripts", mpvnet.SUBS_SCRIPT)
        self.assertEqual("ar", self.selected_sub(script, folder_file=True))
        self.assertEqual("eng", self.selected_sub("", folder_file=True))   # mpv alone doesn't look there

    def test_the_arabic_track_is_chosen_over_the_default(self):
        from utils import mpvnet
        script = os.path.join(mpvnet.bundle_dir(), "scripts", mpvnet.SUBS_SCRIPT)
        self.assertEqual("ara", self.selected_sub(script))
        self.assertEqual("eng", self.selected_sub(""))          # without it: mpv's default

    def test_installed_with_the_apps_scripts_and_bundled(self):
        from utils import mpvnet
        self.assertIn(mpvnet.SUBS_SCRIPT, mpvnet.APP_SCRIPTS)
        self.assertTrue(os.path.isfile(os.path.join(mpvnet.bundle_dir(), "scripts", mpvnet.SUBS_SCRIPT)))
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "tools", "build_release.py"), encoding="utf-8") as f:
            self.assertIn('"aed-subs.lua"', f.read())


class ShaderToggleBindingTests(unittest.TestCase):
    """Ctrl+1 must reach the Lua binding. Newer mpv renames shader-toggle.lua's
    client to "shader_toggle", so a "shader-toggle/toggle" binding silently died."""

    def test_input_conf_binds_the_name_the_script_registers(self):
        import re
        from utils import mpvnet
        base = mpvnet.bundle_dir()
        with open(os.path.join(base, "input.conf"), encoding="utf-8") as f:
            conf = f.read()
        with open(os.path.join(base, "scripts", "shader-toggle.lua"), encoding="utf-8") as f:
            lua = f.read()
        bound = re.search(r"^Ctrl\+1\s+script-binding\s+(\S+)", conf, re.M).group(1)
        self.assertNotIn("/", bound)
        self.assertIn(f'add_key_binding(nil, "{bound}"', lua)


class SkipTimesTests(unittest.TestCase):
    """Openings/endings found from the audio (utils/intro_detect.py), saved beside
    the episodes and offered by scripts/aed-skip.lua (utils/skip_times.py)."""

    RATE = 11025

    def setUp(self):
        import numpy as np
        from utils import intro_detect, skip_times
        self.np, self.d, self.st = np, intro_detect, skip_times
        self.tmp = tempfile.mkdtemp(prefix="aed_skiptest_")
        self.rng = np.random.default_rng(7)
        self.song = self.noise(90)          # the "opening": the same in every episode
        self.ending = self.noise(85)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def noise(self, seconds):
        return self.rng.standard_normal(int(seconds * self.RATE)).astype("float32") * 3000

    def episode(self, seconds, op_at=None, ed_at=None, dialogue=0.0, song_len=90):
        audio = self.noise(seconds)
        r = self.RATE
        if op_at is not None:
            song = self.song[:int(song_len * r)]
            seg = song + (self.noise(len(song) / r) * dialogue if dialogue else 0)
            audio[int(op_at * r):int(op_at * r) + len(seg)] = seg
        if ed_at is not None:
            audio[int(ed_at * r):int(ed_at * r) + len(self.ending)] = self.ending
        return audio

    def test_fingerprint_is_the_one_scipy_gave(self):
        try:
            from scipy.signal import stft
        except ImportError:
            self.skipTest("scipy isn't installed")
        for n in (self.RATE, self.RATE + 1, 4096 + 551 * 20, self.RATE * 70 + 123):
            x = self.noise(80)[:n]
            f, _t, z = stft(x, self.RATE, nperseg=4096, noverlap=4096 - 551, boundary=None)
            band = self.np.digitize(f, self.d._BANDS) - 1
            e = self.np.log(self.np.array([(abs(z[band == b]) ** 2).sum(0) for b in range(24)]) + 1e-6)
            want = self.np.vstack([e[1:] > e[:-1], self.np.diff(e, axis=1, prepend=e[:, :1]) > 0]).T
            got = self.d.fingerprint(x)
            self.assertEqual(want.shape, got.shape)
            self.assertGreater((want == got).mean(), 0.9999)     # rounding may flip a tie

    def test_openings_are_found_without_scipy(self):
        from unittest import mock
        # The installed app has none: this raised there, and no opening was ever found.
        gone = {m: None for m in ("scipy", "scipy.signal")}
        with mock.patch.dict(sys.modules, gone):
            self.assertEqual((0, 47), self.d.fingerprint(self.noise(0.5)).shape)
            a = self.d.fingerprint(self.episode(300, op_at=30))
            b = self.d.fingerprint(self.episode(300, op_at=75))
            self.assertIsNotNone(self.d.shared_segment(a, b))

    def test_shared_opening_found_where_each_episode_puts_it(self):
        a = self.d.fingerprint(self.episode(300, op_at=30))
        b = self.d.fingerprint(self.episode(300, op_at=75))
        length, start_a, start_b, _agree = self.d.shared_segment(a, b)
        self.assertAlmostEqual(90, length, delta=2)
        self.assertAlmostEqual(30, start_a, delta=1)
        self.assertAlmostEqual(75, start_b, delta=1)

    def test_opening_under_dialogue_still_found(self):
        a = self.d.fingerprint(self.episode(300, op_at=10, dialogue=0.5))
        b = self.d.fingerprint(self.episode(300, op_at=120, dialogue=0.5))
        found = self.d.shared_segment(a, b)
        self.assertIsNotNone(found)
        self.assertAlmostEqual(10, found[1], delta=1.5)
        self.assertAlmostEqual(120, found[2], delta=1.5)

    def test_nothing_shared_or_too_short_finds_nothing(self):
        a = self.d.fingerprint(self.episode(300))
        b = self.d.fingerprint(self.episode(300))
        self.assertIsNone(self.d.shared_segment(a, b))
        # 30 s in common is a recap jingle or a reused cue, not an opening.
        a = self.d.fingerprint(self.episode(300, op_at=20, song_len=30))
        b = self.d.fingerprint(self.episode(300, op_at=90, song_len=30))
        self.assertIsNone(self.d.shared_segment(a, b))

    def test_a_segment_needs_two_neighbours_to_agree(self):
        self.assertIsNone(self.d._confirmed([(30.0, 120.0)]))
        self.assertIsNone(self.d._confirmed([(30.0, 120.0), (60.0, 150.0)]))
        self.assertEqual([30.5, 120.5], self.d._confirmed([(30.0, 120.0), (31.0, 121.0)]))

    def make_folder(self, ops, seconds=400, ed=True):
        """Episodes "Show Ep<n>.mp4" (n from 1) with their audio kept in memory."""
        audio = {}
        for n, op_at in enumerate(ops, 1):
            path = os.path.join(self.tmp, f"Show Ep{n}.mp4")
            with open(path, "wb") as f:
                f.write(b"\0" * (1000 + n))          # distinct sizes
            audio[path] = self.episode(seconds, op_at=op_at,
                                       ed_at=(seconds - 100) if ed else None)
        calls = []

        def decoder(path, start, length):
            calls.append(path)
            a = audio[path]
            s = int((len(a) / self.RATE + start if start < 0 else start) * self.RATE)
            return a[max(0, s):max(0, s) + int(length * self.RATE)]
        return audio, decoder, calls

    def test_folder_detection_saves_times_and_reuses_them(self):
        audio, decoder, calls = self.make_folder([5, 40, 0, 70])
        found = self.d.detect_folder(self.tmp, decoder=decoder, duration=lambda p: 400.0)
        self.assertEqual(4, found)
        data = self.st.read_skip_file(self.tmp)
        eps = data["episodes"]
        for n, op_at in enumerate([5, 40, 0, 70], 1):
            entry = eps[f"Show Ep{n}.mp4"]
            self.assertAlmostEqual(op_at, entry["op"][0], delta=1.5)
            self.assertAlmostEqual(op_at + 90, entry["op"][1], delta=2.5)
            self.assertAlmostEqual(300, entry["ed"][0], delta=1.5)
            self.assertEqual("audio", entry["source"])
        self.assertEqual((4, 4), self.st.skip_counts(self.tmp))
        # Second visit: every file unchanged, nothing decoded again.
        calls.clear()
        self.assertEqual(4, self.d.detect_folder(self.tmp, decoder=decoder,
                                                 duration=lambda p: 400.0))
        self.assertEqual([], calls)
        # A replaced episode is done again (with its neighbours, to compare).
        ep2 = os.path.join(self.tmp, "Show Ep2.mp4")
        with open(ep2, "wb") as f:
            f.write(b"\0" * 5000)
        self.assertEqual((3, 4), self.st.skip_counts(self.tmp))
        calls.clear()
        self.d.detect_folder(self.tmp, decoder=decoder, duration=lambda p: 400.0)
        self.assertIn(ep2, calls)
        self.assertEqual((4, 4), self.st.skip_counts(self.tmp))

    def test_fewer_than_three_episodes_or_no_mpvnet_saves_nothing(self):
        from unittest import mock
        _audio, decoder, _calls = self.make_folder([5, 40])
        self.assertEqual(-1, self.d.detect_folder(self.tmp, decoder=decoder))
        self.make_folder([5, 40, 0])
        with mock.patch.object(self.d, "find_libmpv", return_value=""):
            self.assertEqual(-1, self.d.detect_folder(self.tmp))
        # Not saved as "nothing found": it's tried again once mpv.net is there.
        self.assertFalse(os.path.exists(os.path.join(self.tmp, self.st.SKIP_FILE)))

    def test_an_episode_that_fails_to_decode_is_tried_again_later(self):
        _audio, decoder, _calls = self.make_folder([5, 40, 0, 70])
        bad = os.path.join(self.tmp, "Show Ep4.mp4")

        def flaky(path, start, length):
            if path == bad:
                raise self.d.DecodeError("broken file")
            return decoder(path, start, length)
        self.d.detect_folder(self.tmp, decoder=flaky, duration=lambda p: 400.0)
        eps = self.st.read_skip_file(self.tmp)["episodes"]
        self.assertNotIn("Show Ep4.mp4", eps)
        self.assertEqual(3, len(eps))

    def test_player_settings_round_trip(self):
        self.assertEqual({"opening": "ask", "ending": "off", "up_next": True},
                         self.st.read_settings(self.tmp))
        self.assertTrue(self.st.write_settings(self.tmp, "auto", "ask"))
        self.assertEqual({"opening": "auto", "ending": "ask", "up_next": True},
                         self.st.read_settings(self.tmp))
        self.assertTrue(self.st.write_settings(self.tmp, "auto", "ask", up_next=False))
        self.assertFalse(self.st.read_settings(self.tmp)["up_next"])
        self.assertFalse(self.st.write_settings(self.tmp, "sometimes", "ask"))
        with open(os.path.join(self.tmp, self.st.SETTINGS_FILE), "a", encoding="utf-8") as f:
            f.write("ending=loud\n")                  # a bad hand edit is ignored
        self.assertEqual("ask", self.st.read_settings(self.tmp)["ending"])

    def test_queue_runs_each_folder_once(self):
        import threading
        from unittest import mock
        done, seen = threading.Event(), []
        other = os.path.join(self.tmp, "Another Show")     # removed with self.tmp
        os.makedirs(other)
        gate = threading.Event()

        def fake(folder, force=False, should_stop=None):
            gate.wait(5)
            seen.append((folder, force))
            if len(seen) == 2:
                done.set()
        with mock.patch.object(self.d, "detect_folder", side_effect=fake):
            self.assertTrue(self.st.queue_folder(self.tmp))
            self.assertTrue(self.st.queue_folder(other))
            self.assertTrue(self.st.queue_folder(other, force=True))   # merged, now forced
            self.assertFalse(self.st.queue_folder(os.path.join(self.tmp, "missing")))
            gate.set()
            self.assertTrue(done.wait(10))
        self.assertEqual([(self.tmp, False), (other, True)], seen)

    def test_player_script_is_bundled_with_its_settings_and_key(self):
        import re
        from utils import mpvnet
        base = mpvnet.bundle_dir()
        with open(os.path.join(base, "scripts", mpvnet.SKIP_SCRIPT), encoding="utf-8") as f:
            lua = f.read()
        # read_options' name is the settings file the Video Player tab writes.
        name = re.search(r'read_options\(o, "([^"]+)"\)', lua).group(1)
        self.assertEqual(os.path.join("script-opts", name + ".conf"), self.st.SETTINGS_FILE)
        for key in ("opening", "ending"):
            self.assertRegex(lua, rf'{key} = "{self.st.DEFAULTS[key]}"')
        self.assertIn(self.st.SKIP_FILE, lua)
        # K belongs to the script (forced, so it beats input.conf) while "Skip" is
        # on screen, and to "ignore" otherwise -- unbound, mpv.net's own K opened
        # input.conf when pressed after the prompt.
        key = re.search(r'local KEY = "([^"]+)"', lua).group(1)
        self.assertIn("add_forced_key_binding(KEY", lua)
        with open(os.path.join(base, "input.conf"), encoding="utf-8") as f:
            self.assertRegex(f.read(), rf"(?m)^{re.escape(key)}\s+ignore\s*$")
        # The text shows for 10 s; K stays bound for the whole song (only clear()
        # unbinds it, and the timed hide only removes the overlay).
        self.assertIn("prompt_seconds = 10", lua)
        # Seek bar: the opening and ending as chapters, keeping a release's own
        # named chapters (only empty / "Chapter 1"-style ones are replaced).
        self.assertIn('mp.set_property_native("chapter-list", list)', lua)
        self.assertRegex(lua, r'if not generic\(c\.title\) then return end')
        # Next episode: on by default (up_next=no in the same file turns it off).
        # Plain text like "Skip opening", in place of "Skip ending": K plays the
        # next episode, taken only while it's offered; the ending's own K prompt
        # stands aside for it.
        self.assertIn("up_next = true", lua)
        self.assertIn('local NEXT_TEXT = "Play next episode  ▸  K"', lua)
        self.assertIn('add_forced_key_binding(KEY, "aed-next-play", play_next)', lua)
        self.assertIn('remove_key_binding("aed-next-play")', lua)
        self.assertRegex(lua, r'seg\.kind == "ed" and next_state == "shown" then')
        self.assertIn('if prompt and prompt.kind == "ed" then clear() end', lua)
        self.assertIn("next_text_until = t + o.prompt_seconds", lua)
        for gone in ('"ENTER"', '"ESC"', "overlay-add", "subprocess"):
            self.assertNotIn(gone, lua)                 # no card, no picture
        timed = re.search(r"elseif text_until and t >= text_until then(.*?)\n\s*end", lua, re.S)
        self.assertIsNotNone(timed)
        self.assertIn("overlay:remove()", timed.group(1))
        self.assertNotIn("remove_key_binding", timed.group(1))
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "tools", "build_release.py"), encoding="utf-8") as f:
            self.assertIn('"aed-skip.lua"', f.read())


if __name__ == "__main__":
    unittest.main(verbosity=2)
