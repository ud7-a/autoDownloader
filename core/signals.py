from PyQt6.QtCore import QObject, pyqtSignal

class WorkerSignals(QObject):
    update_status = pyqtSignal(str, str) 
    update_progress = pyqtSignal(int, int) 
    update_buttons = pyqtSignal(bool, bool, bool) 
    task_finished = pyqtSignal(list) 
    history_updated = pyqtSignal()
    add_active_download = pyqtSignal(int)
    update_active_download = pyqtSignal(int, str)
    update_active_bar = pyqtSignal(int, int)
    remove_active_download = pyqtSignal(int)
    task_started = pyqtSignal()
    task_cancelled = pyqtSignal()
    # A newer release (core/updater.py): {"version", "url", "size", "sha256",
    # "notes", "page", "manual"}.
    update_available = pyqtSignal(dict)
    # A check from the "Check for updates" button that found no update: (level, message).
    update_check_result = pyqtSignal(str, str)
    # An update wasn't installed the last time: {"version", "reason", "bad"}.
    update_not_installed = pyqtSignal(dict)
    add_picked_step = pyqtSignal(object, str)
    concurrency_changed = pyqtSignal(str)   # human-readable auto-concurrency state
    remote_commands_received = pyqtSignal(list)
    # Settings changed on the paused download screen: {"limit", "auto", "headless"}.
    # The Downloader tab mirrors them so its controls and saved settings agree.
    paused_settings_changed = pyqtSignal(dict)
    # A run ended on its own (not cancelled by the user), success or not:
    # {"profile": str, "episodes": [ints actually in the run], "failed": [ints],
    #  "cancelled": [ints the user cancelled one by one]}.
    # task_finished only fires when something succeeded, so it can't report a
    # run where everything failed.
    run_report = pyqtSignal(dict)
    # Where the run's episodes come from now: {"source": "torrent" | "website"}.
    # When a torrent run hands episodes to the website, also "why": {episode:
    # the reason, as run_outcome's}, "done" (landed already) and "total".
    run_source = pyqtSignal(dict)
    # A downloaded episode turned out to be another one (core/episode_check.py):
    # {"profile", "ep", "why", "path", "aside": True (set aside, another release
    # is tried) or False (found later: it's still in the Library)}.
    episode_doubted = pyqtSignal(dict)
    # A profile's known episode range grew (a Watchlist check found newer
    # episodes); carries the profile name so an open Downloader can widen its boxes.
    profile_limits_changed = pyqtSignal(str)
    # A Watchlist / Discord download's episode is only out in HD so far: a
    # core.hd_choice.Request for the window to answer (HD now, or wait for FHD).
    hd_choice_needed = pyqtSignal(object)

# We instantiate it here so it's a true global singleton
signals = WorkerSignals()