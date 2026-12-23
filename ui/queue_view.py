"""Active Tasks' parts (design A of .taste-skill/queue_compare, 2026-12-22):
RunPanel, the show downloading now with its episodes; QueueList, "Up next": the
downloads waiting behind it (ui/download_queue.py); and FinishedList, the runs
that have ended, with what failed in them."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from ui import icons
from ui import theme as t
from ui import download_queue as dq
from ui.name_select import selectable
from ui.week_board import Poster


def tool(icon, tip, size=36):
    """An icon button on a row: bare until hovered, or reached with Tab."""
    from qfluentwidgets import ToolButton, ToolTipFilter, ToolTipPosition
    btn = ToolButton(icon)
    btn.setToolTip(tip)
    btn.setAccessibleName(tip)
    btn.installEventFilter(ToolTipFilter(btn, 500, ToolTipPosition.TOP))
    btn.setFixedSize(size, size)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    t.fluent(btn, lambda: (
        "ToolButton { background: transparent; border: none; border-radius: 10px; }"
        f"ToolButton:hover, ToolButton:focus {{ background: {t.RAISED2}; border: none; }}"
        "ToolButton:pressed { background: transparent; border: none; }"))
    return btn


def source_words(info):
    """"From torrents.", "From the website.", or after a switch "Episode 11 comes
    from the website: no torrent was found.", a sentence for each reason."""
    from ui.progress_tab import episodes_words
    why = info.get("why") or {}
    if not why:
        return {"torrent": "From torrents.", "website": "From the website."}.get(info.get("source"), "")
    groups = {}
    for ep, reason in sorted(why.items()):
        groups.setdefault(reason, []).append(ep)
    return " ".join(f"{episodes_words(eps)} {'comes' if len(eps) == 1 else 'come'} from the website: "
                    f"{str(reason).strip().rstrip('.')}." for reason, eps in groups.items())


class RunPanel(QFrame):
    """The run going now: poster, name, "Episodes 9 to 12. 1 of 4 downloaded.",
    and under them a line for each episode downloading (`rows`, filled by
    ProgressTab.add_active_card)."""

    COVER = (118, 168)

    def __init__(self, parent=None):
        super().__init__(parent)
        from qfluentwidgets import IndeterminateProgressRing
        self.setObjectName("RunPanel")
        t.rounded_panel(self, "SHEET", 20)
        self.episodes, self.count, self.base = "", None, (0, 0)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(24, 22, 18, 22)
        lay.setSpacing(24)
        self.poster = Poster("", *self.COVER, 12)
        lay.addWidget(self.poster, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.title = selectable(t.Elided("", 22, 700))
        self.detail = t.Elided("", 14, 400, t.MUTED)
        col.addWidget(self.title)
        col.addSpacing(2)
        col.addWidget(self.detail)
        # Where they come from: a torrent, the website, and why it changed.
        self.source, self._switched = t.label("", 14, 400, t.MUTED, wrap=True), False
        self.source.hide()
        col.addSpacing(2)
        col.addWidget(self.source)
        col.addSpacing(12)
        self.waiting = QWidget()                 # until the first episode begins
        self.waiting.setStyleSheet("background: transparent;")
        w = QHBoxLayout(self.waiting)
        w.setContentsMargins(0, 8, 0, 0)
        w.setSpacing(12)
        self.ring = IndeterminateProgressRing()
        self.ring.setFixedSize(20, 20)
        self.ring.setStrokeWidth(3)
        w.addWidget(self.ring)
        w.addWidget(t.label("Starting the download…", 14, 400, t.MUTED))
        w.addStretch(1)
        col.addWidget(self.waiting)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(0)
        col.addLayout(self.rows)
        col.addStretch(1)
        lay.addLayout(col, 1)

    def set_waiting(self, on):
        self.waiting.setVisible(on)
        (self.ring.start if on else self.ring.stop)()

    def set_run(self, title, episodes, cover):
        self.title.set_full_text(title)
        self.episodes = episodes
        self.poster.set_path(cover)
        self._words()

    def set_count(self, done, total):
        # After a switch the website counts only its own episodes.
        before, whole = self.base
        self.count = (before + done, max(whole, before + total))
        self._words()

    def set_source(self, info):
        """signals.run_source: said once the run knows it."""
        if self._switched and not info.get("why"):
            return                               # the website's own start, after a switch
        self._switched = bool(info.get("why"))
        self.base = (info.get("done", 0), info.get("total", 0))
        self.source.setText(source_words(info))
        t.set_shown(self.source, bool(self.source.text()))

    def reset(self):
        self.count, self.base, self._switched = None, (0, 0), False
        self.source.setText("")
        self.source.hide()
        self._words()
        self.set_waiting(True)

    def _words(self):
        parts = [self.episodes] if self.episodes else []
        if self.count:
            parts.append(f"{self.count[0]} of {self.count[1]} downloaded")
        self.detail.set_full_text(". ".join(parts) + ("." if parts else ""))


class QueueRow(QWidget):
    def __init__(self, item, cover, first, parent=None):
        super().__init__(parent)
        from ui.progress_tab import episodes_words
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 7, 0, 7)
        lay.setSpacing(16)
        self.item = item
        lay.addWidget(Poster(cover, 38, 54, 8))
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addStretch(1)
        self.title = selectable(t.Elided(dq.title_of(item), 15, 600))
        words.addWidget(self.title)
        words.addWidget(t.Elided(episodes_words(dq.episodes_of(item)), 14, 400, t.MUTED))
        words.addStretch(1)
        lay.addLayout(words, 1)
        acts = QHBoxLayout()
        acts.setSpacing(4)
        self.btn_up = tool(icons.Regular.UP, "Move up")
        keep = self.btn_up.sizePolicy()
        keep.setRetainSizeWhenHidden(True)       # the first row's Remove stays in the column
        self.btn_up.setSizePolicy(keep)
        self.btn_remove = tool(icons.Regular.CLOSE, "Remove from the queue")
        acts.addWidget(self.btn_up)
        acts.addWidget(self.btn_remove)
        lay.addLayout(acts)
        self.btn_up.setVisible(not first)         # in its row by now, or it is a window


def result_words(run):
    """(what landed, what didn't) of a finished run, each "" when there is none."""
    from ui.progress_tab import episodes_words
    good = ""
    if run.got:
        good = (f"{len(run.got)} of {len(run.episodes)} downloaded." if len(run.got) < len(run.episodes)
                else f"{episodes_words(run.got)} downloaded.")
    if run.cancelled:
        good = f"{good} {episodes_words(run.cancelled)} cancelled.".strip()
    return good, f"{episodes_words(run.failed)} failed." if run.failed else ""


class FinishedRow(QWidget):
    def __init__(self, run, cover, parent=None):
        super().__init__(parent)
        from qfluentwidgets import PushButton
        self.run = run
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 7, 0, 7)
        lay.setSpacing(16)
        lay.addWidget(Poster(cover, 38, 54, 8))
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addStretch(1)
        words.addWidget(selectable(t.Elided(run.title, 15, 600)))
        good, bad = result_words(run)
        line = QHBoxLayout()
        line.setSpacing(5)
        if good:
            line.addWidget(t.label(good, 14, 400, t.MUTED))
        if bad:
            line.addWidget(t.Elided(bad, 14, 600, t.CORAL), 1)
        else:
            line.addStretch(1)
        words.addLayout(line)
        words.addStretch(1)
        lay.addLayout(words, 1)
        self.btn_retry = t.fluent_button(PushButton("Try again"), height=t.COMPACT_H)
        lay.addWidget(self.btn_retry)             # first: shown without a parent it is a window
        self.btn_retry.setVisible(bool(run.failed))
        self.btn_dismiss = tool(icons.Regular.CLOSE, "Remove from this list")
        lay.addWidget(self.btn_dismiss)


class FinishedList(QWidget):
    """The runs that have ended, newest first, each with what failed and Try
    again. The next queued download takes over the page the moment one ends."""

    def __init__(self, queue, covers, title, but_shown=False, parent=None):
        """`but_shown`: on the finished screen, less the run it is about."""
        super().__init__(parent)
        self.setObjectName("FinishedList")
        self.setStyleSheet("#FinishedList { background: transparent; }")
        self.queue, self.covers, self.rows = queue, covers, []
        self.but_shown, self.shown = but_shown, None
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)     # rows stay together
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 26, 0, 0)
        lay.setSpacing(8)
        head, _heading, self.lbl_count = t.section_heading(title, 0)
        lay.addLayout(head)
        self.list = QVBoxLayout()
        self.list.setSpacing(0)
        lay.addLayout(self.list)
        queue.finished_changed.connect(self.fill)
        self.fill()

    def show_all_but(self, run):
        self.shown = run
        self.fill()

    def fill(self):
        for row in self.rows:
            self.list.removeWidget(row)
            row.hide()
            row.deleteLater()
        runs = [r for r in reversed(self.queue.finished) if not (self.but_shown and r is self.shown)]
        covers = self.covers([r.title for r in runs]) if runs else []
        self.rows = [FinishedRow(run, cover) for run, cover in zip(runs, covers)]
        for row in self.rows:
            row.btn_retry.clicked.connect(lambda _=False, r=row.run: self.queue.retry(r))
            row.btn_dismiss.clicked.connect(lambda _=False, r=row.run: self.queue.dismiss(r))
            self.list.addWidget(row)
        self.lbl_count.setText(str(len(runs)))
        self.setVisible(bool(runs))


class QueueList(QWidget):
    """"Up next": each waiting download, with Move up and Remove, and Clear queue.
    Taking something out can be undone for a few seconds."""

    UNDO_MS = 6000

    def __init__(self, queue, covers, parent=None):
        """`covers(titles)` -> a cover file ("" for none) for each."""
        super().__init__(parent)
        from qfluentwidgets import PushButton
        self.setObjectName("QueueList")
        self.setStyleSheet("#QueueList { background: transparent; }")
        self.queue, self.covers = queue, covers
        self.rows, self._undo_bar = [], None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 26, 0, 0)
        lay.setSpacing(8)
        head, _heading, self.lbl_count = t.section_heading("Up next", 0)
        self.btn_clear = t.fluent_button(PushButton("Clear queue"), level=0, height=t.COMPACT_H)
        self.btn_clear.clicked.connect(self.clear)
        keep = self.btn_clear.sizePolicy()
        keep.setRetainSizeWhenHidden(True)
        self.btn_clear.setSizePolicy(keep)
        head.addWidget(self.btn_clear)
        lay.addLayout(head)
        self.lbl_empty = t.label("Nothing is waiting. Press Start on the Downloader during a "
                                 "download to add one here.", 14, 400, t.MUTED, wrap=True)
        lay.addWidget(self.lbl_empty)
        self.list = QVBoxLayout()
        self.list.setSpacing(0)
        lay.addLayout(self.list)
        queue.changed.connect(self.fill)
        self.fill()

    def fill(self):
        for row in self.rows:
            self.list.removeWidget(row)
            row.hide()
            row.deleteLater()                    # it may be handling the click that led here
        items = self.queue.items
        covers = self.covers([dq.title_of(i) for i in items]) if items else []
        self.rows = [QueueRow(item, cover, first=not n)
                     for n, (item, cover) in enumerate(zip(items, covers))]
        for row in self.rows:
            row.btn_up.clicked.connect(lambda _=False, i=row.item: self.move_up(i))
            row.btn_remove.clicked.connect(lambda _=False, i=row.item: self.remove(i))
            self.list.addWidget(row)
        self.lbl_count.setText(str(len(items)))
        self.lbl_count.setVisible(bool(items))
        self.btn_clear.setVisible(len(items) > 1)
        self.lbl_empty.setVisible(not items)

    def _index(self, item):
        return next((n for n, i in enumerate(self.queue.items) if i is item), None)

    def move_up(self, item):
        index, tabbed = self._index(item), self._by_keyboard()
        if index:
            self.queue.move(index, -1)
            if tabbed:                           # Enter again moves the same one further
                row = self.rows[index - 1]
                (row.btn_up if index > 1 else row.btn_remove).setFocus(Qt.FocusReason.TabFocusReason)

    def remove(self, item):
        index, tabbed = self._index(item), self._by_keyboard()
        if index is not None:
            self.queue.remove(index)
            self._offer_undo(f"{dq.label(item)} removed from the queue", [item], index)
            if tabbed and self.rows:
                self.rows[min(index, len(self.rows) - 1)].btn_remove.setFocus(Qt.FocusReason.TabFocusReason)

    def clear(self):
        items = list(self.queue.items)
        if items:
            self.queue.clear()
            self._offer_undo("Queue cleared", items, 0)

    def _by_keyboard(self):
        return any(b.hasFocus() for r in self.rows for b in (r.btn_up, r.btn_remove))

    def _offer_undo(self, words, items, index):
        from PyQt6 import sip
        from qfluentwidgets import InfoBar, InfoBarPosition, PushButton
        if self._undo_bar is not None and not sip.isdeleted(self._undo_bar):
            self._undo_bar.close()               # only the last one can be undone
        bar = InfoBar.info("", words, position=InfoBarPosition.TOP, duration=self.UNDO_MS,
                           parent=self.window())
        btn = PushButton("Undo")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)

        def undo():
            bar.close()
            self.queue.put_back(items, index)
        btn.clicked.connect(undo)
        bar.addWidget(btn)
        self._undo_bar = bar
