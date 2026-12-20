"""The page sections the Settings page, the Downloader and the Profile Manager
share: a heading, then the section's controls on one rounded panel, set apart
from the next section by the page background and the heading's space.

A card that lands inside a panel (the Downloader's anime card, the Watchlist's
cloud row) is flattened -- no card inside a card.
"""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import IconWidget


class HintIcon(IconWidget):
    """The small info icon next to a setting's name: what the setting does, on
    hover in the Downloader's panels. Settings shows the same text as a muted
    line under the name instead (theme.SettingRow), as the Video player does."""

    changed = pyqtSignal(str)       # its text, for a Settings row that shows it as a line

    def __init__(self, text="", parent=None):
        # IconWidget's (icon, parent) form calls self.__init__(parent) itself,
        # which re-entered this one forever: the parent-only form, then the icon.
        super().__init__(parent)
        self.setIcon(FIF.INFO)
        self.setFixedSize(14, 14)
        self.setCursor(Qt.CursorShape.WhatsThisCursor)
        self.setText(text)

    def setText(self, text):
        self.setToolTip(text)
        from ui.theme import set_shown
        set_shown(self, bool(text))                    # often before it is in its row
        self.changed.emit(text)

    def text(self):
        return self.toolTip()


def setting_label(text, first=False, hint=None):
    """A setting's name inside a panel: sentence case, no colon; `hint` (what it
    does) on an info icon beside it -- `.info`, a HintIcon, whose text can
    change later ("" hides it)."""
    row = QWidget()
    row.setStyleSheet("background: transparent;")
    lay = QHBoxLayout(row)
    lay.setContentsMargins(0, 0 if first else 12, 0, 0)
    lay.setSpacing(6)
    label = QLabel(text, styleSheet="font-weight: 600; background: transparent;")
    lay.addWidget(label)
    row.info = HintIcon(hint or "", row)
    lay.addWidget(row.info, 0, Qt.AlignmentFlag.AlignVCenter)
    lay.addStretch(1)
    return row


SECTION_STYLE = ("#SettingsSection { background: rgba(255,255,255,0.035);"
                 " border: 1px solid rgba(255,255,255,0.07); border-radius: 10px; }")


def heading(text, first=False):
    label = QLabel(text)
    label.setStyleSheet(f"font-size: 18px; font-weight: 600; background: transparent;"
                        f" margin-top: {8 if first else 26}px;")
    return label


def section(*items, spacing=12):
    """A section's panel holding `items` (widgets or layouts), top to bottom."""
    panel = QFrame()
    panel.setObjectName("SettingsSection")
    panel.setStyleSheet(SECTION_STYLE)
    box = QVBoxLayout(panel)
    box.setContentsMargins(20, 16, 20, 20)
    box.setSpacing(spacing)
    for item in items:
        if isinstance(item, QWidget):
            box.addWidget(item)
            item.show()
        else:
            box.addLayout(item)
    return panel


def flatten_card(card, margins=(0, 0, 0, 0)):
    """A card widget drawn as a plain part of the panel it sits in."""
    card.paintEvent = lambda _event: None
    if card.layout() is not None:
        card.layout().setContentsMargins(*margins)
    return card
