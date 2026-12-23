"""The download queue: what waits its turn behind the running download.

The engines run one download at a time (core/selenium_engine.py and
core/torrent_engine.py share one task id, one cancel event), so whatever is
asked for while one runs -- by the Watchlist, Discord, or the Downloader's own
Start -- waits in DownloadQueue and starts when the one before it has ended.

Two kinds of item:

  * a Watchlist / Discord download: the tuple (title, template, domain,
    newest episode, episodes spec[, release picked]) that
    DownloaderWidget.start_watch_download takes;
  * a download set up on the Downloader page: {"manual": True, "title": profile,
    "params": what DownloaderWidget._begin_download takes, less PREFS}. Its
    release was picked when it was queued, so nothing is asked when its turn
    comes: nobody may be at the PC then.

The waiting items are kept in the settings ("download_queue") as they change, so
a close or a crash doesn't lose them: the next launch offers them with the
unfinished download (DownloaderWidget.check_and_prompt_resume).
"""

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from core.signals import signals
from ui.episode_range import compact_episode_spec, spec_to_ranges
from utils.app_log import get as _get_log
from utils.config import app_settings, config_lock, save_config
from utils.naming import safe_folder_name

_log = _get_log(__name__)

SETTING = "download_queue"
FAILED_SETTING = "failed_downloads"
# Read from Settings when the download starts, not when it was queued -- and the
# webhook must not land in the settings file in the clear.
PREFS = ("headless", "webhook", "selected_sound", "volume", "concurrency")


# -------------------------------------------------------------------- the items

def is_manual(item):
    return isinstance(item, dict)


def manual_item(params):
    """A Downloader download (its _begin_download parameters) as a queue item."""
    return {"manual": True, "title": params.get("site") or "",
            "params": {k: v for k, v in params.items() if k not in PREFS}}


def title_of(item):
    return (item["title"] if is_manual(item) else item[0]) or "Anime"


def episodes_of(item):
    if is_manual(item):
        return sorted({int(e) for e in item["params"].get("episodes_list") or []})
    return sorted({e for a, b in spec_to_ranges(str(item[4])) for e in range(a, b + 1)})


def label(item):
    """"Black Clover 2nd Season, Ep 9 to 12"."""
    eps = episodes_of(item)
    if not eps:
        return title_of(item)
    spec = compact_episode_spec(eps)
    if spec == f"{eps[0]}-{eps[-1]}":
        spec = f"{eps[0]} to {eps[-1]}"
    return f"{title_of(item)}, Ep {spec}"


def with_episodes(item, episodes):
    """The same download for `episodes` alone: a retry of those that failed."""
    if is_manual(item):
        return dict(item, params=dict(item["params"], episodes_list=sorted(episodes)))
    return (*item[:4], compact_episode_spec(sorted(episodes)), *item[5:])


class Finished:
    """A run that ended on its own, or never could start, for Active Tasks'
    "Finished" list. `folder`: where its episodes are."""

    def __init__(self, item, report, folder=""):
        self.item, self.title, self.folder = item, title_of(item), folder
        self.episodes = sorted(set(report.get("episodes") or episodes_of(item)))
        self.failed = sorted(set(report.get("failed") or []) & set(self.episodes))
        self.cancelled = sorted((set(report.get("cancelled") or []) & set(self.episodes))
                                - set(self.failed))

    def saved(self):
        return {"item": to_saved([self.item])[0], "episodes": self.episodes, "failed": self.failed,
                "cancelled": self.cancelled, "folder": self.folder}

    @property
    def got(self):
        return [e for e in self.episodes if e not in self.failed and e not in self.cancelled]


def _folder(title):
    return (safe_folder_name(title) or "").casefold()


def same_download(a, b):
    """The same episodes of the same show: from one episode page, or into one
    folder (the Watchlist's and the Downloader's request for it)."""
    if episodes_of(a) != episodes_of(b):
        return False
    if not is_manual(a) and not is_manual(b) and a[1] and \
            (a[1] or "").rstrip("/") == (b[1] or "").rstrip("/"):
        return True
    return _folder(title_of(a)) == _folder(title_of(b))


def to_saved(items):
    """As the settings file keeps them (json turns tuples into lists)."""
    return [dict(i) if is_manual(i) else list(i) for i in items]


def from_saved(saved):
    """Back from the settings file; what can't be read is left out."""
    items = []
    for raw in saved if isinstance(saved, list) else []:
        try:
            if isinstance(raw, dict):
                item = manual_item(raw["params"])
                ok = bool(item["title"])
            else:
                item = tuple(raw)
                ok = len(item) >= 5
            if ok and episodes_of(item):
                items.append(item)
        except Exception:
            _log.warning("A queued download in the settings couldn't be read")
    return items


# -------------------------------------------------------------------- the queue

class DownloadQueue(QObject):
    """`items` wait; `running_item` is the run going now (None when idle)."""

    changed = pyqtSignal()             # the waiting items did, or a run began
    item_started = pyqtSignal(object)  # its turn came (not the user's own Start)
    ran_dry = pyqtSignal()             # had items, and not one of them could start
    finished_changed = pyqtSignal()    # the runs that have ended

    BUSY_MS = 250        # how often to look whether the engine has ended
    SETTLE_MS = 60       # then: its last signals are delivered first
    GIVE_UP_MS = 90_000  # an engine that never ends doesn't hold the queue for good

    def __init__(self, downloader, parent=None):
        super().__init__(parent)
        self.downloader = downloader
        self.items = []
        self.running_item = None
        self.finished = []             # Finished, oldest first, until seen and left
        self.result = None             # the last run's, once it ended on its own
        self.starting = False          # inside a start of ours: task_started is quiet
        self._waited = 0               # ms spent waiting for the engine to end
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._turn)
        signals.task_started.connect(self._on_started)
        signals.run_report.connect(self._on_report)     # comes before the run's end
        signals.task_finished.connect(self._on_ended)
        # Cancelled, or a run in which every episode failed: the next one's turn
        # either way. Dropping the queue is the user's answer (ask_cancel), taken
        # when it is given -- the engine's signal comes seconds later, twice, and
        # used to take downloads queued since with it.
        signals.task_cancelled.connect(self._on_ended)

    # -- what runs

    @property
    def running(self):
        return self.running_item is not None

    def _on_started(self):
        self.result = None
        if not self.starting:                      # Start, Retry or Resume
            self.running_item = manual_item(self.downloader.last_download_params or {})
        self.changed.emit()

    def _on_ended(self, *_args):
        self.running_item = None
        self.start_next()

    def _on_report(self, report):
        item = self.running_item or manual_item(self.downloader.last_download_params or {})
        run = Finished(item, report, getattr(self.downloader, "last_download_folder", ""))
        # What failed is kept in "failed_downloads": not offered as unfinished too.
        with config_lock:
            app_settings.pop("unfinished_session", None)
            save_config()
        if run.got or run.failed:                # not when every episode was cancelled
            self._record(run)

    def _record(self, run):
        self.result = run
        self.finished.append(run)
        self._finished_did_change()

    def _finished_did_change(self):
        saved = [run.saved() for run in self.failures()]
        with config_lock:
            if saved != (app_settings.get(FAILED_SETTING) or []):
                app_settings[FAILED_SETTING] = saved
                save_config()
        self.finished_changed.emit()

    def restore_failures(self):
        """What failed before the app was closed, not seen since."""
        for raw in app_settings.get(FAILED_SETTING) or []:
            try:
                item = from_saved([raw["item"]])[0]
                run = Finished(item, raw, str(raw.get("folder") or ""))
            except Exception:
                _log.warning("A failed download in the settings couldn't be read")
                continue
            if run.failed:
                self.finished.append(run)
        self.finished_changed.emit()

    # -- the runs that have ended

    def failures(self):
        return [run for run in self.finished if run.failed]

    def dismiss(self, run):
        self.finished = [r for r in self.finished if r is not run]
        self._finished_did_change()

    def clear_finished(self):
        if self.finished:
            self.finished = []
            self._finished_did_change()

    def retry(self, run, episodes=None):
        """Download the episodes of `run` that failed (or `episodes`) once more:
        now, or after what is waiting. They leave `run`: the new run reports them."""
        again = sorted(episodes or run.failed)
        if not again:
            return
        self.add([with_episodes(run.item, again)])
        run.episodes = [e for e in run.episodes if e not in again]
        run.failed = [e for e in run.failed if e not in again]
        run.cancelled = [e for e in run.cancelled if e not in again]
        if run.got or run.failed:
            self._finished_did_change()
        else:
            self.dismiss(run)
        self.start_next()

    # -- the room they need

    def space_needed(self, default_dir):
        """What the running download and those waiting still have to download:
        (target_dir, anime_folder, episodes) for each (utils/disk.check_space)."""
        import os
        runs = []
        if self.running:
            with config_lock:        # its episodes leave the session as they land
                left = (app_settings.get("unfinished_session") or {}).get("episodes") or []
            runs.append((self.running_item, len(left)))
        runs += [(i, len(episodes_of(i))) for i in self.items]
        out = []
        for item, count in runs:
            target = (item["params"].get("target_dir") if is_manual(item) else "") or default_dir
            out.append((target, os.path.join(target, safe_folder_name(title_of(item)) or "Anime"), count))
        return out

    def uses_profile(self, name):
        """Whether the run going now, or one waiting, downloads with profile `name`."""
        using = list(self.items)
        if self.running:
            using += [self.running_item, manual_item(self.downloader.last_download_params or {})]
        return any(_folder(title_of(i)) == _folder(name) for i in using)

    # -- the waiting items

    def save(self):
        with config_lock:
            app_settings[SETTING] = to_saved(self.items)
            save_config()

    def _set(self, items):
        self.items = list(items)
        self.save()
        self.changed.emit()

    def add(self, items):
        """Put `items` at the end; returns those that weren't running or waiting
        already. They start with start_next()."""
        there = self.items + ([self.running_item] if self.running else [])
        fresh = []
        for item in items:
            if not any(same_download(item, other) for other in there + fresh):
                fresh.append(item)
        if fresh:
            self._set(self.items + fresh)
        return fresh

    def put_first(self, item):
        self._set([item] + [i for i in self.items if not same_download(i, item)])

    def remove(self, index):
        if 0 <= index < len(self.items):
            self._set(self.items[:index] + self.items[index + 1:])

    def put_back(self, items, index):
        """Undo a removal: `items` at `index` again, less what was asked for since."""
        there = self.items + ([self.running_item] if self.running else [])
        items = [i for i in items if not any(same_download(i, other) for other in there)]
        if items:
            self._set(self.items[:index] + items + self.items[index:])
            self.start_next()

    def move(self, index, step):
        """Item `index`, `step` places later (-1: earlier)."""
        if 0 <= index < len(self.items):
            items = list(self.items)
            item = items.pop(index)
            items.insert(max(0, min(len(items), index + step)), item)
            self._set(items)

    def clear(self):
        self._set([])

    # -- whose turn it is

    def start_next(self):
        """Start the first waiting item once the engine is free. Never from inside
        the ending run's own signal: other listeners still have to see it end."""
        if self.items and not self._timer.isActive():
            self._waited = 0
            self._timer.start(0)

    def _turn(self):
        if self.running or not self.items:
            return
        # A cancelled engine takes seconds to wind down. A second run on top of it
        # clears its cancel event, and both then feed one progress page.
        if self.downloader.engine_busy():
            if self._waited < self.GIVE_UP_MS:
                self._waited += self.BUSY_MS
                self._timer.start(self.BUSY_MS)
                return
            _log.warning("The last download's engine hasn't ended; starting the next one anyway")
        elif self._waited:
            self._waited = 0
            self._timer.start(self.SETTLE_MS)
            return
        while self.items:
            item = self.items[0]
            self._set(self.items[1:])
            if self._start(item):
                self.item_started.emit(item)
                return
            # Said in a notice nobody may have seen: kept, to try again.
            self._record(Finished(item, {"failed": episodes_of(item)}))
        self.ran_dry.emit()

    def _start(self, item):
        """False when it can't start (its folder, profile or steps are missing):
        no signal will come from it, so the next one's turn is now."""
        self.starting, self.running_item = True, item
        started = False
        try:
            if is_manual(item):
                started = self.downloader.begin_queued(item["params"])
            else:
                started = self.downloader.start_watch_download(*item[:3], item[4], *item[5:6])
        except Exception:
            _log.exception("Starting a queued download failed: %s", label(item))
        finally:
            self.starting = False
            if not started:
                self.running_item = None
        return bool(started)


# ---------------------------------------------------------------- the questions

QUEUE, REPLACE = "queue", "replace"
CANCEL_ONE, CANCEL_ALL = "one", "all"


def waiting_words(items):
    """"Hyouken II, Ep 12 and 2 more"."""
    more = len(items) - 1
    return label(items[0]) + (f" and {more} more" if more > 0 else "")


def _ask(parent, heading, detail, answers, back, names=()):
    """`answers`: two (value, button text). The value chosen, or None. `names`: the
    anime `detail` names."""
    from PyQt6.QtCore import Qt
    from qfluentwidgets import BodyLabel, MessageBoxBase, PushButton, SubtitleLabel
    dialog = MessageBoxBase(parent)
    dialog.choice = None
    from ui.name_select import selectable
    text = selectable(BodyLabel(detail), names)
    text.setWordWrap(True)
    dialog.viewLayout.addWidget(SubtitleLabel(heading))
    dialog.viewLayout.addWidget(text)
    dialog.widget.setMinimumWidth(520)

    def answer(value):
        dialog.choice = value
        dialog.accept()
    (first, first_text), (second, second_text) = answers
    dialog.yesButton.setText(first_text)
    dialog.yesButton.clicked.disconnect()
    dialog.yesButton.clicked.connect(lambda: answer(first))
    button = PushButton(second_text)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(lambda: answer(second))
    dialog.buttonLayout.insertWidget(1, button, 1)
    dialog.cancelButton.setText(back)
    dialog.exec()
    return dialog.choice


def ask_busy_start(parent, running):
    """Start pressed while `running` (an item) downloads: QUEUE, REPLACE or None."""
    return _ask(parent, "A download is running",
                f"{label(running)} is downloading. Episodes it has finished are kept either way.",
                ((QUEUE, "Add to queue"), (REPLACE, "Stop it and start this")), "Cancel",
                (title_of(running),))


def ask_cancel(parent, waiting):
    """Cancel pressed with `waiting` behind it: CANCEL_ONE, CANCEL_ALL or None."""
    return _ask(parent, "Cancel downloading?",
                f"Waiting in the queue: {waiting_words(waiting)}. Episodes already finished are kept.",
                ((CANCEL_ONE, "Cancel just this one"), (CANCEL_ALL, "Cancel this and the queue")),
                "Keep downloading", (title_of(waiting[0]),))
