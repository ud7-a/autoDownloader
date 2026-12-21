import subprocess
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QPainter, QPen, QColor
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QStackedWidget, QFrame, QSizePolicy

# THE UPGRADE: Fluent Components
from qfluentwidgets import (PushButton, PrimaryPushButton, ProgressBar, SmoothScrollArea,
                            IndeterminateProgressRing, SpinBox, CheckBox,
                            InfoBar, InfoBarPosition)

from core.signals import signals
from ui import icons
from ui.episode_grid import EpisodePicker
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


def finished_text(report):
    """What the finished screen says about a run (the engine's run_report:
    {"profile", "episodes", "failed"}): {"heading", "detail", "note", "watch",
    "retry", "got", "total", "failed"}. It used to say "All downloads
    completed!" even when some had failed."""
    episodes = sorted(set((report or {}).get("episodes") or []))
    failed = sorted(set((report or {}).get("failed") or []) & set(episodes))
    got = [e for e in episodes if e not in failed]
    title = (report or {}).get("profile") or ""
    n = len(episodes)
    if not episodes:
        return {"heading": "Download finished", "detail": "", "note": "", "watch": "Start watching",
                "retry": "", "got": 0, "total": 0, "failed": []}
    if failed:
        heading = f"{len(got)} of {n} episodes downloaded"
        note = f"{episodes_words(failed)} failed."
        if len(failed) == 1:
            retry = f"Try episode {failed[0]} again"
        elif len(failed) == 2:
            retry = f"Try {failed[0]} and {failed[1]} again"
        else:
            retry = f"Try the {len(failed)} failed again"
    else:
        heading = f"{n} episode{'s' if n != 1 else ''} downloaded"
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
        if not failed or not self.total:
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


class ProgressTab(QWidget):
    watch_requested = pyqtSignal()   # "Watch episode N" pressed on the finished screen
    retry_requested = pyqtSignal(list)   # "Try ... again": the failed episodes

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
        layout.addWidget(self.header)

        self.stack = QStackedWidget()
        
        # --- PAGE 0: Loading Spinner ---
        self.page_loading = QWidget()
        l_layout = QVBoxLayout(self.page_loading)
        l_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        
        # Fluent Progress Ring
        self.spinner = IndeterminateProgressRing()
        self.spinner.setFixedSize(60, 60)
        l_layout.addWidget(self.spinner, alignment=Qt.AlignmentFlag.AlignCenter)
        
        l_layout.addSpacing(16)
        lbl_wait = t.label("Starting the downloads…", 15, 400, t.MUTED)
        l_layout.addWidget(lbl_wait, alignment=Qt.AlignmentFlag.AlignCenter)
        self.stack.addWidget(self.page_loading)

        # --- PAGE 1: Active Downloads ---
        self.page_active = QWidget()
        a_layout = QVBoxLayout(self.page_active)
        a_layout.setContentsMargins(0,0,0,0)
        
        self.scroll = SmoothScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        
        # Make scroll area transparent for Mica Glass!
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        
        self.content = QWidget()
        self.content.setStyleSheet("QWidget { background: transparent; }")
        self.active_tasks_layout = QVBoxLayout(self.content)
        self.active_tasks_layout.setContentsMargins(0, 0, 0, 0)    # the scroll area keeps the gutter
        self.active_tasks_layout.setSpacing(t.ROW_GAP)
        self.active_tasks_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        
        self.scroll.setWidget(self.content)
        a_layout.addWidget(self.scroll)
        self.stack.addWidget(self.page_active)

        # --- PAGE 2: Success Checkmark ---
        # Design C of .taste-skill/done_compare: the ring closes in the accent;
        # what landed and what didn't, in words; Watch, and Try again when some failed.
        from ui.week_board import small_button
        self.page_success = QWidget()
        s_layout = QVBoxLayout(self.page_success)
        s_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        s_layout.setSpacing(0)
        self.ring = DoneRing()
        s_layout.addWidget(self.ring, alignment=Qt.AlignmentFlag.AlignCenter)
        s_layout.addSpacing(18)
        self.lbl_done = t.label("", 22, 700, t.TEXT)
        s_layout.addWidget(self.lbl_done, alignment=Qt.AlignmentFlag.AlignCenter)
        s_layout.addSpacing(6)
        self.lbl_done_detail = t.label("", 14, 400, t.MUTED)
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
            lambda: self.retry_requested.emit(list(self.shown_failed)))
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

        # Under the cards, ending where they end: the run's bar and count, then
        # its status on the left and Stop / Resume / Cancel on the right.
        bottom = QVBoxLayout()
        bottom.setContentsMargins(0, 16, t.SCROLL_GUTTER, 0)
        bottom.setSpacing(8)
        self.progress = ProgressBar()
        self.progress.hide()
        self.lbl_prog = t.label("", 14, 400, t.MUTED)
        self.lbl_prog.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.lbl_prog.hide()
        bottom.addWidget(self.progress)
        bottom.addWidget(self.lbl_prog)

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

        # Top to bottom: downloads (swapped for the paused panel while paused),
        # progress, then status and the Stop/Resume/Cancel buttons pinned to the bottom.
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
        signals.task_started.connect(self.reset_ui)
        # The engines send run_report just before task_finished: what the run was.
        signals.run_report.connect(self._remember_report)
        signals.task_finished.connect(self.show_success)

    # ---- settings that can change while paused ---------------------------------
    def _build_paused_panel(self, layout):
        """Shown only while paused: concurrency, browser mode, episodes not yet begun.

        The rest of the app is locked during a download (navigation is disabled), so
        this is the one place these can be changed without cancelling. Nothing is
        applied until Resume.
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
        on Resume, Cancel or the next run."""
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
        self.stack.setCurrentIndex(0)
        self.header.title.setText("Downloading")
        self.header.show()
        self.btn_pause.show()                    # hidden on the last run's finished screen
        self.btn_cancel.show()
        self.btn_resume.hide()
        self.progress.hide()
        self.lbl_prog.hide()
        self.lbl_prog.setText("")

    def add_active_card(self, ep_num):
        # Never stack a second card for the same episode -- replace the old one,
        # otherwise repeated add signals (retries/resume) leave orphan cards piling up.
        if ep_num in self.active_cards:
            self.remove_active_card(ep_num)
        if self.stack.currentIndex() != 1:
            self.stack.setCurrentIndex(1)
            
        # A tile as the setting rows are (theme.SettingRow): SHEET, TILE_RADIUS
        # round, no border; the episode in the row's 16/600, its state muted.
        from ui import theme as t
        card = QFrame()
        card.setObjectName("ActiveEpisode")
        t.rounded_panel(card, "SHEET", t.TILE_RADIUS)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(24, 12, 16, 16)
        layout.setSpacing(8)

        header_layout = QHBoxLayout()
        header_layout.setSpacing(4)
        title = t.label(f"Episode {ep_num}", 16, 600)
        stats = t.label("Starting…", 14, 400, t.MUTED)
        
        header_layout.addWidget(title)
        header_layout.addStretch()
        header_layout.addWidget(stats)
        
        import threading
        if ep_num not in ep_pause_events: ep_pause_events[ep_num] = threading.Event()
        if ep_num not in ep_cancel_events: ep_cancel_events[ep_num] = threading.Event()
        
        from qfluentwidgets import ToolButton, ToolTipFilter, ToolTipPosition
        btn_card_pause = ToolButton(icons.PAUSE)
        btn_card_pause.setToolTip("Pause this episode")
        btn_card_pause.installEventFilter(ToolTipFilter(btn_card_pause, 500, ToolTipPosition.TOP))
        btn_card_pause.setFixedSize(32, 32)
        btn_card_pause.setStyleSheet("background: transparent; border: none;")
        btn_card_pause.setCursor(Qt.CursorShape.PointingHandCursor)
        
        btn_card_cancel = ToolButton(icons.CLOSE)
        btn_card_cancel.setToolTip("Cancel this episode")
        btn_card_cancel.installEventFilter(ToolTipFilter(btn_card_cancel, 500, ToolTipPosition.TOP))
        btn_card_cancel.setFixedSize(32, 32)
        btn_card_cancel.setStyleSheet("background: transparent; border: none;")
        btn_card_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        
        def toggle_ep_pause():
            if ep_pause_events[ep_num].is_set():
                ep_pause_events[ep_num].clear()
                btn_card_pause.setIcon(icons.PAUSE)
                btn_card_pause.setToolTip("Pause this episode")
            else:
                ep_pause_events[ep_num].set()
                btn_card_pause.setIcon(icons.PLAY)
                btn_card_pause.setToolTip("Resume this episode")
                # Force kill the aria2c process for this episode so it stops downloading
                # and lets the thread enter the paused state loop
                if ep_num in ep_aria2_processes:
                    try: ep_aria2_processes[ep_num].kill()
                    except: pass
                
        def cancel_ep():
            ep_cancel_events[ep_num].set()
            if ep_num in ep_aria2_processes:
                try: ep_aria2_processes[ep_num].kill()
                except: pass
            
        btn_card_pause.clicked.connect(toggle_ep_pause)
        btn_card_cancel.clicked.connect(cancel_ep)
        
        header_layout.addSpacing(10)
        header_layout.addWidget(btn_card_pause)
        header_layout.addWidget(btn_card_cancel)
        
        pbar = ProgressBar()
        pbar.setRange(0, 100)
        pbar.setValue(0)
        
        layout.addLayout(header_layout)
        layout.addWidget(pbar)
        
        # Keep the cards in episode order: after a resume the restarted episodes are
        # re-added one by one, and appending put them at the bottom in random order.
        position = sum(1 for other in self.active_cards if other < ep_num)
        self.active_tasks_layout.insertWidget(position, card)
        self.active_cards[ep_num] ={"widget": card, "stats": stats, "pbar": pbar, "pause_btn": btn_card_pause}

    def update_active_card(self, ep_num, status_text):
        if ep_num in self.active_cards:
            self.active_cards[ep_num]["stats"].setText(status_text)
            
    def update_active_bar_ui(self, ep_num, percent):
        if ep_num in self.active_cards:
            self.active_cards[ep_num]["pbar"].setValue(percent)

    def remove_active_card(self, ep_num):
        if ep_num in self.active_cards:
            card_info = self.active_cards.pop(ep_num)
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
        self.progress.show() 
        self.lbl_prog.show() 
        self.progress.setMaximum(total)
        self.progress.setValue(current)
        self.lbl_prog.setText(f"{current} of {total} episode{'s' if total != 1 else ''} downloaded")

    def set_buttons(self, start_en, close_en, _prof_en):
        self.btn_pause.setEnabled(close_en)
        self.btn_cancel.setEnabled(close_en)
        self.btn_resume.setEnabled(True)
        if start_en: 
            self.btn_resume.hide()
            self.btn_pause.show()

    def _remember_report(self, report):
        self._report = dict(report or {})

    def show_success(self, failed=None):
        report = dict(self._report)
        if failed and not report.get("failed"):
            report["failed"] = list(failed)
        words = finished_text(report)
        self.ring.set_counts(words["got"] or 1, words["total"] or 1)
        self.lbl_done.setText(words["heading"])
        self.lbl_done_detail.setText(words["detail"])
        self.lbl_done_detail.setVisible(bool(words["detail"]))
        self.lbl_done_note.setText(words["note"])
        self.lbl_done_note.setVisible(bool(words["note"]))
        self.btn_watch.setText(words["watch"])
        self.btn_retry_failed.setText(words["retry"])
        self.btn_retry_failed.setVisible(bool(words["failed"]))
        self.shown_failed = list(words["failed"])
        self._report = {}                        # the next run reports its own
        self._show_paused_panel(False)
        self.stack.setCurrentIndex(2)
        self.header.hide()                       # the ring and its heading say it
        # Nothing left to stop: the finished screen without two dead bars under it.
        for b in (self.btn_pause, self.btn_resume, self.btn_cancel):
            b.hide()
        self.btn_pause.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        self.progress.hide()
        self.lbl_prog.hide()
        self.lbl_status.setText("")

    def pause_task(self):
        self.set_status("Paused. Progress saved.", "amber")
        self.header.title.setText("Paused")
        pause_event.set()
        self.btn_pause.hide()
        self.btn_resume.show()
        _kill_aria2()
        self._fill_paused_panel()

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
        if self._resume_note:
            # The status line is overwritten by the engine within a second, so the
            # confirmation of what changed goes in a toast that stays a few seconds.
            InfoBar.success("Settings applied", self._resume_note,
                            position=InfoBarPosition.TOP, duration=6000, parent=self.window())
        self.btn_resume.hide()
        self.btn_pause.show()

    def cancel_task(self):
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