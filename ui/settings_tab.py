"""Settings: every preference in one place, at the bottom of the sidebar.

The Downloader asks only what to download (anime, episodes). Its preferences --
folder, concurrent downloads, the hidden browser, where episodes come from, the
FHD/HD choice; the subtitle keys and machine translation; sounds and
notifications -- are built by the Downloader itself (same widgets, same code,
ui/downloader_tab.py) into panels this page shows. How subtitles look and which
audio plays live on the Video Player tab. The Watchlist's cloud notifications card comes here
the same way. The Profile Manager (XPaths, automation steps) has no sidebar
item: it opens from here.
"""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import PushButton, SmoothScrollArea

HINT = "color: #9a9a9a; font-size: 12px; background: transparent;"


def heading(text, first=False):
    label = QLabel(text)
    label.setStyleSheet(f"font-size: 18px; font-weight: 600; background: transparent;"
                        f" margin-top: {8 if first else 22}px;")
    return label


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
        lay.addWidget(downloader.download_settings)
        downloader.download_settings.show()

        # Where Arabic subtitles come from (how they look and play: Video Player).
        lay.addWidget(heading("Subtitles"))
        lay.addWidget(downloader.subtitle_settings)
        downloader.subtitle_settings.show()

        lay.addWidget(heading("Notifications"))
        lay.addWidget(downloader.notify_settings)
        downloader.notify_settings.show()
        if watchlist is not None and getattr(watchlist, "cloud_card", None) is not None:
            lay.addWidget(watchlist.cloud_card)

        lay.addWidget(heading("Websites"))
        hint = QLabel("A profile tells the app how to get episodes from a website. Search "
                      "makes one for you; edit them by hand only when a site changes. The "
                      "browser opens with the app's own profile, for logins and extensions.")
        hint.setWordWrap(True)
        hint.setStyleSheet(HINT)
        lay.addWidget(hint)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_profiles = PushButton(FIF.EDIT, "Manage website profiles")
        self.btn_profiles.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_profiles.clicked.connect(self.profiles_requested.emit)
        row.addWidget(self.btn_profiles)
        row.addWidget(downloader.btn_profile)
        downloader.btn_profile.show()
        row.addStretch(1)
        lay.addLayout(row)
        lay.addStretch(1)

        self.scroll.setWidget(content)
        outer.addWidget(self.scroll)
