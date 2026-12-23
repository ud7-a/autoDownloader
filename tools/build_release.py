"""Builds the shippable release artifacts. Used by CI and reproducible locally.

    py tools/build_release.py                     # app + installer
    py tools/build_release.py --app-only          # just dist/AutoDownloader/
    py tools/build_release.py --expect-version 4.2.3

Two artifacts come out of this, in order:

  1. dist/AutoDownloader/            -- the app itself (--onedir; faster to launch
                                        than --onefile, which re-extracts on every run)
  2. dist/AutoDownloader_Setup.exe   -- a --onefile installer with (1) bundled inside
                                        it as data; installer.py reads it back out of
                                        sys._MEIPASS/AutoDownloader

Microsoft Defender then scans both (scan). A build it flags fails: every user's PC
would flag it too.

The Setup name is a contract, not a preference: core/updater.py picks the release
asset whose name contains "Setup" and ends with .exe, then runs it with --silent.
Renaming the output here breaks in-app updates for every installed copy.

exeCompile.py is intentionally untracked (maintainer-local deploy convenience), so
the PyInstaller flags are duplicated here rather than imported -- this file is the
one CI can actually see. Keep the two in sync when either changes. The bundled
data files are the exception: exeCompile.py takes them from data_flags() here.
"""

import argparse
import glob
import os
import re
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_NAME = "AutoDownloader"
SETUP_NAME = "AutoDownloader_Setup"
ICON = os.path.join("assets", "app_icon.ico")

APP_FLAGS = [
    "--noconfirm", "--onedir", "--windowed",
    "--name", APP_NAME,
    "--collect-all", "selenium",
    "--collect-all", "qfluentwidgets",
    "--hidden-import", "PyQt6.QtXml",
    "--hidden-import", "PyQt6.QtSvg",
    # Imported inside core.extensions.load_into (browser-level CDP call that installs
    # the ad blocker), so name it explicitly rather than rely on static analysis.
    "--hidden-import", "websocket",
    # core/watcher.py needs psutil to spot a running app or watcher. The shipped build
    # only contained it because the machine that built it happened to have psutil
    # installed -- CI installs exactly what requirements.txt declares, so a CI-built
    # release would have shipped a watcher that dies on import, silently disabling
    # remote downloads for every user.
    "--hidden-import", "psutil",
    "--exclude-module", "PyQt5",
    # Trim packages installed in the dev environment but never imported by the app.
    # Every extra file costs launch time (disk I/O + antivirus scanning).
    # numpy and PIL stay: qfluentwidgets genuinely uses them.
    #
    # scipy does NOT stay. qfluentwidgets imports gaussian_filter for one thing --
    # AcrylicLabel's blur -- and this app forces Mica and Acrylic off, so that code
    # never runs. It was still costing 48 MB across 85 files on every cold start.
    # utils.fast_start already stubs the import out; its fallback now returns the
    # image unblurred when scipy is absent, so nothing can crash on it.
    "--exclude-module", "scipy",
    "--exclude-module", "cv2",
    "--exclude-module", "Pythonwin",
    "--exclude-module", "tkinter",
    "--exclude-module", "matplotlib",
    "--exclude-module", "pandas",
    "--exclude-module", "pytest",
    "--exclude-module", "IPython",
    "--exclude-module", "notebook",
    "--icon", ICON,
]

# What the app reads at run time -- and nothing else. "assets;assets" and
# "tools;tools" used to copy whole folders, which shipped the build and dev
# scripts in tools/ to every user, and on a local build any stray file lying in
# either folder (an old assets/ublock.zip, __pycache__). A new runtime file has
# to be listed here. (source in the repo, folder inside the bundle)
BUNDLE_DATA = [
    ("assets/app_icon.ico", "assets"),                # shortcut icon (default colours)
    ("assets/app_icon.svg", "assets"),                # window and tray icon, in the user's
    ("assets/app_icon_small.svg", "assets"),          # colours (ui/app_icon.py); 32 px and under
    ("assets/finishingDownloadSound.wav", "assets"),  # "downloads finished" sound
    ("assets/fonts", "assets/fonts"),                 # the app's typeface and its license
    ("assets/icons/phosphor", "assets/icons/phosphor"),  # every icon (ui/icons.py), and theirs
    ("assets/site_icons", "assets/site_icons"),       # Search's site badges
    ("assets/mpvnet", "assets/mpvnet"),               # mpv.net config, shaders, scripts
    ("tools/aria2c.exe", "tools"),                    # the downloader
    ("tools/unrar.exe", "tools"),                     # RAR episodes
    ("tools/ublock_lite.crx", "tools"),               # the browser's ad blocker
    ("tools/alass-cli.exe", "tools"),                 # re-times SubDL subtitles (GPL-3.0)
    ("tools/alass-LICENSE.txt", "tools"),             # ... its license, shipped with it
    ("tools/THIRD_PARTY.txt", "tools"),               # ... and where its source is
    ("CHANGELOG.md", "."),                            # "What's new" after an update
    ("assets/whats_new", "assets/whats_new"),         # ... and its pictures
]


def data_flags():
    """--add-data for BUNDLE_DATA (exeCompile.py's local build uses it too)."""
    flags = []
    for src, dest in BUNDLE_DATA:
        flags += ["--add-data", f"{os.path.normpath(src)}{os.pathsep}{dest}"]
    return flags


APP_FLAGS = APP_FLAGS + data_flags() + ["main.py"]

# Files that must survive into the bundle. A build that silently loses one of these
# still launches, then fails at runtime on a user's machine -- so fail here instead.
REQUIRED_IN_BUNDLE = [
    os.path.join("_internal", "CHANGELOG.md"),          # read by "What's new"
    os.path.join("_internal", "tools", "aria2c.exe"),
    os.path.join("_internal", "tools", "unrar.exe"),
    os.path.join("_internal", "tools", "ublock_lite.crx"),
    os.path.join("_internal", "tools", "alass-cli.exe"),
    os.path.join("_internal", "tools", "alass-LICENSE.txt"),
    os.path.join("_internal", "assets", "finishingDownloadSound.wav"),
    os.path.join("_internal", "assets", "fonts", "SchibstedGrotesk-Variable.ttf"),
    os.path.join("_internal", "assets", "icons", "phosphor", "arrow-down-regular.svg"),
    # The mpv.net script the Library's watched-episode tracking depends on.
    os.path.join("_internal", "assets", "mpvnet", "scripts", "aed-progress.lua"),
    # ... and the one that offers "Skip opening" from the detected times.
    os.path.join("_internal", "assets", "mpvnet", "scripts", "aed-skip.lua"),
    # ... and the one that makes the shortcuts work on non-Latin keyboard layouts.
    os.path.join("_internal", "assets", "mpvnet", "scripts", "key-layouts.lua"),
    # ... and the one that turns on a torrent episode's Arabic subtitle track.
    os.path.join("_internal", "assets", "mpvnet", "scripts", "aed-subs.lua"),
]


def log(msg):
    print(f"[build] {msg}", flush=True)


def run(cmd):
    log(" ".join(cmd))
    if subprocess.run(cmd, cwd=REPO).returncode != 0:
        sys.exit("[build] FAILED")


def pyinstaller(flags):
    run([sys.executable, "-m", "PyInstaller"] + flags)


def app_version():
    """Reads APP_VERSION out of utils/config.py without importing it (importing
    pulls in Qt and touches the real config directory)."""
    src = open(os.path.join(REPO, "utils", "config.py"), encoding="utf-8").read()
    m = re.search(r'^APP_VERSION\s*=\s*["\']([^"\']+)["\']', src, re.M)
    if not m:
        sys.exit("[build] APP_VERSION not found in utils/config.py")
    return m.group(1)


def ensure_icon():
    if os.path.exists(os.path.join(REPO, ICON)):
        return
    log("icon missing, generating it")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    subprocess.run([sys.executable, os.path.join("tools", "make_icon.py")],
                   cwd=REPO, env=env, check=True)


def clean():
    for folder in ("build", "dist"):
        path = os.path.join(REPO, folder)
        if os.path.exists(path):
            shutil.rmtree(path, ignore_errors=True)
    for spec in (f"{APP_NAME}.spec", f"{SETUP_NAME}.spec"):
        path = os.path.join(REPO, spec)
        if os.path.exists(path):
            os.remove(path)


def build_app():
    log("compiling app")
    ensure_icon()
    pyinstaller(APP_FLAGS)

    out = os.path.join(REPO, "dist", APP_NAME)
    if not os.path.exists(os.path.join(out, f"{APP_NAME}.exe")):
        sys.exit("[build] app exe missing from dist/")
    missing = [f for f in REQUIRED_IN_BUNDLE if not os.path.exists(os.path.join(out, f))]
    if missing:
        sys.exit("[build] bundle is missing required files:\n  " + "\n  ".join(missing))
    # Nothing from the repo's dev side may ride along.
    internal = os.path.join(out, "_internal")
    extra = [os.path.relpath(os.path.join(root, f), internal)
             for sub in ("assets", "tools")
             for root, _dirs, files in os.walk(os.path.join(internal, sub))
             for f in files if f.endswith((".py", ".pyc", ".zip", ".log"))]
    if extra:
        sys.exit("[build] bundle carries files the app doesn't use:\n  " + "\n  ".join(extra))
    log(f"app OK ({_dir_mb(out):.0f} MB)")


def build_installer():
    """Wraps dist/AutoDownloader/ into the single-file Setup exe."""
    app_dir = os.path.join(REPO, "dist", APP_NAME)
    if not os.path.exists(app_dir):
        sys.exit("[build] build the app before the installer")

    log("compiling installer")
    # --windowed: installer talks to the user through ctypes MessageBoxW, so a console
    # would only flash on screen during a silent auto-update.
    pyinstaller([
        "--noconfirm", "--onefile", "--windowed",
        "--name", SETUP_NAME,
        "--icon", ICON,
        "--add-data", f"{app_dir}{os.pathsep}{APP_NAME}",
        "installer.py",
    ])

    setup = os.path.join(REPO, "dist", f"{SETUP_NAME}.exe")
    if not os.path.exists(setup):
        sys.exit("[build] setup exe missing from dist/")
    log(f"installer OK ({os.path.getsize(setup) / 1e6:.0f} MB) -> {setup}")
    return setup


def defender_tool():
    """Defender's command-line scanner, the updated copy first, or None."""
    found = sorted(glob.glob(os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"),
                                          "Microsoft", "Windows Defender", "Platform", "*", "MpCmdRun.exe")))
    found.append(os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                              "Windows Defender", "MpCmdRun.exe"))
    return next((p for p in reversed(found[:-1]) if os.path.isfile(p)),
                found[-1] if os.path.isfile(found[-1]) else None)


def scan_result(code, output):
    """"clean", "threat" or "not scanned", from what MpCmdRun answered. It exits
    with 2 both for a threat and for a scan that couldn't run, and with 0 for a
    file it skipped. An answer nobody knows counts as a threat."""
    text = output.lower()
    if "failed with hr" in text or "was skipped" in text:
        return "not scanned"
    if code == 0:
        return "clean" if "found no threats" in text else "not scanned"
    return "threat"


def scan(paths):
    """Fail the build when Defender flags it. -DisableRemediation only reports, and
    ignores exclusions. Defender can be off or missing where this runs (a GitHub
    runner, another antivirus): that is said out loud, and doesn't fail the build."""
    in_ci = bool(os.environ.get("GITHUB_ACTIONS"))
    tool, problem = defender_tool(), "Defender isn't on this machine"
    if tool and in_ci:                 # a runner's image can be weeks old
        try:
            subprocess.run([tool, "-SignatureUpdate"], capture_output=True, timeout=300)
        except (OSError, subprocess.TimeoutExpired):
            pass
    for path in paths:
        name = os.path.basename(path)
        result = "not scanned"
        if tool:
            log(f"scanning {name} with Defender")
            try:
                done = subprocess.run([tool, "-Scan", "-ScanType", "3", "-File", path, "-DisableRemediation"],
                                      capture_output=True, text=True, errors="replace", timeout=900)
                output = (done.stdout or "") + (done.stderr or "")
                result, problem = scan_result(done.returncode, output), output.strip()
            except (OSError, subprocess.TimeoutExpired) as e:
                problem = str(e)
        if result == "threat":
            sys.exit(f"[build] Defender flags {name}:\n{problem}\n"
                     "[build] A false alarm can be reported at https://www.microsoft.com/wdsi/filesubmission")
        if result == "clean":
            log(f"{name}: no threats")
        else:
            reason = " ".join(problem.split())[-300:]
            print(f"{'::warning::' if in_ci else '[build] WARNING: '}{name} was NOT scanned "
                  f"by Defender: {reason}", flush=True)


def _dir_mb(path):
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total / 1e6


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app-only", action="store_true")
    ap.add_argument("--installer-only", action="store_true")
    ap.add_argument("--expect-version", metavar="X.Y.Z",
                    help="fail unless utils/config.py APP_VERSION matches (leading v ok)")
    args = ap.parse_args()

    version = app_version()
    if args.expect_version:
        want = args.expect_version.lstrip("v")
        if want != version:
            sys.exit(f"[build] version mismatch: tag says {want}, "
                     f"utils/config.py APP_VERSION is {version}")
        log(f"version {version} matches the tag")

    if not args.installer_only:
        clean()
        build_app()
    built = [os.path.join(REPO, "dist", APP_NAME)]
    if not args.app_only:
        built.append(build_installer())
    scan(built)
    log(f"done (version {version})")


if __name__ == "__main__":
    main()
