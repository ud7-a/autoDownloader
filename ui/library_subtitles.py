"""The Library's "Find Arabic subtitles" and "Fix subtitle timing": each run off
the GUI thread, their progress dialog, and what the results say. Moved out of
ui/watch_later_tab.py (which keeps subtitle_jobs, the episodes to check)."""
from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from qfluentwidgets import MessageBoxBase, SubtitleLabel, BodyLabel, ProgressBar

from ui.name_select import selectable


def describe_subtitle_check(results, gemini_missing=False):
    """(InfoBar kind, title, body) for SubsCheckThread's results
    [(label, {"added", "missing", "error"})]. `gemini_missing`: translation is
    on in Settings but has no Gemini key, so nothing could be translated."""
    from ui.downloader_tab import compact_episode_spec

    def eps(label, found):
        return f"{label + ' ' if label else ''}Ep {compact_episode_spec(sorted(found))}"
    def kept(engine):
        return "; ".join(eps(lbl, [e for e, en in r.get("kept", {}).items() if en == engine])
                         for lbl, r in results if engine in r.get("kept", {}).values())
    borrowed = "; ".join(eps(lbl, r["borrowed"]) for lbl, r in results if r.get("borrowed"))
    added = "; ".join(eps(lbl, r["added"]) for lbl, r in results if r["added"])
    machine = "; ".join(eps(lbl, r.get("machine", [])) for lbl, r in results if r.get("machine"))
    kept_gemini, kept_google = kept("gemini"), kept("google")
    missing = "; ".join(eps(lbl, r["missing"]) for lbl, r in results if r["missing"])
    error = next((r["error"] for _l, r in results if r["error"]), None)
    why = next((r.get("translate_error") for _l, r in results if r.get("translate_error")), None)
    lines = []
    if borrowed:
        lines.append(f"From another release of the episode: {borrowed}.")
    if added:
        lines.append(f"From SubDL: {added}.")
    if machine:
        lines.append(f"Machine-translated now (SubDL has none yet): {machine}.")
    if kept_gemini:
        lines.append(f"{kept_gemini} keeps its Gemini translation; SubDL has no human one yet.")
    if kept_google:                                 # made before Google Translate was removed
        lines.append(f"{kept_google} keeps its old Google Translate version"
                     + (f" -- Gemini couldn't redo it ({why.split(':', 1)[1].strip()}); try again later."
                        if why else "; add a Gemini key in Settings for a better one."))
    if missing:
        lines.append(f"No Arabic for {missing}" + (f" ({why.split(':', 1)[1].strip()})." if why else
                                                  "." if gemini_missing else
                                                  ": it has no English subtitles to translate."))
        if gemini_missing and not why:
            lines.append("Add a Gemini key in Settings > Subtitles to translate the English subtitles.")
    if error:
        hint = (" Check the SubDL key in Settings." if error.startswith(("HTTP 401", "HTTP 403"))
                else " Try again later.")
        return "warning", "SubDL couldn't be checked", f"SubDL: {error}.{hint} " + " ".join(lines)
    if borrowed or added or machine:
        return "success", "Arabic subtitles added", " ".join(lines) + " They play in mpv.net from now on."
    if missing or (kept_google and why):
        return "warning", "Some episodes still lack good Arabic", " ".join(lines)
    return "info", "No human subtitles on SubDL yet", " ".join(lines)


def moved_words(pieces):
    """"2.4 s later", or "in 3 parts" when the release was cut differently."""
    from utils.sub_timing import SAME
    if len(pieces) > 1 and any(abs(s) > SAME for _at, s in pieces):
        return f"in {len(pieces)} parts, its release was cut differently"
    shift = pieces[0][1]
    return f"{abs(shift):.1f} s {'later' if shift > 0 else 'earlier'}"


def describe_timing(results):
    """(InfoBar kind, title, body) for TimingThread's results [(label, {ep: (verdict, pieces)})]."""
    from ui.downloader_tab import compact_episode_spec
    from utils.sub_timing import MOVED, RIGHT, UNSURE

    def of(verdict):
        found = [(label, sorted(ep for ep, (v, _p) in r.items() if v == verdict)) for label, r in results]
        return "; ".join(f"{label + ' ' if label else ''}Ep {compact_episode_spec(eps)}" for label, eps in found if eps)
    lines = [f"{label + ' ' if label else ''}Ep {ep} moved {moved_words(pieces)}."
             for label, r in results for ep, (v, pieces) in sorted(r.items()) if v == MOVED]
    moved, right, unsure, unheard = bool(lines), of(RIGHT), of(UNSURE), of(None)
    if right:
        lines.append(f"Already in time: {right}.")
    if unsure:
        lines.append(f"Left as it was: {unsure}. Its lines don't match the sound well enough to be sure.")
    if unheard:
        lines.append(f"Couldn't read the sound of {unheard}. This needs mpv.net.")
    body = " ".join(lines)
    if moved:
        return "success", "Subtitle timing fixed", body
    if right and not unsure and not unheard:
        return "success", "Subtitles are in time", body
    return "warning", "Nothing was changed", body


def subtitle_step(text):
    """(where the current episode is, 0-1; creeps) for a status line from
    arabic_subs: SubDL is quick, a Gemini translation takes about a minute
    (one request, so its bar creeps)."""
    if "(Gemini)" in text:
        return 0.2, True
    if "SubDL" in text:
        return 0.1, False
    return None, False


class SubsProgressDialog(MessageBoxBase):
    """The Library's "Find Arabic subtitles", shown in the middle of the window:
    what is happening to which episode, and a bar across all of them. Hide
    leaves it running; the result then comes as a notification."""
    CREEP_SECONDS = 12                # a Gemini request (~25 s): the bar eases towards 90%

    def __init__(self, title, total, parent=None, heading="Arabic subtitles for {}"):
        super().__init__(parent)
        self.total, self.complete, self.episodes_done = max(1, total), False, 0
        self._frac, self._creep_from, self._creep_start = 0.0, None, 0.0
        heading = selectable(SubtitleLabel(heading.format(title)), title)
        heading.setWordWrap(True)
        self.viewLayout.addWidget(heading)
        self.lbl_count = BodyLabel("")
        self.lbl_count.setStyleSheet("color: #b8b8b8; background: transparent;")
        self.viewLayout.addWidget(self.lbl_count)
        self.bar = ProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.viewLayout.addSpacing(4)
        self.viewLayout.addWidget(self.bar)
        self.lbl_status = BodyLabel("Starting…")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setMinimumHeight(44)
        self.lbl_status.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.viewLayout.addWidget(self.lbl_status)
        self.widget.setFixedWidth(500)       # the result text wraps instead of widening it
        self.yesButton.setText("Hide")
        self.yesButton.setToolTip("Keeps going in the background; you get a notification when it's done.")
        self.cancelButton.hide()
        self._timer = QTimer(self)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._tick)
        self._update_count()

    def _update_count(self):
        if self.complete:
            self.lbl_count.setText(f"{self.total} of {self.total} episodes checked")
        else:
            self.lbl_count.setText(f"Episode {min(self.episodes_done + 1, self.total)} of {self.total}")

    def _show_value(self):
        self.bar.setValue(int(1000 * (self.episodes_done + min(self._frac, 1.0)) / self.total))

    def _tick(self):
        import math
        import time
        if self._creep_from is None:
            return
        t = time.monotonic() - self._creep_start
        self._frac = self._creep_from + (0.9 - self._creep_from) * (1 - math.exp(-t / self.CREEP_SECONDS))
        self._show_value()

    def set_status(self, text):
        """A status line from arabic_subs ("Ep 9: Looking for … on SubDL...")."""
        import time
        if self.complete:
            return
        self.lbl_status.setText(text.replace("...", "…"))
        frac, creeps = subtitle_step(text)
        if frac is not None and frac >= self._frac:
            self._frac = frac
            self._creep_from, self._creep_start = (frac, time.monotonic()) if creeps else (None, 0.0)
            if creeps:
                self._timer.start()
            else:
                self._timer.stop()
        self._show_value()

    def episode_done(self, count):
        self.episodes_done, self._frac, self._creep_from = count, 0.0, None
        self._timer.stop()
        self._update_count()
        self._show_value()

    def finish(self, title, body):
        self.complete = True
        self._timer.stop()
        self.episodes_done, self._frac = self.total, 0.0
        self.bar.setValue(1000)
        self._update_count()
        self.lbl_status.setText(f"{title}. {body}")
        self.yesButton.setText("Done")
        self.yesButton.setToolTip("")


class TimingThread(QThread):
    """Compares each Arabic file with its episode's sound and moves its lines
    into place (utils/sub_timing.py), off the GUI thread."""
    progress = pyqtSignal(str)
    advanced = pyqtSignal(int)
    done = pyqtSignal(object)         # [(label, {ep: (verdict, pieces)})]

    def __init__(self, jobs):
        super().__init__()
        self.jobs = jobs              # [(label, {ep: path})]

    def run(self):
        from utils import sub_timing
        from utils.app_log import get
        results, count = [], 0
        for label, videos in self.jobs:
            found = {}
            for ep, path in sorted(videos.items()):
                self.progress.emit(f"Ep {ep}: comparing the subtitles with the sound...")
                try:
                    found[ep] = sub_timing.fix_file(path)
                except Exception:                        # a broken file must not kill the thread
                    get(__name__).exception("Couldn't check the subtitle timing of %s", path)
                    found[ep] = (None, [])
                count += 1
                self.advanced.emit(count)
            results.append((label, found))
        self.done.emit(results)


class SubsCheckThread(QThread):
    """Looks SubDL up for episodes without Arabic subtitles, off the GUI thread."""
    progress = pyqtSignal(str)
    advanced = pyqtSignal(int)        # episodes finished so far
    done = pyqtSignal(object)         # [(label, {"added", "machine", "missing", "error"})]

    def __init__(self, jobs, key, gemini_key="", machine=True):
        super().__init__()
        self.jobs, self.key, self.gemini_key, self.machine = jobs, key, gemini_key, machine

    @staticmethod
    def _borrow(names, season):
        """ep -> Arabic tracks of other releases of it (as after a download)."""
        def borrow(ep):
            from core import animetosho
            return animetosho.arabic_subtitles(names, season, ep)
        return borrow

    def run(self):
        from utils import arabic_subs
        results = []
        key = self.key
        count = [0]

        def finished_one(_ep, _got):
            count[0] += 1
            self.advanced.emit(count[0])
        for label, names, season, videos in self.jobs:
            try:
                r = arabic_subs.check_subdl(videos, names, season, key, status=self.progress.emit,
                                            gemini_key=self.gemini_key, done=finished_one,
                                            machine=self.machine, borrow=self._borrow(names, season))
            except Exception as e:                       # a broken file must not kill the thread
                r = {"borrowed": [], "added": [], "machine": [], "kept": {}, "missing": sorted(videos),
                     "error": None,
                     "translate_error": f"Error: {str(e) or type(e).__name__}"}
            results.append((label, r))
            if r["error"]:
                key = ""                                 # SubDL refused or down: the rest translated
        self.done.emit(results)
