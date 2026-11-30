"""Settings: every preference in one place, at the bottom of the sidebar.

The Downloader asks only what to download (anime, episodes). Its preferences --
folder, concurrent downloads, the hidden browser, where episodes come from, the
FHD/HD choice; the subtitle keys and machine translation; sounds and
notifications -- are built by the Downloader itself (same widgets, same code,
ui/downloader_tab.py) into panels this page shows. How subtitles look and which
audio plays live on the Video Player tab.

Each section is its own rounded panel under its heading, and a setting's
explanation sits on the info icon beside its name rather than as a line of text
under it. The Watchlist's cloud notifications row comes into Notifications the
same way. The Profile Manager (XPaths, automation steps) has no sidebar item: it
opens from here.
"""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import PushButton, SmoothScrollArea

SECTION_STYLE = ("#SettingsSection { background: rgba(255,255,255,0.035);"
                 " border: 1px solid rgba(255,255,255,0.07); border-radius: 10px; }")


def heading(text, first=False):
    label = QLabel(text)
    label.setStyleSheet(f"font-size: 18px; font-weight: 600; background: transparent;"
                        f" margin-top: {8 if first else 26}px;")
    return label


def section(*widgets):
    """A section's panel: its settings on one rounded surface, set apart from the
    next section by the page's background and the heading's space."""
    panel = QFrame()
    panel.setObjectName("SettingsSection")
    panel.setStyleSheet(SECTION_STYLE)
    box = QVBoxLayout(panel)
    box.setContentsMargins(20, 16, 20, 20)
    box.setSpacing(12)
    for w in widgets:
        if isinstance(w, QWidget):
            box.addWidget(w)
            w.show()
        else:
            box.addLayout(w)
    return panel


def flatten_cloud_card(card):
    """The Watchlist's cloud notifications card, as a plain row of the
    Notifications panel: no card of its own (a card inside the panel), no emoji
    icon, no grey status line under the title -- the switch says on or off."""
    card.paintEvent = lambda _event: None
    card.setFixedHeight(40)
    card.layout().setContentsMargins(0, 4, 0, 0)
    for label in card.findChildren(QLabel):
        if label.text().strip() == "☁️":
            label.hide()
    status = getattr(card.parent(), "lbl_cloud_status", None) or getattr(card, "lbl_cloud_status", None)
    if status is not None:
        status.hide()


class SettingsWidget(QWidget):
    profiles_requested = pyqtSignal()     # open the Profile Manager

    def __init__(self, downloader, watchlist=None, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = SmoothScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        content = QWidget()
        content.setStyleSheet("QWidget { background: transparent; }")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(30, 20, 30, 30)
        lay.setSpacing(12)

        title = QLabel("Settings")
        title.setStyleSheet("font-size: 26px; font-weight: 600; background: transparent;")
        lay.addWidget(title)

        lay.addWidget(heading("Downloads", first=True))
        lay.addWidget(section(downloader.download_settings))

        # Where Arabic subtitles come from (how they look and play: Video Player).
        lay.addWidget(heading("Subtitles"))
        lay.addWidget(section(downloader.subtitle_settings))

        lay.addWidget(heading("Notifications"))
        notify = [downloader.notify_settings]
        cloud = getattr(watchlist, "cloud_card", None) if watchlist is not None else None
        if cloud is not None:
            if watchlist is not None and getattr(watchlist, "lbl_cloud_status", None) is not None:
                watchlist.lbl_cloud_status.hide()
            flatten_cloud_card(cloud)
            notify.append(cloud)
        lay.addWidget(section(*notify))

        lay.addWidget(heading("Websites"))
        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_profiles = PushButton(FIF.EDIT, "Manage website profiles")
        self.btn_profiles.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_profiles.setToolTip("A profile tells the app how to get episodes from a website. Search "
                                     "makes one for you; edit them by hand only when a site changes.")
        self.btn_profiles.clicked.connect(self.profiles_requested.emit)
        row.addWidget(self.btn_profiles)
        row.addWidget(downloader.btn_profile)
        downloader.btn_profile.show()
        row.addStretch(1)
        lay.addWidget(section(row))
        lay.addStretch(1)

        self.scroll.setWidget(content)
        outer.addWidget(self.scroll)
