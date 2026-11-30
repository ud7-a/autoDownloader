"""utils/sub_style.py and the player script that applies it (scripts/aed-subs.lua)."""
import os
import re
import shutil
import tempfile
import time
import unittest

from utils import sub_style

LUA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "assets", "mpvnet", "scripts", "aed-subs.lua")


class SubStyleTests(unittest.TestCase):
    def setUp(self):
        self.cfg = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.cfg, True)

    def test_values_are_checked(self):
        s = sub_style.clean({"custom": "yes", "scale": "999", "opacity": -5, "outline": "2.57",
                             "color": "#abcdef", "edge_color": "red", "look": "glow",
                             "font": "Bad, Font", "bold": "no", "unknown": 1})
        self.assertEqual((True, 200, 10, 2.6, "#ABCDEF"),
                         (s["custom"], s["scale"], s["opacity"], s["outline"], s["color"]))
        self.assertEqual(("#000000", "outline", "", False),               # bad ones: defaults
                         (s["edge_color"], s["look"], s["font"], s["bold"]))
        self.assertNotIn("unknown", s)
        self.assertEqual("Segoe UI Semibold", sub_style.clean({"font": " Segoe UI Semibold "})["font"])

    def test_saved_and_read_back_keeping_the_arabic_option(self):
        path = os.path.join(self.cfg, sub_style.SETTINGS_FILE)
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            f.write("arabic=no\njapanese=no\n# my note\nspacing=2.0\n")   # spacing: a removed option
        self.assertEqual(dict(sub_style.DEFAULTS, arabic=False, japanese=False), sub_style.read_settings(self.cfg))
        want = dict(sub_style.DEFAULTS, arabic=False, japanese=False, custom=True, font="Georgia", scale=120,
                    look="box", box_opacity=75)
        self.assertTrue(sub_style.write_settings(self.cfg, want))
        self.assertTrue(sub_style.write_settings(self.cfg, want))          # twice: no duplicate lines
        self.assertEqual(want, sub_style.read_settings(self.cfg))
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(1, text.count("arabic=no\n"))                     # saved once, not twice
        self.assertEqual(1, text.count("japanese=no\n"))
        self.assertIn("# my note\n", text)
        self.assertEqual(1, text.count("font=Georgia\n"))
        self.assertIn("custom=yes\n", text)
        self.assertNotIn("spacing=", text)                                 # dropped on save
        self.assertFalse(sub_style.write_settings("", want))

    def test_the_latest_episode_to_try_the_style_on(self):
        def video(rel, age):
            path = os.path.join(self.cfg, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path, "wb").close()
            t = time.time() - age
            os.utime(path, (t, t))
            return path
        self.assertIsNone(sub_style.latest_episode(self.cfg))
        site = video(os.path.join("animes", "A", "A Ep1.mp4"), 10)
        self.assertEqual(site, sub_style.latest_episode(self.cfg))
        old = video(os.path.join("animes", "B", "B Ep1.mkv"), 500)
        new = video(os.path.join("animes", "B", "B Ep2.mkv"), 100)
        self.assertEqual(new, sub_style.latest_episode(self.cfg))         # a torrent episode, newest
        self.assertNotEqual(old, sub_style.latest_episode(self.cfg))
        video(os.path.join("a", "b", "c", "d", "e", "deep.mkv"), 1)        # past the depth: not looked at
        self.assertEqual(new, sub_style.latest_episode(self.cfg))
        self.assertIsNone(sub_style.latest_episode(os.path.join(self.cfg, "missing")))

    def test_the_player_script_knows_every_option_and_default(self):
        with open(LUA, encoding="utf-8") as f:
            lua = f.read()
        block = re.search(r"local o = \{(.*?)\}", lua, re.DOTALL).group(1)
        found = dict(re.findall(r"(\w+)\s*=\s*([^,]+)", block))
        for key, default in sub_style.DEFAULTS.items():
            self.assertIn(key, found)
            value = found[key].strip()
            if isinstance(default, bool):
                self.assertEqual("true" if default else "false", value, key)
            elif isinstance(default, str):
                self.assertEqual(f'"{default}"', value, key)
            else:
                self.assertEqual(float(default), float(value), key)
        self.assertEqual("true", found["arabic"].strip())
        # Re-read for every video, so a change in the app reaches a running mpv.net.
        self.assertRegex(lua, r'register_event\("file-loaded", function\(\)\s*\n\s*options\.read_options')
        self.assertIn("sub-ass-style-overrides", lua)
        self.assertIn("PlayResY", lua)
        self.assertNotIn("Spacing=", lua)                                # letter spacing was removed
        # Japanese voices in dual-audio releases, as the file opens (japanese=no turns it off).
        self.assertEqual("true", found["japanese"].strip())
        self.assertRegex(lua, r'choose_audio\(\)\s*\n\s*choose\(\)')
        self.assertIn('mp.set_property_number("aid", first.id)', lua)
        conf = os.path.join(os.path.dirname(LUA), "..", "mpv.conf")
        with open(conf, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("\nalang=ja,jpn\n", text)
        # Arabic subtitle files that aren't UTF-8 (Windows Arabic) read correctly
        # instead of as Cyrillic; set by the script too, over mpv's own "auto" only.
        self.assertIn("\nsub-codepage=cp1256\n", text)
        self.assertRegex(lua, r'== "auto" then\s*\n\s*mp\.set_property\("sub-codepage", "cp1256"\)')


if __name__ == "__main__":
    unittest.main()
