"""Releases and updates: what the build ships, the installed app's imports, release notes and the in-app updater.

Run with: py -m unittest discover -s tests
"""

import os
import sys
import tempfile
import time
import unittest

# The app's data, shortcut and mpv.net state folders point at a temp folder
# (tests/__init__.py) BEFORE any app module is imported. `discover -s tests`
# imports this file on its own, so the package is imported here explicitly.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")


class ShippedImportTests(unittest.TestCase):
    """The installed app only has what requirements.txt installs. Importing anything
    else -- the cloud service's code pulled in httpx and the Postgres driver -- works
    from source on a developer machine and kills the shipped app."""

    CLIENT = ["main.py", "aed_watcher.pyw", "ui", "core", "utils"]
    # requirements.txt distribution name -> the module name it is imported as
    DIST_TO_MODULE = {"pyqt6": "PyQt6", "pyqt6-fluent-widgets": "qfluentwidgets",
                      "selenium": "selenium", "websocket-client": "websocket",
                      "py7zr": "py7zr", "rarfile": "rarfile", "pillow": "PIL",
                      "scipy": "scipy", "psutil": "psutil", "numpy": "numpy"}

    def client_files(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for entry in self.CLIENT:
            path = os.path.join(root, entry)
            if os.path.isfile(path):
                yield path
            else:
                for dirpath, _dirs, files in os.walk(path):
                    for name in files:
                        if name.endswith(".py"):
                            yield os.path.join(dirpath, name)

    def imports(self, path):
        import ast
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read(), filename=path)
        for node in ast.walk(tree):                 # inside functions too
            if isinstance(node, ast.Import):
                for alias in node.names:
                    yield node.lineno, alias.name.split(".")[0]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                yield node.lineno, node.module.split(".")[0]

    def test_desktop_app_never_imports_the_cloud_service(self):
        offenders = [f"{os.path.basename(p)}:{line}" for p in self.client_files()
                     for line, mod in self.imports(p) if mod == "service"]
        self.assertEqual(offenders, [])

    def test_nothing_left_out_of_the_build_is_imported(self):
        # Works from source, fails installed: scipy did, in utils/intro_detect.py.
        from tools.build_release import APP_FLAGS
        left_out = {APP_FLAGS[i + 1] for i, flag in enumerate(APP_FLAGS) if flag == "--exclude-module"}
        self.assertIn("scipy", left_out)
        # Its one import is expected to fail there, and falls back (utils/fast_start.py).
        offenders = [f"{os.path.basename(p)}:{line} imports {mod}" for p in self.client_files()
                     for line, mod in self.imports(p)
                     if mod in left_out and os.path.basename(p) != "fast_start.py"]
        self.assertEqual([], offenders)

    def test_every_import_is_stdlib_local_or_a_declared_requirement(self):
        import re
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        declared = set()
        with open(os.path.join(root, "requirements.txt"), encoding="utf-8") as f:
            for line in f:
                name = re.split(r"[=<>\[ #;]", line.strip(), maxsplit=1)[0].lower()
                if name in self.DIST_TO_MODULE:
                    declared.add(self.DIST_TO_MODULE[name])
        local = {"ui", "core", "utils", "main", "tools"}
        # Bundled only into the sandbox update test's build, imported under
        # `except ImportError` (core/updater.py): never in a release, on purpose.
        test_build_only = {"aed_update_test"}
        missing = []
        for p in self.client_files():
            for line, mod in self.imports(p):
                if (mod in sys.stdlib_module_names or mod in local or mod in declared
                        or mod in test_build_only):
                    continue
                missing.append(f"{os.path.relpath(p, root)}:{line} imports {mod!r}")
        self.assertEqual(missing, [], "not installed in the release build")


class UpdaterTests(unittest.TestCase):
    """core/updater.py: which release is offered, and the download that must
    never hang, run a damaged file, or install over the real app from source."""

    RELEASE = {"tag_name": "v5.0.1", "assets": [
        {"name": "AutoDownloader_Portable.zip", "browser_download_url": "https://x/p.zip",
         "size": 9, "digest": "sha256:" + "0" * 64},
        {"name": "AutoDownloader_Setup.exe", "browser_download_url": "https://x/s.exe",
         "size": 11, "digest": "sha256:" + "AB" * 32},
    ]}

    def setUp(self):
        from core import updater
        self.up = updater
        self.tmp = tempfile.mkdtemp(prefix="aed_up_")
        import shutil
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_only_a_strictly_newer_release_counts(self):
        newer = self.up.is_newer
        self.assertTrue(newer("v5.0.1", "5.0.0"))
        self.assertTrue(newer("v5.1", "5.0.9"))
        self.assertTrue(newer("release-v5.0.1", "5.0.0"))     # was read as 0.0.0
        self.assertFalse(newer("v4.9.0", "4.9"))               # same version, was offered
        self.assertFalse(newer("v5.0", "5.0.0"))
        self.assertFalse(newer("v4.9.1", "5.0.0"))             # never a downgrade
        self.assertFalse(newer("", "5.0.0"))
        self.assertTrue(newer("v5.0.1", "5"))

    def test_the_setup_asset_with_its_size_and_checksum(self):
        info = self.up.update_info(self.RELEASE, current="5.0.0")
        self.assertEqual({"version": "5.0.1", "url": "https://x/s.exe", "size": 11,
                          "sha256": "ab" * 32, "notes": "", "page": ""}, info)
        page = "https://github.com/ud7-a/autoDownloader/releases/tag/v5.0.1"
        info = self.up.update_info({**self.RELEASE, "body": "### New", "html_url": page}, current="5.0.0")
        self.assertEqual(("### New", page), (info["notes"], info["page"]))
        for bad in ("https://evil.com/github.com/", 'https://github.com/"><a href="x', None):
            self.assertEqual("", self.up.update_info({**self.RELEASE, "html_url": bad}, current="5.0.0")["page"])
        self.assertIsNone(self.up.update_info(self.RELEASE, current="5.0.1"))
        no_setup = {"tag_name": "v5.0.1", "assets": self.RELEASE["assets"][:1]}
        self.assertIsNone(self.up.update_info(no_setup, current="5.0.0"))
        no_digest = {"tag_name": "v5.0.1", "assets": [{"name": "AutoDownloader_Setup.exe",
                                                       "browser_download_url": "https://x/s.exe"}]}
        self.assertEqual("", self.up.update_info(no_digest, current="5.0.0")["sha256"])

    def _signals(self):
        from core.signals import signals
        got = []
        signals.update_available.connect(lambda info: got.append(("available", info)))
        signals.update_check_result.connect(lambda level, msg: got.append((level, msg)))
        self.addCleanup(signals.update_available.disconnect)
        self.addCleanup(signals.update_check_result.disconnect)
        return got

    def test_a_copy_run_from_source_never_offers_to_install(self):
        from unittest import mock
        got = self._signals()
        with mock.patch.object(self.up, "fetch_latest") as fetch:
            self.assertFalse(self.up.updates_enabled())        # tests: not frozen, isolated
            self.assertIsNone(self.up.check_for_updates(manual=False))
            self.assertIsNone(self.up.check_for_updates(manual=True))
            fetch.assert_not_called()
        self.assertEqual(["info"], [g[0] for g in got])          # only the manual one says so

    def test_check_offers_reports_up_to_date_or_the_error(self):
        from unittest import mock
        got = self._signals()
        with mock.patch.object(self.up, "updates_enabled", return_value=True):
            with mock.patch.object(self.up, "APP_VERSION", "5.0.1"), \
                    mock.patch.object(self.up, "fetch_latest", return_value=self.RELEASE):
                self.assertIsNone(self.up.check_for_updates(manual=True))
            self.assertEqual(("success", "You're up to date (version 5.0.1)."), got[-1])
            with mock.patch.object(self.up, "APP_VERSION", "5.0.0"), \
                    mock.patch.object(self.up, "fetch_latest", return_value=self.RELEASE):
                self.assertEqual("5.0.1", self.up.check_for_updates(manual=False)["version"])
            self.assertEqual("available", got[-1][0])
            with mock.patch.object(self.up, "fetch_latest", side_effect=OSError("offline")):
                self.assertIsNone(self.up.check_for_updates(manual=True))
            self.assertEqual("error", got[-1][0])
            self.assertIn("offline", got[-1][1])

    def test_check_emits_what_to_install(self):
        from unittest import mock
        got = self._signals()
        info = {"version": "5.0.1", "url": "https://x/s.exe", "size": 11, "sha256": "ab" * 32}
        with mock.patch.object(self.up, "updates_enabled", return_value=True), \
                mock.patch.object(self.up, "fetch_latest", return_value=self.RELEASE), \
                mock.patch.object(self.up, "update_info", return_value=dict(info)):
            self.up.check_for_updates(manual=True)
        self.assertEqual([("available", {**info, "manual": True})], got)
        got.clear()
        with mock.patch.object(self.up, "updates_enabled", return_value=True), \
                mock.patch.object(self.up, "fetch_latest", return_value={"tag_name": "v1.0.0"}):
            self.up.check_for_updates(manual=True)
        self.assertEqual("success", got[0][0])                  # "You're up to date"

    def test_a_release_without_a_checksum_is_never_installed(self):
        from unittest import mock
        got = self._signals()
        release = {"tag_name": "v5.0.1", "assets": [{"name": "AutoDownloader_Setup.exe",
                                                     "browser_download_url": "https://x/s.exe"}]}
        with mock.patch.object(self.up, "updates_enabled", return_value=True), \
                mock.patch.object(self.up, "APP_VERSION", "5.0.0"), \
                mock.patch.object(self.up, "fetch_latest", return_value=release):
            self.assertIsNone(self.up.check_for_updates(manual=False))
            self.assertEqual([], got)                            # not nagged at every start
            self.assertIsNone(self.up.check_for_updates(manual=True))
        self.assertEqual("error", got[0][0])
        self.assertIn("no checksum", got[0][1])
        opener = mock.Mock()
        with self.assertRaises(IOError):
            self.up.download({"url": "https://x/s.exe", "size": 1, "sha256": ""},
                             os.path.join(self.tmp, "s.exe"), opener=opener)
        opener.assert_not_called()

    def _opener(self, body, length=None, calls=None):
        class Response:
            def __init__(self):
                self.headers = {"Content-Length": str(len(body) if length is None else length)}
                self._data = body

            def read(self, n):
                chunk, self._data = self._data[:n], self._data[n:]
                return chunk

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def opener(req, timeout=None):
            if calls is not None:
                calls.append(timeout)
            return Response()
        return opener

    def test_download_is_checked_against_the_release(self):
        import hashlib
        from unittest import mock
        body = os.urandom(600_000)                               # a few chunks
        digest = hashlib.sha256(body).hexdigest()
        path = os.path.join(self.tmp, "setup.exe")
        seen, calls = [], []
        info = {"url": "https://x/s.exe", "size": len(body), "sha256": digest}
        with mock.patch.object(self.up, "log"):
            self.assertEqual(digest, self.up.download(info, path, progress=seen.append,
                                                      opener=self._opener(body, calls=calls)))
            self.assertEqual(self.up.READ_TIMEOUT, calls[0])     # a stall can't hang it
            self.assertEqual(100, seen[-1])
            with open(path, "rb") as f:
                self.assertEqual(body, f.read())

            os.remove(path)
            for bad, why in (({**info, "size": len(body) + 1}, "incomplete"),
                             ({**info, "sha256": "0" * 64}, "SHA-256")):
                with self.assertRaises(IOError) as cm:
                    self.up.download(bad, path, opener=self._opener(body))
                self.assertIn(why, str(cm.exception))
                self.assertFalse(os.path.exists(path))           # never under its own name

            with self.assertRaises(self.up.DownloadCancelled):
                self.up.download(info, path, cancelled=lambda: True, opener=self._opener(body))
            self.assertFalse(os.path.exists(path))

    def _breaking_opener(self, body, stop_at, ranges=True, asked=None):
        """A server whose connection breaks off after `stop_at` bytes of an answer."""
        def opener(req, timeout=None):
            start = int((req.get_header("Range") or "bytes=0-")[6:-1])
            if asked is not None:
                asked.append(start)
            start = start if ranges else 0
            response = self._opener(body[start:])(req)
            response.status = 206 if start else 200
            if start:
                response.headers["Content-Range"] = f"bytes {start}-{len(body) - 1}/{len(body)}"
            left, read = [stop_at], response.read

            def cut(n):
                if left[0] <= 0 and start + stop_at < len(body):
                    raise TimeoutError("timed out")
                chunk = read(min(n, left[0]))
                left[0] -= len(chunk)
                return chunk
            response.read = cut
            return response
        return opener

    def test_a_download_that_broke_off_goes_on_from_there(self):
        import hashlib
        body = os.urandom(900_000)
        info = {"url": "https://x/s.exe", "size": len(body), "sha256": hashlib.sha256(body).hexdigest()}
        for ranges, want in ((True, [0, 300_000, 600_000]), (False, None)):
            path, asked = os.path.join(self.tmp, f"setup{ranges}.exe"), []
            opener = self._breaking_opener(body, 300_000, ranges, asked)
            seen = []
            for _ in range(2):
                with self.assertRaises(TimeoutError):
                    self.up.download(info, path, opener=opener)
                self.assertFalse(os.path.exists(path))           # never a part under its name
            if want:
                self.up.download(info, path, progress=seen.append, opener=opener)
                self.assertEqual(want, asked)
                self.assertGreater(seen[0], 60)                  # the bar goes on too
            else:                                                # a server that starts again
                self.up.download(info, path, opener=self._breaking_opener(body, 10 ** 9, False))
            with open(path, "rb") as f:
                self.assertEqual(body, f.read())
            self.assertFalse(os.path.exists(path + self.up.PART))
        # A part that isn't this file's: found out, and not kept for the next time.
        self._write(path + self.up.PART, b"x" * 300_000)
        with self.assertRaises(self.up.WrongFile):
            self.up.download(info, path, opener=self._breaking_opener(body, 10 ** 9))
        self.assertFalse(os.path.exists(path + self.up.PART))

    def test_the_setup_runs_only_if_it_is_still_the_downloaded_file(self):
        import hashlib
        from unittest import mock
        path = os.path.join(self.tmp, "setup.exe")
        with open(path, "wb") as f:
            f.write(b"setup")
        digest = hashlib.sha256(b"setup").hexdigest()
        with mock.patch.object(self.up.subprocess, "Popen") as popen, \
                mock.patch.object(self.up, "log"):
            app = os.path.join(self.up.DEFAULT_APP_DIR, "App", "AutoDownloader.exe")
            with mock.patch.object(self.up.sys, "executable", app):
                self.assertEqual((True, ""), self.up.launch_setup(path, digest))
                # Run from its own folder: the inherited app folder couldn't be replaced.
                popen.assert_called_once_with([path, "--silent"], close_fds=True, cwd=self.tmp)
                self.up.launch_setup(path, digest, open_after=False)
                self.assertEqual([path, "--silent", "--no-open"], popen.call_args[0][0])
            # A portable copy: its own folder, not a second copy in the default one.
            with mock.patch.object(self.up.sys, "executable", os.path.join(self.tmp, "AutoDownloader.exe")):
                self.up.launch_setup(path, digest)
            self.assertEqual([path, "--silent", "--dir", self.tmp], popen.call_args[0][0])
            popen.reset_mock()
            self.assertFalse(self.up.launch_setup(path, "")[0])
            ok, why = self.up.launch_setup(path, "0" * 64)       # swapped after the download
            self.assertFalse(ok)
            self.assertIn("changed", why)
            popen.assert_not_called()
            popen.side_effect = OSError("blocked by policy")
            self.assertEqual((False, "blocked by policy"), self.up.launch_setup(path, digest))

    def _setup_folder(self, name, body=b"setup"):
        path = os.path.join(self.tmp, name, "AutoDownloader_Setup.exe")
        os.makedirs(os.path.dirname(path))
        self._write(path, body)
        return path

    @staticmethod
    def _write(path, body=b"setup"):
        with open(path, "wb") as f:
            f.write(body)

    def test_the_download_thread_gets_the_setup_ready(self):
        import hashlib
        from unittest import mock
        sha = hashlib.sha256(b"setup").hexdigest()
        info = {"url": "https://x/s.exe", "size": 5, "sha256": sha}

        def run(**patches):
            thread, got = self.up.UpdateDownloaderThread(info), []
            thread.ready.connect(lambda p: got.append(("ready", p)))
            thread.error.connect(lambda m: got.append(("error", m)))
            thread.cancelled.connect(lambda: got.append(("cancelled",)))
            with mock.patch.object(self.up, "log"), \
                    mock.patch.object(self.up.tempfile, "tempdir", self.tmp), \
                    mock.patch.object(self.up, "RETRIES", ()), \
                    mock.patch.object(self.up, "download", **patches) as download, \
                    mock.patch.object(self.up.subprocess, "Popen") as popen:
                thread.run()
            popen.assert_not_called()                            # only when the user says so
            return got, download

        got, _ = run(side_effect=IOError("access denied"))
        self.assertEqual([("error", "access denied")], got)
        got, _ = run(side_effect=self.up.DownloadCancelled())
        self.assertEqual([("cancelled",)], got)
        self.assertEqual([], os.listdir(self.tmp))               # nothing left behind

        cut_off = self._setup_folder(f"aed_update_{sha[:16]}_a", b"set")
        got, _ = run(side_effect=lambda info, path, **kw: self._write(path) or sha)
        self.assertEqual("ready", got[0][0])
        self.assertFalse(os.path.exists(cut_off))                # half a download isn't used
        again, download = run(return_value=sha)
        self.assertEqual(got, again)                             # put off, then found again
        download.assert_not_called()

    def _download_thread(self, answers):
        """Run the thread over download()s that end as in `answers`: an exception to
        raise after some bytes were written, or None for a finished one."""
        import hashlib
        from unittest import mock
        info = {"url": "https://x/s.exe", "size": 50, "sha256": hashlib.sha256(b"setup").hexdigest()}
        thread, got, answers = self.up.UpdateDownloaderThread(info), [], iter(answers)
        for name in ("ready", "error", "cut"):
            getattr(thread, name).connect(lambda v, n=name: got.append((n, v)))
        thread.cancelled.connect(lambda: got.append(("cancelled", "")))

        def download(info, path, progress, **kw):
            wrote, error = next(answers)
            if wrote:
                progress(1)
            with open(path + self.up.PART, "ab") as f:
                f.write(b"." * wrote)
            if error:
                raise error
            return "digest"
        with mock.patch.object(self.up, "log"), mock.patch.object(self.up, "RETRIES", (0, 0)), \
                mock.patch.object(self.up.tempfile, "tempdir", self.tmp), \
                mock.patch.object(self.up, "download", side_effect=download) as calls:
            thread.run()
        return got, calls.call_count

    def test_the_thread_goes_on_by_itself(self):
        lost = ConnectionError("connection lost")
        # It goes on for as long as it takes, and says when it waits.
        got, calls = self._download_thread([(9, lost)] * 5 + [(5, None)])
        self.assertEqual(("ready", 6), (got[-1][0], calls))
        self.assertEqual([("cut", True), ("cut", False)] * 5, got[:-1])
        folder = os.path.dirname(got[-1][1])
        got, calls = self._download_thread([(0, lost)] * 9 + [(0, self.up.DownloadCancelled())])
        self.assertEqual((("cancelled", ""), 10), (got[-1], calls))
        self.assertEqual([os.path.basename(folder)], os.listdir(self.tmp))
        # Trouble that doesn't pass by itself is said at once, and what is there is kept.
        got, calls = self._download_thread([(0, OSError(28, "No space left on device"))])
        self.assertEqual(([("error", "The disk with your temporary files is full.")], 1), (got, calls))
        self.assertEqual([os.path.basename(folder)], os.listdir(self.tmp))
        # The next start finds that part. Closing the app keeps it as well.
        got, calls = self._download_thread([(1, self.up.DownloadCancelled())])
        self.assertEqual(([("cancelled", "")], 1), (got, calls))
        self.assertEqual(51, os.path.getsize(os.path.join(folder, self.up.SETUP_NAME + self.up.PART)))
        got, calls = self._download_thread([(0, self.up.WrongFile("SHA-256 differs"))])
        self.assertEqual(("error", 1), (got[0][0], calls))       # no use trying again

    def _setup_thread(self, says, code=None, stop=False):
        """Run SetupThread against a setup that writes `says` into its status file."""
        import threading
        from unittest import mock
        path = os.path.join(self.tmp, "AutoDownloader_Setup.exe")
        self._write(path)
        thread, got = self.up.SetupThread(path, self.up.sha256_of(path), "9.9.9"), []
        thread.step.connect(lambda v: got.append(("step", v)))
        thread.started_setup.connect(lambda: got.append(("close now", "")))
        thread.error.connect(lambda v: got.append(("error", v)))
        status = os.path.join(self.tmp, "status.txt")

        def play():
            for text in says:
                self._write(status, text.encode())
                time.sleep(0.45)
            if stop:
                stopped.append(True)
        stopped = []
        process = mock.Mock(returncode=code, poll=lambda: code)
        player = threading.Thread(target=play)

        def popen(args, **kw):
            self.assertEqual(["--status", status], args[-2:])
            player.start()
            return process
        with mock.patch.object(self.up, "log"), mock.patch.object(self.up, "APP_DIR", self.tmp), \
                mock.patch.object(self.up, "SETUP_SECONDS", 2), \
                mock.patch.object(thread, "isInterruptionRequested", lambda: bool(stopped)), \
                mock.patch.object(self.up.subprocess, "Popen", side_effect=popen):
            thread.run()
        player.join()
        return got, os.path.exists(status)

    def test_the_app_stays_open_until_the_new_version_is_prepared(self):
        got, there = self._setup_thread(["copying", "testing", "ready"])
        self.assertEqual([("step", "copying"), ("step", "testing"), ("close now", "")], got)
        self.assertTrue(there)
        got, there = self._setup_thread(["copying", "failed: the new version closed"])
        self.assertEqual(("error", "the new version closed"), got[-1])
        self.assertFalse(there)
        # Without its file the setup changes nothing: too slow, stopped, or the app closed.
        got, there = self._setup_thread(["copying"])
        self.assertEqual(("error", "the installer didn't answer"), got[-1])
        self.assertFalse(there)
        got, there = self._setup_thread(["copying"], code=5)
        self.assertEqual([("error", "the installer stopped (code 5)")], got[-1:])
        got, there = self._setup_thread(["copying"], stop=True)
        self.assertEqual(([("step", "copying")], False), (got, there))

    def test_an_update_that_failed_is_said_once_and_not_offered_again(self):
        import json
        from unittest import mock
        import utils.config as cfg
        tried, result = (os.path.join(self.tmp, n) for n in (self.up.TRIED, self.up.RESULT))

        def attempt(version="5.0.1", age=0, **ended):
            self.up._note_attempt(version)
            if age:
                os.utime(tried, (time.time() - age,) * 2)
            if ended:
                self._write(result, json.dumps(ended).encode())
            elif os.path.exists(result):
                os.utime(result, (time.time() - age - 99,) * 2)      # an earlier update's
        with mock.patch.object(self.up, "APP_DIR", self.tmp), mock.patch.object(self.up, "log"), \
                mock.patch.object(self.up, "APP_VERSION", "5.0.0"), \
                mock.patch.object(self.up, "updates_enabled", return_value=True), \
                mock.patch.object(cfg, "save_config") as save, \
                mock.patch.object(self.up, "fetch_latest", return_value=self.RELEASE), \
                mock.patch.dict(self.up.app_settings, {"failed_update": "", "skipped_update": ""}):
            self.assertIsNone(self.up.last_attempt())                # never updated
            attempt("5.0.0", ok=True)
            self.assertIsNone(self.up.last_attempt())                # it worked
            attempt(ok=False, cancelled=True, reason="x")
            self.assertIsNone(self.up.last_attempt())
            attempt(age=60)
            self.assertIsNone(self.up.last_attempt())                # may still be at work
            attempt(age=3600)
            self.assertIn("interrupted", self.up.last_attempt()["reason"])

            attempt(ok=False, reason="its files are in use by another program", bad=False)
            self.assertFalse(self.up.settle_attempt()["bad"])        # not the version's fault
            self.assertIsNotNone(self.up.check_for_updates(manual=False))
            save.assert_not_called()
            attempt(ok=False, reason="the new version closed as soon as it started", bad=True)
            self.assertEqual("5.0.1", self.up.settle_attempt()["version"])
            save.assert_called_once()
            self.assertIsNone(self.up.settle_attempt())              # once
            self.assertIsNone(self.up.check_for_updates(manual=False))
            self.assertIsNotNone(self.up.check_for_updates(manual=True))
            newer = {**self.RELEASE, "tag_name": "v5.0.2"}
            with mock.patch.object(self.up, "fetch_latest", return_value=newer):
                self.assertIsNotNone(self.up.check_for_updates(manual=False))

    def test_old_update_downloads_are_cleaned_up(self):
        from unittest import mock
        for name in ("aed_update_abc", f"aed_update_{'a' * 16}_x", f"aed_update_{'b' * 16}_x", "unrelated"):
            self._setup_folder(name)
        with mock.patch.object(self.up, "log"):
            self.assertEqual(2, self.up.remove_old_downloads(self.tmp, keep="b" * 64))
            self.assertEqual([f"aed_update_{'b' * 16}_x", "unrelated"], sorted(os.listdir(self.tmp)))
            self.assertEqual(1, self.up.remove_old_downloads(self.tmp))
        self.assertEqual(["unrelated"], os.listdir(self.tmp))

    def test_a_failed_check_keeps_the_download(self):
        from unittest import mock
        with mock.patch.object(self.up, "updates_enabled", return_value=True), \
                mock.patch.object(self.up, "APP_VERSION", "5.0.0"), \
                mock.patch.object(self.up, "log"), \
                mock.patch.object(self.up, "remove_old_downloads") as remove:
            with mock.patch.object(self.up, "fetch_latest", side_effect=OSError("offline")):
                self.up.check_for_updates_silently()
            remove.assert_not_called()
            with mock.patch.object(self.up, "fetch_latest", return_value=self.RELEASE):
                self.up.check_for_updates_silently()
            remove.assert_called_once_with(keep="ab" * 32)

    def test_a_skipped_version_is_offered_only_when_asked(self):
        from unittest import mock
        got = self._signals()
        with mock.patch.object(self.up, "updates_enabled", return_value=True), \
                mock.patch.object(self.up, "APP_VERSION", "5.0.0"), \
                mock.patch.object(self.up, "log"), \
                mock.patch.object(self.up, "fetch_latest", return_value=self.RELEASE), \
                mock.patch.dict(self.up.app_settings, {"skipped_update": "5.0.1"}):
            self.assertIsNone(self.up.check_for_updates(manual=False))
            self.assertEqual([], got)
            self.assertIsNotNone(self.up.check_for_updates(manual=True))
            self.up.app_settings["skipped_update"] = "5.0.0.9"       # the next one is offered
            self.assertIsNotNone(self.up.check_for_updates(manual=False))

    def test_installing_once_the_app_has_closed(self):
        from unittest import mock
        with mock.patch.object(self.up, "launch_setup", return_value=(True, "")) as launch, \
                mock.patch.object(self.up, "log"), \
                mock.patch.object(self.up, "_windows_is_ending", return_value=True) as ending, \
                mock.patch.object(self.up, "_on_exit", None):
            self.assertFalse(self.up.install_on_exit())
            self.up.install_when_closed("s.exe", "ab")
            self.assertFalse(self.up.install_on_exit())              # Windows shuts down: not now
            launch.assert_not_called()
            ending.return_value = False
            self.assertTrue(self.up.install_on_exit())
            launch.assert_called_once_with("s.exe", "ab", open_after=False, version="")
            self.up.install_when_closed(None, None)                  # changed their mind
            self.assertFalse(self.up.install_on_exit())

    def test_shipped_builds_only_ever_update_from_github(self):
        """Only the sandbox test build (an extra aed_update_test module) can name
        another release URL; nothing a shipped build reads at runtime can."""
        import importlib
        import types
        from unittest import mock
        github = "https://api.github.com/repos/ud7-a/autoDownloader/releases/latest"
        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        try:
            with mock.patch.dict(os.environ, {"AED_UPDATE_API_URL": "http://127.0.0.1:1/x"}):
                self.assertEqual(github, importlib.reload(self.up).API_URL)
            hook = types.ModuleType("aed_update_test")
            hook.API_URL = "http://127.0.0.1:8765/release.json"
            with mock.patch.dict(sys.modules, {"aed_update_test": hook}):
                self.assertEqual(hook.API_URL, importlib.reload(self.up).API_URL)
        finally:
            importlib.reload(self.up)
        self.assertEqual(github, self.up.API_URL)
        self.assertFalse(os.path.exists(os.path.join(repo, "aed_update_test.py")))
        with open(os.path.join(repo, "tools", "build_release.py"), encoding="utf-8") as f:
            self.assertNotIn("aed_update_test", f.read())

    def test_the_installer_leaves_defender_on(self):
        import installer
        with open(installer.__file__, encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("MpPreference", text)
        self.assertNotIn("RunAs", text)

    def test_installer_paths_are_escaped_for_powershell(self):
        import installer
        filled = installer.fill_template("$a = '{launcher_exe}'\n$b = '{dest_dir}'",
                                         {"launcher_exe": r"C:\Users\O'Brien\setup.exe",
                                          "dest_dir": r"C:\Auto Episodes Downloader\App"})
        self.assertEqual("$a = 'C:\\Users\\O''Brien\\setup.exe'\n"
                         "$b = 'C:\\Auto Episodes Downloader\\App'", filled)
        with open(installer.__file__, encoding="utf-8") as f:
            self.assertIn('encoding="utf-8-sig"', f.read())       # PowerShell 5.1 reads it as UTF-8


class UpdateOfferTests(unittest.TestCase):
    """AppWindow's side: downloaded in the background, installed when the user said,
    and what the sidebar's button and its panel show meanwhile."""
    INFO = {"version": "9.9.0", "url": "https://x/s.exe", "size": 5, "sha256": "ab" * 32,
            "notes": "", "page": "", "manual": False}

    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from types import SimpleNamespace
        from unittest import mock
        from PyQt6.QtWidgets import QApplication
        from core import updater
        from ui.app_window import AppWindow
        type(self)._app = QApplication.instance() or QApplication([])
        self.mock, self.updater = mock, updater
        self.thread = mock.Mock()
        self.panel = mock.Mock()
        self.panel.isVisible.return_value = False
        self.panel.show_state.side_effect = lambda _said: self.panel.isVisible.configure_mock(return_value=True)
        self.win = win = SimpleNamespace(
            _update_busy=False, _update_info=None, _update_path="", _update_percent=0, _update_when="",
            _update_cut=False, _update_said="", _update_facts={}, _update_panel=self.panel,
            update_button=mock.Mock(), update_thread=None, _countdown=None, _download_running=False,
            queue=SimpleNamespace(running=None, items=[]),
            downloader_interface=SimpleNamespace(engine_busy=lambda: False),
            isVisible=lambda: True, isMinimized=lambda: False, _dialog_open=lambda: False,
            _toast=mock.Mock(), _later=mock.Mock(), close=mock.Mock(), show_whats_new=mock.Mock())
        for name in ("_downloads_going", "_on_update_found", "_update_progress", "_on_update_cut", "_update_state",
                     "_update_thread_ended", "_on_update_ready", "_update_choice", "_update_after_downloads",
                     "_close_for_update", "_setup_failed", "_download_failed", "_forget_update", "_refresh_update",
                     "_update_panel_closed", "_show_update_check_result", "_on_update_not_installed",
                     "_update_didnt_work", "_check_for_updates", "check_for_updates_now"):
            setattr(win, name, getattr(AppWindow, name).__get__(win))
        for target, name, new in ((updater, "UpdateDownloaderThread", mock.Mock(return_value=self.thread)),
                                  (updater, "SetupThread", mock.Mock()), (updater, "check_for_updates", mock.Mock()),
                                  (updater, "log", mock.Mock()), (updater, "_on_exit", None),
                                  (updater, "settle_attempt", mock.Mock(return_value=None))):
            patch = mock.patch.object(target, name, new)
            patch.start()
            self.addCleanup(patch.stop)

    def ready(self, choice="", **info):
        self.win._on_update_found({**self.INFO, **info})
        self.win._on_update_ready("s.exe")
        self.win._update_thread_ended(self.thread)
        if choice:
            self.win._update_choice(choice)

    def shown(self):
        """The title of what the panel shows."""
        return self.panel.show_state.call_args[0][0]["title"]

    def test_downloaded_quietly_then_the_button_says_so(self):
        self.win._on_update_found(dict(self.INFO))
        self.thread.start.assert_called_once()
        self.win._on_update_found(dict(self.INFO))                   # a second check: one download
        self.thread.start.assert_called_once()
        self.win._update_progress(40)
        self.assertEqual(("down", "9.9.0", 40), self.win.update_button.show_state.call_args[0])
        self.win._on_update_ready("s.exe")
        self.assertEqual("ready", self.win.update_button.show_state.call_args[0][0])
        self.panel.show_state.assert_not_called()                    # nothing opens by itself
        self.updater.SetupThread.assert_not_called()
        self.win.check_for_updates_now()                             # the button: no new check
        self.assertEqual("Version 9.9 is ready", self.shown())
        self.updater.check_for_updates.assert_not_called()
        self.win.check_for_updates_now()                             # again: closed
        self.panel.dismiss.assert_called_once()

    def test_checking(self):
        self.win.check_for_updates_now()
        self.assertEqual("Checking for updates", self.shown())
        self.win._show_update_check_result("success", "You're up to date.")
        self.assertEqual("You're up to date", self.shown())
        self.panel.isVisible.return_value = False
        self.win._update_panel_closed()                              # read: the next click checks again
        self.assertEqual("", self.win._update_state())
        self.win.check_for_updates_now()
        self.panel.isVisible.return_value = False                    # closed before the answer
        self.panel.show_state.reset_mock()
        self.win._show_update_check_result("error", "x")
        self.panel.show_state.assert_not_called()
        self.assertEqual("", self.win._update_state())

    def test_a_lost_connection(self):
        self.win._on_update_found(dict(self.INFO))
        self.win._update_progress(62)
        self.win._on_update_cut(True)
        self.win.check_for_updates_now()
        self.assertEqual("Connection lost", self.shown())
        self.win._update_choice("resume")
        self.thread.go_on.assert_called_once()
        self.win._on_update_cut(False)
        self.assertEqual("Downloading 9.9", self.shown())

    def test_restart_now(self):
        self.ready("now")
        self.updater.SetupThread.assert_called_once_with("s.exe", "ab" * 32, "9.9.0")
        self.assertEqual("Preparing 9.9", self.shown())
        with self.mock.patch("ui.app_window.QApplication") as qapp:
            self.win._close_for_update()
        self.win.close.assert_called_once()                          # a normal close, not os._exit
        qapp.instance.return_value.quit.assert_called_once()

    def test_a_download_started_while_the_setup_prepares(self):
        self.ready("now")
        self.win._download_running = True
        with self.mock.patch.object(self.updater, "call_off") as off:
            self.win._close_for_update()
        off.assert_called_once()
        self.win.close.assert_not_called()
        self.assertEqual("after", self.win._update_state())
        self.win._download_running = False
        self.win._update_after_downloads()                           # then it is prepared again
        self.assertEqual(2, self.updater.SetupThread.call_count)

    def test_running_downloads_are_never_cut_off(self):
        self.win._download_running = True
        self.ready()
        self.assertEqual("busy", self.win._update_state())
        self.win._update_choice("idle")
        self.assertEqual("after", self.win._update_state())
        self.updater.SetupThread.assert_not_called()
        self.win._download_running, self.win.queue.items = False, ["next"]
        self.win._update_after_downloads()                           # one still waits its turn
        self.updater.SetupThread.assert_not_called()
        self.win.queue.items, self.win._countdown = [], object()
        self.win._update_after_downloads()                           # the PC shuts down first
        self.updater.SetupThread.assert_not_called()
        self.win._countdown = None
        self.win._update_after_downloads()
        self.updater.SetupThread.assert_called_once()

    def test_when_the_app_is_closed(self):
        self.win._download_running = True
        self.ready("close")
        self.assertEqual(("s.exe", "ab" * 32, "9.9.0"), self.updater._on_exit)
        self.assertEqual("wait_busy", self.win._update_state())
        self.win._download_running = False
        self.win._update_after_downloads()                           # not before that
        self.assertEqual("wait", self.win._update_state())
        self.updater.SetupThread.assert_not_called()
        self.win._update_choice("now")                               # changed their mind
        self.updater.SetupThread.assert_called_once()
        self.assertIsNone(self.updater._on_exit)

    def test_skip(self):
        import utils.config as cfg
        with self.mock.patch.dict(cfg.app_settings), self.mock.patch.object(cfg, "save_config") as save:
            self.ready("skip")
            self.assertEqual("9.9.0", cfg.app_settings["skipped_update"])
            save.assert_called_once()
        self.assertEqual(("", ""), (self.win._update_path, self.win._update_state()))
        self.win._update_after_downloads()
        self.updater.SetupThread.assert_not_called()

    def test_a_failed_download_is_said_only_to_someone_who_asked(self):
        for manual in (False, True):
            self.panel.show_state.reset_mock()
            self.win._on_update_found({**self.INFO, "manual": manual})
            self.win._download_failed("The disk is full.")
            self.win._update_thread_ended(self.thread)
            self.assertEqual(manual, self.panel.show_state.called)
        self.assertEqual("Couldn't download 9.9", self.shown())

    def test_an_update_that_didnt_work(self):
        self.ready("now")
        self.win._setup_failed("Couldn't start the installer: blocked")
        self.assertEqual("9.9 wasn't installed", self.shown())
        self.assertEqual((False, "", "fail"), (self.win._update_busy, self.win._update_path, self.win._update_state()))
        self.win._update_choice("why")
        self.assertIn("blocked", self.panel.show_state.call_args[0][0]["text"])
        self.win._update_choice("check")                             # Try again
        self.assertEqual("check", self.win._update_state())
        # Told at the next start: once nothing else is open.
        self.win._update_said = ""
        failure = {"version": "9.9.0", "reason": "it closed", "bad": True}
        self.win._dialog_open = lambda: True
        self.win._on_update_not_installed(failure)
        self.win._later.assert_called_once()
        self.assertEqual("", self.win._update_state())
        self.win._dialog_open = lambda: False
        self.win._on_update_not_installed(failure)
        self.assertEqual("9.9 didn't open on this PC", self.shown())

    def test_an_older_thread_ending_late(self):
        self.win.update_thread = newer = self.mock.Mock()
        self.win._update_thread_ended(self.thread)
        self.assertIs(newer, self.win.update_thread)


class UpdatePanelTests(unittest.TestCase):

    NOTES = "### 🎧 Small thing\n- Detail.\n\n### 📰 News\n<!-- page: 2 the big thing -->\n- Detail.\n\n" \
            "### 📺 More\n<!-- page: 1 The first -->\n"

    def test_the_main_changes(self):
        from ui.update_panel import main_changes
        self.assertEqual(["The first", "The big thing"], main_changes(self.NOTES))
        self.assertEqual(["A", "B"], main_changes("### a\n- x\n### b\n- y"))          # none has a page
        self.assertEqual(5, len(main_changes("".join(f"### f{i}\n- x\n" for i in range(9)))))
        self.assertEqual([], main_changes(None))
        self.assertEqual([], main_changes("**Full Changelog**: https://github.com/x"))

    def test_versions(self):
        from ui.update_panel import short
        self.assertEqual(["5.3", "5.3.1", "5.0", "5.10", ""], [short(v) for v in ("5.3.0", "5.3.1", "5.0.0", "5.10", "")])

    def test_the_panel(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6 import sip
        from PyQt6.QtCore import QPoint, Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QApplication, QWidget
        from ui import update_panel as up
        type(self)._app = QApplication.instance() or QApplication([])
        host = QWidget()
        host.resize(1100, 800)
        host.navigationInterface = QWidget(host)
        host.navigationInterface.setFixedSize(48, 800)
        button, page = up.UpdateButton(host.navigationInterface), QWidget(host)
        page.setGeometry(600, 0, 400, 400)
        self.addCleanup(lambda: sip.isdeleted(host) or sip.delete(host))
        panel = up.UpdatePanel(host, button)
        self.addCleanup(lambda: sip.isdeleted(panel) or panel.dismiss())
        picked, closed = [], []
        panel.picked.connect(picked.append)
        panel.closed.connect(lambda: closed.append(True))
        host.show()
        facts = {"version": "9.9.0", "have": "5.2.0", "size": 100 * up.MB, "notes": self.NOTES, "page": "https://x"}
        for state in ("ready", "busy", "after", "wait", "wait_busy", "prep", "down", "cut", "check", "ok", "fail",
                      "error", "source"):
            said = up.say(state, **facts)
            self.assertTrue(said["title"], state)
            panel.show_state(said)
            self.assertEqual({c for _t, c, _p in said["buttons"]} | {c for _t, c in said["links"]}, set(panel.buttons))
            self.assertTrue(host.rect().contains(panel.geometry()) and panel.height() > 60, state)
            for choice, b in list(panel.buttons.items()):
                b.click()
                self.assertEqual(choice, picked.pop())
        panel.show_state(up.say("cut", percent=10, **facts))
        kept = panel.buttons["resume"]
        panel.show_state(up.say("cut", percent=11, **facts))                 # a new number, the same buttons
        self.assertIs(kept, panel.buttons["resume"])
        self.assertIn("11%", panel.text.text())
        QTest.mouseClick(panel, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
        self.assertTrue(panel.isVisible())
        QTest.mouseClick(page, Qt.MouseButton.LeftButton)                    # elsewhere: closed
        self.assertEqual((False, [True]), (panel.isVisible(), closed))
        panel.show_state(up.say("ok", **facts))
        QTest.keyClick(page, Qt.Key.Key_Escape)
        self.assertFalse(panel.isVisible())
        panel.show_state(up.say("ok", **facts))
        QTest.mousePress(button, Qt.MouseButton.LeftButton)                  # the button closes it itself
        self.assertTrue(panel.isVisible())
        for state in ("ready", "fail", "down", "cut", ""):                   # paints
            button.show_state(state, "9.9.0", 40)
            button.grab()


class ReleaseNotesTests(unittest.TestCase):
    """CHANGELOG.md's section for a version is the GitHub release's text
    (tools/release_notes.py, used by publish.py and the Release workflow)."""

    LOG = ("# Changelog\n\nIntro.\n\n## Unreleased\n\n### New\n- Library tab\n\n"
           "## 4.9.1 — 2026-09-30\n\n- Older fix\n")

    def setUp(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "tools"))
        import release_notes
        self.rn = release_notes

    def test_stamp_turns_unreleased_into_the_version(self):
        from datetime import date
        out = self.rn.stamp(self.LOG, "4.10.0", today=date(2026, 10, 11))
        self.assertIn("## Unreleased\n\n## 4.10.0 — 2026-10-11\n\n### New\n- Library tab", out)
        self.assertEqual(out, self.rn.stamp(out, "4.10.0"))          # once only
        self.assertEqual("### New\n- Library tab\n", self.rn.notes_for(out, "4.10.0"))
        self.assertEqual("", self.rn.notes_for(out, "4.11.0"))       # new Unreleased is empty

    def test_notes_for_a_version_or_unreleased(self):
        self.assertEqual("- Older fix\n", self.rn.notes_for(self.LOG, "4.9.1"))
        self.assertEqual("- Older fix\n", self.rn.notes_for(self.LOG, "v4.9.1".lstrip("v")))
        self.assertEqual("### New\n- Library tab\n", self.rn.notes_for(self.LOG, "4.10.0"))
        self.assertNotIn("4.9.10", self.rn.notes_for(self.LOG, "4.9.10"))   # no prefix match
        empty = "# Changelog\n\n## Unreleased\n\n## 4.9.1\n\n- x\n"
        self.assertEqual(empty, self.rn.stamp(empty, "4.10.0"))       # nothing to stamp

    def test_the_shipped_changelog_parses(self):
        with open(self.rn.CHANGELOG, encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(any(t.lower() == "unreleased" for t, _b in self.rn._sections(text)))


class ReleaseBundleTests(unittest.TestCase):
    """What an update ships: the release build bundles only the files the app reads
    at run time. Whole "assets" and "tools" folders shipped the build scripts in
    tools/ to every user, plus any stray local file."""

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def _build_release(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "build_release_for_test", os.path.join(self.ROOT, "tools", "build_release.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def _bundled(self, br):
        """Every repo file the bundle data expands to, as repo paths."""
        out = []
        for src, _dest in br.BUNDLE_DATA:
            path = os.path.join(self.ROOT, src)
            self.assertTrue(os.path.exists(path), f"{src} is listed but missing")
            if os.path.isdir(path):
                for root, _dirs, files in os.walk(path):
                    out += [os.path.relpath(os.path.join(root, f), self.ROOT).replace("\\", "/")
                            for f in files]
            else:
                out.append(src)
        return out

    def test_a_build_defender_flags_is_not_released(self):
        import contextlib
        import io
        from unittest import mock
        br = self._build_release()
        clean = "Scan starting...\nScan finished.\nScanning C:\\x found no threats.\n"
        failed = "CmdTool: Failed with hr = 0x80070002. Check C:\\MpCmdRun.log for more information"
        for code, output, want in ((0, clean, "clean"), (2, failed, "not scanned"), (2, "Scanning x found 1 threats.",
                                   "threat"), (0, "Scanning x was skipped.", "not scanned"), (2, "", "threat")):
            self.assertEqual(want, br.scan_result(code, output), output)

        def scan(code, output, tool="MpCmdRun.exe", **env):
            said = io.StringIO()
            answer = mock.Mock(returncode=code, stdout=output, stderr="")
            with mock.patch.object(br, "defender_tool", return_value=tool), \
                    mock.patch.object(br.subprocess, "run", return_value=answer) as run, \
                    mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "", **env}), contextlib.redirect_stdout(said):
                br.scan(["app", "setup.exe"])
            return run, said.getvalue()
        run, said = scan(0, clean)
        self.assertEqual(2, run.call_count)
        self.assertTrue(all("-DisableRemediation" in c[0][0] for c in run.call_args_list))   # looks, deletes nothing
        with self.assertRaises(SystemExit) as cm:
            scan(2, "Scanning x found 1 threats.")
        self.assertIn("flags app", str(cm.exception))
        for run, said in (scan(2, failed, GITHUB_ACTIONS="true"), scan(0, "", tool=None, GITHUB_ACTIONS="true")):
            self.assertIn("\n::warning::setup.exe was NOT scanned", said)

    def test_only_runtime_files_are_bundled(self):
        import subprocess
        br = self._build_release()
        adds = [br.APP_FLAGS[i + 1] for i, f in enumerate(br.APP_FLAGS) if f == "--add-data"]
        self.assertEqual(len(br.BUNDLE_DATA), len(adds))
        self.assertNotIn(f"assets{os.pathsep}assets", adds)
        self.assertNotIn(f"tools{os.pathsep}tools", adds)
        self.assertEqual("main.py", br.APP_FLAGS[-1])
        bundled = self._bundled(br)
        self.assertFalse([p for p in bundled if p.endswith((".py", ".pyc", ".zip", ".log"))])
        # Every bundled file is in the repository, so a CI build ships the same.
        tracked = set(subprocess.run(["git", "ls-files"], cwd=self.ROOT, capture_output=True,
                                     text=True, encoding="utf-8").stdout.splitlines())
        if tracked:
            self.assertEqual([], [p for p in bundled if p not in tracked])

    def test_every_file_the_app_opens_is_bundled(self):
        br = self._build_release()
        bundled = set(self._bundled(br))
        for rel in ("assets/app_icon.ico", "assets/app_icon.svg", "assets/app_icon_small.svg",
                    "assets/finishingDownloadSound.wav",
                    "assets/fonts/SchibstedGrotesk-Variable.ttf",
                    "assets/site_icons/witanime.site.png",
                    "assets/mpvnet/mpv.conf", "assets/mpvnet/input.conf",
                    "assets/mpvnet/mpvnet.conf", "assets/mpvnet/THIRD_PARTY.txt",
                    "assets/mpvnet/scripts/aed-progress.lua", "assets/mpvnet/scripts/aed-skip.lua",
                    "assets/mpvnet/scripts/sync-guard.lua",
                    "assets/mpvnet/scripts/shader-toggle.lua",
                    "tools/aria2c.exe", "tools/unrar.exe", "tools/ublock_lite.crx"):
            self.assertIn(rel, bundled)
        for name in os.listdir(os.path.join(self.ROOT, "assets", "mpvnet", "Shaders")):
            self.assertIn(f"assets/mpvnet/Shaders/{name}", bundled)
        # The app's icons and typeface were read from folders the build left out:
        # from source all was well, a built app had neither.
        for name in os.listdir(os.path.join(self.ROOT, "assets", "icons", "phosphor")):
            self.assertIn(f"assets/icons/phosphor/{name}", bundled)
        for required in br.REQUIRED_IN_BUNDLE:
            rel = os.path.relpath(required, "_internal").replace("\\", "/")
            self.assertIn(rel, bundled)


if __name__ == "__main__":
    unittest.main(verbosity=2)
