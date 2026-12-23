import subprocess
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QPainter, QPen, QColor
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QStackedWidget, QFrame, QSizePolicy

# THE UPGRADE: Fluent Components
from qfluentwidgets import (PushButton, PrimaryPushButton, ProgressBar, SmoothScrollArea,
                            SpinBox, CheckBox,
                            InfoBar, InfoBarPosition)

from core.signals import signals
from ui import icons
from ui.episode_grid import EpisodePicker
from ui.name_select import selectable
from core.selenium_engine import (active_aria2_processes, pause_event, cancel_event, finish_event,
                                  ep_pause_events, ep_cancel_events, ep_aria2_processes,
                                  run_snapshot, request_adjustments)

def describe_changes(before, *, limit, auto, headless, skip):
    """One line for the "Settings applied" toast: only what differs from the
    paused screen's starting state, and when each change takes effect."""
    parts = []
    if bool(auto) != bool(before.get("auto")) or (not auto and limit != before.get("limit")):
        parts.append(f"auto concurrency (starting at {limit})" if auto
                     else f"{limit} download{'s' if limit != 1 else ''} at once")
    if bool(headless) != bool(before.get("headless")):
        parts.append(f"browser {'hidden' if headless else 'visible'} from the next episode")
    if set(skip) != set(before.get("pending_skip", ())):
        parts.append(f"skipping {len(skip)} episode{'s' if len(skip) != 1 else ''}" if skip
                     else "no episodes skipped")
    text = ", ".join(parts)
    return text[:1].upper() + text[1:]


def _kill_aria2():
    """Stop every aria2c download. The known processes are killed directly; the
    taskkill sweep for strays is started but not waited on -- it used to block the
    UI thread for up to a second on every Stop/Cancel."""
    for p in list(active_aria2_processes):
        try:
            p.kill()
        except Exception:
            pass
    try:
        subprocess.Popen(["taskkill", "/F", "/IM", "aria2c.exe", "/T"],
                         creationflags=0x08000000,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def episodes_words(eps):
    """"Episode 12", "Episodes 9 to 12", "Episodes 4 and 7", "Episodes 1, 3 and 5",
    else the compact spec ("Episodes 1-3, 8-12")."""
    eps = sorted(set(eps))
    if len(eps) == 1:
        return f"Episode {eps[0]}"
    if eps == list(range(eps[0], eps[-1] + 1)):
        return f"Episodes {eps[0]} and {eps[1]}" if len(eps) == 2 else f"Episodes {eps[0]} to {eps[-1]}"
    if len(eps) <= 3:
        return "Episodes " + ", ".join(map(str, eps[:-1])) + f" and {eps[-1]}"
    from ui.downloader_tab import compact_episode_spec
    return "Episodes " + compact_episode_spec(eps)


def _is_film(profile):
    from core.film import length
    try:
        return bool(profile) and length(profile) is not None
    except Exception:
        return False


def finished_text(report):
    """What the finished screen says about a run (the engine's run_report:
    {"profile", "episodes", "failed"}): {"heading", "detail", "note", "watch",
    "retry", "got", "total", "failed"}. It used to say "All downloads
    completed!" even when some had failed."""
    episodes = sorted(set((report or {}).get("episodes") or []))
    failed = sorted(set((report or {}).get("failed") or []) & set(episodes))
    cancelled = sorted((set((report or {}).get("cancelled") or []) & set(episodes)) - set(failed))
    got = [e for e in episodes if e not in failed and e not in cancelled]
    title = (report or {}).get("profile") or ""
    n = len(episodes)
    if (report or {}).get("film") and episodes:
        return {"heading": "Film downloaded" if got else "Nothing was downloaded",
                "detail": f"{title}." if title else "", "note": "The film failed." if failed else "",
                "watch": "Watch the film", "retry": "Try the film again" if failed else "",
                "got": len(got), "total": n, "failed": failed}
    if not episodes:
        return {"heading": "Download finished", "detail": "", "note": "", "watch": "Start watching",
                "retry": "", "got": 0, "total": 0, "failed": []}
    if not got:
        heading = "Nothing was downloaded"
    elif failed or cancelled:
        heading = f"{len(got)} of {n} episodes downloaded"
    else:
        heading = f"{n} episode{'s' if n != 1 else ''} downloaded"
    if failed:
        note = f"{episodes_words(failed)} failed."
        if len(failed) == 1:
            retry = f"Try episode {failed[0]} again"
        elif len(failed) == 2:
            retry = f"Try {failed[0]} and {failed[1]} again"
        else:
            retry = f"Try the {len(failed)} failed again"
    else:
        note = retry = ""
    detail = f"{episodes_words(episodes)} of {title}." if title else f"{episodes_words(episodes)}."
    return {"heading": heading, "detail": detail, "note": note,
            "watch": f"Watch episode {got[0]}" if got else "Start watching",
            "retry": retry, "got": len(got), "total": n, "failed": failed}


class DoneRing(QWidget):
    """The finished screen's picture: the progress ring, closed in the accent
    with a check inside; when some episodes failed, the accent part is what
    landed, the coral part what didn't, and the count is in the middle."""
    SIZE, STROKE = 88, 5

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.got, self.total = 1, 1
        from ui import theme as t
        t.on_change(self.update)                 # a new accent colour

    def set_counts(self, got, total):
        self.got, self.total = max(0, got), max(0, total)
        self.update()
        self.setAccessibleName(f"{got} of {total} episodes downloaded")

    def paintEvent(self, _event):
        from PyQt6.QtCore import QRectF
        from ui import theme as t
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        half = self.STROKE / 2 + 1
        r = QRectF(half, half, self.SIZE - 2 * half, self.SIZE - 2 * half)
        failed = self.total - self.got
        if self.total and not self.got:
            p.setPen(QPen(QColor(t.CORAL), self.STROKE))
            p.drawEllipse(r)
            p.setPen(QColor(t.TEXT))
            p.setFont(t.font(20 if self.total < 100 else 15, 800))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, f"0/{self.total}")
        elif not failed or not self.total:
            p.setPen(QPen(QColor(t.ACCENT), self.STROKE))
            p.drawEllipse(r)
            pen = QPen(QColor(t.ACCENT), 6.4)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            from PyQt6.QtCore import QPointF
            s = self.SIZE / 88
            p.drawPolyline(QPointF(34 * s, 45 * s), QPointF(40.8 * s, 51.8 * s), QPointF(55 * s, 37.6 * s))
        else:
            gap = 10 * 16                        # 10 degrees between the two parts, in 1/16ths
            whole = 360 * 16
            done = round(whole * self.got / self.total)
            for color, start, span in ((t.ACCENT, 90 * 16, -(done - gap)),
                                       (t.CORAL, 90 * 16 - done, -(whole - done - gap))):
                if abs(span) < 16:
                    continue
                pen = QPen(QColor(color), self.STROKE)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                p.drawArc(r, start - gap // 2, span)
            p.setPen(QColor(t.TEXT))
            p.setFont(t.font(20 if self.total < 100 else 15, 800))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, f"{self.got}/{self.total}")
        p.end()


_FAILED = {"#e74c3c", "#ff4c4c", "#ff4d4d", "#ff0000"}
_DONE = {"#2ecc71", "#00e676", "#27ae60"}


def status_words(text, color):
    """(words, colour) for the status line from what the engines send
    ("Status: 🛡️ Captcha Solved! Injecting token...", "#00e676"): no "Status:"
    prefix or leading emoji, "…" for "...", and the app's colours by meaning
    (theme: CORAL failed, MINT done, AMBER paused, TEXT the rest) instead of six
    other reds, greens and oranges."""
    import re
    from ui import theme as t
    words = re.sub(r"^\s*Status:\s*", "", text or "")
    words = re.sub(r"^[^\w\[(]+", "", words).replace("...", "…").strip()
    key = (color or "").strip().lower()
    if key in _FAILED:
        tone = t.CORAL
    elif key in _DONE:
        tone = t.MINT
    elif key == "amber":
        tone = t.AMBER
    else:
        tone = t.TEXT
    return words, tone


def episode_status_words(text):
    """How an episode is going, from what the engines send ("⚡ 8.0 MB/s   •   45%
    of 400 MB"): "8.0 MB/s, 45% of 400 MB"."""
    import re
    words = re.sub(r"^[^\w\[(]+", "", text or "")
    return re.sub(r"\s*•\s*", ", ", words).replace("...", "…").strip()


class ProgressTab(QWidget):
    watch_requested = pyqtSignal()   # "Watch episode N" pressed on the finished screen
    retry_requested = pyqtSignal()   # "Try ... again": the failed episodes of the run shown
    paused_changed = pyqtSignal()    # Stop, or Resume

    def __init__(self, parent=None):
        super().__init__(parent)
        from ui import theme as t
        # The page template every tab shares (the consistency spec): its ground,
        # 28 px sides, the 36 px title; what doesn't scroll ends SCROLL_GUTTER
        # short, where the scrolling cards end.
        t.page_ground(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(t.PAGE_MARGIN, 4, t.PAGE_MARGIN, 24)
        layout.setSpacing(0)
        self.header = t.page_heading("Downloading")
        selectable(self.header.lead, "")          # while paused: "Naruto. Episode 3."
        from ui.when_done import WhenDone
        self.when_done = WhenDone()
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, t.SCROLL_GUTTER, 0)
        head.addWidget(self.header, 1)
        head.addWidget(self.when_done, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(head)

        self.stack = QStackedWidget()
        
        # --- The run: the show downloading now, and "Up next" under it, in one
        # scroll (a small window, or six episodes at once, needs it).
        from ui.queue_view import RunPanel
        self.scroll = SmoothScrollArea()         # by this name: smooth_scroll.FastPages
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.content = QWidget()
        self.content.setObjectName("RunContent")
        self.content.setStyleSheet("#RunContent { background: transparent; }")
        self.run_layout = QVBoxLayout(self.content)
        self.run_layout.setContentsMargins(0, 0, 0, 0)    # the scroll area keeps the gutter
        self.run_layout.setSpacing(0)
        self.run_panel = RunPanel()
        self.active_tasks_layout = self.run_panel.rows
        self.run_layout.addWidget(self.run_panel)
        self.run_layout.addStretch(1)
        self.scroll.setWidget(self.content)
        self.stack.addWidget(self.scroll)

        # --- The finished screen ---
        # Design C of .taste-skill/done_compare: the ring closes in the accent;
        # what landed and what didn't, in words; Watch, and Try again when some failed.
        from ui.week_board import small_button
        self.page_success = SmoothScrollArea()   # the runs before it may be many
        self.page_success.setWidgetResizable(True)
        self.page_success.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.page_success.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        result = QWidget()
        result.setObjectName("RunResult")
        result.setStyleSheet("#RunResult { background: transparent; }")
        self.page_success.setWidget(result)
        self.result_layout = s_layout = QVBoxLayout(result)
        s_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        s_layout.setSpacing(0)
        self.ring = DoneRing()
        s_layout.addWidget(self.ring, alignment=Qt.AlignmentFlag.AlignCenter)
        s_layout.addSpacing(18)
        self.lbl_done = t.label("", 22, 700, t.TEXT)
        s_layout.addWidget(self.lbl_done, alignment=Qt.AlignmentFlag.AlignCenter)
        s_layout.addSpacing(6)
        self.lbl_done_detail = selectable(t.label("", 14, 400, t.MUTED), "")
        s_layout.addWidget(self.lbl_done_detail, alignment=Qt.AlignmentFlag.AlignCenter)
        self.lbl_done_note = t.label("", 14, 600, t.CORAL)
        self.lbl_done_note.setContentsMargins(0, 8, 0, 0)
        s_layout.addWidget(self.lbl_done_note, alignment=Qt.AlignmentFlag.AlignCenter)
        s_layout.addSpacing(22)

        # Offer to play what was just downloaded. This tab stays open until the user
        # either clicks here or navigates away, so the result is never yanked away
        # before it can be acted on.
        done_btns = QHBoxLayout()
        done_btns.setSpacing(10)
        self.btn_watch = small_button("Start watching", "primary", icons.Regular.PLAY, height=40)
        self.btn_watch.clicked.connect(self.watch_requested.emit)
        self.btn_retry_failed = small_button("", "normal", icons.Regular.REFRESH, height=40)
        self.btn_retry_failed.clicked.connect(
            lambda: self.retry_requested.emit())
        done_btns.addWidget(self.btn_watch)
        done_btns.addWidget(self.btn_retry_failed)
        s_layout.addLayout(done_btns)
        s_layout.setAlignment(done_btns, Qt.AlignmentFlag.AlignCenter)
        self.shown_failed = []                  # the failures the screen names
        self._report = {}
        self.stack.addWidget(self.page_success)

        layout.addWidget(self.stack, 1)
        # Same slot as the stack: while paused it is shown in the stack's place.
        mid = QVBoxLayout()
        mid.setContentsMargins(0, 0, t.SCROLL_GUTTER, 0)
        self._build_paused_panel(mid)
        layout.addLayout(mid, 1)

        self.active_cards = {}
        self._slow_bars = {}     # {first episode: the message about its slow release}
        self._torrents = False   # the run's episodes come from torrents (signals.run_source)
        self.queue = None        # the downloads waiting (ui/download_queue.py): set_queue
        self._covers = None

        # Under the list, ending where it ends: the status on the left and
        # Stop / Resume / Cancel on the right.
        bottom = QVBoxLayout()
        bottom.setContentsMargins(0, 16, t.SCROLL_GUTTER, 0)
        bottom.setSpacing(8)
        self.btn_layout = QHBoxLayout()
        self.btn_layout.setSpacing(10)

        self.btn_pause = t.fluent_button(PushButton(icons.Regular.PAUSE, "Stop"))
        self.btn_pause.setEnabled(False)
        self.btn_pause.clicked.connect(self.pause_task)

        self.btn_resume = t.fluent_button(PrimaryPushButton(icons.Regular.PLAY, "Resume"), "primary")
        self.btn_resume.hide()
        self.btn_resume.clicked.connect(self.resume_task)
        # Destructive: the secondary button with its words in CORAL (the spec's
        # one colour for failures and what can't be undone).
        self.btn_cancel = PushButton(icons.Regular.CLOSE, "Cancel downloading")
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        t.fluent(self.btn_cancel, lambda: t.fluent_button_qss("normal")
                 + f"PushButton, PushButton:hover, PushButton:pressed {{ color: {t.CORAL}; }}"
                 + f"PushButton:disabled {{ color: {t.FAINT}; }}")
        self.btn_cancel.setIcon(icons.Regular.CLOSE.icon(color=QColor(t.CORAL)))
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self.cancel_task)

        # Top to bottom: the run and the queue (swapped for the paused panel while
        # paused), then status and the Stop/Resume/Cancel buttons pinned to the bottom.
        self.lbl_status = QLabel()
        self.lbl_status.setFont(t.font(14, 600))
        self.lbl_status.setMinimumWidth(1)          # a long status gives way, never pushes the buttons off
        self.set_status("Waiting to start...", "")
        self.btn_layout.addWidget(self.lbl_status, 1)
        self.btn_layout.addWidget(self.btn_pause)
        self.btn_layout.addWidget(self.btn_resume)
        self.btn_layout.addWidget(self.btn_cancel)
        bottom.addLayout(self.btn_layout)
        layout.addLayout(bottom)

        signals.update_status.connect(self.set_status)
        signals.update_progress.connect(self.set_progress)
        signals.update_buttons.connect(self.set_buttons)
        signals.add_active_download.connect(self.add_active_card)
        signals.update_active_download.connect(self.update_active_card)
        signals.update_active_bar.connect(self.update_active_bar_ui)
        signals.remove_active_download.connect(self.remove_active_card)
        signals.run_source.connect(self.run_panel.set_source)
        signals.run_source.connect(self._set_source)
        signals.release_open.connect(self._release_open)
        signals.release_slow.connect(self._release_slow)
        signals.task_started.connect(self.reset_ui)
        # The engines send run_report just before task_finished: what the run was.
        signals.run_report.connect(self._remember_report)
        signals.task_finished.connect(self.show_success)

    # ---- the run and the queue --------------------------------------------------
    def set_queue(self, queue, covers):
        """The window's DownloadQueue, and covers(titles) -> their cover files."""
        from ui.queue_view import FinishedList, QueueList
        self.queue, self._covers = queue, covers
        self.queue_list = QueueList(queue, covers)
        self.run_layout.insertWidget(1, self.queue_list)
        self.finished_list = FinishedList(queue, covers, "Finished")
        self.run_layout.insertWidget(2, self.finished_list)
        # Under the last run's result: the ones before it.
        self.earlier_list = FinishedList(queue, covers, "Before this one", but_shown=True)
        self.earlier_list.setFixedWidth(620)
        self.result_layout.addWidget(self.earlier_list, 0, Qt.AlignmentFlag.AlignHCenter)
        queue.changed.connect(self._name_the_run)

    def _name_the_run(self):
        from ui import download_queue as dq
        item = self.queue.running_item
        if item is None:
            return                               # over: its result stays as it is
        eps, title = dq.episodes_of(item), dq.title_of(item)
        self._film_run = _is_film(title)
        self.run_panel.set_run(title, "Film" if self._film_run else episodes_words(eps) if eps else "", self._covers([title])[0])

    # ---- settings that can change while paused ---------------------------------
    def _build_paused_panel(self, layout):
        """Shown only while paused: concurrency, browser mode, episodes not yet begun.

        A run takes its settings when it starts, so this is the one place they can
        be changed for the running one without cancelling. Nothing is applied until
        Resume.
        """
        from ui import theme as t
        panel = QFrame()
        panel.setObjectName("PausedPanel")
        t.rounded_panel(panel, "SHEET", 20)
        v = QVBoxLayout(panel)
        v.setContentsMargins(24, 20, 24, 20)
        v.setSpacing(12)

        # Title and hint share a line, and all three settings share a row: the panel
        # has to fit a 520 px-tall window with the progress bar and buttons below.
        head_row = QHBoxLayout()
        head_row.setSpacing(10)
        head = t.label("While paused", 20, 600)
        sub = t.label("Changes take effect when you press Resume.", 14, 400, t.MUTED)
        head_row.addWidget(head)
        head_row.addWidget(sub, 1, Qt.AlignmentFlag.AlignVCenter)
        v.addLayout(head_row)

        row = QHBoxLayout()
        row.addWidget(QLabel("Concurrent downloads"))
        self.spin_paused_limit = SpinBox()
        self.spin_paused_limit.setRange(1, 6)
        self.chk_paused_auto = CheckBox("Auto")
        self.chk_paused_auto.setToolTip("Choose the number automatically from your connection speed.")
        self.chk_paused_auto.toggled.connect(
            lambda on: self.spin_paused_limit.setEnabled(not on))
        row.addWidget(self.spin_paused_limit)
        row.addSpacing(10)
        row.addWidget(self.chk_paused_auto)
        row.addSpacing(24)
        self.chk_paused_headless = CheckBox("Hidden browser")
        self.chk_paused_headless.setToolTip(
            "Run the browser invisibly (headless). It restarts before the next episode; "
            "downloads already running are not affected.")
        row.addWidget(self.chk_paused_headless)
        row.addStretch(1)
        v.addLayout(row)

        self.lbl_paused_eps = t.label("Episodes not started yet", 16, 600)
        v.addWidget(self.lbl_paused_eps)
        self.episode_picker = EpisodePicker()
        v.addWidget(self.episode_picker, 1)

        # Takes the picker's place (and its stretch) when every episode has begun.
        # Without something stretchy here the three rows above were spread down
        # the whole panel with big gaps between them.
        self.lbl_paused_empty = QLabel("Every episode has already started, so there's "
                                       "nothing left to skip.\nPress Resume to carry on.")
        self.lbl_paused_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_paused_empty.setWordWrap(True)
        self.lbl_paused_empty.setStyleSheet(f"color: {t.MUTED}; font-size: 14px; background: transparent;")
        self.lbl_paused_empty.hide()
        v.addWidget(self.lbl_paused_empty, 1)

        panel.hide()
        self.paused_panel = panel
        self._paused_task_id = None
        self._paused_pending = 0
        self._paused_total = 0
        layout.addWidget(panel, 1)

    def _show_paused_panel(self, on):
        """While paused the panel takes the downloads area's place (the spinner or
        the paused cards have nothing to show then); everything else comes back
        on Resume, Cancel or the next run. The heading says what is paused."""
        from ui import theme as t
        panel = self.run_panel
        self.header.lead.setText(f"{panel.title.full_text}. {panel.detail.full_text}")
        self.header.lead._name_select.name = panel.title.full_text
        t.set_shown(self.header.lead, on and bool(panel.title.full_text))
        self.paused_panel.setVisible(on)
        self.stack.setVisible(not on)

    def _fill_paused_panel(self):
        snap = run_snapshot()
        self._paused_task_id = snap.get("task_id")
        if not snap:
            self._show_paused_panel(False)
            return
        self.spin_paused_limit.setValue(int(snap.get("limit") or 1))
        self.chk_paused_auto.setChecked(bool(snap.get("auto")))
        self.spin_paused_limit.setEnabled(not snap.get("auto"))
        self.chk_paused_headless.setChecked(bool(snap.get("headless")))
        self.chk_paused_headless.setEnabled(True)
        self.chk_paused_headless.setToolTip(
            "Run the browser invisibly (headless). It restarts before the next episode; "
            "downloads already running are not affected.")

        pending = snap.get("not_started", [])
        # Episodes skipped on an earlier pause that the engine hasn't reached yet
        # stay unticked -- and ticking one again un-skips it.
        already_skipped = set(snap.get("pending_skip", ()))
        self.episode_picker.set_episodes(
            pending, [e for e in pending if e not in already_skipped])
        self._paused_snap = snap
        self.lbl_paused_eps.setVisible(bool(pending))
        self.episode_picker.setVisible(bool(pending))
        self.lbl_paused_empty.setVisible(not pending)
        self._paused_pending = len(pending)
        self._paused_total = snap.get("total", len(pending))
        self._show_paused_panel(True)

    def _apply_paused_panel(self):
        """Send the paused screen's choices to the engine. False keeps the task paused."""
        if self._paused_task_id is None:
            return True
        skip = self.episode_picker.skipped() if self._paused_pending else []
        if self._paused_pending and len(skip) == self._paused_pending == self._paused_total:
            InfoBar.warning("Nothing left to download",
                            "Keep at least one episode, or use \"Cancel downloading\".",
                            position=InfoBarPosition.TOP, duration=4000, parent=self.window())
            return False
        auto = self.chk_paused_auto.isChecked()
        limit = self.spin_paused_limit.value()
        headless = self.chk_paused_headless.isChecked()
        before = getattr(self, "_paused_snap", {}) or {}
        if not request_adjustments(self._paused_task_id, limit=limit, auto=auto,
                                   headless=headless, skip=skip):
            self._resume_note = ""          # that run already ended
            return True
        signals.paused_settings_changed.emit({"limit": limit, "auto": auto, "headless": headless})
        self._resume_note = describe_changes(before, limit=limit, auto=auto,
                                             headless=headless, skip=skip)
        return True

    def reset_ui(self):
        if hasattr(self, 'cancel_timer') and self.cancel_timer:
            self.cancel_timer.stop()
        if hasattr(self, "paused_panel"):
            self._show_paused_panel(False)
            
        for ep_num in list(self.active_cards.keys()):
            self.remove_active_card(ep_num)
        # Purge any leftover/orphan card widgets so a new download starts clean.
        while self.active_tasks_layout.count():
            item = self.active_tasks_layout.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
        self.active_cards.clear()
        self.run_panel.reset()
        self.stack.setCurrentWidget(self.scroll)
        self.header.title.setText("Downloading")
        self.header.show()
        self.when_done.show()
        self.btn_pause.show()                    # hidden on the last run's finished screen
        self.btn_cancel.show()
        self.btn_resume.hide()

    def add_active_card(self, ep_num):
        # Never stack a second card for the same episode -- replace the old one,
        # otherwise repeated add signals (retries/resume) leave orphan cards piling up.
        if ep_num in self.active_cards:
            self.remove_active_card(ep_num)
        self.run_panel.set_waiting(False)

        # A line in the run's panel: the episode, its bar, how it is going, its buttons.
        from ui import theme as t
        from ui.queue_view import tool
        card = QWidget()
        card.setObjectName("ActiveEpisode")
        card.setStyleSheet("#ActiveEpisode { background: transparent; }")
        card.setFixedHeight(42)
        layout = QHBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        title = t.label("Film" if getattr(self, "_film_run", False) else f"Episode {ep_num}", 15, 600)
        title.setMinimumWidth(92)
        stats = t.Elided("Starting…", 14, 400, t.MUTED)
        stats.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        stats.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        stats.setFixedWidth(306)

        import threading
        if ep_num not in ep_pause_events: ep_pause_events[ep_num] = threading.Event()
        if ep_num not in ep_cancel_events: ep_cancel_events[ep_num] = threading.Event()

        btn_change = tool(icons.CHANGE, "Change the release")
        btn_card_pause = tool(icons.PAUSE, "Pause this episode")
        btn_card_cancel = tool(icons.CLOSE, "Cancel this episode")

        def toggle_ep_pause():
            self.pause_episode(ep_num, not ep_pause_events[ep_num].is_set())

        def cancel_ep():
            ep_cancel_events[ep_num].set()
            if ep_num in ep_aria2_processes:
                try: ep_aria2_processes[ep_num].kill()
                except: pass
            
        btn_change.clicked.connect(lambda: self.change_release(ep_num))
        btn_card_pause.clicked.connect(toggle_ep_pause)
        btn_card_cancel.clicked.connect(cancel_ep)
        
        pbar = ProgressBar()
        pbar.setRange(0, 100)
        pbar.setMinimumWidth(40)                 # gives way in the smallest window
        pbar.setValue(0)
        layout.addWidget(title)
        layout.addSpacing(12)
        layout.addWidget(pbar, 1)
        layout.addSpacing(12)
        layout.addWidget(stats)
        layout.addSpacing(8)
        layout.addWidget(btn_change)
        btn_change.setVisible(self._torrents)    # the website has no releases to choose from
        layout.addWidget(btn_card_pause)
        layout.addWidget(btn_card_cancel)

        # Keep the cards in episode order: after a resume the restarted episodes are
        # re-added one by one, and appending put them at the bottom in random order.
        position = sum(1 for other in self.active_cards if other < ep_num)
        self.active_tasks_layout.insertWidget(position, card)
        self.active_cards[ep_num] = {"widget": card, "stats": stats, "pbar": pbar, "pause_btn": btn_card_pause,
                                     "change_btn": btn_change}

    def pause_episode(self, ep_num, on):
        """Pause or resume one episode of the run."""
        if ep_num not in ep_pause_events:
            return                               # another run began meanwhile
        if ep_num in self.active_cards:
            btn = self.active_cards[ep_num]["pause_btn"]
            btn.setIcon(icons.PLAY if on else icons.PAUSE)
            btn.setToolTip("Resume this episode" if on else "Pause this episode")
        if not on:
            ep_pause_events[ep_num].clear()
            return
        ep_pause_events[ep_num].set()
        # Force kill the aria2c process for this episode so it stops downloading
        # and lets the thread enter the paused state loop
        if ep_num in ep_aria2_processes:
            try:
                ep_aria2_processes[ep_num].kill()
            except Exception:
                pass

    def _set_source(self, info):
        self._torrents = info.get("source") == "torrent"

    def _release_open(self, ep_num, on):
        if ep_num in self.active_cards:
            self.active_cards[ep_num]["change_btn"].setVisible(self._torrents and on)

    def change_release(self, ep_num):
        """The release list for an episode that is downloading: another one for it
        alone. The episode is paused while the list is open."""
        from core import torrent_engine
        from ui.release_picker import ReleasePickerDialog
        now = torrent_engine.changeable(ep_num)
        if now is None:
            self._too_late(ep_num)
            return
        card, paused = self.active_cards.get(ep_num), ep_pause_events[ep_num].is_set()
        if not paused:
            self.pause_episode(ep_num, True)
        changed = False
        try:
            dialog = ReleasePickerDialog(now["names"][0], now["names"], now["season"], ep_num, self.window(),
                                         preferred_res=(now["release"] or {}).get("res") or "1080p",
                                         changing=True, current=now["release"])
            if dialog.exec() and dialog.chosen:
                changed = torrent_engine.change_release(ep_num, dialog.chosen, dialog.releases)
                if not changed and self.active_cards.get(ep_num) is card:
                    self._too_late(ep_num)
        finally:
            # Not a later run's episode of the same number.
            if (changed or not paused) and self.active_cards.get(ep_num) is card:
                self.pause_episode(ep_num, False)

    def _release_slow(self, info):
        """A release the user chose is slow: go on with it, or switch? Closing the
        message keeps it."""
        from ui.release_picker import human_size
        eps = info["eps"]
        if info.get("over"):
            self._close_slow_bars(eps)
            return
        if not any(ep in self.active_cards for ep in eps):
            return
        self._close_slow_bars(eps)
        from core import torrent_engine
        who = ("The film is" if getattr(self, "_film_run", False) else f"Episode {eps[0]} is" if len(eps) == 1
               else f"Episodes {eps[0]} to {eps[-1]} are" if eps == list(range(eps[0], eps[-1] + 1))
               else f"Episodes {', '.join(map(str, eps[:-1]))} and {eps[-1]} are")
        usual = f" Your usual speed is {human_size(info['usual'])}/s." if info.get("usual") else ""
        bar = InfoBar.warning(f"{who} downloading slowly",
                              f"{human_size(info['speed']) or '0 KB'}/s from the release you chose.{usual} "
                              f"This one should be faster: {info['to']}.",
                              position=InfoBarPosition.TOP, duration=-1, parent=self.window())
        button = PushButton("Switch")
        bar.eps, bar.yes = list(eps), None        # None: nothing answered yet

        def switch():
            bar.yes = True
            torrent_engine.answer_slow(bar.eps, True)
            bar.close()

        def closed():
            self._slow_bars = {ep: b for ep, b in self._slow_bars.items() if b is not bar}
            if bar.yes is None:
                torrent_engine.answer_slow(bar.eps, False)
        button.clicked.connect(switch)
        bar.closedSignal.connect(closed)
        bar.addWidget(button)
        self._slow_bars[eps[0]] = bar

    def _close_slow_bars(self, eps=None):
        """The messages about any of `eps` (all without) are out of date."""
        for bar in [b for b in self._slow_bars.values() if eps is None or set(b.eps) & set(eps)]:
            bar.yes = False
            bar.close()

    def _too_late(self, ep_num):
        InfoBar.info("It's already downloaded", f"Episode {ep_num} has arrived, so its release can't be changed any more.",
                     position=InfoBarPosition.TOP, duration=5000, parent=self.window())

    def update_active_card(self, ep_num, status_text):
        if ep_num in self.active_cards:
            self.active_cards[ep_num]["stats"].set_full_text(episode_status_words(status_text))
            
    def update_active_bar_ui(self, ep_num, percent):
        if ep_num in self.active_cards:
            self.active_cards[ep_num]["pbar"].setValue(percent)

    def remove_active_card(self, ep_num):
        if ep_num in self.active_cards:
            card_info = self.active_cards.pop(ep_num)
            self._close_slow_bars([ep for b in self._slow_bars.values() for ep in b.eps
                                   if ep_num in b.eps and not set(b.eps) & set(self.active_cards)])
            # Out of the layout now, not when deleteLater runs, so the next insert's
            # position counts only live cards.
            self.active_tasks_layout.removeWidget(card_info["widget"])
            card_info["widget"].hide()
            card_info["widget"].deleteLater()

    def set_status(self, text, color_hex):
        words, tone = status_words(text, color_hex)
        self.lbl_status.setText(words)
        self.lbl_status.setStyleSheet(f"color: {tone}; background: transparent;")

    def set_progress(self, current, total):
        self.run_panel.set_count(current, total)

    def set_buttons(self, start_en, close_en, _prof_en):
        self.btn_pause.setEnabled(close_en)
        self.btn_cancel.setEnabled(close_en)
        self.btn_resume.setEnabled(True)
        if start_en: 
            self.btn_resume.hide()
            self.btn_pause.show()

    def _remember_report(self, report):
        self._report = dict(report or {})

    def show_result(self, run):
        """The finished screen for `run` (download_queue.Finished), not the last one."""
        self._report = {"profile": run.title, "episodes": run.episodes,
                        "failed": run.failed, "cancelled": run.cancelled}
        self.show_success(run=run)

    def show_success(self, failed=None, run=None):
        if self.queue is not None:
            self.earlier_list.show_all_but(run or self.queue.result)
        report = dict(self._report)
        if failed and not report.get("failed"):
            report["failed"] = list(failed)
        report.setdefault("film", _is_film(report.get("profile")))
        words = finished_text(report)
        self.ring.set_counts(*((words["got"], words["total"]) if words["total"] else (1, 1)))
        self.lbl_done.setText(words["heading"])
        self.lbl_done_detail.setText(words["detail"])
        self.lbl_done_detail._name_select.name = report.get("profile") or ""
        self.lbl_done_detail.setVisible(bool(words["detail"]))
        self.lbl_done_note.setText(words["note"])
        self.lbl_done_note.setVisible(bool(words["note"]))
        self.btn_watch.setText(words["watch"])
        self.btn_watch.setVisible(bool(words["got"] or not words["total"]))
        self.btn_retry_failed.setText(words["retry"])
        self.btn_retry_failed.setVisible(bool(words["failed"]))
        self.shown_failed = list(words["failed"])
        self._report = {}                        # the next run reports its own
        self._show_paused_panel(False)
        self.stack.setCurrentWidget(self.page_success)
        self.header.hide()                       # the ring and its heading say it
        self.when_done.hide()
        # Nothing left to stop.
        for b in (self.btn_pause, self.btn_resume, self.btn_cancel):
            b.hide()
        self.btn_pause.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        self.lbl_status.setText("")

    def pause_task(self):
        self.set_status("Paused. Progress saved.", "amber")
        self.header.title.setText("Paused")
        pause_event.set()
        self.btn_pause.hide()
        self.btn_resume.show()
        _kill_aria2()
        self._fill_paused_panel()
        self.paused_changed.emit()

    def resume_task(self):
        # Hand over what was changed while paused first; the engine only continues
        # once pause_event clears, so nothing can start under the old settings.
        self._resume_note = ""
        if not self._apply_paused_panel():
            return
        self._show_paused_panel(False)
        self.header.title.setText("Downloading")
        self.set_status("Resuming downloads...", "")
        pause_event.clear()
        self.paused_changed.emit()
        if self._resume_note:
            # The status line is overwritten by the engine within a second, so the
            # confirmation of what changed goes in a toast that stays a few seconds.
            InfoBar.success("Settings applied", self._resume_note,
                            position=InfoBarPosition.TOP, duration=6000, parent=self.window())
        self.btn_resume.hide()
        self.btn_pause.show()

    def cancel_task(self):
        """Cancel pressed. With downloads waiting, ask whether they go too."""
        queue = self.queue
        if queue is None or not queue.items:
            self.cancel_now()
            return
        from ui import download_queue as dq
        asked_about = queue.running_item
        answer = dq.ask_cancel(self.window(), queue.items)
        if answer is None:
            return
        if answer == dq.CANCEL_ALL:
            queue.clear()
        elif queue.running_item is not asked_about:
            return        # it ended during the question: the next one isn't to be cancelled
        if queue.running:
            self.cancel_now()

    def cancel_now(self):
        self._show_paused_panel(False)
        self.set_status("Cancelling…", "")
        self.header.title.setText("Cancelling")
        self.btn_pause.setEnabled(False)
        self.btn_resume.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        cancel_event.set()
        pause_event.clear()
        finish_event.set()
        
        # Clear unfinished session recovery on explicit user cancellation
        from utils.config import app_settings, save_config, config_lock
        with config_lock:
            app_settings.pop("unfinished_session", None)
            save_config()

        _kill_aria2()

        from PyQt6.QtCore import QTimer
        
        if hasattr(self, 'cancel_timer') and self.cancel_timer:
            self.cancel_timer.stop()
            
        self.cancel_timer = QTimer()
        self.cancel_timer.setSingleShot(True)
        self.cancel_timer.timeout.connect(lambda: signals.task_cancelled.emit())
        self.cancel_timer.start(2000)