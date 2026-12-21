"""What the PC does once everything has downloaded: the choice on Active Tasks,
and the countdown that can still be cancelled. The choice is for one time and
never saved: a forgotten one must not shut the PC down another day."""

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QHBoxLayout, QWidget
from qfluentwidgets import BodyLabel, ComboBox, MessageBoxBase, SubtitleLabel

from ui import theme as t
from utils import power

COUNTDOWN_S = 60


class WhenDone(QWidget):
    """"When everything is done: Do nothing / Sleep / Shut down"."""

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(t.label("When everything is done", 14, 400, t.MUTED))
        self.combo = ComboBox()
        self.combo.setAccessibleName("When everything is done")
        self._choices = [power.NOTHING] + ([power.SLEEP] if power.can_sleep() else []) + [power.SHUT_DOWN]
        words = {power.NOTHING: "Do nothing", power.SLEEP: "Sleep", power.SHUT_DOWN: "Shut down"}
        for choice in self._choices:
            self.combo.addItem(words[choice])
        self.combo.setCurrentIndex(0)
        self.combo.setFixedWidth(150)
        self.combo.setToolTip("Once every download here has ended, the waiting ones too.\n"
                              "A one-minute countdown comes first. For this time only.")
        t.fluent_combo(self.combo)
        lay.addWidget(self.combo)

    def choice(self):
        return self._choices[max(0, self.combo.currentIndex())]

    def choose(self, choice):
        self.combo.setCurrentIndex(self._choices.index(choice))

    def reset(self):
        self.combo.setCurrentIndex(0)


class Countdown(MessageBoxBase):
    """"Shutting down in 60 seconds". `on_zero` is called when it runs out or is
    confirmed; Cancel (or Esc) calls `on_cancel`; stop() neither."""

    def __init__(self, what, detail, on_zero, on_cancel, parent, seconds=COUNTDOWN_S):
        super().__init__(parent)
        self.what, self.left = what, seconds
        self._on_zero, self._on_cancel = on_zero, on_cancel
        self.heading = SubtitleLabel()
        body = BodyLabel(detail)
        body.setWordWrap(True)
        self.viewLayout.addWidget(self.heading)
        self.viewLayout.addWidget(body)
        self.widget.setMinimumWidth(460)
        self.yesButton.setText("Sleep now" if what == power.SLEEP else "Shut down now")
        self.cancelButton.setText("Cancel")
        for button in (self.yesButton, self.cancelButton):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._tick)
        self.accepted.connect(lambda: self._answer(self._on_zero))
        self.rejected.connect(lambda: self._answer(self._on_cancel))
        self._say()

    def begin(self):
        self.timer.start()
        self.open()                     # not exec(): downloads may start meanwhile

    def stop(self):
        """Something downloads again."""
        self._on_zero = self._on_cancel = None
        self.timer.stop()
        self.reject()

    def _answer(self, call):
        self.timer.stop()
        self._on_zero = self._on_cancel = None
        self.deleteLater()
        if call:
            call()

    def _say(self):
        doing = "Going to sleep" if self.what == power.SLEEP else "Shutting down"
        self.heading.setText(f"{doing} in {self.left} second{'s' if self.left != 1 else ''}")

    def _tick(self):
        self.left -= 1
        if self.left <= 0:
            self.timer.stop()
            self.accept()
        else:
            self._say()
