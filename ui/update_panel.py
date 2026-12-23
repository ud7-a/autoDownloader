"""Updating the app: a small panel beside the sidebar's update button.

The button shows the state by itself (UpdateButton): filled in the accent when a new
version can be installed, a line while it downloads, red when an update didn't work.
Clicking it opens the panel. Nothing opens by itself over the page, except to say once
that an update didn't work.

What the panel says in each state is in say(); AppWindow._update_state picks the state
and AppWindow._update_choice acts on what is clicked.
"""
import re

from PyQt6.QtCore import QEvent, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import (QApplication, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QPushButton, QSizePolicy,
                             QVBoxLayout, QWidget)

from qfluentwidgets import NavigationPushButton, PrimaryPushButton, PushButton

from ui import icons
from ui import theme as t
from utils import changelog

# What can be clicked. The first three are also when to install it.
NOW, IDLE, CLOSE = "now", "idle", "close"
SKIP, CHECK, RESUME, NEWS, NOTES, WHY, LOG = "skip", "check", "resume", "news", "notes", "why", "log"
WIDTH = 372
MB = 1024 * 1024


def short(version):
    """5.3.0 is written 5.3."""
    return re.sub(r"^(\d+\.\d+)\.0$", r"\1", version or "")


def main_changes(notes, most=5):
    """The titles of a release's main features: its What's new pages, in their order
    (changelog.py), or else the first ones."""
    feats = [f for f in changelog.features(notes or "") if f["title"]]
    pages = sorted((f["page"] for f in feats if f["page"]), key=lambda p: p[0])
    titles = [title for _place, title in pages] or [f["title"] for f in feats]
    return [title[:1].upper() + title[1:] for title in titles[:most]]


def say(state, version="", have="", percent=0, size=0, message="", bad=False, notes="", page="", why=False):
    """What the panel shows: title, text, changes, bar (None, a percentage, or -1 for
    "busy"), paused, buttons [(text, choice, primary)] and links [(text, choice)]."""
    new, have = short(version), short(have)
    out = {"title": "", "text": "", "changes": [], "bar": None, "paused": False, "buttons": [], "links": []}
    close = ("When I close the app", CLOSE, False)
    if state in ("ready", "busy"):
        out.update(title=f"Version {new} is ready", changes=main_changes(notes),
                   links=([("All changes", NOTES)] if page else []) + [("Skip this version", SKIP)])
        if state == "ready":
            out.update(text="The app closes for a moment and opens again.",
                       buttons=[("Restart now", NOW, True), close])
        else:
            out.update(text="Episodes are still downloading. They are finished first.",
                       buttons=[("When downloads finish", IDLE, True), close])
    elif state == "after":
        out.update(title=f"{new} installs when the downloads finish", text="The app restarts then.", buttons=[close])
    elif state == "wait":
        out.update(title=f"{new} installs when you close the app", text="Nothing else to do. The app stays closed.",
                   buttons=[("Restart now", NOW, False)])
    elif state == "wait_busy":
        out.update(title=f"{new} installs when you close the app", text="Nothing else to do. The app stays closed.",
                   buttons=[("When downloads finish", IDLE, False)])
    elif state == "prep":
        out.update(title=f"Preparing {new}", bar=-1,
                   text="You can keep using the app. It closes for a moment when this is done.")
    elif state == "down":
        far = f"{percent}%, {size * percent / 100 / MB:.0f} of {size / MB:.0f} MB" if size else f"{percent}%"
        out.update(title=f"Downloading {new}", text=f"{far}. You can keep using the app.", bar=percent)
    elif state == "cut":
        out.update(title="Connection lost", bar=percent, paused=True, buttons=[("Try now", RESUME, False)],
                   text=f"{new} goes on from {percent}% by itself when you're back online.")
    elif state == "check":
        out.update(title="Checking for updates", bar=-1)
    elif state == "ok":
        out.update(title="You're up to date", text=f"Version {have}. Checked just now.",
                   buttons=[(f"What's new in {have}", NEWS, False)])
    elif state == "fail":
        out.update(title=f"{new} didn't open on this PC" if bad else f"{new} wasn't installed",
                   text=f"You still have {have}, and nothing of yours changed."
                        + (" It isn't offered again unless you check for updates." if bad else ""),
                   buttons=[("Try again", CHECK, False), ("See why", WHY, False)])
        if why:
            reason = message[:1].upper() + message[1:].rstrip(".") + "."
            out.update(text=reason, buttons=[("Try again", CHECK, False), ("Open the log", LOG, False)])
    elif state == "error":
        out.update(title=f"Couldn't download {new}" if new else "Couldn't check for updates", text=message,
                   buttons=[("Try again", CHECK, False)])
    elif state == "source":
        out.update(title="This copy doesn't update itself", text=message)
    return out


class UpdateButton(NavigationPushButton):
    """The sidebar's button. `look`: "" (nothing to do), "hot", "warn", "down" or "cut"."""

    def __init__(self, parent=None):
        super().__init__(icons.REFRESH, "Check for updates", False, parent)
        self.look, self.percent = "", 0

    def show_state(self, state, version="", percent=0):
        new = short(version)
        look, text = {"ready": ("hot", f"Update to {new}"), "busy": ("hot", f"Update to {new}"),
                      "fail": ("warn", "The update didn't work"), "down": ("down", f"Downloading {new}"),
                      "cut": ("cut", f"Downloading {new}"), "prep": ("", f"Preparing {new}"),
                      "wait": ("", f"{new} installs on closing"), "wait_busy": ("", f"{new} installs on closing"),
                      "after": ("", f"{new} installs later")}.get(state, ("", "Check for updates"))
        if (look, percent, text) == (self.look, self.percent, self.text()):
            return
        self.look, self.percent = look, percent
        self.setIcon(icons.REFRESH.icon(color=QColor(t.CORAL)) if look == "warn" else icons.REFRESH)
        self.setText(text)

    def paintEvent(self, event):
        if self.look != "hot":
            super().paintEvent(event)
            if self.look in ("down", "cut"):
                p = QPainter(self)
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                _line(p, QRectF(8, self.height() - 5, self.width() - 16, 3), self.percent, self.look == "cut")
                p.end()
            return
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(t.ACCENT_HOVER if self.isEnter else t.ACCENT))
        p.drawRoundedRect(QRectF(self.rect()), 8, 8)
        left = self._margins().left()
        t.paint_icon(p, t.tinted(icons.REFRESH, t.ON_ACCENT), 9 + left, 8, 20)
        if not self.isCompacted:
            p.setFont(self.font())
            p.setPen(QColor(t.ON_ACCENT))
            p.drawText(QRectF(44 + left, 0, self.width() - 57 - left, self.height()),
                       Qt.AlignmentFlag.AlignVCenter, self.text())
        p.end()


def _line(p, box, percent, paused=False):
    r = box.height() / 2
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(t.RAISED3))
    p.drawRoundedRect(box, r, r)
    if percent > 0:
        p.setBrush(QColor(t.FAINT if paused else t.ACCENT))
        p.drawRoundedRect(QRectF(box.x(), box.y(), max(2 * r, box.width() * percent / 100), box.height()), r, r)


class _Bar(QWidget):
    """The progress line; -1 percent: a piece of it runs along."""
    ROUND = 1500          # ms

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(4)
        self.percent, self.paused, self.at = 0, False, 0
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._tick)

    def set(self, percent, paused=False):
        self.percent, self.paused = percent, paused
        self._run()
        self.update()

    def _run(self):
        if self.percent < 0 and self.isVisible():
            self.timer.start()
        else:
            self.timer.stop()

    def _tick(self):
        self.at = (self.at + self.timer.interval()) % self.ROUND
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self._run()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect())
        _line(p, box, self.percent, self.paused)
        if self.percent < 0:
            w = box.width() * 0.28
            x = -w + (box.width() + w) * self.at / self.ROUND
            piece = QRectF(x, 0, w, box.height()).intersected(box)
            p.setBrush(QColor(t.ACCENT))
            p.drawRoundedRect(piece, 2, 2)
        p.end()


class UpdatePanel(QFrame):
    """Beside `button`, at the bottom of the window. A click elsewhere or Esc closes it."""
    picked = pyqtSignal(str)
    closed = pyqtSignal()

    def __init__(self, window, button):
        super().__init__(window)
        self.window_, self.button = window, button
        self.said, self.content = None, None
        self.setObjectName("updatePanel")
        self.setAccessibleName("Updates")
        self.setFixedWidth(WIDTH)
        t.styled(self, lambda: f"#updatePanel {{ background: {t.RAISED}; border: 1px solid {t.RAISED2};"
                               " border-radius: 16px; }")
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(44)
        shadow.setOffset(0, 14)
        shadow.setColor(QColor(0, 0, 0, 130))
        self.setGraphicsEffect(shadow)
        self.col = QVBoxLayout(self)
        self.col.setContentsMargins(0, 0, 0, 0)
        self.hide()

    def show_state(self, said):
        """`said`: say()'s answer. Only the numbers changed: nothing is built again, so a
        button isn't lost under the mouse."""
        same = self.said is not None and all(self.said[k] == said[k] for k in said if k not in ("text", "bar"))
        if not (same and self.content is not None and bool(self.said["text"]) == bool(said["text"])
                and (self.said["bar"] is None) == (said["bar"] is None)):
            self._build(said)
        elif self.text is not None:
            self.text.setText(said["text"])
        if self.bar is not None:
            self.bar.set(said["bar"], said["paused"])
        self.said = said
        self._place()
        if not self.isVisible():
            self.show()
            QApplication.instance().installEventFilter(self)
        self.raise_()

    def _build(self, said):
        if self.content is not None:
            self.col.removeWidget(self.content)
            self.content.hide()
            self.content.deleteLater()
        self.content = QWidget(self)
        col = QVBoxLayout(self.content)
        col.setContentsMargins(20, 18, 20, 20)
        col.setSpacing(0)
        self.title = t.label(said["title"], 18, 700, t.TEXT, wrap=True)
        col.addWidget(self.title)
        self.text = self.bar = None
        if said["text"]:
            self.text = t.label(said["text"], 15, 400, t.MUTED, wrap=True)
            col.addSpacing(4)
            col.addWidget(self.text)
        if said["bar"] is not None:
            self.bar = _Bar()
            col.addSpacing(16)
            col.addWidget(self.bar)
        if said["changes"]:
            col.addSpacing(12)
            for title in said["changes"]:
                col.addWidget(t.label(title, 15, 600, t.TEXT, wrap=True))
                col.addSpacing(5)
        self.buttons = {}
        for n, (words, choice, primary) in enumerate(said["buttons"]):
            col.addSpacing(8 if n else 16)
            button = t.fluent_button((PrimaryPushButton if primary else PushButton)(words),
                                     "primary" if primary else "normal", 4)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            col.addWidget(self._button(button, choice))
        if said["links"]:
            row = QHBoxLayout()
            row.setContentsMargins(0, 8, 0, 0)
            for n, (words, choice) in enumerate(said["links"]):
                if n:
                    row.addStretch(1)
                link = QPushButton(words)
                link.setCursor(Qt.CursorShape.PointingHandCursor)
                t.styled(link, lambda: (
                    f"QPushButton {{ background: transparent; border: none; color: {t.MUTED}; padding: 6px 4px;"
                    f" font-family: {t.css_family()}; font-size: 14px; font-weight: 600; border-radius: 6px; }}"
                    f"QPushButton:hover, QPushButton:focus {{ color: {t.TEXT}; }}"))
                row.addWidget(self._button(link, choice))
            if len(said["links"]) == 1:
                row.addStretch(1)
            col.addLayout(row)
        self.col.addWidget(self.content)
        self.content.show()                      # a hidden one counts for nothing in the layout

    def _button(self, button, choice):
        self.buttons[choice] = button
        button.clicked.connect(lambda _checked=False: self.picked.emit(choice))
        return button

    def _place(self):
        self.content.ensurePolished()
        height = self.col.totalHeightForWidth(WIDTH)
        self.setFixedHeight(height if height > 0 else self.sizeHint().height())
        side = self.window_.navigationInterface.width()
        self.move(side + 8, max(8, self.window_.height() - self.height() - 12))

    def dismiss(self):
        if self.isVisible():
            QApplication.instance().removeEventFilter(self)
            self.hide()
            self.closed.emit()

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and isinstance(obj, QWidget):
            # By place, not by `obj`: a click nothing takes is passed on to the parents.
            spot = event.globalPosition().toPoint()
            if not any(w.rect().contains(w.mapFromGlobal(spot)) for w in (self, self.button)):
                self.dismiss()                   # and the click does what it does
        elif kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape and isinstance(obj, QWidget):
            self.dismiss()
            return True
        elif kind == QEvent.Type.Resize and (obj is self.window_ or obj is self.window_.navigationInterface):
            self._place()
        return False
