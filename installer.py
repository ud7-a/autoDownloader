"""Setup: installs the app, and updates it (core/updater.py starts it with --silent).

    AutoDownloader_Setup.exe                         asks, installs, opens the app
    AutoDownloader_Setup.exe --silent                an update: no questions, opens the app
    AutoDownloader_Setup.exe --silent --no-open      an update once the app was closed
    AutoDownloader_Setup.exe --silent --dir FOLDER   updates the portable copy in FOLDER
    AutoDownloader_Setup.exe --silent --status FILE  the app is still open, and waits

The old version stays until the new one is known to work:

  1. The new files are copied beside it and compared (stage, here).
  2. A detached PowerShell helper (HELPER) starts the new version there with
     --self-test (utils/start_check.py), then waits until the app has closed.
  3. Old files are moved aside, new ones moved in: renames, not copies.
  4. The new version is opened. If it doesn't say it opened, the old files go back.

While the app is closed a small window says what is going on (Show-Working).

A step that fails leaves, or puts back, the old version, and says so in a message.
install_log.txt has every step, install_result.json how it ended.

With --status the app stays open during 1 and 2. FILE says how far the setup is:
"copying", "testing", then "ready" (the app closes now) or "failed: why" (it never
had to). The app calls it off by deleting FILE.

With AED_SETUP_QUIET set there are no windows (tests, tools/try_setup.py).
"""
import ctypes
import json
import os
import re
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
        self.status = (argv[argv.index("--status") + 1:] or [""])[0] if "--status" in argv else ""


def fill_template(ps_content, values):
    """Put each value into its '{name}' slot. Every slot sits inside a
    single-quoted PowerShell string, where the only special character is ' --
    written ''. Unescaped, a profile like C:\\Users\\O'Brien ended the string
    early and the whole helper failed to parse, so nothing was installed."""
    for name, value in values.items():
        ps_content = ps_content.replace("{" + name + "}", str(value).replace("'", "''"))
    return ps_content


def tell(path, text):
    """Say how far it is, unless the app called it off (deleted the file)."""
    if path and os.path.exists(path):
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        except OSError:
            pass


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
$statusPath   = '{status_file}'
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
$bad          = $false                            # the new version itself doesn't work here
$cancelled    = $false

function Tell-App($text) {
    if ($statusPath -and (Test-Path -LiteralPath $statusPath)) {
        try { [IO.File]::WriteAllText($statusPath, $text) } catch {}
    }
}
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

# Has the app said it opened? Its file is there a moment before the version in it.
function Test-Opened($marker) {
    $file = Get-Item -LiteralPath $marker -ErrorAction SilentlyContinue
    return [bool]($file -and $file.Length -gt 0)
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
        while (-not (Test-Opened $marker)) {
            if ($p.HasExited) {
                Start-Sleep -Milliseconds 300
                if (Test-Opened $marker) { break }
                $why = 'the new version closed as soon as it started (code ' + $p.ExitCode + ')'
                if (Test-Path -LiteralPath ($marker + '.error')) { Log (Get-Content -LiteralPath ($marker + '.error') -Raw) }
                break
            }
            # A crash while it opens: PyInstaller's error box keeps the process there.
            $p.Refresh()
            if ($p.MainWindowTitle -like 'Unhandled exception*') {
                $why = 'the new version stopped with an error while it opened'
                try { Stop-Process -Id $p.Id -Force -ErrorAction Stop } catch {}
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
                $aside = Join-Path $stageDir $name
                if (Test-Path -LiteralPath $aside) { Remove-Item -LiteralPath $aside -Recurse -Force }
                New-Item -ItemType Directory -Force -Path $stageDir | Out-Null
                Move-Entry $target $aside
            }
            Move-Entry $kept $target
        } catch { $ok = $false; Log ("Could not put " + $name + " back: " + $_.Exception.Message) }
    }
    return $ok
}

# The window shown while the app is closed. It has a thread of its own, so it stays
# alive while this one copies and waits; $working is what the two share.
$working = [hashtable]::Synchronized(@{ title = ''; text = ''; stop = $false; error = ''; at = $null
                                        accent = '{accent}'; folder = (Split-Path -Parent $PSCommandPath) })
$workingXaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Auto Episodes Downloader" Width="400" SizeToContent="Height" WindowStyle="None" ResizeMode="NoResize"
        AllowsTransparency="True" Background="Transparent" ShowActivated="False" Topmost="True"
        WindowStartupLocation="CenterScreen" FontFamily="Segoe UI Variable Text, Segoe UI"
        UseLayoutRounding="True" TextOptions.TextFormattingMode="Ideal">
  <Border Background="#1B1B1B" CornerRadius="16" BorderBrush="#2F2F2F" BorderThickness="1" Padding="39,33,39,35">
    <StackPanel>
      <Image x:Name="Picture" Width="84" Height="84" Margin="0,0,0,16" RenderOptions.BitmapScalingMode="HighQuality"/>
      <TextBlock x:Name="Heading" Foreground="#ECEEF2" FontSize="20" FontWeight="ExtraBold" TextWrapping="Wrap"
                 TextAlignment="Center"/>
      <TextBlock x:Name="Words" Foreground="#A3A8B3" FontSize="15" Margin="0,4,0,22" TextWrapping="Wrap"
                 TextAlignment="Center"/>
      <Border Height="4" CornerRadius="2" Background="#2F2F2F" Width="320">
        <Border.Clip><RectangleGeometry Rect="0,0,320,4" RadiusX="2" RadiusY="2"/></Border.Clip>
        <Border x:Name="Piece" Width="90" HorizontalAlignment="Left" CornerRadius="2" Background="#F7A1C4">
          <Border.RenderTransform><TranslateTransform X="-90"/></Border.RenderTransform>
          <Border.Triggers><EventTrigger RoutedEvent="Loaded"><BeginStoryboard><Storyboard RepeatBehavior="Forever">
            <DoubleAnimation Storyboard.TargetProperty="(UIElement.RenderTransform).(TranslateTransform.X)"
                             From="-90" To="320" Duration="0:0:1.5"/>
          </Storyboard></BeginStoryboard></EventTrigger></Border.Triggers>
        </Border>
      </Border>
    </StackPanel>
  </Border>
</Window>
'@
$workingCode = {
    param($working, $xaml)
    try {
        Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase
        $window = [Windows.Markup.XamlReader]::Parse($xaml)
        $heading = $window.FindName('Heading'); $words = $window.FindName('Words')
        try {                                      # the app's typeface, icon and colour
            $base = New-Object Uri ($working.folder + '\')
            if ([IO.File]::Exists($working.folder + '\app.ttf')) {
                $window.FontFamily = New-Object Windows.Media.FontFamily $base, './#Schibsted Grotesk, Segoe UI'
            }
            if ($working.accent) { $window.FindName('Piece').Background = $working.accent }
            $bytes = New-Object IO.MemoryStream (,[IO.File]::ReadAllBytes($working.folder + '\app.ico'))
            $sizes = (New-Object Windows.Media.Imaging.IconBitmapDecoder $bytes, 'None', 'OnLoad').Frames
            $window.FindName('Picture').Source = $sizes | Sort-Object PixelWidth | Select-Object -Last 1
        } catch { $working.error = $_.Exception.Message }
        if (-not $window.FindName('Picture').Source) { $window.FindName('Picture').Visibility = 'Collapsed' }
        $heading.Text = $working.title; $words.Text = $working.text
        $window.Add_Closing({ if (-not $working.stop) { $_.Cancel = $true } })
        $window.Add_ContentRendered({ $window.Topmost = $false })   # seen once, it doesn't stay in the way
        $window.Add_SourceInitialized({
            if ($working.at) {                         # where the app was
                $scale = [Windows.PresentationSource]::FromVisual($window).CompositionTarget.TransformFromDevice
                $spot = $scale.Transform((New-Object Windows.Point $working.at[0], $working.at[1]))
                $window.Left = $spot.X - $window.Width / 2; $window.Top = $spot.Y - 130
            }
        })
        $timer = New-Object Windows.Threading.DispatcherTimer
        $timer.Interval = [TimeSpan]::FromMilliseconds(120)
        $timer.Add_Tick({
            if ($working.stop) { $timer.Stop(); $window.Close(); return }
            $heading.Text = $working.title; $words.Text = $working.text
        })
        $timer.Start()
        [void]$window.ShowDialog()
    } catch { $working.error = $_.Exception.Message }
}
# The middle of the app's window, asked while it is still open.
function Find-Place {
    if ($quiet) { return }
    try {
        Add-Type -AssemblyName UIAutomationClient -ErrorAction Stop
        foreach ($p in Get-Windowed) {
            $handle = (Get-Process -Id $p.ProcessId).MainWindowHandle
            if (-not $handle -or $handle -eq [IntPtr]::Zero) { continue }
            $box = [Windows.Automation.AutomationElement]::FromHandle($handle).Current.BoundingRectangle
            if ($box.Width -gt 300 -and $box.X -gt -30000) { $working.at = @(($box.X + $box.Width / 2), ($box.Y + $box.Height / 2)) }
        }
    } catch {}
}
function Show-Working($title, $text) {
    if ($quiet -or -not ($openAfter -or -not $silent)) { return }
    $working.title = $title; $working.text = $text
    if ($script:workingShell) { return }
    # Copies: a file of the new version that is in use couldn't be moved into place.
    $assets = Join-Path $stageDir '_internal\assets'
    Copy-Item -LiteralPath (Join-Path $assets 'fonts\SchibstedGrotesk-Variable.ttf') (Join-Path $working.folder 'app.ttf')
    Copy-Item -LiteralPath (Join-Path $assets 'app_icon.ico') (Join-Path $working.folder 'app.ico')
    try {
        $space = [RunspaceFactory]::CreateRunspace()
        $space.ApartmentState = 'STA'; $space.ThreadOptions = 'ReuseThread'
        $space.Open()
        $script:workingShell = [PowerShell]::Create()
        $script:workingShell.Runspace = $space
        [void]$script:workingShell.AddScript($workingCode).AddArgument($working).AddArgument($workingXaml)
        $script:workingWait = $script:workingShell.BeginInvoke()
    } catch { Log ("Window not shown: " + $_.Exception.Message) }
}
function Close-Working {
    if (-not $script:workingShell) { return }
    $working.stop = $true
    [void]$script:workingWait.AsyncWaitHandle.WaitOne(5000)
    if ($working.error) { Log ("Window: " + $working.error) }
    $script:workingShell = $null
}

function Show-Message($text, $icon) {
    Close-Working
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

$updating = Test-Path -LiteralPath $appExe
$doing = if ($updating) { 'Updating the app' } else { 'Installing the app' }
Find-Place
if (-not $statusPath) { Show-Working $doing 'Checking that the new version works on this PC.' }

# 1. The new version has to start before the old one is closed or touched.
Log 'Step 1: Starting the new version where it was unpacked...'
Tell-App 'testing'
$reason = Start-Checked (Join-Path $stageDir 'AutoDownloader.exe') '--self-test' $openSeconds
$bad = [bool]$reason
if (-not $reason) {
    Log ("It starts: version " + $version)
    $short = $version -replace '^(\d+\.\d+)\.0$', '$1'
    $doing = $(if ($updating) { 'Updating to ' } else { 'Installing ' }) + $short
}

# 2. The app closes by itself (settings saved); what is left of it is ended, unless
# it was told to wait: then it is still in use.
$hadWatcher = [bool]@(Get-App | Where-Object { $_.CommandLine -match '--watcher' })
if (-not $reason) {
    Log 'Step 2: Waiting for the app to close...'
    Find-Place
    Tell-App 'ready'
    Show-Working $doing 'Closing the app.'
    if (-not $silent) {
        foreach ($p in Get-Windowed) { try { [void](Get-Process -Id $p.ProcessId).CloseMainWindow() } catch {} }
    }
    $until = (Get-Date).AddSeconds($closeSeconds)
    while (@(Get-Windowed).Count -and (Get-Date) -lt $until) {
        if ($statusPath -and -not (Test-Path -LiteralPath $statusPath)) { break }
        Start-Sleep -Milliseconds 300
    }
    if (@(Get-Windowed).Count) {
        if ($statusPath) { $reason = 'the app was still in use'; $cancelled = $true }
        elseif (-not $openAfter) { $reason = 'the app was opened again'; $cancelled = $true }
    } elseif ($statusPath -and -not (Test-Path -LiteralPath $statusPath)) {
        $reason = 'it was called off'; $cancelled = $true       # closed by the user meanwhile
    }
}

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

# 3. Swap.
$hadOld = Test-Path -LiteralPath $appExe
$safe = $true                                     # the previous version is (back) in place
if (-not $reason) {
    Log 'Step 3: Putting the new version in place...'
    Show-Working $doing $(if ($updating) { 'The app opens again by itself in a moment.' } else { 'The app opens by itself in a moment.' })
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
        $bad = $true
        Log ("Failed: " + $reason)
        Show-Working "$short didn't open" 'Putting back the version you had.'
        Stop-App
        if ($hadOld) { $safe = Restore-Files }
    } else { Log ("It opened: version " + $version) }
}
if ($reason) {
    Log ("NOT INSTALLED: " + $reason)
    # Open again what the update closed.
    if ($openAfter -and $hadOld -and $safe -and -not $cancelled -and -not @(Get-Windowed).Count) {
        Start-Process -FilePath $appExe -WorkingDirectory $destDir
    }
}
Close-Working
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

$result = @{ ok = (-not $reason); version = $version; reason = $reason; bad = $bad; cancelled = $cancelled; at = (Get-Date -Format 's') } | ConvertTo-Json
try { [IO.File]::WriteAllText($resultPath, $result) } catch {}
Log 'Finished.'

if (-not $reason) {
    if (-not $silent) { Show-Message ("Auto Episodes Downloader " + $version + " is installed. There is a shortcut on your desktop.") 'Information' }
    if ($statusPath) { Remove-Item -LiteralPath $statusPath -Force }
} elseif ($statusPath -and $safe) {
    Tell-App ('failed: ' + $reason)               # the app says so, now or when it opens
} elseif ($openAfter -or -not $silent) {          # closed by the user: the app says so when it opens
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


def accent(data):
    """The user's own colour (Settings > Appearance), or ""."""
    try:
        with open(os.path.join(data, "sites_config.json"), encoding="utf-8") as f:
            color = str(json.load(f)["settings"].get("accent_color") or "")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ""
    return color if re.fullmatch(r"#[0-9a-fA-F]{6}", color) else ""


def values(opts, launcher, desktop="", open_seconds=180, close_seconds=20):
    """The helper's slots."""
    return {"dest_dir": opts.dest, "stage_dir": opts.stage, "old_dir": opts.old, "data_dir": opts.data,
            "desktop_dir": desktop, "launcher_exe": launcher, "status_file": opts.status,
            "accent": accent(opts.data),
            "is_silent_update": opts.silent,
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
    """Nothing was touched yet. An update has closed the app: open it again. With
    --status it is still open, and says it itself."""
    data = opts.data if opts else os.environ.get("AED_APP_DIR") or ROOT
    try:
        os.makedirs(data, exist_ok=True)
        with open(os.path.join(data, "install_result.json"), "w", encoding="utf-8") as f:
            json.dump({"ok": False, "version": "", "reason": str(why), "bad": False, "cancelled": False}, f)
    except OSError:
        pass
    if opts and opts.status:
        tell(opts.status, f"failed: {why}")
        return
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
        tell(opts.status, "copying")
        stage(os.path.join(sys._MEIPASS, "AutoDownloader"), opts.stage)
        start_helper(fill_template(HELPER, values(opts, sys.executable, close_seconds=60 if opts.status else 20)))
    except Exception as e:
        failed(opts, e)
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
