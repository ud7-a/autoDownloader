"""Windows Defender and the app's folder.

Until 5.2 the installer asked Defender to skip the whole folder, where any program
can write: whatever landed there was never scanned. It no longer asks. Taking the
old exception off needs an administrator, so Settings > Help has a button for it.
"""
from utils.config import DEFAULT_APP_DIR, IS_ISOLATED

SETTING = "defender_scans_folder"      # True: nothing to take off (a new install), or done


def scan_folder_script(folder=DEFAULT_APP_DIR):
    path = "'" + folder.replace("'", "''") + "'"
    return "\n".join([
        "$ErrorActionPreference = 'Stop'",
        "try {",
        f"  Remove-MpPreference -ExclusionPath {path}",
        f"  if ((Get-MpPreference).ExclusionPath -contains {path}) {{ exit 2 }}",
        "} catch { exit 1 }",
        "exit 0",
    ])


def scan_folder():
    """Take the exception off (Windows asks for permission). The exit code, 0 when
    done; utils.mpvnet.ERROR_CANCELLED when the user said no."""
    if IS_ISOLATED:
        return 1                       # the sandbox and the tests never touch Defender
    from utils.mpvnet import run_elevated_powershell
    return run_elevated_powershell(scan_folder_script())
