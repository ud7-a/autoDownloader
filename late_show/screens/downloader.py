"""Downloader and Active Tasks."""

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QHBoxLayout, QLabel, QProgressBar, QSpinBox, QVBoxLayout,
                             QWidget)

from .. import data, motion
from ..theme import C, SIZE, SPACE
from ..widgets import (Dropdown, Page, Panel, Row, Switch, button, date_block, heading, icon, icon_button, label,
                       page_header, poster, status, text_column)

RESULT_COLOR = {"Success": "success", "Partial": "waiting", "Failed": "error", "Cancelled": "finished"}


def field_label(text):
    return label(text, SIZE["small"], "text2", 600)


class DownloaderScreen(Page):
    start_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay.addLayout(page_header("Downloader", "Pick an anime and its episodes. Everything else is in Settings."))
        body = QHBoxLayout()
        body.setSpacing(SPACE["xxl"] + 8)

        # ---- the form
        form = QVBoxLayout()
        form.setSpacing(SPACE["m"])
        form.addWidget(field_label("Anime"))
        self.combo = Dropdown(data.PROFILES)
        self.combo.currentTextChanged.connect(self._show_anime)
        form.addWidget(self.combo)

        self.overview = Panel(vertical=False, margins=(14, 14, 18, 14), spacing=16)
        self.cover = poster("", 72, 108)
        self.overview.lay.addWidget(self.cover, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(6)
        self.title = heading("", 18, 600)
        self.title.setWordWrap(True)
        self.details = label("", SIZE["small"], "text2")
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.missing = button("", icon_name="download")
        self.missing.clicked.connect(self._select_missing)
        words.addWidget(self.title)
        words.addWidget(self.details)
        words.addWidget(self.progress)
        words.addSpacing(4)
        words.addWidget(self.missing, 0, Qt.AlignmentFlag.AlignLeft)
        words.addStretch(1)
        self.overview.lay.addLayout(words, 1)
        form.addWidget(self.overview)

        form.addSpacing(6)
        form.addWidget(field_label("Download from"))
        source = Dropdown(data.SOURCES)
        form.addWidget(source)

        form.addSpacing(6)
        form.addWidget(field_label("Episodes"))
        eps = QHBoxLayout()
        eps.setSpacing(10)
        eps.addWidget(label("From", color="text2"))
        self.ep_from, self.ep_to = QSpinBox(), QSpinBox()
        for spin in (self.ep_from, self.ep_to):
            spin.setRange(1, 2000)
            spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        eps.addWidget(self.ep_from, 1)
        eps.addWidget(label("to", color="text2"))
        eps.addWidget(self.ep_to, 1)
        eps.addWidget(button("Add range", "ghost", "plus", "text2"))
        form.addLayout(eps)
        self.feedback = label("", SIZE["caption"], "success", 500)
        form.addWidget(self.feedback)
        self.ep_from.valueChanged.connect(self._count)
        self.ep_to.valueChanged.connect(self._count)

        filler = QHBoxLayout()
        filler.addWidget(label("Skip filler episodes"))
        filler.addStretch(1)
        filler.addWidget(Switch(False))
        form.addLayout(filler)

        form.addSpacing(8)
        start = button("Start download", "primary", "download")
        start.setMinimumHeight(44)
        start.clicked.connect(self.start_requested.emit)
        form.addWidget(start)
        where = QHBoxLayout()
        where.addWidget(label(f"Saving to {data.SAVE_FOLDER}", SIZE["caption"], "text3"), 1)
        where.addWidget(button("Change", "ghost", "folder", "text2"))
        form.addLayout(where)
        form.addStretch(1)
        left = QWidget()
        left.setLayout(form)
        left.setMaximumWidth(640)
        body.addWidget(left, 3)

        # ---- recent downloads, as showtimes
        recent = QVBoxLayout()
        recent.setSpacing(8)
        recent.addWidget(heading("Recent downloads"))
        recent.addSpacing(4)
        for day, sub, anime, eps_text, result in data.RECENT:
            row = Row(margins=(0, 8, 14, 8), spacing=12)
            row.lay.addWidget(date_block(day, sub, width=86))
            row.lay.addLayout(text_column(anime, eps_text), 1)
            row.lay.addWidget(status(result, RESULT_COLOR[result], width=86))
            recent.addWidget(row)
        recent.addStretch(1)
        right = QWidget()
        right.setLayout(recent)
        right.setMinimumWidth(320)
        body.addWidget(right, 2)

        self.lay.addLayout(body)
        self.finish()
        self._show_anime(self.combo.currentText())

    def _show_anime(self, name):
        title, have, total, watched, missing = data.OVERVIEW[name]
        self.cover.setPixmap(poster(data.cover(title), 72, 108).pixmap())
        self.title.setText(title)
        bits = [f"{have} of {total} episodes downloaded"] + ([f"{watched} watched"] if watched else [])
        self.details.setText(" · ".join(bits))
        # The bar glides to this anime's count (it says how far the season is).
        self.progress.setRange(0, max(total, 1) * 10)
        motion.prop(self.progress, b"value", have * 10, "move")
        self._missing = missing
        self.missing.setVisible(bool(missing))
        self.missing.setText(f"Select the episodes not downloaded yet ({missing})")
        self.ep_from.setValue(have + 1 if have < total else 1)
        self.ep_to.setValue(have + 1 if have < total else 1)
        self._count()

    def _select_missing(self):
        a, _, b = self._missing.partition("-")
        self.ep_from.setValue(int(a))
        self.ep_to.setValue(int(b or a))

    def _count(self):
        n = self.ep_to.value() - self.ep_from.value() + 1
        if n < 1:
            self.feedback.setText("The last episode comes before the first.")
            self.feedback.setStyleSheet(f"color: {C['error']};")
        else:
            self.feedback.setText(f"{n} episode{'s' if n != 1 else ''} · Ep {self.ep_from.value()}"
                                  + (f"-{self.ep_to.value()}" if n > 1 else ""))
            self.feedback.setStyleSheet(f"color: {C['success']};")


class TasksScreen(Page):
    """Active Tasks: what's downloading right now (simulated)."""
    back_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay.addLayout(page_header("Downloading", "Black Clover 2nd Season · Ep 7-9 · torrent"))
        self.episodes = []
        rows = QVBoxLayout()
        rows.setSpacing(8)
        self.lay.addLayout(rows)
        for ep, pct, line in data.TASK_EPISODES:
            row = Row(margins=(0, 12, 14, 12), spacing=16)
            when = date_block(str(ep), "Episode", "accent" if pct else "text", width=86)
            row.lay.addWidget(when)
            col = QVBoxLayout()
            col.setSpacing(8)
            top = QHBoxLayout()
            top.addWidget(label(f"Black Clover 2nd Season Ep{ep}.mkv", 15, weight=600), 1)
            pct_label = label(f"{pct}%", SIZE["small"], "text2", 600)
            top.addWidget(pct_label)
            col.addLayout(top)
            bar = QProgressBar()
            bar.setTextVisible(False)
            bar.setRange(0, 1000)                  # fine steps, so the bar glides
            bar.setValue(pct * 10)
            col.addWidget(bar)
            info = label(line, SIZE["small"], "text2")
            col.addWidget(info)
            row.lay.addLayout(col, 1)
            pause = icon_button("pause", "Pause this episode")
            cancel_ep = icon_button("close", "Cancel this episode")
            row.lay.addWidget(pause)
            row.lay.addWidget(cancel_ep)
            rows.addWidget(row)
            self.episodes.append({"bar": bar, "pct": pct_label, "info": info, "value": pct, "done": False,
                                  "number": when.findChildren(QLabel)[0], "pause": pause, "cancel": cancel_ep})

        footer = Panel(vertical=False, margins=(18, 14, 14, 14), spacing=12)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.done = label("0 of 3 episodes downloaded", weight=600)
        words.addWidget(self.done)
        words.addWidget(label("Ep 7: [Erai-raws] Black Clover 2nd Season - 07 [1080p][MultiSub]",
                              SIZE["caption"], "text2"))
        footer.lay.addLayout(words, 1)
        footer.lay.addWidget(button("Stop", icon_name="pause"))
        cancel = button("Cancel downloading", "danger", "close", "error")
        cancel.clicked.connect(self.back_requested.emit)
        footer.lay.addWidget(cancel)
        self.lay.addWidget(footer)
        self.finish()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)

    def showEvent(self, e):
        super().showEvent(e)
        self.timer.start(400)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.timer.stop()

    def _tick(self):
        finished = 0
        first_done = self.episodes[0]["value"] >= 100
        for i, e in enumerate(self.episodes):
            v = e["value"]
            if v < 100:
                step = 3 if i < 2 or first_done else 0
                v = e["value"] = min(100, v + step)
                motion.prop(e["bar"], b"value", v * 10, "move")
                e["pct"].setText(f"{v}%")
                if 0 < v < 100:
                    e["info"].setText(f"{6 + i}.{v % 10} MB/s · {v}% of 1.6 GB")
            if v >= 100:
                finished += 1
                if not e["done"]:
                    self._finished(e)
        self.done.setText(f"{finished} of 3 episodes downloaded")

    def _finished(self, e):
        """The showtime ends: the episode number turns from ice blue to green
        and its pause button becomes a check."""
        e["done"] = True
        e["info"].setText("Done · Arabic subtitles in the video")
        number = e["number"]
        motion.tween(number, "done", QColor(C["accent"]), QColor(C["success"]),
                     lambda c: number.setStyleSheet(f"color: {QColor(c).name()};"), "focal")
        e["pause"].setIcon(icon("check", C["success"]))
        e["pause"].setToolTip("Downloaded")
        e["cancel"].hide()
