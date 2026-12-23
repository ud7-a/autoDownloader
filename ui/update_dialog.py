"""The "Version 5.3.0 is ready" window: what the update brings, and when to install it.

The update is downloaded by then (core/updater.py). The notes are the release's own,
from GitHub: the same text its "What's new" window shows after the update.
"""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from qfluentwidgets import MessageBoxBase, ToolButton

from ui import icons
from ui import theme as t
from ui.whats_new import _button, _label, _scroll
from utils import changelog
from utils.config import APP_VERSION

NOW, IDLE, CLOSE, SKIP, LATER = "now", "idle", "close", "skip", "later"
WIDTH = 640
NOTES_HEIGHT = 300            # px at most; longer notes scroll


def brings(notes):
    """[(title, short text)] of a release's notes, its main features first."""
    feats = [f for f in changelog.features(notes or "") if f["title"]]
    feats.sort(key=lambda f: f["page"][0] if f["page"] else 99)          # stable: the rest in their order
    return [(f["title"][:1].upper() + f["title"][1:], f["summary"]) for f in feats]


class UpdateDialog(MessageBoxBase):
    """`choice` is what was picked; closing the window (X, Esc) is LATER: asked again
    the next time the app starts. `busy`: episodes are downloading, or wait to."""

    def __init__(self, info, busy=False, parent=None):
        super().__init__(parent)
        self.choice = LATER
        self.viewLayout.setContentsMargins(32, 28, 32, 20)
        self.viewLayout.setSpacing(8)
        self.title = _label(f"Version {info['version']} is ready", 24, weight=800)
        self.viewLayout.addWidget(self.title)
        self.about = _label(
            f"You have {APP_VERSION}. " + (
                "Episodes are still downloading: the app can update once they have finished." if busy
                else "The app closes, updates and opens again."), 15, t.MUTED)
        self.viewLayout.addWidget(self.about)

        found = brings(info.get("notes"))
        wide = WIDTH - 64
        if found:
            content = QWidget()
            col = QVBoxLayout(content)
            col.setContentsMargins(0, 0, 16, 0)
            col.setSpacing(3)
            high = 0
            for n, (title, summary) in enumerate(found):
                for text, size, color, weight in ((title, 16, t.TEXT, 600), (summary, 15, t.MUTED, 400)):
                    if not text:
                        continue
                    label = _label(text, size, color, weight, rich=size == 15)
                    col.addWidget(label)
                    label.ensurePolished()
                    high += label.heightForWidth(wide - 16) + 3
                if n < len(found) - 1:
                    col.addSpacing(12)
                    high += 15
            col.addStretch(1)
            area = _scroll(content)
            room = NOTES_HEIGHT if parent is None else max(140, min(NOTES_HEIGHT, parent.height() - 360))
            area.setFixedHeight(min(high + 4, room))
            self.viewLayout.addSpacing(14)
            self.viewLayout.addWidget(area)
        if info.get("page"):
            self.viewLayout.addSpacing(8)
            self.link = _label(f'<a href="{info["page"]}" style="color: {t.ACCENT};">'
                               "All release notes on GitHub</a>", 14, rich=True)
            self.viewLayout.addWidget(self.link)

        self.yesButton.setText("When downloads finish" if busy else "Restart now")
        self.cancelButton.setText("When I close the app")
        self.skipButton = _button(QPushButton, "Skip this version", self.buttonGroup)
        self.skipButton.setObjectName("cancelButton")          # the dialog's own secondary look
        for button in (self.yesButton, self.cancelButton):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.yesButton.clicked.disconnect()
        self.cancelButton.clicked.disconnect()
        self.yesButton.clicked.connect(lambda: self._pick(IDLE if busy else NOW))
        self.cancelButton.clicked.connect(lambda: self._pick(CLOSE))
        self.skipButton.clicked.connect(lambda: self._pick(SKIP))
        lay = self.buttonLayout
        for button in (self.yesButton, self.cancelButton):
            lay.removeWidget(button)
        lay.setSpacing(10)
        lay.setContentsMargins(32, 24, 32, 24)                 # in line with the text above
        for button in (self.skipButton, self.cancelButton, self.yesButton):
            lay.addWidget(button, 1, Qt.AlignmentFlag.AlignVCenter)

        self.widget.setFixedWidth(WIDTH)
        self.closeButton = _button(ToolButton, icons.CLOSE, self.widget)
        self.closeButton.setFixedSize(32, 32)
        self.closeButton.setToolTip("Ask again next time")
        self.closeButton.setAccessibleName("Close")
        t.fluent(self.closeButton, lambda: (
            "ToolButton { background: transparent; border: none; border-radius: 16px; }"
            f"ToolButton:hover, ToolButton:focus {{ background: {t.RAISED2}; }}"))
        self.closeButton.clicked.connect(self.reject)
        self.closeButton.move(WIDTH - 32 - 16, 16)
        self.closeButton.raise_()

    def _pick(self, choice):
        self.choice = choice
        self.accept()
