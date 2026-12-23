"""Releases and updates: what the build ships, the installed app's imports, release notes and the in-app updater.

Run with: py -m unittest discover -s tests
"""

import os
import sys
import tempfile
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

            for bad, why in (({**info, "size": len(body) + 1}, "incomplete"),
                             ({**info, "sha256": "0" * 64}, "SHA-256")):
                with self.assertRaises(IOError) as cm:
                    self.up.download(bad, path, opener=self._opener(body))
                self.assertIn(why, str(cm.exception))
                self.assertFalse(os.path.exists(path))           # nothing half-written left

            with self.assertRaises(self.up.DownloadCancelled):
                self.up.download(info, path, cancelled=lambda: True, opener=self._opener(body))
            self.assertFalse(os.path.exists(path))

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
                    mock.patch.object(self.up, "download", **patches) as download, \
                    mock.patch.object(self.up.subprocess, "Popen") as popen:
                thread.run()
            popen.assert_not_called()                            # only when the user says so
            return got, download

        got, _ = run(side_effect=IOError("timed out"))
        self.assertEqual([("error", "Couldn't download the update: timed out")], got)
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
            launch.assert_called_once_with("s.exe", "ab", open_after=False)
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
    """AppWindow's side: downloaded in the background, offered when nothing is going
    on, installed when the user said."""
    INFO = {"version": "9.9.9", "url": "https://x/s.exe", "size": 5, "sha256": "ab" * 32,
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
        self.win = win = SimpleNamespace(
            _update_busy=False, _update_info=None, _update_path="", _update_percent=0, _update_when="",
            update_thread=None, _countdown=None, _download_running=False,
            queue=SimpleNamespace(running=None, items=[]),
            downloader_interface=SimpleNamespace(engine_busy=lambda: False),
            isVisible=lambda: True, isMinimized=lambda: False, _dialog_open=lambda: False,
            _toast=mock.Mock(), _later=mock.Mock(), close=mock.Mock())
        for name in ("_downloads_going", "_say_downloading", "_on_update_found", "_update_progress",
                     "_update_thread_ended", "_on_update_ready", "_offer_update", "_update_after_downloads",
                     "_close_for_update", "_setup_failed", "_update_failed", "check_for_updates_now"):
            setattr(win, name, getattr(AppWindow, name).__get__(win))
        self.dialog = mock.Mock(choice="later")
        for target, name, new in ((updater, "UpdateDownloaderThread", mock.Mock(return_value=self.thread)),
                                  (updater, "SetupThread", mock.Mock()),
                                  (updater, "log", mock.Mock()), (updater, "_on_exit", None)):
            patch = mock.patch.object(target, name, new)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch("ui.update_dialog.UpdateDialog", return_value=self.dialog)
        self.asked = patch.start()
        self.addCleanup(patch.stop)

    def ready(self, choice="later", **info):
        self.dialog.choice = choice
        self.win._on_update_found({**self.INFO, **info})
        self.win._on_update_ready("s.exe")

    def test_downloaded_quietly_then_offered(self):
        self.win._on_update_found(dict(self.INFO))
        self.thread.start.assert_called_once()
        self.win._toast.assert_not_called()
        self.win._on_update_found(dict(self.INFO))                   # a second check: one download
        self.thread.start.assert_called_once()
        self.win._update_progress(40)
        self.win.check_for_updates_now()                             # says how far it is
        self.assertIn("40%", self.win._toast.call_args[0][1])
        self.asked.assert_not_called()
        self.win._on_update_ready("s.exe")
        self.asked.assert_called_once()
        self.updater.SetupThread.assert_not_called()                 # closed without choosing: nothing
        self.assertIsNone(self.updater._on_exit)
        self.win.check_for_updates_now()                             # ready: asks again, no new check
        self.assertEqual(2, self.asked.call_count)

    def test_restart_now(self):
        self.ready("now")
        self.updater.SetupThread.assert_called_once_with("s.exe", "ab" * 32)
        with self.mock.patch("ui.app_window.QApplication") as qapp:
            self.win._close_for_update()
        self.win.close.assert_called_once()                          # a normal close, not os._exit
        qapp.instance.return_value.quit.assert_called_once()

    def test_running_downloads_are_never_cut_off(self):
        self.win._download_running = True
        self.ready("idle")
        self.asked.assert_not_called()                               # by itself: not over a download
        self.win.check_for_updates_now()                             # asked for: offered, for later
        self.assertTrue(self.asked.call_args[0][1])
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

    def test_offered_once_the_downloads_have_ended(self):
        self.win._download_running = True
        self.ready("close")
        self.asked.assert_not_called()
        self.win._download_running = False
        self.win._update_after_downloads()
        self.asked.assert_called_once()
        self.assertEqual(("s.exe", "ab" * 32), self.updater._on_exit)
        self.win._update_after_downloads()                           # chosen: not asked again
        self.asked.assert_called_once()
        self.updater.SetupThread.assert_not_called()

    def test_not_over_another_window(self):
        self.win._dialog_open = lambda: True
        self.ready()
        self.asked.assert_not_called()
        self.win._later.assert_called_with(5000, self.win._offer_update)

    def test_skip(self):
        import utils.config as cfg
        with self.mock.patch.dict(cfg.app_settings), self.mock.patch.object(cfg, "save_config") as save:
            self.ready("skip")
            self.assertEqual("9.9.9", cfg.app_settings["skipped_update"])
            save.assert_called_once()
        self.assertEqual("", self.win._update_path)
        self.win._update_after_downloads()
        self.asked.assert_called_once()

    def test_a_failure_is_said_only_to_someone_who_asked(self):
        with self.mock.patch("qfluentwidgets.InfoBar") as bar:
            for manual in (False, True):
                self.win._on_update_found({**self.INFO, "manual": manual})
                self.win._update_failed("Couldn't download the update: timed out")
                self.win._update_thread_ended(self.thread)
                self.assertEqual(int(manual), bar.error.call_count)
            self.ready("now")
            self.win._setup_failed("Couldn't start the installer: blocked")
            self.assertEqual(2, bar.error.call_count)                # they pressed the button
        self.assertEqual((False, ""), (self.win._update_busy, self.win._update_path))

    def test_an_older_thread_ending_late(self):
        self.win.update_thread = newer = self.mock.Mock()
        self.win._update_thread_ended(self.thread)
        self.assertIs(newer, self.win.update_thread)


class UpdateDialogTests(unittest.TestCase):

    NOTES = """### 🎧 Small thing
<!-- app: It is small. -->
- Detail.

### 📰 Big thing <b>
<!-- app: Reads <script>news</script> & more. -->
<!-- page: 1 The big thing -->
- Detail.
"""

    def test_what_it_brings_main_features_first(self):
        from ui.update_dialog import brings
        found = brings(self.NOTES)
        self.assertEqual(["Big thing <b>", "Small thing"], [title for title, _ in found])
        self.assertNotIn("<script", found[0][1])                     # shown as rich text
        self.assertEqual("It is small.", found[1][1])
        self.assertEqual([], brings(None))
        self.assertEqual([], brings("**Full Changelog**: https://github.com/x"))

    def test_the_choices(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6 import sip
        from PyQt6.QtWidgets import QApplication, QWidget
        from ui import update_dialog as ud
        type(self)._app = QApplication.instance() or QApplication([])
        host = QWidget()
        host.resize(1100, 800)
        self.addCleanup(lambda: sip.isdeleted(host) or sip.delete(host))
        info = {"version": "9.9.9", "notes": self.NOTES, "page": "https://github.com/x/y"}
        for busy, words, first in ((False, "Restart now", ud.NOW), (True, "When downloads finish", ud.IDLE)):
            d = ud.UpdateDialog(info, busy, host)
            self.assertEqual(words, d.yesButton.text())
            self.assertEqual(ud.LATER, d.choice)
            for button, choice in ((d.yesButton, first), (d.cancelButton, ud.CLOSE), (d.skipButton, ud.SKIP)):
                button.click()
                self.assertEqual(choice, d.choice)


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
