"""Setup: installs the app, and updates it (core/updater.py starts it with --silent).

    AutoDownloader_Setup.exe                         asks, installs, opens the app
    AutoDownloader_Setup.exe --silent                an update: no questions, opens the app
    AutoDownloader_Setup.exe --silent --no-open      an update once the app was closed
    AutoDownloader_Setup.exe --silent --dir FOLDER   updates the portable copy in FOLDER

The old version stays until the new one is known to work:

  1. The new files are copied beside it and compared (stage, here).
  2. A detached PowerShell helper (HELPER) waits until the app has closed, then
     starts the new version there with --self-test (utils/start_check.py).
  3. Old files are moved aside, new ones moved in: renames, not copies.
  4. The new version is opened. If it doesn't say it opened, the old files go back.

A step that fails leaves, or puts back, the old version, and says so in a message.
install_log.txt has every step, install_result.json how it ended.

With AED_SETUP_QUIET set there are no messages (tests, tools/try_setup.py).
"""
import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

APP_EXE = "AutoDownloader.exe"
ROOT = r"C:\Auto Episodes Downloader"
TITLE = "Auto Episodes Downloader Setup"
CREATE_NO_WINDOW = 0x08000000


class Options:
    """What to install where, from the command line."""

    def __init__(self, argv, executable=""):
        # Old updaters ran the setup from inside the app folder, without --silent.
        self.silent = "--silent" in argv or "Auto Episodes Downloader" in executable
        self.open = "--no-open" not in argv
        folder = ""
        if "--dir" in argv:
            folder = (argv[argv.index("--dir") + 1:] or [""])[0]
            if not os.path.isfile(os.path.join(folder, APP_EXE)):
                raise ValueError(f"there is no {APP_EXE} in the folder to update ({folder or 'none given'})")
        self.portable = bool(folder)
        if folder:
            # Only our own files there are touched: people unpack it into Downloads.
            self.dest = os.path.abspath(folder)
            self.stage = os.path.join(self.dest, "_update_new")
            self.old = os.path.join(self.dest, "_update_old")
        else:
            self.dest = os.path.join(ROOT, "App")
            self.stage = os.path.join(ROOT, "App_new")
            self.old = os.path.join(ROOT, "App_old")
        self.data = os.environ.get("AED_APP_DIR") or ROOT


def fill_template(ps_content, values):
    """Put each value into its '{name}' slot. Every slot sits inside a
    single-quoted PowerShell string, where the only special character is ' --
    written ''. Unescaped, a profile like C:\\Users\\O'Brien ended the string
    early and the whole helper failed to parse, so nothing was installed."""
    for name, value in values.items():
        ps_content = ps_content.replace("{" + name + "}", str(value).replace("'", "''"))
    return ps_content


def listing(folder):
    """{relative path: size} of every file in `folder`."""
    return {os.path.relpath(os.path.join(root, f), folder): os.path.getsize(os.path.join(root, f))
            for root, _dirs, files in os.walk(folder) for f in files}


def stage(src, folder, attempts=5, wait=2):
    """Copy the new version to `folder` and compare: a full disk or a virus scanner
    holding a file must never end as half an app. Raises OSError."""
    wanted = listing(src)
    if APP_EXE not in wanted:
        raise OSError("the setup file is damaged")
    for attempt in range(1, attempts + 1):
        try:
            if os.path.exists(folder):
                shutil.rmtree(folder)
            shutil.copytree(src, folder)
            if listing(folder) == wanted:
                return
            problem = OSError("some files were not copied")
        except OSError as e:                       # shutil.Error is one too
            problem = OSError(e.strerror or "some files couldn't be copied")
        if attempt < attempts:
            time.sleep(wait)
    shutil.rmtree(folder, ignore_errors=True)
    raise problem


# Slots: see values() below. Messages end in $reason, which the user reads.
HELPER = r"""$ErrorActionPreference = 'SilentlyContinue'

$destDir      = '{dest_dir}'
$stageDir     = '{stage_dir}'
$oldDir       = '{old_dir}'
$dataDir      = '{data_dir}'
$desktopDir   = '{desktop_dir}'
$launcherExe  = '{launcher_exe}'
$silent       = '{is_silent_update}' -eq 'True'
$openAfter    = '{open_after}' -eq 'True'
$portable     = '{is_portable}' -eq 'True'
$openSeconds  = [int]'{open_seconds}'
$closeSeconds = [int]'{close_seconds}'
$quiet        = [bool]$env:AED_SETUP_QUIET
$appExe       = Join-Path $destDir 'AutoDownloader.exe'
$logPath      = Join-Path $dataDir 'install_log.txt'
$resultPath   = Join-Path $dataDir 'install_result.json'
$launcherDir  = Split-Path -Parent $launcherExe
$launcherName = Split-Path -Leaf $launcherExe
$ln           = $launcherName.ToLower()
$version      = ''
$reason       = ''

function Log($m) { try { Add-Content -LiteralPath $logPath -Value ((Get-Date -Format 'HH:mm:ss') + ' ' + $m) -Encoding UTF8 } catch {} }

# This copy of the app only: another one (portable, or another folder) is left alone.
function Get-App {
    $inside = $destDir.TrimEnd('\') + '\'
    @(Get-CimInstance Win32_Process -Filter "Name='AutoDownloader.exe' OR Name='autoDownload.exe'" |
        Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($inside, [StringComparison]::OrdinalIgnoreCase) })
}
# Ask @(Get-Windowed).Count: PowerShell 5.1 has no Count on a single process.
function Get-Windowed { @(Get-App | Where-Object { $_.CommandLine -notmatch '--watcher' }) }
function Stop-App {
    foreach ($p in Get-App) { try { Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop } catch {} }
    Start-Sleep -Milliseconds 800
}

# Renames, so a file is never half there. Something can hold one for a moment (a
# virus scanner, a program just closed), so it is tried for 15 s.
function Move-Entry($from, $to) {
    for ($try = 1; ; $try++) {
        try {
            if ([IO.Directory]::Exists($from)) { [IO.Directory]::Move($from, $to) } else { [IO.File]::Move($from, $to) }
            return
        } catch {
            if ($try -ge 15) { throw }
            Start-Sleep -Seconds 1
        }
    }
}
function Remove-Folder($path) {
    for ($try = 1; $try -le 5 -and (Test-Path -LiteralPath $path); $try++) {
        try { Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction Stop; Log ("Removed " + $path) }
        catch { if ($try -eq 5) { Log ("Could not remove " + $path + ": " + $_.Exception.Message) } else { Start-Sleep -Seconds 1 } }
    }
}

# Start $exe and wait until it says it opened: it writes its version into the file
# AED_OPENED_FILE names (utils/start_check.py). Returns why not, or ''.
function Start-Checked($exe, $argument, $seconds) {
    $marker = Join-Path $env:TEMP ('aed_opened_' + [Guid]::NewGuid().ToString('N') + '.txt')
    $env:AED_OPENED_FILE = $marker
    $why = ''
    try {
        $start = @{ FilePath = $exe; WorkingDirectory = (Split-Path -Parent $exe); PassThru = $true; ErrorAction = 'Stop' }
        if ($argument) { $start.ArgumentList = $argument }
        $p = Start-Process @start
        $null = $p.Handle                         # or its exit code is lost
        $until = (Get-Date).AddSeconds($seconds)
        while (-not (Test-Path -LiteralPath $marker)) {
            if ($p.HasExited) {
                Start-Sleep -Milliseconds 300
                if (Test-Path -LiteralPath $marker) { break }
                $why = 'the new version closed as soon as it started (code ' + $p.ExitCode + ')'
                if (Test-Path -LiteralPath ($marker + '.error')) { Log (Get-Content -LiteralPath ($marker + '.error') -Raw) }
                break
            }
            if ((Get-Date) -gt $until) {
                $why = 'the new version did not open within ' + $seconds + ' seconds'
                try { Stop-Process -Id $p.Id -Force -ErrorAction Stop } catch {}
                break
            }
            Start-Sleep -Milliseconds 300
        }
        if (-not $why) {
            Start-Sleep -Milliseconds 200
            $script:version = ([string](Get-Content -LiteralPath $marker -Raw)).Trim()
            if ($argument -eq '--self-test' -and -not $p.WaitForExit(20000)) { Stop-Process -Id $p.Id -Force }
        }
    } catch { $why = 'the new version could not be started: ' + $_.Exception.Message }
    Remove-Item Env:AED_OPENED_FILE
    Remove-Item -LiteralPath $marker, ($marker + '.error') -Force
    return $why
}

# WScript.Shell can't write a path with letters outside the PC's code page (a user
# name in Arabic on an English Windows): no shortcut. The shell's own interface can.
$linkCode = @'
using System; using System.Runtime.InteropServices; using System.Runtime.InteropServices.ComTypes;
[ComImport, Guid("00021401-0000-0000-C000-000000000046")] class ShellLink { }
[ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
interface IShellLinkW {
    void GetPath(IntPtr f, int n, IntPtr d, uint g); void GetIDList(out IntPtr p); void SetIDList(IntPtr p);
    void GetDescription(IntPtr s, int n); void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string s);
    void GetWorkingDirectory(IntPtr s, int n); void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string s);
    void GetArguments(IntPtr s, int n); void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string s);
    void GetHotkey(out short k); void SetHotkey(short k); void GetShowCmd(out int c); void SetShowCmd(int c);
    void GetIconLocation(IntPtr s, int n, out int i); void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string s, int i);
    void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string s, uint r); void Resolve(IntPtr h, uint f);
    void SetPath([MarshalAs(UnmanagedType.LPWStr)] string s);
}
public static class AedLink {
    public static void Save(string link, string target, string folder) {
        var l = (IShellLinkW)new ShellLink();
        l.SetPath(target); l.SetWorkingDirectory(folder); l.SetIconLocation(target, 0);
        ((IPersistFile)l).Save(link, true);
    }
}
'@
function New-Shortcut($link, $target, $folder) {
    try {
        Add-Type -TypeDefinition $linkCode -ErrorAction Stop
        [AedLink]::Save($link, $target, $folder)
    } catch {
        Log ("Shortcut, first way: " + $_.Exception.Message)
        $sc = (New-Object -ComObject WScript.Shell).CreateShortcut($link)
        $sc.TargetPath = $target; $sc.WorkingDirectory = $folder; $sc.IconLocation = $target + ',0'
        $sc.Save()
    }
}

$swapped = New-Object System.Collections.ArrayList
function Install-Files {
    New-Item -ItemType Directory -Force -Path $destDir, $oldDir | Out-Null
    foreach ($entry in @(Get-ChildItem -LiteralPath $stageDir -Force)) {
        $target = Join-Path $destDir $entry.Name
        [void]$swapped.Add($entry.Name)
        if (Test-Path -LiteralPath $target) { Move-Entry $target (Join-Path $oldDir $entry.Name) }
        Move-Entry $entry.FullName $target
    }
}
function Restore-Files {
    Log 'Putting the previous version back...'
    $ok = $true
    foreach ($name in $swapped) {
        $target = Join-Path $destDir $name
        $kept = Join-Path $oldDir $name
        if (-not (Test-Path -LiteralPath $kept)) { continue }       # never moved, or wasn't there before
        try {
            if (Test-Path -LiteralPath $target) {
                $bad = Join-Path $stageDir $name
                if (Test-Path -LiteralPath $bad) { Remove-Item -LiteralPath $bad -Recurse -Force }
                New-Item -ItemType Directory -Force -Path $stageDir | Out-Null
                Move-Entry $target $bad
            }
            Move-Entry $kept $target
        } catch { $ok = $false; Log ("Could not put " + $name + " back: " + $_.Exception.Message) }
    }
    return $ok
}

function Show-Message($text, $icon) {
    if ($quiet) { return }
    try {
        Add-Type -AssemblyName System.Windows.Forms
        [void][System.Windows.Forms.MessageBox]::Show($text, 'Auto Episodes Downloader', 'OK', $icon)
    } catch { Log ("Message not shown: " + $_.Exception.Message) }
}

try { New-Item -ItemType Directory -Force -Path $dataDir | Out-Null } catch {}
try { Set-Content -LiteralPath $logPath -Value '=== AUTO DOWNLOADER INSTALL LOG ===' -Encoding UTF8 } catch {}
Remove-Item -LiteralPath $resultPath -Force
Log ("Date: " + (Get-Date))
Log ("Setup: " + $launcherExe)
Log ("Into: " + $destDir + " (portable: " + $portable + ", silent: " + $silent + ", open: " + $openAfter + ")")

# An update cut off between its two renames (a power cut) left the old files aside.
if ((Test-Path -LiteralPath (Join-Path $oldDir 'AutoDownloader.exe')) -and -not (Test-Path -LiteralPath $appExe)) {
    Log 'An earlier update was cut off: its old files go back first.'
    foreach ($entry in @(Get-ChildItem -LiteralPath $oldDir -Force)) {
        $target = Join-Path $destDir $entry.Name
        if (-not (Test-Path -LiteralPath $target)) { try { Move-Entry $entry.FullName $target } catch { Log $_.Exception.Message } }
    }
}
Remove-Folder $oldDir

# 1. The app closes by itself (settings saved); what is left of it is ended.
Log 'Step 1: Waiting for the app to close...'
$hadWatcher = [bool]@(Get-App | Where-Object { $_.CommandLine -match '--watcher' })
if (-not $silent) {
    foreach ($p in Get-Windowed) { try { [void](Get-Process -Id $p.ProcessId).CloseMainWindow() } catch {} }
}
$until = (Get-Date).AddSeconds($closeSeconds)
while (@(Get-Windowed).Count -and (Get-Date) -lt $until) { Start-Sleep -Milliseconds 500 }
if (-not $openAfter -and @(Get-Windowed).Count) { $reason = 'the app was opened again' }

# Very old updaters put this setup in the app's place, as AutoDownloader.exe: move it
# out, and the app back in.
if (-not $portable -and ($ln -eq 'autodownloader.exe' -or $ln -eq 'autodownload.exe') -and ($launcherDir -eq $destDir)) {
    $aside = Join-Path (Split-Path -Parent $destDir) 'AutoDownloader_Setup.exe'
    Log ("Old kind of update: moving the setup to " + $aside)
    try {
        if (Test-Path -LiteralPath $aside) { Remove-Item -LiteralPath $aside -Force }
        Move-Entry $launcherExe $aside
        $before = $launcherExe + '.old'
        if ((Test-Path -LiteralPath $before) -and -not (Test-Path -LiteralPath $launcherExe)) { Move-Entry $before $launcherExe }
    } catch { Log ("Failed: " + $_.Exception.Message) }
}

# 2. The new version has to start before the old one is touched.
if (-not $reason) {
    Log 'Step 2: Starting the new version where it was unpacked...'
    $reason = Start-Checked (Join-Path $stageDir 'AutoDownloader.exe') '--self-test' $openSeconds
}
if (-not $reason) {
    Log ("It starts: version " + $version)
    if (-not $openAfter -and @(Get-Windowed).Count) { $reason = 'the app was opened again' }
}

# 3. Swap.
$hadOld = Test-Path -LiteralPath $appExe
$safe = $true                                     # the previous version is (back) in place
if (-not $reason) {
    Log 'Step 3: Putting the new version in place...'
    if (@(Get-App | Where-Object { $_.CommandLine -match '--watcher' })) { $hadWatcher = $true }
    Stop-App
    try { Install-Files; Log 'Done.' }
    catch {
        $reason = 'its files are in use by another program'
        Log ("Failed: " + $_.Exception.Message)
        $safe = Restore-Files
    }
}

# 3b. Only this user, administrators and Windows may change the program; others may
# run it. Folders made on C:\ can be changed by every account on the PC, and the
# app starts with Windows. The settings beside App are left as they are.
if (-not $reason -and -not $portable) {
    try {
        $me = [Security.Principal.WindowsIdentity]::GetCurrent()
        $asAdmin = (New-Object Security.Principal.WindowsPrincipal $me).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
        $signedIn = (Get-CimInstance Win32_ComputerSystem).UserName
        if ($asAdmin -and $signedIn -and ($signedIn -ne $me.Name)) {
            # Set up with another account's password: the one who uses the app couldn't update it.
            Log 'Step 3b: set up by another account; permissions left as they are.'
        } else {
            & "$env:SystemRoot\System32\icacls.exe" $destDir /reset 2>&1 | Out-Null
            $out = & "$env:SystemRoot\System32\icacls.exe" $destDir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' ('*' + $me.User.Value + ':(OI)(CI)F') 2>&1
            Log ("Step 3b: permissions of the program folder: exit " + $LASTEXITCODE + " " + ($out -join ' '))
        }
    } catch { Log ("Step 3b failed: " + $_.Exception.Message) }
}

# 4. The shortcut.
if (-not $reason -and -not $portable) {
    Log 'Step 4: Desktop shortcut...'
    try {
        if (-not $desktopDir) { $desktopDir = [Environment]::GetFolderPath('Desktop') }
        New-Shortcut (Join-Path $desktopDir 'AutoDownloader.lnk') $appExe $destDir
    } catch { Log ("Shortcut failed: " + $_.Exception.Message) }
    if (-not $quiet) {
        try { Start-Process 'ie4uinit.exe' -ArgumentList '-show' -WindowStyle Hidden } catch {}
    }
}

# 5. Open it. If it doesn't, the previous version comes back.
if (-not $reason -and $openAfter) {
    Log 'Step 5: Opening the app...'
    $reason = Start-Checked $appExe '' $openSeconds
    if ($reason) {
        Log ("Failed: " + $reason)
        Stop-App
        if ($hadOld) { $safe = Restore-Files }
    } else { Log ("It opened: version " + $version) }
}
if ($reason) {
    Log ("NOT INSTALLED: " + $reason)
    # Open again what the update closed.
    if ($openAfter -and $hadOld -and $safe) { Start-Process -FilePath $appExe -WorkingDirectory $destDir }
}
# Opened, the app starts its watcher itself.
if (-not $openAfter -and $hadWatcher -and $safe -and -not @(Get-App | Where-Object { $_.CommandLine -match '--watcher' })) {
    Log 'Starting the background watcher again.'
    Start-Process -FilePath $appExe -ArgumentList '--watcher' -WorkingDirectory $destDir
}

# 6. Leftovers of this update and older ones. Only these exact names: the same
# folder holds the settings, the history, the browser's profile and the covers.
Log 'Step 6: Cleaning up...'
Remove-Folder $stageDir
if ($safe) { Remove-Folder $oldDir }              # otherwise the only good copy
if (-not $portable) {
    $rootDir = Split-Path -Parent $destDir
    Remove-Folder (Join-Path $rootDir 'App_temp')
    Remove-Folder (Join-Path $destDir 'App_new')
    foreach ($old in @(Get-ChildItem -LiteralPath $rootDir -Directory -Filter 'App_prev_*')) { Remove-Folder $old.FullName }
}
foreach ($folder in @($destDir, $launcherDir, (Split-Path -Parent $launcherDir))) {
    foreach ($name in 'AutoDownloader.exe.old', 'autoDownload.exe.old') {
        if ($folder) { Remove-Item -LiteralPath (Join-Path $folder $name) -Force }
    }
}

$result = @{ ok = (-not $reason); version = $version; reason = $reason; at = (Get-Date -Format 's') } | ConvertTo-Json
try { [IO.File]::WriteAllText($resultPath, $result) } catch {}
Log 'Finished.'

if (-not $reason) {
    if (-not $silent) { Show-Message ("Auto Episodes Downloader " + $version + " is installed. There is a shortcut on your desktop.") 'Information' }
} elseif ($openAfter -or -not $silent) {          # closed by the user: offered again next time
    if ($hadOld -and $safe) {
        $text = "The update wasn't installed: " + $reason + ".`n`nYou still have the version you had, and nothing of yours was changed."
    } elseif ($hadOld) {
        $text = "The update wasn't installed: " + $reason + ".`n`nThe previous version couldn't be put back either. Please run the setup again; your settings and episodes are safe."
    } else {
        $text = "Auto Episodes Downloader wasn't installed: " + $reason + "."
    }
    Show-Message ($text + "`n`nDetails: " + $logPath) 'Error'
}
try { Remove-Item -LiteralPath (Split-Path -Parent $PSCommandPath) -Recurse -Force } catch {}
"""


def values(opts, launcher, desktop="", open_seconds=180, close_seconds=20):
    """The helper's slots."""
    return {"dest_dir": opts.dest, "stage_dir": opts.stage, "old_dir": opts.old, "data_dir": opts.data,
            "desktop_dir": desktop, "launcher_exe": launcher, "is_silent_update": opts.silent,
            "open_after": opts.open, "is_portable": opts.portable,
            "open_seconds": open_seconds, "close_seconds": close_seconds}


def start_helper(filled):
    """Run the helper detached, so that it outlives the setup and the app."""
    folder = tempfile.mkdtemp(prefix="aed_setup_")
    path = os.path.join(folder, "install_helper.ps1")
    # With a BOM: Windows PowerShell 5.1 reads a .ps1 without one as the ANSI
    # code page, which garbles an Arabic or accented user name in the paths.
    with open(path, "w", encoding="utf-8-sig") as f:
        f.write(filled)
    # A packaged app started from here is a new app, not a part of this one.
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    # PowerShell, not VBScript (absent on Windows 11 24H2+ and hardened PCs).
    # -ExecutionPolicy Bypass: a Restricted policy would refuse the file.
    return subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
         "-WindowStyle", "Hidden", "-File", path],
        close_fds=True, env=env,
        # Not the inherited folder: a process sitting in the app folder keeps it in use.
        cwd=tempfile.gettempdir(), creationflags=CREATE_NO_WINDOW)


def say(message, flags):
    if os.environ.get("AED_SETUP_QUIET"):
        return 6                                   # yes
    return ctypes.windll.user32.MessageBoxW(0, message, TITLE, flags)


def failed(opts, why):
    """Nothing was touched yet. An update has closed the app: open it again."""
    data = opts.data if opts else os.environ.get("AED_APP_DIR") or ROOT
    try:
        os.makedirs(data, exist_ok=True)
        with open(os.path.join(data, "install_result.json"), "w", encoding="utf-8") as f:
            json.dump({"ok": False, "version": "", "reason": str(why)}, f)
    except OSError:
        pass
    app = os.path.join(opts.dest, APP_EXE) if opts else ""
    if opts and opts.silent and opts.open and os.path.isfile(app):
        try:
            subprocess.Popen([app], cwd=opts.dest, close_fds=True,
                             env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))
        except OSError:
            pass
    if opts is None or opts.open or not opts.silent:
        say(f"Auto Episodes Downloader wasn't installed: {why}.\n\nNothing was changed.", 0 | 16)


def main():
    if not getattr(sys, "frozen", False):
        print("This installer must be compiled to run.")
        return
    opts = None
    try:
        opts = Options(sys.argv[1:], sys.executable)
        if not opts.silent and say("This will install (or update) Auto Episodes Downloader on your system.\n\n"
                                   "Do you want to proceed?", 4 | 64) != 6:       # Yes/No; 6 is Yes
            sys.exit(0)
        stage(os.path.join(sys._MEIPASS, "AutoDownloader"), opts.stage)
        start_helper(fill_template(HELPER, values(opts, sys.executable)))
    except Exception as e:
        failed(opts, e)
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
