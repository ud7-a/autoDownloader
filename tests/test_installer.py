"""The setup (installer.py): an update never leaves a broken app, and says how it ended.

The real helper runs in Windows PowerShell, on folders made here, with small programs
standing in for the app. All runs start together: each only touches its own folder.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")

import installer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# _internal\self.txt and open.txt say how this "version" behaves.
STAND_IN = r"""
using System; using System.IO; using System.Threading;
class App {
    static string Read(string n) {
        var f = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "_internal", n);
        return File.Exists(f) ? File.ReadAllText(f).Trim() : "";
    }
    static int Main(string[] a) {
        var arg = a.Length > 0 ? a[0] : "";
        var marker = Environment.GetEnvironmentVariable("AED_OPENED_FILE");
        var log = Environment.GetEnvironmentVariable("AED_TEST_STARTS");
        if (arg != "--self-test" && !string.IsNullOrEmpty(log))
            File.AppendAllText(log, Read("version.txt") + arg + "\n");
        if (arg == "--watcher") { Thread.Sleep(90000); return 0; }
        var how = Read(arg == "--self-test" ? "self.txt" : "open.txt");
        if (how == "crash") return 5;
        if (how == "hang") { Thread.Sleep(90000); return 0; }
        if (!string.IsNullOrEmpty(marker)) using (var f = new StreamWriter(marker)) {
            if (how == "slow") Thread.Sleep(2000);          // a busy PC: the file is there, still empty
            f.Write(Read("version.txt"));
        }
        if (arg != "--self-test") Thread.Sleep(90000);
        return 0;
    }
}"""


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read(path):
    with open(path, encoding="utf-8-sig") as f:
        return f.read()


class Run:
    """One install into a folder of its own."""

    def __init__(self, base, exe, name, new=("ok", "ok"), old=True, args=("--silent",), portable=False,
                 seconds=25, close=1, starts=1, app=None):
        self.app_does = app                    # --status: "closes", "stays" or "calls off"
        self.starts_wanted = starts            # how often an app is started in all
        self.root = os.path.join(base, name)
        self.exe = exe
        os.makedirs(self.root)
        self.starts = os.path.join(self.root, "starts.txt")
        self.desktop = os.path.join(self.root, "Desktop")
        os.makedirs(self.desktop)
        self.dest = os.path.join(self.root, "Unpacked here" if portable else "App")
        if old:
            self.version(self.dest, "1.0", "ok", "ok")
            write(os.path.join(self.dest, "_internal", "only_in_old.txt"), "old")
        write(os.path.join(self.root, "sites_config.json"), "settings")
        self.src = os.path.join(self.root, "bundle")
        self.version(self.src, "2.0", *new)
        args = list(args) + (["--dir", self.dest] if portable else [])
        self.status = os.path.join(self.root, "status.txt")
        if app:
            write(self.status, "starting")
            args += ["--status", self.status]
        with mock.patch.object(installer, "ROOT", self.root), \
                mock.patch.dict(os.environ, {"AED_APP_DIR": self.root}):
            self.opts = installer.Options(args, "")
        self.seconds, self.close, self.app = seconds, close, []

    def version(self, folder, number, on_self_test, on_open):
        write(os.path.join(folder, "_internal", "version.txt"), number)
        write(os.path.join(folder, "_internal", "self.txt"), on_self_test)
        write(os.path.join(folder, "_internal", "open.txt"), on_open)
        shutil.copy(self.exe, os.path.join(folder, "AutoDownloader.exe"))

    def env(self):
        return {"AED_SETUP_QUIET": "1", "AED_TEST_STARTS": self.starts}

    def run_app(self, *args):
        self.app.append(subprocess.Popen([os.path.join(self.dest, "AutoDownloader.exe"), *args],
                                         env=dict(os.environ, **self.env())))

    def start(self):
        installer.stage(self.src, self.opts.stage)
        filled = installer.fill_template(installer.HELPER, installer.values(
            self.opts, os.path.join(self.root, "AutoDownloader_Setup.exe"), self.desktop, self.seconds, self.close))
        with mock.patch.dict(os.environ, self.env()):
            self.helper = installer.start_helper(filled)

    def wait(self):
        """--status: play the app's part, then wait for the helper to end."""
        self.said, until = "", time.time() + 60
        while self.app_does and time.time() < until and not self.said.startswith(("ready", "failed")):
            self.said = read(self.status) if os.path.exists(self.status) else ""
            time.sleep(0.05)
        if self.app_does == "calls off":
            os.remove(self.status)
        elif self.app_does == "closes" and self.said == "ready":
            self.app[0].kill()
        self.helper.wait(100)
        self.result = json.loads(read(os.path.join(self.root, "install_result.json")))
        self.log = read(os.path.join(self.root, "install_log.txt"))
        until = time.time() + 15               # an app just started says so a moment later
        while len(self.started()) < self.starts_wanted and time.time() < until:
            time.sleep(0.1)

    def installed(self):
        return read(os.path.join(self.dest, "_internal", "version.txt"))

    def started(self):
        return read(self.starts).split() if os.path.exists(self.starts) else []


@unittest.skipUnless(sys.platform == "win32", "Windows PowerShell")
class HelperTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        # An apostrophe, a space and Arabic: what user names bring into the paths.
        cls.base = os.path.realpath(tempfile.mkdtemp(prefix="aed O'Brien سر_"))
        cls.addClassCleanup(shutil.rmtree, cls.base, True)
        source, exe = os.path.join(cls.base, "app.cs"), os.path.join(cls.base, "stand_in.exe")
        write(source, STAND_IN)
        subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                        "Add-Type -Path $env:SRC -OutputAssembly $env:OUT -OutputType WindowsApplication"],
                       env=dict(os.environ, SRC=source, OUT=exe), check=True, capture_output=True)
        cls.addClassCleanup(cls.end_apps)

        def run(name, **kw):
            return Run(cls.base, exe, name, **kw)
        cls.good = run("good", starts=2)
        cls.fresh = run("fresh", old=False, new=("slow", "slow"))
        cls.broken = run("broken", new=("crash", "ok"))
        cls.crash = run("crash", new=("ok", "crash"), starts=2)
        cls.hang = run("hang", new=("ok", "hang"), seconds=12, starts=2)
        cls.closed = run("closed", args=("--silent", "--no-open"), starts=2)
        cls.reopened = run("reopened", args=("--silent", "--no-open"))
        cls.portable = run("portable", portable=True)
        cls.locked = run("locked")
        cls.cut = run("cut", new=("crash", "ok"))
        # The app stays open while the setup prepares (--status).
        cls.live = run("live", app="closes", starts=2, close=20)
        cls.live_broken = run("live_broken", app="stays", new=("crash", "ok"), close=20)
        cls.live_crash = run("live_crash", app="closes", new=("ok", "crash"), close=20, starts=3)
        cls.called_off = run("called_off", app="calls off", close=20)
        live = [cls.live, cls.live_broken, cls.live_crash, cls.called_off]
        for r in live:
            r.run_app()
        cls.good.run_app()                                 # still open when the setup runs
        cls.closed.run_app("--watcher")
        cls.reopened.run_app()
        write(os.path.join(cls.portable.dest, "holiday.jpg"), "mine")
        cls.held = open(os.path.join(cls.locked.dest, "_internal", "only_in_old.txt"))
        cls.addClassCleanup(cls.held.close)
        # A power cut between the two renames: nothing in App, the old files aside.
        os.makedirs(cls.cut.opts.old)
        for entry in ("AutoDownloader.exe", "_internal"):
            os.rename(os.path.join(cls.cut.dest, entry), os.path.join(cls.cut.opts.old, entry))
        runs = [cls.good, cls.fresh, cls.broken, cls.crash, cls.hang, cls.closed, cls.reopened,
                cls.portable, cls.locked, cls.cut]
        for r in runs:
            r.start()
        for r in live:                                     # after the others: 14 at once is a lot
            r.start()
        for r in live + runs:
            r.wait()

    @classmethod
    def end_apps(cls):
        import psutil
        for p in psutil.process_iter(["exe"]):
            if (p.info["exe"] or "").startswith(cls.base):
                try:
                    p.kill()
                    p.wait(5)
                except psutil.Error:
                    pass

    def assertTidy(self, run):
        left = sorted(os.listdir(run.root))
        self.assertEqual(sorted({"App", "Desktop", "bundle", "install_log.txt", "install_result.json",
                                 "sites_config.json", "starts.txt"}), left, run.log)
        self.assertEqual("settings", read(os.path.join(run.root, "sites_config.json")))

    def assertKeptOld(self, run, why):
        self.assertFalse(run.result["ok"], run.log)
        self.assertIn(why, run.result["reason"])
        self.assertEqual("1.0", run.installed(), run.log)
        self.assertTrue(os.path.exists(os.path.join(run.dest, "_internal", "only_in_old.txt")))
        self.assertTidy(run)

    def test_an_update(self):
        """fresh's app is slow to say which version it is: its file is empty at first,
        and the setup took that for a version that couldn't be started."""
        for run in (self.good, self.fresh):
            self.assertEqual((True, "2.0"), (run.result["ok"], run.result["version"]), run.log)
            self.assertEqual("2.0", run.installed())
            self.assertFalse(os.path.exists(os.path.join(run.dest, "_internal", "only_in_old.txt")))
            self.assertEqual("2.0", run.started()[-1])                 # opened, once
            self.assertEqual(["AutoDownloader.lnk"], os.listdir(run.desktop), run.log)
            with open(os.path.join(run.desktop, "AutoDownloader.lnk"), "rb") as f:
                self.assertIn(os.path.join(run.dest, installer.APP_EXE).encode("utf-16-le"), f.read())
            self.assertTidy(run)
        self.assertEqual(["1.0", "2.0"], self.good.started())
        self.assertIsNotNone(self.good.app[0].poll())                  # the old one is gone

    def test_a_version_that_cannot_start_is_never_installed(self):
        self.assertKeptOld(self.broken, "closed as soon as it started")
        self.assertNotIn("Step 3", self.broken.log)                    # the old one wasn't touched
        self.assertEqual(["1.0"], self.broken.started())               # the app is open again

    def test_a_version_that_does_not_open_is_taken_back(self):
        self.assertKeptOld(self.crash, "closed as soon as it started (code 5)")
        self.assertEqual(["2.0", "1.0"], self.crash.started())
        self.assertKeptOld(self.hang, "did not open within 12 seconds")
        self.assertEqual(["2.0", "1.0"], self.hang.started())

    def test_files_in_use(self):
        self.assertKeptOld(self.locked, "in use")
        self.assertEqual(["1.0"], self.locked.started())

    def test_after_the_app_was_closed(self):
        """It stays closed; its background watcher goes on, in the new version."""
        self.assertTrue(self.closed.result["ok"], self.closed.log)
        self.assertEqual("2.0", self.closed.installed())
        self.assertEqual(["1.0--watcher", "2.0--watcher"], self.closed.started())
        self.assertTidy(self.closed)

    def test_opened_again_meanwhile(self):
        """Closed, then opened again before the update began: it isn't ended."""
        self.assertKeptOld(self.reopened, "opened again")
        self.assertIsNone(self.reopened.app[0].poll())
        self.assertEqual(["1.0"], self.reopened.started())

    def test_a_portable_copy_is_updated_where_it_is(self):
        run = self.portable
        self.assertTrue(run.result["ok"], run.log)
        self.assertEqual("2.0", run.installed())
        self.assertEqual(["AutoDownloader.exe", "_internal", "holiday.jpg"], sorted(os.listdir(run.dest)))
        self.assertEqual([], os.listdir(run.desktop))
        self.assertFalse(os.path.exists(os.path.join(run.root, "App")))

    def test_the_app_stays_open_while_the_new_version_is_tried(self):
        run = self.live
        self.assertEqual((True, "ready"), (run.result["ok"], run.said), run.log)
        self.assertEqual("2.0", run.installed())
        self.assertEqual(["1.0", "2.0"], run.started())
        self.assertFalse(os.path.exists(run.status))
        self.assertTidy(run)

    def test_the_window_has_the_users_colour(self):
        folder = os.path.join(self.base, "colour")
        for settings, want in (('{"settings": {"accent_color": "#12aBef"}}', "#12aBef"), ('{"settings": {}}', ""),
                               ("not json", ""), ("[]", ""),
                               ('{"settings": {"accent_color": "red\'; Remove-Item x"}}', "")):
            write(os.path.join(folder, "sites_config.json"), settings)
            self.assertEqual(want, installer.accent(folder))
        self.assertEqual("", installer.accent(os.path.join(folder, "none")))

    def test_a_broken_version_never_closes_the_app(self):
        run = self.live_broken
        self.assertIn("failed: the new version closed as soon as it started", run.said)
        self.assertTrue(run.result["bad"])                             # not offered again
        self.assertIsNone(run.app[0].poll())                           # open all along
        self.assertEqual(["1.0"], run.started())
        os.remove(run.status)
        self.assertKeptOld(run, "closed as soon as it started")

    def test_a_version_that_opens_only_in_the_test_is_taken_back(self):
        run = self.live_crash
        self.assertEqual(["1.0", "2.0", "1.0"], run.started())
        self.assertTrue(run.result["bad"])
        self.assertIn("failed: ", read(run.status))
        os.remove(run.status)
        self.assertKeptOld(run, "closed as soon as it started (code 5)")

    def test_called_off_by_the_app(self):
        run = self.called_off
        self.assertTrue(run.result["cancelled"], run.log)
        self.assertIsNone(run.app[0].poll())
        self.assertEqual(["1.0"], run.started())
        self.assertKeptOld(run, "still in use")

    def test_whose_fault_it_was(self):
        """A version that can't work here is told from trouble that may pass."""
        self.assertTrue(self.broken.result["bad"] and self.crash.result["bad"] and self.hang.result["bad"])
        self.assertFalse(self.locked.result["bad"] or self.reopened.result["bad"])

    def test_an_update_cut_off_before(self):
        self.assertKeptOld(self.cut, "closed as soon as it started")


class SetupTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aed_setup_test_")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_the_command_line(self):
        o = installer.Options([], r"C:\Downloads\AutoDownloader_Setup.exe")
        self.assertEqual((False, True, False, r"C:\Auto Episodes Downloader\App"),
                         (o.silent, o.open, o.portable, o.dest))
        o = installer.Options(["--silent", "--no-open"])
        self.assertEqual((True, False, False), (o.silent, o.open, o.portable))
        for args in (["--dir"], ["--silent", "--dir", self.tmp]):          # no app in there
            with self.assertRaises(ValueError):
                installer.Options(args)

    def test_the_copy_is_compared(self):
        src, to = os.path.join(self.tmp, "src"), os.path.join(self.tmp, "to")
        write(os.path.join(src, "_internal", "a.dll"), "a" * 50)
        with self.assertRaises(OSError):                                    # no app in the bundle
            installer.stage(src, to)
        write(os.path.join(src, installer.APP_EXE), "exe")
        write(os.path.join(to, "leftover.txt"), "x")
        installer.stage(src, to)
        self.assertEqual(installer.listing(src), installer.listing(to))

        def short(_src, folder):                                            # a file cut short
            write(os.path.join(folder, installer.APP_EXE), "exe")
            write(os.path.join(folder, "_internal", "a.dll"), "a")
        with mock.patch.object(installer.shutil, "copytree", side_effect=short) as copy, \
                mock.patch.object(installer.time, "sleep"), self.assertRaises(OSError):
            installer.stage(src, to)
        self.assertEqual(5, copy.call_count)
        self.assertFalse(os.path.exists(to))

    def test_failing_before_the_helper_opens_the_app_again(self):
        write(os.path.join(self.tmp, "App", installer.APP_EXE), "exe")
        with mock.patch.object(installer, "ROOT", self.tmp), \
                mock.patch.dict(os.environ, {"AED_APP_DIR": self.tmp}):
            opts = installer.Options(["--silent"])
            closed = installer.Options(["--silent", "--no-open"])
        with mock.patch.object(installer.subprocess, "Popen") as popen, mock.patch.object(installer, "say") as say:
            installer.failed(opts, OSError("No space left on device"))
            self.assertEqual([os.path.join(self.tmp, "App", installer.APP_EXE)], popen.call_args[0][0])
            self.assertIn("No space left", say.call_args[0][0])
            installer.failed(closed, "x")                                   # the user closed it: quiet
            opts.status = os.path.join(self.tmp, "status.txt")
            write(opts.status, "copying")
            installer.failed(opts, OSError("No space left on device"))      # still open: it says so
            self.assertEqual("failed: No space left on device", read(opts.status))
            self.assertEqual((1, 1), (popen.call_count, say.call_count))
            os.remove(opts.status)
            installer.tell(opts.status, "testing")                          # called off: stays so
            self.assertFalse(os.path.exists(opts.status))
        self.assertFalse(json.loads(read(os.path.join(self.tmp, "install_result.json")))["ok"])


class StartCheckTests(unittest.TestCase):

    def test_the_app_says_it_opened_once(self):
        from utils import start_check
        from utils.config import APP_VERSION
        path = os.path.join(tempfile.mkdtemp(prefix="aed_opened_"), "opened.txt")
        self.addCleanup(shutil.rmtree, os.path.dirname(path), True)
        with mock.patch.dict(os.environ, {start_check.ENV: path}):
            start_check.opened()
            self.assertNotIn(start_check.ENV, os.environ)       # not for what it starts
        self.assertEqual(APP_VERSION, read(path))
        os.remove(path)
        start_check.opened()
        self.assertFalse(os.path.exists(path))

    def test_the_self_test_builds_the_whole_window_and_leaves_nothing(self):
        from utils.config import APP_VERSION
        tmp = tempfile.mkdtemp(prefix="aed_self_")
        self.addCleanup(shutil.rmtree, tmp, True)
        marker, temp = os.path.join(tmp, "opened.txt"), os.path.join(tmp, "temp")
        os.makedirs(temp)
        env = dict(os.environ, AED_OPENED_FILE=marker, TEMP=temp, TMP=temp, QT_QPA_PLATFORM="offscreen",
                   AED_APP_DIR=os.path.join(tmp, "real"))
        t0 = time.time()
        done = subprocess.run([sys.executable, os.path.join(REPO, "main.py"), "--self-test"],
                              env=env, cwd=tmp, capture_output=True, text=True, errors="replace", timeout=90)
        error = read(marker + ".error") if os.path.exists(marker + ".error") else ""
        self.assertEqual(0, done.returncode, error + (done.stderr or "")[-1500:])
        self.assertEqual(APP_VERSION, read(marker))
        self.assertFalse(os.path.exists(env["AED_APP_DIR"]), "the settings folder was used")
        self.assertEqual([], [f for f in os.listdir(temp) if f.startswith("aed_")])
        self.assertLess(time.time() - t0, 90)


if __name__ == "__main__":
    unittest.main()
