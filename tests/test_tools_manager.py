"""utils/tools_manager.py: aria2c and UnRAR are only used when they match their
pinned SHA-256 -- installed, bundled or downloaded."""

import hashlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils import tools_manager as tm  # noqa: E402

GOOD = b"MZ the real tool " * 1000
BAD = b"MZ something else" * 1000
GOOD_SHA = hashlib.sha256(GOOD).hexdigest()


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class ToolsManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aed_tools_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bundle = os.path.join(self.tmp, "bundle")
        os.makedirs(self.bundle)
        self.dest = os.path.join(self.tmp, "app", "aria2c.exe")
        for p in (mock.patch.dict(tm.TOOLS, {"aria2c": ("aria2c.exe", "https://example.invalid/a.exe", GOOD_SHA)}),
                  mock.patch.object(tm, "_bundle_dir", return_value=self.bundle),
                  mock.patch.object(tm, "ARIA2C_PATH", self.dest)):
            p.start()
            self.addCleanup(p.stop)

    def write(self, path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)

    def test_bundled_copy_is_used_only_when_it_matches(self):
        self.write(os.path.join(self.bundle, "aria2c.exe"), GOOD)
        with mock.patch("urllib.request.urlopen") as net:
            self.assertTrue(tm.ensure_aria2c())
            net.assert_not_called()
        self.assertEqual(GOOD_SHA, tm.sha256(self.dest))
        self.write(os.path.join(self.bundle, "aria2c.exe"), BAD)                # a tampered bundle
        os.remove(self.dest)
        with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
            self.assertFalse(tm.ensure_aria2c())
        self.assertFalse(os.path.exists(self.dest))

    def test_a_tampered_download_is_refused_and_leaves_nothing(self):
        with mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: Response(BAD)):
            self.assertFalse(tm.ensure_aria2c())
        self.assertEqual([], os.listdir(os.path.dirname(self.dest)))          # no .part, no exe
        with mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: Response(GOOD)):
            self.assertTrue(tm.ensure_aria2c())
        self.assertEqual(GOOD_SHA, tm.sha256(self.dest))

    def test_a_certificate_error_retry_is_still_checked(self):
        calls = []

        def urlopen(*a, **k):
            calls.append(k.get("context"))
            if len(calls) == 1:
                raise OSError("SSL: CERTIFICATE_VERIFY_FAILED")
            return Response(BAD)                                              # unverified + wrong file
        with mock.patch("urllib.request.urlopen", side_effect=urlopen):
            self.assertFalse(tm.ensure_aria2c())
        self.assertEqual(2, len(calls))
        self.assertFalse(os.path.exists(self.dest))

    def test_alass_comes_out_of_its_checked_release_zip(self):
        """Not bundled: the official zip is downloaded, its fingerprint checked,
        and alass-cli.exe taken out of it -- kept only if that matches too."""
        import zipfile

        def zip_of(exe):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("alass-windows64/bin/alass-cli.exe", exe)
                z.writestr("alass-windows64/ffmpeg/bin/ffmpeg.exe", b"not needed")
            return buf.getvalue()
        good_zip, tampered_zip = zip_of(GOOD), zip_of(BAD)
        dest = os.path.join(self.tmp, "app", "alass-cli.exe")
        pins = (mock.patch.dict(tm.TOOLS, {"alass": ("alass-cli.exe", "https://example.invalid/a.zip", GOOD_SHA)}),
                mock.patch.object(tm, "ALASS_ZIP", (hashlib.sha256(good_zip).hexdigest(),
                                                    "alass-windows64/bin/alass-cli.exe")))
        for p in pins:
            p.start()
            self.addCleanup(p.stop)
        with mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: Response(tampered_zip)):
            self.assertFalse(tm.ensure_alass(dest))                             # the zip's pin fails
        self.assertEqual([], os.listdir(os.path.dirname(dest)))
        with mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: Response(good_zip)):
            self.assertTrue(tm.ensure_alass(dest))
        self.assertEqual(GOOD_SHA, tm.sha256(dest))
        self.assertEqual(["alass-cli.exe"], os.listdir(os.path.dirname(dest)))  # no zip, no ffmpeg
        with mock.patch.object(tm, "ALASS_ZIP", (hashlib.sha256(tampered_zip).hexdigest(),
                                                 "alass-windows64/bin/alass-cli.exe")):
            os.remove(dest)
            with mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: Response(tampered_zip)):
                self.assertFalse(tm.ensure_alass(dest))                         # zip fine, program not
        self.assertEqual([], os.listdir(os.path.dirname(dest)))

    def test_a_replaced_installed_copy_is_put_back(self):
        self.write(self.dest, BAD)                                             # swapped on disk
        self.write(os.path.join(self.bundle, "aria2c.exe"), GOOD)
        self.assertTrue(tm.ensure_aria2c())
        self.assertEqual(GOOD_SHA, tm.sha256(self.dest))


class HardeningTests(unittest.TestCase):
    def test_the_pins_are_the_bundled_tools(self):
        repo_tools = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
        for key, (name, _url, sha) in tm.TOOLS.items():
            path = os.path.join(repo_tools, name)
            if os.path.exists(path):
                self.assertEqual(sha, tm.sha256(path), name)

    def test_no_local_peer_discovery(self):
        from core import torrent_engine as te
        cmd = te.aria2_command("r.torrent", "C:/t")
        self.assertIn("--bt-enable-lpd=false", cmd)
        self.assertNotIn("--bt-enable-lpd=true", cmd)
        self.assertFalse(any(a.startswith("--enable-rpc") for a in cmd))      # no remote control

    def test_oversized_subtitle_zips_are_not_unpacked(self):
        import zipfile
        from utils import arabic_subs as subs

        def zipped(files):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                for name, data in files.items():
                    z.writestr(name, data)
            return buf.getvalue()
        small = "1\n00:00:01,000 --> 00:00:02,000\nمرحبا\n"
        self.assertEqual((small, ".srt"), subs.subtitle_from_zip(zipped({"ep.srt": small}), 1))
        # A "zip bomb": tiny compressed, huge unpacked.
        bomb = zipped({"ep.srt": "0" * (subs.SUBTITLE_MAX + 1)})
        self.assertLess(len(bomb), 100_000)
        self.assertIsNone(subs.subtitle_from_zip(bomb, 1))
        self.assertIsNone(subs.subtitle_from_zip(b"x" * (subs.ZIP_MAX + 1), 1))


if __name__ == "__main__":
    unittest.main()
