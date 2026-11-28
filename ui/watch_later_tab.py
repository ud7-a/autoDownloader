"""Library: anime you plan to watch, are watching, and have finished.

Replaces the History tab. Each anime keeps its own download history and the
episodes you've watched; nothing here creates a profile until you press Download.

Layout: a Continue watching strip on top (the next episode of everything you're
watching, one click to play), then Watching / Watch later / Completed.
"""
import copy
import os
import sys

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel

from qfluentwidgets import (PushButton, PrimaryPushButton, SimpleCardWidget, SmoothScrollArea,
                            ToolButton, PrimaryToolButton, FluentIcon as FIF, InfoBar,
                            InfoBarPosition, MessageBoxBase, SubtitleLabel, BodyLabel,
                            ComboBox, ProgressBar, SegmentedWidget, RoundMenu,
                            Action, FlowLayout, IndeterminateProgressRing, CheckBox,
                            MessageBox)

from core.signals import signals
from utils import watch_later as wl
from utils.library_scan import is_local
from utils.config import app_settings, sites_data, config_lock, save_config
from ui.episode_grid import EpisodeGrid
from ui.styles import rounded_pixmap, show_undo

CONTINUE_LIMIT = 6        # cards in the Continue watching strip
# An anime found only as a folder on disk: no profile or Watchlist entry says
# which site page its episodes come from.
NO_LINK_MESSAGE = ("This anime was found in your download folder, but the app doesn't "
                   "know which website it came from. Find it in Search and add it to "
                   "your Library -- its watched episodes carry over.")
LOG_POLL_MS = 5000        # how often mpv.net's progress log is checked while open

STATUS_COLORS = {"Success": "#2ecc71", "Failed": "#e74c3c",
                 "Partial": "#f39c12", "Cancelled": "#aaaaaa"}


def _download_dir():
    return app_settings.get("download_dir", "")


def _settings():
    with config_lock:
        return dict(app_settings)


def _announce_cleanup(report, permanent, parent, quiet_failures=False):
    """What Free up space just deleted. Files in use (open in mpv.net) are only
    mentioned when the user asked for the clean-up; the automatic pass simply
    tries them again next time."""
    from utils import storage
    text = storage.describe(report)
    failed = sum(r["failed"] for r in report)
    if text:
        title, body = text
        if not permanent:
            body += ". They stay in the Recycle Bin until you empty it."
        InfoBar.success(title, body, position=InfoBarPosition.TOP, duration=6000, parent=parent)
    elif failed and not quiet_failures:
        InfoBar.warning("Nothing deleted", f"{failed} episode file(s) are in use. Close "
                        "mpv.net and try again.", position=InfoBarPosition.TOP,
                        duration=6000, parent=parent)


def _poster(cover, w, h, radius=6):
    label = QLabel()
    label.setFixedSize(w, h)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    from ui.watchlist_tab import _saved_covers
    held = _saved_covers.get(cover) if cover else None
    if held is not None:
        from ui.styles import rounded_from_image
        pix = rounded_from_image(held, w, h, radius)
    else:
        pix = rounded_pixmap(cover, w, h, radius) if cover and os.path.exists(cover) else None
    if pix is not None:
        label.setPixmap(pix)
        label.setStyleSheet("background: transparent;")
    else:
        from ui.styles import placeholder_poster
        label.setPixmap(placeholder_poster(w, h, radius))
        label.setStyleSheet("background: transparent;")
    return label


def _title(text, size, max_width=None):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)   # a name like "<Infinite Dendrogram>"
    label.setFont(QFont("Segoe UI Variable", size, QFont.Weight.Bold))
    label.setStyleSheet("color: #ffffff; background: transparent;")
    label.setToolTip(text)
    if max_width:
        label.setText(label.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, max_width))
    return label


def _bar(value, maximum, width):
    bar = ProgressBar()
    bar.setRange(0, max(1, maximum))
    bar.setValue(max(0, min(int(value), max(1, maximum))))
    bar.setTextVisible(False)
    bar.setFixedWidth(width)
    return bar


def _fixed(button):
    """Buttons keep their natural width instead of splitting the row's spare room."""
    from PyQt6.QtWidgets import QSizePolicy
    button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    return button


ACCENT = "#4cc2ff"


def airing_note(news):
    """The card's word on a season still coming out (wl.season_news), or "":
    "Airing · Ep 6 on Thu 12 Nov", "Starts April 2027"."""
    if not news or not news.get("applies"):
        return ""
    when = news.get("when") or ""
    if news.get("kind") == "airing":
        if news.get("next_ep") and when:
            return f"Airing · Ep {news['next_ep']} on {when}"
        return "Airing"
    if news.get("kind") == "coming":
        return f"Starts {when}" if when and when != "No date yet" else "Not out yet"
    return ""


def _muted(text, size=12, wrap=False):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)   # names and notes, never markup
    label.setStyleSheet(f"color: #999999; background: transparent; font-size: {size}px;")
    label.setWordWrap(wrap)
    return label


class PosterThread(QThread):
    """Find posters for Library entries that have none (anime imported from the
    download folder or from saved profiles), one at a time, in the background.

    Uses the Search tab's own search, run inside this thread: its results and
    covers arrive through direct connections, so no browser or network object is
    shared with the GUI thread.
    """
    updated = pyqtSignal()
    # A folder-only anime got its page: look its episodes up, so it can download.
    linked = pyqtSignal(str)

    def __init__(self, entries):
        super().__init__()
        self.entries = entries

    def _search(self, query, search_url, title, template):
        """(the result that is this anime or None, its cover or None). Only that
        result's cover is fetched -- not the 60 a search page would load."""
        from ui.search_tab import AnimeSearchThread
        from utils.library_scan import match_result
        found, covers = [], {}
        th = AnimeSearchThread(query, search_url)
        # run() below happens on this thread, so th's own interruption flag is
        # never set; closing the app has to reach its cover loop through ours.
        th.isInterruptionRequested = self.isInterruptionRequested

        def on_results(results):
            match = match_result(title, template, results)
            found.append(match)
            th.cover_links = {match["link"]} if match else set()

        direct = Qt.ConnectionType.DirectConnection
        th.finished.connect(on_results, direct)
        th.cover_loaded.connect(lambda link, img: covers.__setitem__(link, img), direct)
        th.error.connect(lambda _m: None, direct)
        th.run()                       # synchronously, on this thread
        match = found[0] if found else None
        return match, (covers.get(match["link"]) if match else None)

    def run(self):
        from ui.search_tab import SUPPORTED_SITES, site_of, extract_domain
        from ui.watchlist_tab import _persist_cover
        from utils.library_scan import query_variants
        for entry in self.entries:
            if self.isInterruptionRequested():
                return
            template = next((p.get("template") for p in entry.get("parts", [])
                             if p.get("template")), "")
            known = site_of(extract_domain(template)) if template else ""
            sites = [d for d in SUPPORTED_SITES if site_of(d) == known] or list(SUPPORTED_SITES)
            found = cover = None
            domain = ""
            try:
                for domain in sites:
                    for query in query_variants(entry.get("title")):
                        if self.isInterruptionRequested():
                            return
                        found, cover = self._search(query, SUPPORTED_SITES[domain],
                                                    entry.get("title"), template)
                        if found:
                            break
                    if found:
                        break
            except Exception:
                found = None
            if self.isInterruptionRequested():
                return
            path = _persist_cover(found["link"], cover) if (found and cover is not None) else ""
            new_url = wl.set_poster(entry["url"], path, found["link"] if found else "",
                                    domain if found else "")
            if found:                  # nothing on screen changes for a miss
                self.updated.emit()
            if new_url != entry["url"] and not template:
                self.linked.emit(new_url)


def subtitle_jobs(entry, part_index=None):
    """[(season label, names, season, {ep: path})]: the downloaded episodes of
    `entry` (or of one part) that still need Arabic subtitles -- a torrent's
    English release without an Arabic track or file (arabic_subs.needs_arabic)."""
    from core import torrent
    from utils import arabic_subs
    parts = entry.get("parts") or []
    jobs = []
    for i, part in enumerate(parts):
        if part_index is not None and i != part_index:
            continue
        files = wl.episode_files(wl.part_folder(part, _download_dir()))
        videos = {ep: path for ep, path in files.items() if arabic_subs.needs_arabic(path)}
        if not videos:
            continue
        names, season = torrent.show_names(part["profile"])
        label = part.get("label") or ("" if len(parts) == 1 else f"Season {i + 1}")
        jobs.append((label, names, season, videos))
    return jobs


def describe_subtitle_check(results):
    """(InfoBar kind, title, body) for SubsCheckThread's results
    [(label, {"added", "missing", "error"})]."""
    from ui.downloader_tab import compact_episode_spec

    def eps(label, found):
        return f"{label + ' ' if label else ''}Ep {compact_episode_spec(sorted(found))}"
    def kept(engine):
        return "; ".join(eps(lbl, [e for e, en in r.get("kept", {}).items() if en == engine])
                         for lbl, r in results if engine in r.get("kept", {}).values())
    added = "; ".join(eps(lbl, r["added"]) for lbl, r in results if r["added"])
    machine = "; ".join(eps(lbl, r.get("machine", [])) for lbl, r in results if r.get("machine"))
    kept_gemini, kept_google = kept("gemini"), kept("google")
    missing = "; ".join(eps(lbl, r["missing"]) for lbl, r in results if r["missing"])
    error = next((r["error"] for _l, r in results if r["error"]), None)
    why = next((r.get("translate_error") for _l, r in results if r.get("translate_error")), None)
    lines = []
    if added:
        lines.append(f"From SubDL: {added}.")
    if machine:
        lines.append(f"Machine-translated now (SubDL has none yet): {machine}.")
    if kept_gemini:
        lines.append(f"{kept_gemini} keeps its Gemini translation; SubDL has no human one yet.")
    if kept_google:
        lines.append(f"{kept_google} keeps its Google Translate version"
                     + (f" -- Gemini couldn't redo it ({why.split(':', 1)[1].strip()}); try again later."
                        if why else "; add a Gemini key in Settings for a better one."))
    if missing:
        lines.append(f"No Arabic for {missing}" + (f" ({why.split(':', 1)[1].strip()})." if why else
                                                  ": it has no English subtitles to translate."))
    if error:
        hint = (" Check the SubDL key in Settings." if error.startswith(("HTTP 401", "HTTP 403"))
                else " Try again later.")
        return "warning", "SubDL couldn't be checked", f"SubDL: {error}.{hint} " + " ".join(lines)
    if added or machine:
        return "success", "Arabic subtitles added", " ".join(lines) + " They play in mpv.net from now on."
    if missing or (kept_google and why):
        return "warning", "Some episodes still lack good Arabic", " ".join(lines)
    return "info", "No human subtitles on SubDL yet", " ".join(lines)


def subtitle_step(text):
    """(where the current episode is, 0-1; creeps) for a status line from
    arabic_subs: SubDL is quick, a Gemini translation takes about a minute
    (one request, so its bar creeps), Google Translate a few seconds."""
    if "(Gemini)" in text:
        return 0.2, True
    if "Google Translate" in text:
        return 0.6, False
    if "SubDL" in text:
        return 0.1, False
    return None, False


class SubsProgressDialog(MessageBoxBase):
    """The Library's "Find Arabic subtitles", shown in the middle of the window:
    what is happening to which episode, and a bar across all of them. Hide
    leaves it running; the result then comes as a notification."""
    CREEP_SECONDS = 12                # a Gemini request (~25 s): the bar eases towards 90%

    def __init__(self, title, total, parent=None):
        super().__init__(parent)
        self.total, self.complete, self.episodes_done = max(1, total), False, 0
        self._frac, self._creep_from, self._creep_start = 0.0, None, 0.0
        heading = SubtitleLabel(f"Arabic subtitles for {title}")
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
        self.lbl_status.setText(text.replace("...", "…").replace(": ", " · ", 1))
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


class SubsCheckThread(QThread):
    """Looks SubDL up for episodes without Arabic subtitles, off the GUI thread."""
    progress = pyqtSignal(str)
    advanced = pyqtSignal(int)        # episodes finished so far
    done = pyqtSignal(object)         # [(label, {"added", "machine", "missing", "error"})]

    def __init__(self, jobs, key, gemini_key="", machine=True):
        super().__init__()
        self.jobs, self.key, self.gemini_key, self.machine = jobs, key, gemini_key, machine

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
                                            machine=self.machine)
            except Exception as e:                       # a broken file must not kill the thread
                r = {"added": [], "machine": [], "kept": {}, "missing": sorted(videos), "error": None,
                     "translate_error": f"Error: {str(e) or type(e).__name__}"}
            results.append((label, r))
            if r["error"]:
                key = ""                                 # SubDL refused or down: the rest translated
        self.done.emit(results)


class ShortcutThread(QThread):
    """Writes (or removes) shortcuts off the GUI thread: replacing one waits for
    Explorer to let go of the old keys and register the new ones."""
    done = pyqtSignal(object)         # {action: (ok, hotkey or "", message)}

    def __init__(self, changes):
        super().__init__()
        self.changes = changes        # {action: new hotkey, "" removes it}

    def run(self):
        from utils import shortcut
        results = {}
        for action, hotkey in self.changes.items():
            title = shortcut.ACTIONS[action]["title"]
            try:
                if hotkey:
                    ok, message = shortcut.install(hotkey, action=action)
                else:
                    ok = shortcut.remove(action)
                    message = (f"The “{title}” shortcut was removed." if ok
                               else "Couldn't delete the shortcut from the Start menu.")
            except Exception as e:
                ok, message = False, str(e)
            results[action] = (ok, hotkey, message)
        self.done.emit(results)


class KeyCaptureEdit(QLabel):
    """Shows the key combination pressed while it has focus.

    Keys are read by their virtual-key code (QKeyEvent.nativeVirtualKey), never
    by the character they type, so any layout works -- on an Arabic layout
    Ctrl+Alt+L types "م" and Qt reports that, not L -- and so do Space, arrows,
    punctuation, the numpad and F13-F24. Tab and Esc are captured too instead
    of moving focus or closing the dialog."""
    captured = pyqtSignal(str, str)       # (combination or "", error or "")

    PLACEHOLDER = "Click here and press the keys"
    _MODIFIER_VKS = {0x10, 0x11, 0x12, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}
    _MODIFIER_OF_VK = {0x11: "Ctrl", 0xA2: "Ctrl", 0xA3: "Ctrl", 0x12: "Alt", 0xA4: "Alt",
                       0xA5: "Alt", 0x10: "Shift", 0xA0: "Shift", 0xA1: "Shift"}
    _WIN_VKS = {0x5B, 0x5C}
    # Text colour per state: the placeholder is dimmed, keys being held are
    # bright, a finished combination is white, one that can't be used is red.
    _COLORS = {"placeholder": "#7a7a7a", "live": "#9ad9ff", "done": "#ffffff",
               "error": "#ff8a80"}

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumHeight(40)
        self.setCursor(Qt.CursorShape.IBeamCursor)
        self._focused = False
        # What stays shown once the keys are let go: the last finished attempt.
        self._kept = (text, "done") if text else (self.PLACEHOLDER, "placeholder")
        self._finished_this_hold = False
        self._show(*self._kept)
        # While focused, Ctrl/Alt combinations come through a keyboard hook, so
        # one another program (or a shortcut) has registered is seen here instead
        # of firing there (utils/keyhook.py). pass_through lets the dialog's live
        # test combination reach Windows.
        self.pass_through = None
        self._hook = None
        if sys.platform == "win32":
            from utils.keyhook import ComboHook
            self._hook = ComboHook(
                lambda c, a, s, vk: QTimer.singleShot(0, lambda: self.capture_vk(c, a, s, vk)),
                lambda c, a, s, vk: bool(self.pass_through and self.pass_through(c, a, s, vk)))
        self.destroyed.connect(lambda *_: self._hook and self._hook.remove())

    def _show(self, text, state):
        self.setText(text)
        self._state = state
        self._style()

    def _style(self):
        border = "#4cc2ff" if self._focused else "rgba(255,255,255,0.10)"
        self.setStyleSheet(
            f"QLabel {{ background: rgba(255,255,255,0.06); color: {self._COLORS[self._state]};"
            f" font-size: 15px; border: 1px solid {border}; border-radius: 6px;"
            f" padding: 6px 12px; }}")

    def focusInEvent(self, e):
        super().focusInEvent(e)
        self._focused = True
        if self._hook is not None:
            self._hook.install()
        self._style()

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self._focused = False
        if self._hook is not None:
            self._hook.remove()
        self._finished_this_hold = False
        self._show(*self._kept)           # a half-held combination is dropped
        self._style()

    def hideEvent(self, e):
        super().hideEvent(e)
        if self._hook is not None:
            self._hook.remove()

    def capture_vk(self, ctrl, alt, shift, vk):
        """A combination finished (from the keyboard hook or a key press)."""
        from utils.shortcut import from_vk, key_name
        held = "+".join(m for m, on in (("Ctrl", ctrl), ("Alt", alt), ("Shift", shift)) if on)
        try:
            combo = from_vk(ctrl, alt, shift, vk)
        except ValueError as err:
            self._finish("+".join(p for p in (held, key_name(vk)) if p), "", str(err))
            return
        self._finish(combo, combo, "")

    @staticmethod
    def _held(mods, add=None, without=None):
        """The modifiers held, in Ctrl+Alt+Shift order. `add` / `without` correct
        for the key this very event is about: whether the event's own modifier
        state already counts it differs between press and release."""
        names = [m for m, flag in (("Ctrl", Qt.KeyboardModifier.ControlModifier),
                                   ("Alt", Qt.KeyboardModifier.AltModifier),
                                   ("Shift", Qt.KeyboardModifier.ShiftModifier))
                 if (mods & flag or m == add) and m != without]
        return "+".join(names)

    def keyReleaseEvent(self, e):
        """Letting go of a modifier updates the display at once. Once a combination
        was finished during this hold it stays; a hold that never got its key goes
        back to what was shown before."""
        vk = e.nativeVirtualKey()
        if vk not in self._MODIFIER_VKS:
            return
        held = self._held(e.modifiers(), without=self._MODIFIER_OF_VK.get(vk))
        if held:
            if not self._finished_this_hold:
                self._show(f"{held}+…", "live")
            return
        self._finished_this_hold = False
        if self._state == "live":
            self._show(*self._kept)

    def mousePressEvent(self, e):
        self.setFocus()

    def event(self, e):
        # Tab / Shift+Tab would move focus before keyPressEvent ever ran.
        from PyQt6.QtCore import QEvent
        if e.type() == QEvent.Type.KeyPress:
            if e.key() == Qt.Key.Key_Escape and not e.modifiers():
                return super().event(e)       # plain Esc still closes the dialog
            self.keyPressEvent(e)
            return True
        return super().event(e)

    def keyPressEvent(self, e):
        """Every key going down updates the display: modifiers show live as they
        are held ("Ctrl+Alt+…"); the first other key finishes the combination."""
        mods = e.modifiers()
        vk = e.nativeVirtualKey()
        if e.isAutoRepeat() and self._finished_this_hold and vk not in self._MODIFIER_VKS:
            return                        # the finishing key held down repeats
        held = self._held(mods, add=self._MODIFIER_OF_VK.get(vk))
        if vk in self._WIN_VKS or mods & Qt.KeyboardModifier.MetaModifier:
            self._finish(f"{held}+Win" if held else "Win", "",
                         "The Windows key can't be part of a shortcut. Use Ctrl and Alt.")
            return
        if vk in self._MODIFIER_VKS or vk == 0:
            if e.isAutoRepeat():
                return                    # a held modifier repeats: nothing new
            # A modifier going down always starts a fresh attempt, even right
            # after one was finished with keys still held.
            self._finished_this_hold = False
            if held:
                self._show(f"{held}+…", "live")
            else:
                self._show(*self._kept)
            return
        self.capture_vk(bool(mods & Qt.KeyboardModifier.ControlModifier),
                        bool(mods & Qt.KeyboardModifier.AltModifier),
                        bool(mods & Qt.KeyboardModifier.ShiftModifier), vk)

    def mark_unusable(self):
        """The dialog found the finished combination taken: show it in red too."""
        self._kept = (self._kept[0], "error")
        if self._state != "live":
            self._show(*self._kept)

    def _finish(self, text, combo, error):
        self._finished_this_hold = True
        self._kept = (text, "error" if error else "done")
        self._show(*self._kept)
        self.captured.emit(combo, error)


class _HotkeyProbe:
    """Holds a combination for the dialog's live test: while it is registered,
    pressing it reaches the app as WM_HOTKEY -- unless another program caught the
    keys first, which is the conflict Windows can't report on its own."""
    HOTKEY_ID = 0xBFF0
    WM_HOTKEY = 0x0312

    def __init__(self, on_press):
        from PyQt6.QtCore import QAbstractNativeEventFilter
        probe = self

        class Filter(QAbstractNativeEventFilter):
            def nativeEventFilter(self, event_type, message):
                try:
                    if bytes(event_type) in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                        import ctypes.wintypes
                        msg = ctypes.wintypes.MSG.from_address(int(message))
                        if msg.message == probe.WM_HOTKEY and msg.wParam == probe.HOTKEY_ID:
                            QTimer.singleShot(0, on_press)
                            return True, 0
                except Exception:
                    pass          # an exception in a native filter aborts the app
                return False, 0

        self._filter = Filter()
        self.hotkey = None

    def hold(self, hotkey):
        """Register `hotkey` for the test. False when it can't be registered."""
        self.release()
        if sys.platform != "win32":
            return False
        import ctypes
        from PyQt6.QtCore import QCoreApplication
        from utils.shortcut import to_win32, MOD_NOREPEAT
        mods, vk = to_win32(hotkey)
        if not ctypes.windll.user32.RegisterHotKey(None, self.HOTKEY_ID, mods | MOD_NOREPEAT, vk):
            return False
        QCoreApplication.instance().installNativeEventFilter(self._filter)
        self.hotkey = hotkey
        return True

    def release(self):
        if self.hotkey is None:
            return
        import ctypes
        from PyQt6.QtCore import QCoreApplication
        ctypes.windll.user32.UnregisterHotKey(None, self.HOTKEY_ID)
        QCoreApplication.instance().removeNativeEventFilter(self._filter)
        self.hotkey = None


class _ShortcutRow(QWidget):
    """One action in the shortcuts dialog: its key box, what the checks found,
    the live-test line and a Remove button."""

    DESCRIPTIONS = {
        "library": "Opens the app straight on the Library.",
        "play_next": "Continues the anime you watched last in mpv.net: an episode you "
                     "stopped part-way resumes where you left off, otherwise the next one "
                     "starts. No window opens. If it isn't downloaded yet, the Downloader "
                     "opens ready to get it.",
    }

    def __init__(self, action, current, parent=None):
        super().__init__(parent)
        from utils.shortcut import ACTIONS
        self.action = action
        self.current = current or ""
        self.choice = self.current     # what Save will apply ("" = no shortcut)
        self.usable = True             # the choice passed every check
        self.setStyleSheet("background: transparent;")
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(6)
        head = QHBoxLayout()
        title = BodyLabel(ACTIONS[action]["title"])
        title.setFont(QFont("Segoe UI Variable", 11, QFont.Weight.Bold))
        head.addWidget(title)
        head.addStretch(1)
        self.btn_remove = PushButton(FIF.DELETE, "Remove")
        self.btn_remove.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_remove.setVisible(bool(self.current))
        head.addWidget(self.btn_remove)
        col.addLayout(head)
        col.addWidget(_muted(self.DESCRIPTIONS.get(action, ""), 12, wrap=True))
        self.keys = KeyCaptureEdit(self.current)
        col.addWidget(self.keys)
        self.lbl_check = _muted("", 12, wrap=True)
        col.addWidget(self.lbl_check)
        self.lbl_test = _muted("", 12, wrap=True)
        col.addWidget(self.lbl_test)

    @property
    def changed(self):
        return self.choice != self.current


class ShortcutDialog(MessageBoxBase):
    """Keyboard shortcuts that work from anywhere in Windows: one row per action
    (utils.shortcut.ACTIONS).

    Each combination is checked against everything Windows can tell: its own
    reserved keys, the other action's shortcut, other shortcuts using the same
    keys, and programs that have registered it. Overlays and games read the
    keyboard directly, which Windows can't report -- so a free combination is
    held for a live test: pressing it must reach this dialog, or something else
    took it."""

    def __init__(self, current, parent=None):
        super().__init__(parent)
        from utils.shortcut import ACTIONS
        if isinstance(current, str):               # the Library's alone
            current = {"library": current}
        self.results = None            # set on Save: {action: hotkey or ""}
        self._probe = _HotkeyProbe(self._on_test_press)
        self._probe_row = None
        self.viewLayout.addWidget(SubtitleLabel("Keyboard shortcuts"))
        info = BodyLabel("Press the keys you want for each. They work from anywhere in "
                         "Windows, whether the app is open or not.")
        info.setWordWrap(True)
        self.viewLayout.addWidget(info)
        self.rows = []
        for action in ACTIONS:
            row = _ShortcutRow(action, (current or {}).get(action, ""))
            row.keys.captured.connect(lambda combo, err, r=row: self._on_captured(r, combo, err))
            row.keys.pass_through = self._is_test_press
            row.btn_remove.clicked.connect(lambda _c=False, r=row: self._remove(r))
            self.viewLayout.addSpacing(6)
            self.viewLayout.addWidget(row)
            self.rows.append(row)
            self._on_captured(row, row.current, "", initial=True)
        self.yesButton.setText("Save")
        self.cancelButton.setText("Cancel")
        self.widget.setMinimumWidth(540)
        self.finished.connect(lambda _r: self._probe.release())
        self._update_save()
        self.rows[0].keys.setFocus()

    def row(self, action):
        return next(r for r in self.rows if r.action == action)

    @staticmethod
    def _paint(label, text, color):
        label.setText(text)
        label.setStyleSheet(f"color: {color}; background: transparent; font-size: 12px;")

    def _update_save(self):
        self.yesButton.setEnabled(any(r.changed for r in self.rows)
                                  and all(r.usable for r in self.rows))

    def _on_captured(self, row, combo, error, initial=False):
        from utils.shortcut import ACTIONS, conflicts, app_warnings
        if self._probe_row is row:
            self._probe.release()
            self._probe_row = None
        row.lbl_test.setText("")
        row.usable = True
        if error:
            row.choice, row.usable = row.current, False
            self._paint(row.lbl_check, error, "#e74c3c")
            self._update_save()
            return
        if not combo:
            row.choice = ""
            self._paint(row.lbl_check, "No shortcut. For example Ctrl+Alt+L.", "#999999")
            self._update_save()
            return
        row.choice = combo
        # The other rows as they will be after Save, not as they are on disk.
        found = [m for m in conflicts(combo, row.current, row.action)
                 if not any(m.startswith(f"Your “{ACTIONS[o.action]['title']}”") and o.changed
                            for o in self.rows if o is not row)]
        for other in self.rows:
            if other is not row and other.choice == combo and other.changed:
                found.append(f"You picked {combo} for “{ACTIONS[other.action]['title']}” too.")
        if found:
            row.usable = False
            self._paint(row.lbl_check, " ".join(dict.fromkeys(found)) + " Pick another one.",
                        "#e74c3c")
            row.keys.mark_unusable()
            self._update_save()
            return
        if combo == row.current:
            self._paint(row.lbl_check, f"{combo} is set.", "#2ecc71")
            self._update_save()
            return
        warnings = app_warnings(combo)
        if warnings:
            self._paint(row.lbl_check, " ".join(warnings) + " You can still use it.", "#f39c12")
        else:
            self._paint(row.lbl_check, f"Nothing else in Windows uses {combo}.", "#2ecc71")
        self._update_save()
        if not initial and self._probe.hold(combo):
            self._probe_row = row
            self._paint(row.lbl_test, f"Press {combo} now to test it. If nothing turns green, "
                                      "another app (a game, Discord, an overlay) caught the keys.",
                        "#cccccc")

    def _is_test_press(self, ctrl, alt, shift, vk):
        """The combination being live-tested must reach Windows (as WM_HOTKEY),
        not be taken by the key box's hook."""
        from utils.shortcut import from_vk
        if not self._probe.hotkey:
            return False
        try:
            return from_vk(ctrl, alt, shift, vk) == self._probe.hotkey
        except ValueError:
            return False

    def _on_test_press(self):
        row = self._probe_row
        if row is not None and row.choice:
            self._paint(row.lbl_test, f"✓ Tested: {row.choice} reaches the app — no other "
                                      "app caught it.", "#2ecc71")

    def _remove(self, row):
        if self._probe_row is row:
            self._probe.release()
            self._probe_row = None
        row.choice, row.usable = "", True
        row.keys._kept = ("Removed — press Save", "placeholder")
        row.keys._show(*row.keys._kept)
        row.lbl_test.setText("")
        self._paint(row.lbl_check, "This shortcut is removed when you press Save.", "#999999")
        row.btn_remove.hide()
        self._update_save()

    def validate(self):
        if not (any(r.changed for r in self.rows) and all(r.usable for r in self.rows)):
            return False
        self._probe.release()         # Explorer must be able to register it
        self.results = {r.action: r.choice for r in self.rows if r.changed}
        return True


class WatchedGrid(EpisodeGrid):
    STRIKE_OFF = False
    CELL_H = 42           # room for the site line under each episode number


class StorageDialog(MessageBoxBase):
    """Free up space: delete episodes once watched, keeping the last few
    (utils/storage.py). Off until the user picks a number."""

    def __init__(self, keep, permanent, parent=None):
        super().__init__(parent)
        from utils import storage
        self.viewLayout.addWidget(SubtitleLabel("Free up space"))
        self.viewLayout.addWidget(_muted(
            "Delete episodes after you watch them, keeping the last few in case you "
            "want to see a scene again.", 12, wrap=True))
        self._choices = list(storage.KEEP_CHOICES)
        self.combo_keep = ComboBox()
        for n in self._choices:
            self.combo_keep.addItem("Off: keep every episode" if n == 0 else
                                    f"Keep the last {n} watched")
        self.combo_keep.setCurrentIndex(self._choices.index(keep) if keep in self._choices else 0)
        self.combo_where = ComboBox()
        self.combo_where.addItem("Move to the Recycle Bin")
        self.combo_where.addItem("Delete permanently")
        self.combo_where.setCurrentIndex(1 if permanent else 0)
        for label, box in (("After watching", self.combo_keep),
                           ("Deleted episodes", self.combo_where)):
            row = QHBoxLayout()
            row.addWidget(BodyLabel(label))
            row.addStretch(1)
            box.setMinimumWidth(240)
            row.addWidget(box)
            self.viewLayout.addLayout(row)
        self.viewLayout.addWidget(_muted(
            "Only episodes you watched to the end in mpv.net are deleted, never the one "
            "you're on, and always at least 3 per anime. An anime with \"Keep every "
            "episode\" ticked in its details is left alone. In the Recycle Bin, episodes "
            "still use space until it is emptied; deleted permanently, they can't be "
            "restored.", 11, wrap=True))
        self.widget.setMinimumWidth(460)
        self.yesButton.setText("Save")
        self.cancelButton.setText("Cancel")

    def values(self):
        return self._choices[self.combo_keep.currentIndex()], self.combo_where.currentIndex() == 1


class PartPickDialog(MessageBoxBase):
    """Which season to download, for an anime with several."""

    def __init__(self, title, parts, parent=None):
        super().__init__(parent)
        self.viewLayout.addWidget(SubtitleLabel(f"Download — {title}"))
        self.viewLayout.addWidget(BodyLabel("This anime has several seasons. Pick one:"))
        self.combo = ComboBox()
        for i, p in enumerate(parts):
            label = p.get("label") or f"Season {i + 1}"
            eps = p.get("max_ep") or "?"
            self.combo.addItem(f"{label}  ·  {eps} eps")
        self.viewLayout.addWidget(self.combo)
        self.widget.setMinimumWidth(380)
        self.yesButton.setText("Download")
        self.cancelButton.setText("Cancel")

    def index(self):
        return self.combo.currentIndex()


class EntryDialog(MessageBoxBase):
    """One anime: status, watched episodes per season, and its download history."""
    download_part = pyqtSignal(int)    # part index
    refresh_parts = pyqtSignal()
    find_subtitles = pyqtSignal(int)   # part index

    def __init__(self, entry, parent=None, catch_up=None):
        super().__init__(parent)
        self.url = entry.get("url", "")
        self._entry = entry
        self._catch_up = catch_up         # reads mpv.net's progress log; see apply
        self._grids = []
        self._opened = {}                 # part index -> watched when the dialog opened
        self._clear_history = False

        top = QHBoxLayout()
        top.setSpacing(14)
        top.addWidget(_poster(entry.get("cover", ""), 64, 96))
        head = QVBoxLayout()
        title = SubtitleLabel(entry.get("title", "Anime"))
        title.setWordWrap(True)
        head.addWidget(title)
        row = QHBoxLayout()
        row.addWidget(BodyLabel("Status"))
        self.combo_status = ComboBox()
        for key in wl.STATUSES:
            self.combo_status.addItem(wl.STATUS_LABELS[key], userData=key)
        self._status = entry.get("status")
        if self._status not in wl.STATUSES:
            self._status = wl.LATER
        self.combo_status.setCurrentIndex(list(wl.STATUSES).index(self._status))
        row.addWidget(self.combo_status)
        row.addStretch(1)
        head.addLayout(row)
        self._keep_all = bool(entry.get("keep_all"))
        self.check_keep_all = CheckBox("Keep every episode")
        self.check_keep_all.setChecked(self._keep_all)
        self.check_keep_all.setToolTip("Never delete this anime's episodes after watching "
                                       "(Library > Free up space)")
        head.addWidget(self.check_keep_all)
        head.addStretch(1)
        top.addLayout(head, 1)
        self.viewLayout.addLayout(top)

        scroll = SmoothScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        scroll.setMinimumHeight(320)
        host = QWidget()
        host.setStyleSheet("background: transparent;")
        col = QVBoxLayout(host)
        col.setContentsMargins(0, 0, 8, 0)
        col.setSpacing(8)
        col.setAlignment(Qt.AlignmentFlag.AlignTop)

        parts = entry.get("parts") or []
        self.part_idents = [wl.part_ident(p) for p in parts]
        col.addWidget(self._section("Episodes"))
        if not parts:
            col.addWidget(_muted("Episodes aren't known yet. Use Refresh episodes "
                                 "to look them up.", wrap=True))
        from ui.downloader_tab import compact_episode_spec
        for i, part in enumerate(parts):
            files = wl.episode_files(wl.part_folder(part, _download_dir()))
            eps = sorted(set(wl._total_eps(part)) | set(files))
            head = QHBoxLayout()
            name = part.get("label") or ("" if len(parts) == 1 else f"Season {i + 1}")
            if name:
                lbl = BodyLabel(name)
                lbl.setFont(QFont("Segoe UI Variable", 10, QFont.Weight.Bold))
                head.addWidget(lbl)
            cleaned = sorted(set(part.get("cleaned", [])) - set(files))
            if files:
                head.addWidget(_muted(f"Downloaded: {compact_episode_spec(sorted(files))}", 11))
            if cleaned:
                head.addWidget(_muted(f"Deleted after watching: "
                                      f"{compact_episode_spec(cleaned)}", 11))
            if not files and not part.get("profile"):
                head.addWidget(_muted("Not downloaded yet — no profile until you download.", 11))
            head.addStretch(1)
            from utils import arabic_subs
            no_arabic = sorted(ep for ep, path in files.items() if arabic_subs.needs_arabic(path))
            if no_arabic:
                btn_subs = PushButton(FIF.FONT, "Find Arabic subtitles")
                btn_subs.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_subs.setToolTip(f"No human Arabic subtitles yet: Ep {compact_episode_spec(no_arabic)}. "
                                    "Looks them up on SubDL, else machine-translates the English ones.")
                btn_subs.clicked.connect(lambda _c, idx=i: (self.apply(), self.find_subtitles.emit(idx)))
                head.addWidget(btn_subs)
            btn = PushButton(FIF.DOWNLOAD, "Download")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c, idx=i: (self.apply(), self.download_part.emit(idx)))
            head.addWidget(btn)
            col.addLayout(head)
            if eps:
                grid = WatchedGrid()
                grid.set_episodes(eps, part.get("watched", []))
                # Under each number: the site that episode was downloaded from.
                from ui.search_tab import site_display_name
                sources = wl.part_sources(part, _download_dir())
                grid.set_captions({ep: site_display_name(src.get("site", ""))
                                   for ep, src in sources.items() if src.get("site")})
                col.addWidget(grid)
                from utils.skip_times import skip_status
                skips = skip_status(wl.part_folder(part, _download_dir()))
                if skips:
                    col.addWidget(_muted(skips, 11, wrap=True))
                # Saved on Done (see apply), not on every click.
                self._grids.append((i, grid, set(eps), set(part.get("watched", [])),
                                    wl.part_ident(part)))
                self._opened[i] = set(eps) & set(part.get("watched", []))
                grid.changed.connect(self._update_next)
        if parts:
            self.lbl_next = _muted("", 12, wrap=True)
            col.addWidget(self.lbl_next)
            self._update_next()
            col.addWidget(_muted("Click an episode to tick or untick it, then press Done. Episodes "
                                 "you play in mpv.net are ticked automatically. Under each number "
                                 "is the website it was downloaded from.", 11, wrap=True))

        col.addSpacing(6)
        history = [h for h in entry.get("history") or [] if isinstance(h, dict)]
        hist_head = QHBoxLayout()
        hist_head.addWidget(self._section("History"))
        hist_head.addStretch(1)
        self.btn_clear_history = PushButton(FIF.DELETE, "Clear history")
        self.btn_clear_history.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_history.setToolTip("Forget this anime's download history. "
                                          "Watched episodes are kept.")
        self.btn_clear_history.setVisible(bool(history))
        self.btn_clear_history.clicked.connect(self._on_clear_history)
        hist_head.addWidget(self.btn_clear_history)
        col.addLayout(hist_head)
        self.history_rows = QWidget()
        self.history_rows.setStyleSheet("background: transparent;")
        hist_col = QVBoxLayout(self.history_rows)
        hist_col.setContentsMargins(0, 0, 0, 0)
        hist_col.setSpacing(8)
        col.addWidget(self.history_rows)
        self.lbl_no_history = _muted("No downloads yet.")
        self.lbl_no_history.setVisible(not history)
        col.addWidget(self.lbl_no_history)
        for h in history:
            line = QHBoxLayout()
            line.setSpacing(10)
            line.addWidget(_muted(h.get("date", ""), 11))
            line.addWidget(BodyLabel(f"Ep {h.get('episodes', '')}"))
            st = QLabel(h.get("status", ""))
            st.setStyleSheet(f"color: {STATUS_COLORS.get(h.get('status'), '#cccccc')}; "
                             "background: transparent;")
            line.addWidget(st)
            notes = _muted(h.get("notes", ""), 11)
            notes.setToolTip(h.get("notes", ""))
            line.addWidget(notes, 1)
            hist_col.addLayout(line)

        scroll.setWidget(host)
        self.viewLayout.addWidget(scroll, 1)

        self.btn_refresh = PushButton(FIF.SYNC, "Refresh episodes")
        self.btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refresh.clicked.connect(self._on_refresh)
        self.buttonLayout.insertWidget(0, self.btn_refresh)
        # Found only as a folder on disk: there is no anime page to look up.
        self.btn_refresh.setVisible(not is_local(self.url))
        # Watched episodes, minus the last few kept (Free up space's number).
        from utils import storage
        found = ([] if self._keep_all else
                 [path for items in wl.cleanup_candidates(
                     entry, _download_dir(), storage.keep_setting(_settings()),
                     finished_only=False).values() for _ep, path in items])
        size = sum(os.path.getsize(p) for p in found if os.path.isfile(p))
        self.btn_free = PushButton(FIF.DELETE, f"Delete watched ({storage.size_text(size)})")
        self.btn_free.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_free.setToolTip(f"{len(found)} watched episodes are still on disk")
        self.btn_free.setVisible(bool(found))
        self.btn_free.clicked.connect(self._on_free_space)
        self.buttonLayout.insertWidget(1, self.btn_free)
        self.widget.setMinimumWidth(620)
        # Done saves the ticks and status; Close leaves without saving them.
        self.yesButton.setText("Done")
        self.yesButton.clicked.connect(self.apply)
        self.cancelButton.setText("Close")

    @staticmethod
    def _section(text):
        label = QLabel(text)
        label.setStyleSheet("color: #ffffff; background: transparent; font-size: 15px; "
                            "font-weight: bold; padding-top: 4px;")
        return label

    def apply(self):
        """Save what changed: the episodes ticked or unticked here, then the status.
        Only those clicks are written -- episodes the grid doesn't show (past the
        known count, file since deleted) and anything mpv.net ticked while the
        dialog was open stay as they are.

        mpv.net's progress log is read first. A line still unread there (Ep 28
        played, log not yet looked at) was otherwise applied after these clicks,
        by the Continue shortcut or the next poll, and put back what was just
        unticked -- the shortcut went on playing Ep 28."""
        if self._catch_up:
            try:
                self._catch_up()
            except Exception:
                pass
        for idx, grid, shown, before, ident in self._grids:
            selected = set(grid.selected()) & shown
            was = before & shown
            added, removed = selected - was, was - selected
            if added or removed:
                wl.change_watched(self.url, idx, added, removed, ident)
        status = self.combo_status.currentData()
        if status != self._status:
            wl.set_status(self.url, status)
            self._status = status
        keep_all = self.check_keep_all.isChecked()
        if keep_all != self._keep_all:
            wl.update(self.url, keep_all=keep_all)
            self._keep_all = keep_all
        if self._clear_history:
            wl.clear_history(self.url)
            self._clear_history = False
        # Applied once: a second call (Download, then Done) changes nothing.
        self._grids = [(i, g, shown, (set(g.selected()) & shown) | (before - shown), ident)
                       for i, g, shown, before, ident in self._grids]

    def next_text(self):
        """What Next and Continue will play once Done saves the ticks shown now. A
        half-watched episode further on wins over everything, so it is named here
        along with how to move back from it."""
        entry = copy.deepcopy(self._entry)
        parts = entry.get("parts") or []
        for idx, grid, shown, _before, _ident in self._grids:
            if idx < len(parts):
                selected, was = set(grid.selected()) & shown, self._opened[idx]
                wl.edit_watched(parts[idx], selected - was, was - selected)
        nxt = wl.next_episode(entry, _download_dir())
        if nxt is None:
            return "Up next: nothing, every episode is ticked."
        i, ep, file, percent = nxt
        season = parts[i].get("label") if len(parts) > 1 else ""
        text = f"Up next: {season + ' · ' if season else ''}Ep {ep}"
        if percent:
            text += ", started"
        if not file:
            text += ", not downloaded yet"
        return text + ". To go back, untick the episodes you haven't seen."

    def _update_next(self):
        self.lbl_next.setText(self.next_text())

    def _on_free_space(self):
        """Delete this anime's watched episodes now, keeping the last few. Unlike
        the automatic pass, ticked-by-hand and implied episodes count too -- so
        it asks first, naming the episodes."""
        from utils import storage
        self.apply()                       # what's ticked here is what counts
        if self._keep_all:
            return
        settings = _settings()
        entry = wl.find(self.url) or {}
        keep = storage.keep_setting(settings)
        found = wl.cleanup_candidates(entry, _download_dir(), keep, finished_only=False)
        if not found:
            self.btn_free.hide()
            return
        parts = entry.get("parts") or []
        names = "; ".join(
            (f"{parts[i].get('label')} " if parts[i].get("label") else "")
            + f"Ep {storage.episode_spec([ep for ep, _p in items])}"
            for i, items in sorted(found.items()))
        size = sum(os.path.getsize(p) for items in found.values() for _ep, p in items
                   if os.path.isfile(p))
        permanent = bool(settings.get(storage.PERMANENT_SETTING))
        where = ("They are deleted permanently." if permanent else
                 "They go to the Recycle Bin.")
        box = MessageBox("Delete watched episodes?",
                         f"{entry.get('title', 'Anime')}: {names} ({storage.size_text(size)}). "
                         f"{where}", self.window())
        box.yesButton.setText("Delete")
        box.cancelButton.setText("Cancel")
        if not box.exec():
            return
        report = storage.clean(_download_dir(), keep, permanent, url=self.url,
                               finished_only=False)
        _announce_cleanup(report, permanent, self.window())
        self.accept()

    def _on_clear_history(self):
        """Cleared on Done, like every other change here (Close keeps it)."""
        self._clear_history = True
        self.history_rows.hide()
        self.btn_clear_history.hide()
        self.lbl_no_history.show()

    def _on_refresh(self):
        self.apply()
        self.refresh_parts.emit()
        self.accept()


class ContinueCard(SimpleCardWidget):
    # url, part index, episode: plays that episode, or downloads it (and the
    # rest of its season) when it isn't on disk -- exactly what the card says.
    play = pyqtSignal(str, int, int)

    def __init__(self, entry, part_index, ep, file, percent, parent=None):
        super().__init__(parent)
        self.url = entry.get("url", "")
        self.part_index, self.ep = part_index, ep
        self.setFixedSize(300, 88)
        root = QHBoxLayout(self)
        root.setContentsMargins(10, 8, 12, 8)
        root.setSpacing(10)
        root.addWidget(_poster(entry.get("cover", ""), 48, 72, 5))

        info = QVBoxLayout()
        info.setSpacing(4)
        info.addStretch(1)
        info.addWidget(_title(entry.get("title", "Anime"), 10, max_width=160))
        parts = entry.get("parts") or []
        season = parts[part_index].get("label") if len(parts) > 1 else ""
        where = f"{season} · " if season else ""
        if file:
            info.addWidget(_muted(f"{where}Next: Ep {ep}" + (f" · {int(percent)}%" if percent else ""), 11))
        else:
            info.addWidget(_muted(f"{where}Ep {ep} isn't downloaded", 11))
        info.addWidget(_bar(percent, 100, 150), 0, Qt.AlignmentFlag.AlignLeft)
        info.addStretch(1)
        root.addLayout(info, 1)

        btn = _fixed(PrimaryToolButton(FIF.PLAY if file else FIF.DOWNLOAD))
        btn.setFixedSize(38, 38)
        btn.setToolTip(f"Play Ep {ep}" if file else f"Download Ep {ep}")
        btn.clicked.connect(lambda: self.play.emit(self.url, self.part_index, self.ep))
        root.addWidget(btn)


class EntryRow(SimpleCardWidget):
    primary = pyqtSignal(str)            # url -- watch / rewatch
    download_missing = pyqtSignal(str)   # url -- download what isn't on disk yet
    details = pyqtSignal(str)            # url
    move = pyqtSignal(str, str)          # url, status
    remove = pyqtSignal(str)             # url
    find_skips = pyqtSignal(str)         # url -- look for openings/endings again
    find_subtitles = pyqtSignal(str)     # url -- SubDL for episodes without Arabic

    def __init__(self, entry, parent=None, news=None):
        """`news`: wl.season_news(entry) -- an airing season says so on the card,
        which is why a fully watched anime can stay in Watching."""
        super().__init__(parent)
        self.url = entry.get("url", "")
        self._parts = entry.get("parts") or []
        self.setFixedHeight(104)
        root = QHBoxLayout(self)
        root.setContentsMargins(12, 10, 14, 10)
        root.setSpacing(14)
        root.addWidget(_poster(entry.get("cover", ""), 56, 84))

        info = QVBoxLayout()
        info.setSpacing(3)
        root.addLayout(info, 1)          # attached first: what goes in gets this row as parent
        info.addWidget(_title(entry.get("title", "Anime"), 11))

        watched, total, downloaded = wl.summary(entry, _download_dir())
        if not entry.get("parts"):
            text = "Episodes not looked up yet"
        elif not any(p.get("profile") for p in entry["parts"]):
            text = f"{total} episodes · not started, no profile yet" if total else "Not started"
        else:
            text = f"{watched} / {total or '?'} watched · {downloaded} downloaded"
        info.addWidget(_muted(text))
        bar = _bar(watched, total, 220)
        # Aligned, so the fixed-width bar doesn't cap the column's width (a
        # vertical layout takes its narrowest child's maximum otherwise).
        info.addWidget(bar, 0, Qt.AlignmentFlag.AlignLeft)
        # Hide only, never show: setVisible(True) on a widget that isn't inside a
        # window yet opens it as its own window -- a tiny "Python" window flashed
        # once per row on every list switch.
        if not total:
            bar.hide()
        from ui.search_tab import site_display_name, extract_domain
        domain = entry.get("domain") or ("" if is_local(self.url) else extract_domain(self.url))
        source = QHBoxLayout()
        source.setSpacing(0)
        source.addWidget(_muted(site_display_name(domain) if domain else "In your download folder", 11))
        self.airing = None
        note = airing_note(news)
        if note:
            self.airing = QLabel(f" · {note}")
            self.airing.setTextFormat(Qt.TextFormat.PlainText)
            self.airing.setStyleSheet(f"color: {ACCENT}; background: transparent; font-size: 11px;")
            source.addWidget(self.airing)
        source.addStretch(1)
        info.addLayout(source)

        # Up to two actions: watch the next downloaded episode, and download the
        # ones the site has that aren't on disk yet. Whichever exists alone (or
        # watching, when both do) is the primary button.
        status = entry.get("status")
        nxt = wl.next_episode(entry, _download_dir())
        missing = wl.missing_episodes(entry, _download_dir())
        watch_label = None
        if status == wl.COMPLETED:
            if downloaded:
                watch_label = "Rewatch"
        elif nxt and nxt[2]:
            watch_label = (f"Continue watching · Ep {nxt[1]}" if status == wl.WATCHING
                           else f"Start watching · Ep {nxt[1]}")
        download_label = None
        if not entry.get("parts"):
            download_label = "Download"            # looks the episodes up first
        elif missing and status != wl.COMPLETED:
            download_label = "Continue downloading" if downloaded else "Download"

        if watch_label:
            btn = _fixed(PrimaryPushButton(FIF.PLAY, watch_label))
            btn.clicked.connect(lambda: self.primary.emit(self.url))
            root.addWidget(btn)
        if download_label:
            cls = PushButton if watch_label else PrimaryPushButton
            btn_dl = _fixed(cls(FIF.DOWNLOAD, download_label))
            if missing:
                from ui.downloader_tab import compact_episode_spec
                btn_dl.setToolTip(f"Not downloaded yet: Ep {compact_episode_spec(missing[1])}")
            btn_dl.clicked.connect(lambda: self.download_missing.emit(self.url))
            root.addWidget(btn_dl)

        btn_details = _fixed(PushButton(FIF.HISTORY, "Episodes and history"))
        btn_details.clicked.connect(lambda: self.details.emit(self.url))
        root.addWidget(btn_details)

        more = _fixed(ToolButton(FIF.MORE))
        more.setFixedSize(36, 36)
        more.setToolTip("Move, find openings to skip, or remove")
        more.clicked.connect(lambda: self._menu(more, status))
        root.addWidget(more)

    def _menu(self, anchor, status):
        menu = RoundMenu(parent=self)
        for key in wl.STATUSES:
            if key != status:
                act = Action(FIF.RIGHT_ARROW, f"Move to {wl.STATUS_LABELS[key]}")
                act.triggered.connect(lambda _c=False, k=key: self.move.emit(self.url, k))
                menu.addAction(act)
        menu.addSeparator()
        found = total = 0
        try:
            from utils.skip_times import skip_counts
            for part in self._parts:
                f, t = skip_counts(wl.part_folder(part, _download_dir()))
                found, total = found + f, total + t
        except Exception:
            pass
        label = "Find openings to skip"
        if total:
            label += f"  ({found} / {total} found)"
        skips = Action(FIF.SKIP_FORWARD, label)
        skips.setEnabled(total >= 1)          # under 3 episodes: from AniSkip
        skips.triggered.connect(lambda: self.find_skips.emit(self.url))
        menu.addAction(skips)
        subs = Action(FIF.FONT, "Find Arabic subtitles")
        subs.setEnabled(total >= 1)
        subs.triggered.connect(lambda: self.find_subtitles.emit(self.url))
        menu.addAction(subs)
        menu.addSeparator()
        rm = Action(FIF.DELETE, "Remove from Library")
        rm.triggered.connect(lambda: self.remove.emit(self.url))
        menu.addAction(rm)
        menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))


class WatchLaterWidget(QWidget):
    profile_ready = pyqtSignal(str)      # profile to open in the Downloader
    search_requested = pyqtSignal()
    player_requested = pyqtSignal()      # open the Video Player tab (to install mpv.net)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._threads = []
        self._status = wl.WATCHING
        self._rows = []
        self._continue_cards = []
        self._loaded = False

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("Library")
        title.setObjectName("PageTitle")             # the heading size (ui/styles.py)
        title.setFont(QFont("Segoe UI Variable", 20, QFont.Weight.Bold))
        title.setStyleSheet("color: #ffffff; background: transparent;")
        header.addWidget(title)
        header.addStretch(1)
        self.spinner = IndeterminateProgressRing()
        self.spinner.setFixedSize(24, 24)
        self.spinner.hide()
        header.addWidget(self.spinner)
        btn_scan = PushButton(FIF.FOLDER, "Scan anime folder")
        btn_scan.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_scan.setToolTip("Add the anime already in your download folder, with what "
                            "you've watched in mpv.net")
        btn_scan.clicked.connect(lambda: self.scan_folder(announce=True))
        header.addWidget(btn_scan)
        self.btn_shortcut = PushButton(FIF.LINK, "")
        self.btn_shortcut.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_shortcut.clicked.connect(self.edit_shortcut)
        self._update_shortcut_button()
        header.addWidget(self.btn_shortcut)
        self.btn_storage = PushButton(FIF.DELETE, "")
        self.btn_storage.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_storage.clicked.connect(self.edit_storage)
        self._update_storage_button()
        header.addWidget(self.btn_storage)
        btn_add = PushButton(FIF.SEARCH, "Add from Search")
        btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_add.setToolTip("Press the Library button on any Search result to add it here")
        btn_add.clicked.connect(self.search_requested.emit)
        header.addWidget(btn_add)
        root.addLayout(header)

        self.scroll = SmoothScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        host = QWidget()
        host.setStyleSheet("background: transparent;")
        self.col = QVBoxLayout(host)
        self.col.setContentsMargins(0, 0, 6, 0)
        self.col.setSpacing(10)
        self.col.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.lbl_continue = QLabel("Continue watching")
        self.lbl_continue.setStyleSheet("color: #ffffff; background: transparent; "
                                        "font-size: 16px; font-weight: bold;")
        self.col.addWidget(self.lbl_continue)
        self.continue_host = QWidget()
        self.continue_host.setStyleSheet("background: transparent;")
        self.continue_flow = FlowLayout(self.continue_host)
        self.continue_flow.setContentsMargins(0, 0, 0, 0)
        self.continue_flow.setHorizontalSpacing(10)
        self.continue_flow.setVerticalSpacing(10)
        self.col.addWidget(self.continue_host)

        self.seg = SegmentedWidget()
        for key in wl.STATUSES:
            # onClick is wired to clicked(bool): without the first parameter
            # PyQt hands `checked` to k and the status becomes True.
            self.seg.addItem(key, wl.STATUS_LABELS[key],
                             onClick=lambda _checked=False, k=key: self._switch(k))
        self.seg.setCurrentItem(self._status)
        seg_row = QHBoxLayout()
        seg_row.addWidget(self.seg)
        seg_row.addStretch(1)
        self.col.addSpacing(6)
        self.col.addLayout(seg_row)

        self.list_col = QVBoxLayout()
        self.list_col.setSpacing(10)
        self.col.addLayout(self.list_col)
        self.empty = QLabel("")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setStyleSheet("color: #888888; background: transparent; font-size: 14px; "
                                 "padding: 40px 0;")
        self.col.addWidget(self.empty)

        self.scroll.setWidget(host)
        root.addWidget(self.scroll, 1)

        # Pinned under the list: tracking what was watched needs mpv.net.
        self.mpv_notice = SimpleCardWidget()
        notice = QHBoxLayout(self.mpv_notice)
        notice.setContentsMargins(14, 10, 14, 10)
        notice.setSpacing(12)
        notice_icon = QLabel()
        notice_icon.setPixmap(FIF.INFO.icon().pixmap(18, 18))
        notice_icon.setStyleSheet("background: transparent;")
        notice.addWidget(notice_icon)
        notice_text = QLabel("Tracking which episodes you've watched needs mpv.net. "
                             "Install it from the Video Player tab and the Library "
                             "ticks episodes off as you watch.")
        notice_text.setWordWrap(True)
        notice_text.setStyleSheet("color: #cccccc; background: transparent; font-size: 12px;")
        notice.addWidget(notice_text, 1)
        btn_player = _fixed(PushButton(FIF.VIDEO, "Open Video Player"))
        btn_player.clicked.connect(self.player_requested.emit)
        notice.addWidget(btn_player)
        self.mpv_notice.hide()
        root.addWidget(self.mpv_notice)

        self._mpv_dir = ""
        self._log_path = ""
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(300)
        self._refresh_timer.timeout.connect(self.refresh)
        signals.history_updated.connect(self._refresh_if_loaded)
        self._log_timer = QTimer(self)
        self._log_timer.timeout.connect(self._poll_progress)

    # ---- lifecycle
    def showEvent(self, event):
        super().showEvent(event)
        first = not self._loaded
        if first:
            self._loaded = True
        with config_lock:
            wl.resolve_profiles(sites_data)
        wl.fill_earlier_watched()      # one-time catch-up for older tracking
        # Anime moved to Completed while still airing go back, with what Anime
        # news knows now; finished ones move on (wl.reconcile_statuses).
        wl.reconcile_statuses()
        self._poll_progress(refresh=False)
        self.refresh()
        self._log_timer.start(LOG_POLL_MS)
        # Airing anime with a new episode out: read their episode lists again.
        QTimer.singleShot(3000, self._refresh_airing)
        # Finding mpv.net reads the registry: off the first paint, and once per
        # visit while it is missing -- never on the 5-second timer.
        QTimer.singleShot(0, self._check_mpv)
        if first and not wl.imported_from_disk():
            # First open after the update: bring in what is already downloaded
            # (scan_folder then looks up the posters).
            QTimer.singleShot(0, lambda: self.scan_folder(announce=False))
        else:
            QTimer.singleShot(0, self.fetch_posters)
        if first:
            # Openings/endings of episodes downloaded before this (or elsewhere):
            # background, one folder at a time, only files not done yet.
            QTimer.singleShot(5000, self._queue_skip_times)

    def _queue_skip_times(self):
        try:
            from utils.skip_times import queue_library
            queue_library(_download_dir())
        except Exception:
            pass

    def on_find_skip_times(self, url):
        """Library menu: look for this anime's openings/endings again, now."""
        from utils.skip_times import queue_folder
        entry = wl.find(url) or {}
        folders = [wl.part_folder(p, _download_dir()) for p in entry.get("parts") or []]
        queued = sum(1 for f in folders if f and queue_folder(f, force=True))
        if queued:
            InfoBar.info("Finding openings and endings",
                         "This runs in the background, about a second per episode "
                         "(with fewer than 3 episodes, AniSkip is asked instead). "
                         "mpv.net offers \"Skip\" (K) once they're found.",
                         position=InfoBarPosition.TOP, duration=5000, parent=self.window())
        else:
            InfoBar.warning("Nothing to look at", "No downloaded episodes found for this anime.",
                            position=InfoBarPosition.TOP, duration=4000, parent=self.window())

    def on_find_subtitles(self, url, part_index=None):
        """Library: look SubDL up for this anime's downloaded episodes that have
        no Arabic subtitles yet (one season, or all of them)."""
        th = getattr(self, "_subs_thread", None)
        if th is not None and th.isRunning():
            InfoBar.info("Already looking", "Arabic subtitles are being looked up already.",
                         position=InfoBarPosition.TOP, duration=3000, parent=self.window())
            return
        from utils.arabic_subs import translation_choice
        with config_lock:
            key = app_settings.get("subdl_api_key", "")
            gemini_key, machine = translation_choice(app_settings)
        entry = wl.find(url) or {}
        jobs = subtitle_jobs(entry, part_index)
        if not jobs:
            InfoBar.success("Nothing missing", "Every downloaded episode already has Arabic "
                            "subtitles (in the video, or as a file).",
                            position=InfoBarPosition.TOP, duration=4000, parent=self.window())
            return
        count = sum(len(v) for _l, _n, _s, v in jobs)
        dlg = SubsProgressDialog(entry.get("title", "this anime"), count, self.window())
        dlg.set_status(("Looking on SubDL first, then translating the English subtitles..." if machine
                        else "Looking on SubDL...") if key else
                       "No SubDL key: translating the English subtitles..." if machine else
                       "No SubDL key, and translation is off in Settings > Subtitles.")
        hidden = []
        dlg.accepted.connect(lambda: hidden.append(not dlg.complete))
        th = SubsCheckThread(jobs, key, gemini_key, machine)
        th.progress.connect(dlg.set_status)
        th.advanced.connect(dlg.episode_done)

        def finished(results):
            kind, title, body = describe_subtitle_check(results)
            if hidden and hidden[0]:                # hidden while running: a notification instead
                getattr(InfoBar, kind)(title, body, position=InfoBarPosition.TOP,
                                       duration=8000, parent=self.window())
                dlg.deleteLater()
            else:
                dlg.finish(title, body)
                dlg.accepted.connect(dlg.deleteLater)
            self.refresh()
        th.done.connect(finished)
        self._subs_thread = th
        th.start()
        dlg.show()

    def fetch_posters(self):
        """Look up posters for entries without one, in the background. An entry
        whose lookup found nothing is retried after a day, not on every visit."""
        th = getattr(self, "_poster_thread", None)
        if th is not None and th.isRunning():
            return
        todo = [e for e in wl.entries() if wl.needs_poster(e)]
        if not todo:
            return
        th = PosterThread(todo)
        # Posters arrive one by one: rebuild the list once they pause, not per poster.
        th.updated.connect(self._schedule_refresh)
        th.linked.connect(lambda url: self._detect(url))
        self._poster_thread = th
        th.start()

    def _schedule_refresh(self):
        self._refresh_timer.start()

    def _mpv_config_dir(self):
        """mpv.net's config folder, or "" when it isn't installed. Called on a
        visit to the tab and on a scan, never from the 5-second timer, since a
        lookup walks every installed program in the registry. The moment it is
        found the progress script goes in, so tracking starts without a restart."""
        if not self._mpv_dir:
            from utils.mpvnet import find_mpvnet, config_dir, PROGRESS_LOG
            exe = find_mpvnet()[0]
            if exe:
                self._mpv_dir = config_dir(exe)
                self._log_path = os.path.join(self._mpv_dir, PROGRESS_LOG)
                self._install_progress_script()
        return self._mpv_dir

    def _check_mpv(self):
        try:
            installed = bool(self._mpv_config_dir())
        except Exception:
            installed = True        # never nag on a lookup error
        self.mpv_notice.setVisible(not installed)
        self._poll_progress()

    def scan_folder(self, announce=True):
        """Add every anime in the download folder (and every saved profile) that
        isn't in the Library yet, with what mpv.net says was watched."""
        from utils.library_scan import import_library, read_mpv_history
        from utils.config import get_watchlist
        try:
            history = read_mpv_history(self._mpv_config_dir())
        except Exception:
            history = {}
        with config_lock:
            profiles = dict(sites_data)
        try:
            added = import_library(_download_dir(), profiles, get_watchlist(), history)
        except Exception as e:
            if announce:
                InfoBar.error("Scan failed", str(e), position=InfoBarPosition.TOP,
                              duration=5000, parent=self.window())
            return 0
        if added:
            self._status = wl.WATCHING
            self.seg.setCurrentItem(wl.WATCHING)
        self.refresh()
        self.fetch_posters()
        if added or announce:
            InfoBar.success("Library updated" if added else "Nothing new",
                            f"Added {added} anime from your download folder." if added
                            else "Everything in your download folder is already here.",
                            position=InfoBarPosition.TOP, duration=4000, parent=self.window())
        return added

    def hideEvent(self, event):
        super().hideEvent(event)
        self._log_timer.stop()

    # ---- keyboard shortcuts (utils/shortcut.py)
    def _current_shortcuts(self):
        """{action: combination} in effect. The shortcut file is what Windows acts
        on, so it wins and the setting is brought in line; without a file, the
        setting -- the next start re-creates the shortcut from it (health)."""
        from utils.shortcut import ACTIONS, current_hotkey
        out, changed = {}, False
        for action, info in ACTIONS.items():
            saved = app_settings.get(info["setting"], "")
            try:
                on_file = current_hotkey(action)
            except Exception:
                on_file = ""
            out[action] = on_file or saved
            if on_file and on_file != saved:
                with config_lock:
                    app_settings[info["setting"]] = on_file
                changed = True
        if changed:
            save_config()
        return out

    def _update_shortcut_button(self):
        from utils.shortcut import ACTIONS
        current = {a: k for a, k in self._current_shortcuts().items() if k}
        if not current:
            self.btn_shortcut.setText("Add shortcuts")
        elif len(current) == 1:
            self.btn_shortcut.setText(f"Shortcut: {next(iter(current.values()))}")
        else:
            self.btn_shortcut.setText("Shortcuts: " + ", ".join(current.values()))
        lines = [f"{ACTIONS[a]['title']}: {current.get(a, 'not set')}" for a in ACTIONS]
        self.btn_shortcut.setToolTip("Keys that work from anywhere in Windows, whether the "
                                     "app is open or not\n" + "\n".join(lines))

    def edit_shortcut(self):
        dlg = ShortcutDialog(self._current_shortcuts(), self.window())
        if not dlg.exec() or not dlg.results:
            return
        th = ShortcutThread(dlg.results)
        th.done.connect(self._on_shortcuts_saved)
        th.finished.connect(lambda: self._thread_done(th))
        self._threads.append(th)
        self.spinner.show()
        self.btn_shortcut.setEnabled(False)
        th.start()

    def _on_shortcuts_saved(self, results):
        from utils.shortcut import ACTIONS, target_signature
        self.btn_shortcut.setEnabled(True)
        with config_lock:
            for action, (ok, hotkey, _msg) in results.items():
                if not ok:
                    continue
                info = ACTIONS[action]
                if hotkey:
                    app_settings[info["setting"]] = hotkey
                    app_settings[info["target_setting"]] = target_signature(action)
                else:
                    app_settings.pop(info["setting"], None)
                    app_settings.pop(info["target_setting"], None)
        save_config()
        self._update_shortcut_button()
        failed = [msg for ok, _hk, msg in results.values() if not ok]
        done = [msg for ok, _hk, msg in results.values() if ok]
        if failed:
            InfoBar.error("Shortcut not saved", " ".join(failed),
                          position=InfoBarPosition.TOP, duration=8000, parent=self.window())
        if done:
            InfoBar.success("Keyboard shortcuts", " ".join(done),
                            position=InfoBarPosition.TOP, duration=6000, parent=self.window())

    # ---- free up space (utils/storage.py)
    def _update_storage_button(self):
        from utils import storage
        keep = storage.keep_setting(_settings())
        self.btn_storage.setText(f"Free up space: keep {keep}" if keep else "Free up space")
        self.btn_storage.setToolTip("Delete episodes after you watch them, keeping the last "
                                    "few" + ("" if keep else " (off)"))

    def edit_storage(self):
        from utils import storage
        settings = _settings()
        dlg = StorageDialog(storage.keep_setting(settings),
                            bool(settings.get(storage.PERMANENT_SETTING)), self.window())
        if not dlg.exec():
            return
        keep, permanent = dlg.values()
        with config_lock:
            app_settings[storage.KEEP_SETTING] = keep
            app_settings[storage.PERMANENT_SETTING] = permanent
        save_config()
        self._update_storage_button()
        if self._auto_clean():
            self.refresh()

    def _auto_clean(self):
        """The automatic pass: episodes finished in mpv.net, N behind. True when
        anything was deleted."""
        from utils import storage
        settings = _settings()
        try:
            report = storage.auto_clean(settings, settings.get("download_dir", ""))
        except Exception:
            return False
        _announce_cleanup(report, bool(settings.get(storage.PERMANENT_SETTING)),
                          self.window(), quiet_failures=True)
        return any(r["episodes"] for r in report)

    def _install_progress_script(self):
        try:
            from utils.mpvnet import ensure_progress_script
            ensure_progress_script()
        except Exception:
            pass

    def _refresh_if_loaded(self):
        if self._loaded:
            self.refresh()

    def _poll_progress(self, refresh=True):
        """Fold in what mpv.net logged since last time. Only once mpv.net has been
        found (see _mpv_config_dir): this runs every 5 seconds."""
        if not self._log_path:
            return
        try:
            if wl.ingest_log(self._log_path):
                self._auto_clean()        # an episode may have just been finished
                if refresh:
                    self.refresh()
        except Exception:
            pass

    # ---- building
    def refresh(self):
        self._refresh_timer.stop()
        items = wl.entries()
        counts = {k: sum(1 for e in items if e.get("status") == k) for k in wl.STATUSES}
        for key in wl.STATUSES:
            self.seg.setItemText(key, f"{wl.STATUS_LABELS[key]}  {counts[key]}")
        # Each row and card lists its folders several times; once per refresh is enough.
        with wl.cached_listing():
            self._build_continue([e for e in items if e.get("status") == wl.WATCHING])
            self._build_rows([e for e in items if e.get("status") == self._status])

    def _clear(self, widgets):
        # Hidden and deleted in place. setParent(None) turned each old row into a
        # parentless top-level widget until deleteLater ran.
        for w in widgets:
            w.hide()
            w.deleteLater()
        widgets.clear()

    def _build_continue(self, watching):
        # Out of the layout BEFORE they go: qfluentwidgets' FlowLayout.takeAt hands
        # back a widget, not a QLayoutItem, so letting Qt remove a card itself
        # (setParent(None)) raises inside Qt -- which aborts the installed app.
        self.continue_flow.takeAllWidgets()
        self._continue_cards = []
        cards = []
        for e in sorted(watching, key=lambda x: -((x.get("last_played") or {}).get("ts") or 0)):
            nxt = wl.next_episode(e, _download_dir())
            if nxt is None:
                continue
            idx, ep, file, percent = nxt
            card = ContinueCard(e, idx, ep, file, percent)
            card.play.connect(self.on_continue)
            cards.append(card)
            if len(cards) >= CONTINUE_LIMIT:
                break
        for card in cards:
            self.continue_flow.addWidget(card)
        self._continue_cards = cards
        self.lbl_continue.setVisible(bool(cards))
        self.continue_host.setVisible(bool(cards))

    def _build_rows(self, items):
        self._clear(self._rows)
        shows = wl.news_records(None)           # Anime news, read once for every row
        for e in items:
            row = EntryRow(e, news=wl.season_news(e, shows))
            row.primary.connect(self.on_primary)
            row.download_missing.connect(self.on_download_missing)
            row.details.connect(self.open_details)
            row.move.connect(self.on_move)
            row.remove.connect(self.on_remove)
            row.find_skips.connect(self.on_find_skip_times)
            row.find_subtitles.connect(self.on_find_subtitles)
            self.list_col.addWidget(row)
            self._rows.append(row)
        if items:
            self.empty.hide()
            return
        self.empty.setText({
            wl.WATCHING: "Nothing in progress.\nPlay or download an anime from your Watch later list "
                         "and it moves here.",
            wl.LATER: "Your Watch later list is empty.\nOpen Search and press the Library "
                      "button on an anime to save it for later.",
            wl.COMPLETED: "Nothing finished yet.\nAnime move here once every episode is watched.",
        }[self._status])
        self.empty.show()

    def _switch(self, status):
        self._status = status
        self.refresh()

    # ---- adding
    def add(self, title, url, domain, cover=""):
        """Called from Search. Never creates a profile; looks the episodes up in the
        background so the episode list is ready when the anime is opened."""
        from ui.watchlist_tab import _persist_cover, display_title
        title = display_title(title)
        if not wl.add(title, url, domain, _persist_cover(url, cover)):
            InfoBar.info("Already saved", f"'{title}' is already in your Library.",
                         position=InfoBarPosition.TOP, duration=3000, parent=self.window())
            return
        self._status = wl.LATER
        self.seg.setCurrentItem(wl.LATER)
        self.refresh()
        InfoBar.success("Added to Library", f"'{title}' is saved for later.",
                        position=InfoBarPosition.TOP, duration=3000, parent=self.window())
        self._detect(url)

    def _detect(self, url, then=None, after=None):
        """Look up the anime's seasons/episodes; `then(entry)` runs on success,
        `after()` once it's over either way."""
        from ui.search_tab import AnimeDetailsThread
        th = AnimeDetailsThread(url)
        self.spinner.show()

        def done(found):
            wl.set_parts(url, found)
            self._thread_done(th)
            self.refresh()
            entry = wl.find(url)
            if then and entry:
                then(entry)
            if after:
                after()

        def failed(msg):
            self._thread_done(th)
            if then:
                from ui.search_tab import friendly_browser_error
                InfoBar.error("Couldn't find episodes", friendly_browser_error(msg, url),
                              position=InfoBarPosition.TOP, duration=5000, parent=self.window())
            if after:
                after()

        th.finished.connect(done)
        th.error.connect(failed)
        self._threads.append(th)
        th.start()

    def _refresh_airing(self):
        """Read the episode list again of each airing anime with a new episode
        out since the last read (wl.airing_due), quietly, one at a time: each read
        opens a browser. Once per new episode -- set_parts notes the time."""
        if getattr(self, "_airing_busy", False):
            return                                   # a round is still going
        self._airing_queue = wl.airing_due()
        self._next_airing()

    def _next_airing(self):
        self._airing_busy = False
        queue = getattr(self, "_airing_queue", None) or []
        while queue:
            url = queue.pop(0)
            if wl.find(url) is not None:
                self._airing_busy = True
                self._detect(url, after=self._next_airing)
                return

    def _thread_done(self, th):
        try:
            th.wait(100)
        except Exception:
            pass
        if th in self._threads:
            self._threads.remove(th)
        if not self._threads:
            self.spinner.hide()

    def stop_threads(self):
        threads = list(self._threads)
        if getattr(self, "_poster_thread", None) is not None:
            threads.append(self._poster_thread)
        for t in threads:
            try:
                t.requestInterruption()
            except Exception:
                pass
        return [t for t in threads if t.isRunning()]

    # ---- actions
    def on_primary(self, url):
        entry = wl.find(url)
        if not entry:
            return
        if entry.get("status") == wl.COMPLETED:
            self._rewatch(entry)
            return
        nxt = wl.next_episode(entry, _download_dir())
        if nxt:
            self.on_continue(url, nxt[0], nxt[1])
        else:
            self.on_download_missing(url)

    def on_continue(self, url, part_index, ep):
        """A Continue watching card: play its episode, or -- when it isn't on disk
        -- download it and the rest of that season, not some other season."""
        entry = wl.find(url)
        if not entry or not 0 <= part_index < len(entry.get("parts") or []):
            return
        part = entry["parts"][part_index]
        if ep in wl.episode_files(wl.part_folder(part, _download_dir())):
            self._play(entry, part_index, ep)
        else:
            self.download(entry, part_index,
                          episodes=wl.missing_from(entry, part_index, ep, _download_dir()))

    def on_download_missing(self, url):
        """Continue downloading: the episodes the site has that aren't on disk."""
        entry = wl.find(url)
        if not entry:
            return
        missing = wl.missing_episodes(entry, _download_dir())
        if missing:
            self.download(entry, missing[0], episodes=missing[1])
        else:
            self.download(entry)

    def _play(self, entry, part_index, ep):
        files = wl.playlist_from(entry, part_index, ep, _download_dir())
        if not files:
            return
        try:
            from utils.mpvnet import open_videos
            open_videos(files)
        except Exception as e:
            InfoBar.warning("Playback Error", f"Couldn't play it: {e}",
                            position=InfoBarPosition.TOP, duration=4000, parent=self.window())
            return
        if entry.get("status") == wl.LATER:
            wl.set_status(entry["url"], wl.WATCHING)
            self.refresh()

    def _rewatch(self, entry):
        for i, part in enumerate(entry.get("parts") or []):
            files = wl.episode_files(wl.part_folder(part, _download_dir()))
            if files:
                self._play(entry, i, min(files))
                return
        InfoBar.info("Nothing downloaded", "None of its episodes are on disk anymore.",
                     position=InfoBarPosition.TOP, duration=4000, parent=self.window())

    def download(self, entry, part_index=None, episodes=None):
        """Open this anime in the Downloader, creating its profile now if needed.
        `episodes` (when given) is what the Downloader's episode box is set to.
        Returns the profile's name, or None when it didn't (yet)."""
        parts = entry.get("parts") or []
        if not parts and is_local(entry.get("url")):
            InfoBar.warning("Can't download this one", NO_LINK_MESSAGE,
                            position=InfoBarPosition.TOP, duration=6000, parent=self.window())
            return
        if not parts:
            InfoBar.info("Finding episodes", f"Looking up '{entry.get('title')}'…",
                         position=InfoBarPosition.TOP, duration=3000, parent=self.window())
            self._detect(entry["url"], then=lambda e: e.get("parts") and self.download(e))
            return
        if part_index is None:
            if len(parts) == 1:
                part_index = 0
            else:
                dlg = PartPickDialog(entry.get("title", "Anime"), parts, self.window())
                if not dlg.exec():
                    return
                part_index = dlg.index()
        part = parts[part_index]
        if not part.get("template"):
            InfoBar.warning("Can't download this one", NO_LINK_MESSAGE,
                            position=InfoBarPosition.TOP, duration=6000, parent=self.window())
            return

        from ui.search_tab import open_existing_profile, create_profile
        linked = part.get("profile")
        name = linked
        with config_lock:
            if name and (name not in sites_data or sites_data[name].get("_transient")):
                name = None
        max_ep, first_ep = part.get("max_ep") or 1, part.get("first_ep") or 1
        if not name:
            name, _range = open_existing_profile(part["template"], max_ep, first_ep)
        if not name:
            # A part still linked to a deleted profile keeps that name: it names
            # the folder its episodes are in, so new ones land beside them.
            name = create_profile(linked or wl.part_profile_name(entry, part), part["template"],
                                  max_ep, entry.get("domain", ""), first_ep)
        wl.link_profile(entry["url"], part_index, name)
        with config_lock:
            if episodes:
                from ui.downloader_tab import compact_episode_spec
                sites_data[name]["last_episodes"] = compact_episode_spec(sorted(episodes))
            app_settings["last_profile"] = name
        save_config()
        self.refresh()
        self.profile_ready.emit(name)
        return name

    def _catch_up(self):
        """Read mpv.net's progress log now, without rebuilding the list."""
        try:
            self._mpv_config_dir()        # sets the log path once mpv.net is found
        except Exception:
            pass
        self._poll_progress(refresh=False)

    def open_details(self, url):
        self._catch_up()                  # open on what was actually played
        entry = wl.find(url)
        if not entry:
            return
        dlg = EntryDialog(entry, self.window(), catch_up=self._catch_up)
        # Acted on once the dialog has closed, so the Downloader (or a reopened
        # dialog) never opens underneath a dialog that is still on screen.
        after = []
        dlg.download_part.connect(lambda idx: (after.append(("download", idx)), dlg.accept()))
        dlg.refresh_parts.connect(lambda: after.append(("refresh", None)))
        dlg.find_subtitles.connect(lambda idx: (after.append(("subtitles", idx)), dlg.accept()))
        dlg.exec()
        self.refresh()
        for action, idx in after[:1]:
            # Looked up again: the entry may have been folded into another, or
            # removed, while the dialog was open (its old address still finds it).
            entry = wl.find(url)
            if entry is None:
                return
            if action == "download":
                parts = entry.get("parts") or []
                want = dlg.part_idents[idx] if idx < len(dlg.part_idents) else None
                idx = next((i for i, p in enumerate(parts) if wl.part_ident(p) == want), idx)
                if 0 <= idx < len(parts):
                    self.download(entry, idx)
            elif action == "subtitles":
                parts = entry.get("parts") or []
                want = dlg.part_idents[idx] if idx < len(dlg.part_idents) else None
                idx = next((i for i, p in enumerate(parts) if wl.part_ident(p) == want), idx)
                self.on_find_subtitles(entry["url"], idx)
            else:
                self._detect(entry["url"], then=lambda e: self.open_details(e["url"]))

    def on_move(self, url, status):
        wl.set_status(url, status)
        self.refresh()

    def on_remove(self, url):
        entry, index = wl.remove(url)
        if entry is None:
            return
        self.refresh()
        show_undo(self.window(), f"Removed '{entry.get('title', 'anime')}' from your Library.",
                  lambda: wl.restore(entry, index) and self.refresh())
