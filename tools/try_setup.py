"""Install the build in dist/ for real, before it is released.

    py tools/try_setup.py                            # GitHub's runners only
    py tools/try_setup.py --portable FOLDER          # any PC: see below

The first form downloads the latest release (with the GitHub command line), installs
it, and updates it with the new setup while it is running, the way the app does. Then
it installs the new version from nothing, and updates a portable copy: also with two
builds broken on purpose, after which the version that was there has to be back and
open. It really
installs to C:\\Auto Episodes Downloader and deletes that folder in between, so it
refuses to run anywhere but on a GitHub runner.

--portable updates a copy of FOLDER (an older version's app folder) in a temp folder,
with a data folder there too. It touches neither the installed app nor its settings.

Exits 1, which stops the release, unless every install ends with exactly the files
of dist/AutoDownloader, the settings as they were, and the app open.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
import installer  # noqa: E402

BUILT = os.path.join(REPO, "dist", "AutoDownloader")
SETUP = os.path.join(REPO, "dist", "AutoDownloader_Setup.exe")
WAIT = 420                     # seconds for one install; a runner's disk is slow


def log(text):
    print(f"[try_setup] {text}", flush=True)


def running(folder):
    """The app's processes in `folder`, its background watcher left out."""
    import psutil
    found = []
    for p in psutil.process_iter(["exe", "cmdline"]):
        exe = os.path.normcase(p.info["exe"] or "")
        if (exe.startswith(os.path.normcase(folder) + os.sep) and os.path.basename(exe) == "autodownloader.exe"
                and "--watcher" not in (p.info["cmdline"] or [])):
            found.append(p)
    return found


def close(folder):
    for p in running(folder):
        p.kill()
        p.wait(10)


def wait_for(what, test, seconds=WAIT):
    until = time.time() + seconds
    while time.time() < until:
        got = test()
        if got:
            return got
        time.sleep(1)
    raise SystemExit(f"[try_setup] FAILED: {what} not after {seconds} s")


def install(data, dest, args, env=None, opens=True):
    """Run the new setup and check what it left. Returns the seconds it took."""
    from utils.config import APP_VERSION
    result_path, log_path = (os.path.join(data, n) for n in ("install_result.json", "install_log.txt"))
    if os.path.exists(result_path):
        os.remove(result_path)
    t0 = time.time()
    subprocess.run([SETUP, *args], env=dict(os.environ, AED_SETUP_QUIET="1", **(env or {})), timeout=WAIT)
    try:
        wait_for("the setup's result", lambda: os.path.exists(result_path))
        time.sleep(1)
        with open(result_path, encoding="utf-8-sig") as f:
            result = json.load(f)
        problems = []
        if not result["ok"] or result["version"] != APP_VERSION:
            problems.append(f"the setup said {result}, wanted version {APP_VERSION}")
        want, have = installer.listing(BUILT), installer.listing(dest)
        if want != have:
            differ = sorted(k for k in want.keys() | have.keys() if want.get(k) != have.get(k))
            problems.append(f"{len(differ)} files differ from the build: {differ[:8]}")
        if bool(running(dest)) != opens:
            problems.append("the app isn't open" if opens else "the app was opened")
        for left in ("App_new", "App_old", "App_temp"):
            if os.path.exists(os.path.join(data, left)):
                problems.append(f"{left} was left behind")
        if problems:
            raise SystemExit("[try_setup] FAILED: " + "; ".join(problems))
    except SystemExit:
        if os.path.exists(log_path):
            with open(log_path, encoding="utf-8-sig", errors="replace") as f:
                print(f.read(), flush=True)
        raise
    return round(time.time() - t0)


def broken(folder):
    """Updates that don't work. `never`: a library is missing, so the new version can't
    start, and the old one isn't touched. `late`: it passes the self-test and closes
    when it is really opened, so the old one has to come back. Both run the setup's own
    code on a copy of the build, which is the version already there too."""
    data, app = os.path.join(folder, "broken data"), os.path.join(folder, "Broken update")
    env = {"AED_APP_DIR": data, "AED_SHORTCUT_DIR": os.path.join(folder, "shortcuts"), "AED_SETUP_QUIET": "1"}
    os.makedirs(data)
    for kind in ("never", "late"):
        shutil.rmtree(app, ignore_errors=True)
        shutil.copytree(BUILT, app)
        mark = os.path.join(app, "_internal", "this is the old one.txt")
        with open(mark, "w") as f:
            f.write("old")
        before = installer.listing(app)
        result_path = os.path.join(data, "install_result.json")
        if os.path.exists(result_path):
            os.remove(result_path)
        old_env = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        t0 = time.time()
        try:
            opts = installer.Options(["--silent", "--dir", app])
            installer.stage(BUILT, opts.stage)
            slots = installer.values(opts, SETUP)
            if kind == "never":
                os.remove(os.path.join(opts.stage, "_internal", "PyQt6", "QtWidgets.pyd"))
            text = installer.HELPER
            if kind == "late":                       # the file goes missing after the self-test
                line = "$hadOld = Test-Path -LiteralPath $appExe\n"
                if text.count(line) != 1:
                    raise SystemExit("[try_setup] the helper changed: update broken()")
                text = text.replace(line, line + "Remove-Item -LiteralPath (Join-Path $stageDir "
                                                 "'_internal\\PyQt6\\QtWidgets.pyd') -Force\n")
            installer.start_helper(installer.fill_template(text, slots))
            wait_for("the broken update's result", lambda: os.path.exists(result_path))
            time.sleep(1)
            with open(result_path, encoding="utf-8-sig") as f:
                result = json.load(f)
            problems = []
            if time.time() - t0 > 120:                # it waited for a crashed app
                problems.append(f"it took {round(time.time() - t0)} s")
            if result["ok"] or not result["bad"]:
                problems.append(f"the setup said {result}")
            if installer.listing(app) != before:
                problems.append("the previous version isn't as it was")
            try:
                wait_for("the previous version opening", lambda: running(app), 60)
            except SystemExit:
                problems.append("the previous version wasn't opened again")
            if problems:
                with open(os.path.join(data, "install_log.txt"), encoding="utf-8-sig", errors="replace") as f:
                    print(f.read(), flush=True)
                raise SystemExit(f"[try_setup] FAILED ({kind}): " + "; ".join(problems))
        finally:
            for k, v in old_env.items():
                os.environ.pop(k, None) if v is None else os.environ.update({k: v})
            close(app)
            time.sleep(2)
        log(f"a broken update ({kind}) left the previous version, open again after {round(time.time() - t0)} s: "
            f"{result['reason']}")


def portable(previous, folder):
    """Update a copy of `previous`, first with the app open, then with it closed."""
    data, copy = os.path.join(folder, "data"), os.path.join(folder, "My portable copy")
    os.makedirs(data)
    env = {"AED_APP_DIR": data, "AED_SHORTCUT_DIR": os.path.join(folder, "shortcuts")}
    for args, opens in ((["--silent"], True), (["--silent", "--no-open"], False)):
        shutil.rmtree(copy, ignore_errors=True)
        shutil.copytree(previous, copy)
        try:
            took = install(data, copy, [*args, "--dir", copy], env, opens)
        finally:
            close(copy)
            time.sleep(2)
        log(f"portable copy updated in {took} s, the app {'open' if opens else 'left closed'}")


def installed(folder):
    """The previous release updated by this one, then this one from nothing."""
    root, app = installer.ROOT, os.path.join(installer.ROOT, "App")
    config = os.path.join(root, "sites_config.json")
    if os.path.exists(root):
        raise SystemExit(f"[try_setup] {root} exists already: nothing was touched.")
    log("installing the previous release")
    subprocess.run([os.path.join(folder, "AutoDownloader_Setup.exe"), "--silent"], timeout=WAIT)
    wait_for("the previous release opening", lambda: running(app) and os.path.exists(config))
    time.sleep(20)                                   # its installer's last steps
    close(app)
    with open(config, encoding="utf-8") as f:
        settings = json.load(f)
    settings["settings"]["volume"] = 37              # something of the user's
    with open(config, "w", encoding="utf-8") as f:
        json.dump(settings, f)
    subprocess.Popen([os.path.join(app, "AutoDownloader.exe")], cwd=app)
    wait_for("the previous release opening again", lambda: running(app), 60)
    time.sleep(10)
    took = install(root, app, ["--silent"])
    with open(config, encoding="utf-8") as f:
        if json.load(f)["settings"].get("volume") != 37:
            raise SystemExit("[try_setup] FAILED: the settings were lost")
    log(f"the previous release was updated in {took} s, with its settings")
    close(app)
    time.sleep(5)

    subprocess.run(["taskkill", "/F", "/IM", "AutoDownloader.exe"], capture_output=True)
    time.sleep(3)
    shutil.rmtree(root)
    took = install(root, app, [])
    link = os.path.join(os.path.expanduser("~"), "Desktop", "AutoDownloader.lnk")
    if not os.path.exists(link):
        raise SystemExit("[try_setup] FAILED: no shortcut on the desktop")
    log(f"installed from nothing in {took} s, with its shortcut")
    close(app)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--portable", metavar="FOLDER", help="only update a copy of this app folder")
    args = ap.parse_args()
    if not os.path.exists(SETUP):
        raise SystemExit("[try_setup] no dist/AutoDownloader_Setup.exe: build it first")
    folder = tempfile.mkdtemp(prefix="aed_try_setup_")
    try:
        if args.portable:
            portable(args.portable, folder)
            broken(folder)
        elif os.environ.get("GITHUB_ACTIONS") != "true":
            raise SystemExit("[try_setup] this installs for real and deletes the app folder: "
                             "GitHub runners only (or --portable FOLDER)")
        else:
            subprocess.run(["gh", "release", "download", "--dir", folder, "--pattern", "AutoDownloader_*"],
                           check=True, timeout=600)
            installed(folder)
            with zipfile.ZipFile(os.path.join(folder, "AutoDownloader_Portable.zip")) as z:
                z.extractall(os.path.join(folder, "previous"))
            portable(os.path.join(folder, "previous"), folder)
            broken(folder)
        log("everything works")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    main()
