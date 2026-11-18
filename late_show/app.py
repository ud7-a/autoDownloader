"""The prototype's window: the sidebar and the page stack."""

import sys

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import (QApplication, QButtonGroup, QFrame, QHBoxLayout, QMainWindow,
                             QStackedWidget, QVBoxLayout, QWidget)

from . import data, theme
from .theme import C, SIZE
from .widgets import button, heading, icon, label

NAV = [  # key, label, icon
    ("downloader", "Downloader", "download"),
    ("search", "Search Anime", "search"),
    ("watchlist", "Watchlist", "heart"),
    ("library", "Library", "library"),
    ("news", "Anime news", "news"),
    ("player", "Video Player", "play"),
]


class Sidebar(QFrame):
    def __init__(self, window):
        super().__init__()
        self.setObjectName("sidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(SIZE["sidebar_w"])
        self.window_ = window
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 28, 14, 20)
        lay.setSpacing(4)
        name = heading("Auto Episodes\nDownloader", 15, 700)
        name.setContentsMargins(12, 0, 0, 18)
        lay.addWidget(name)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.items = {}
        for key, text, ic in NAV:
            lay.addWidget(self._item(key, text, ic))
        self.tasks = self._item("tasks", "Active Tasks", "tasks")
        self.tasks.hide()
        lay.addWidget(self.tasks)
        lay.addStretch(1)
        lay.addWidget(self._item("settings", "Settings", "settings"))
        updates = button("   Check for updates", "nav")
        updates.setIcon(icon("refresh"))
        updates.setIconSize(QSize(SIZE["icon_nav"], SIZE["icon_nav"]))
        lay.addWidget(updates)
        version = label(f"v{data.VERSION} · UI prototype", SIZE["caption"], "text3")
        version.setContentsMargins(12, 6, 0, 0)
        lay.addWidget(version)

    def _item(self, key, text, ic):
        b = button("   " + text, "nav")
        b.setCheckable(True)
        b.setIconSize(QSize(SIZE["icon_nav"], SIZE["icon_nav"]))
        b.setProperty("icon_name", ic)
        b.clicked.connect(lambda _c=False, k=key: self.window_.show_page(k))
        self.group.addButton(b)
        self.items[key] = b
        self._paint(b, False)
        return b

    def _paint(self, b, on):
        b.setIcon(icon(b.property("icon_name"), C["accent"] if on else C["icon"], fill=on))

    def select(self, key):
        for k, b in self.items.items():
            on = k == key or (key == "profiles" and k == "settings")
            b.setChecked(on)
            self._paint(b, on)


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Auto Episodes Downloader · Late Show (UI prototype)")
        self.resize(1440, 940)
        self.setMinimumSize(1080, 700)
        from .screens.downloader import DownloaderScreen, TasksScreen
        from .screens.library import LibraryScreen
        from .screens.news import NewsScreen
        from .screens.search import SearchScreen
        from .screens.settings import PlayerScreen, ProfilesScreen, SettingsScreen
        from .screens.watchlist import WatchlistScreen
        root = QWidget()
        root.setObjectName("ground")
        root.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.sidebar = Sidebar(self)
        lay.addWidget(self.sidebar)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self.setCentralWidget(root)
        self.pages = {
            "downloader": DownloaderScreen(), "search": SearchScreen(), "watchlist": WatchlistScreen(),
            "library": LibraryScreen(), "news": NewsScreen(), "player": PlayerScreen(),
            "settings": SettingsScreen(), "profiles": ProfilesScreen(), "tasks": TasksScreen(),
        }
        for page in self.pages.values():
            self.stack.addWidget(page)
        self.pages["downloader"].start_requested.connect(self._start)
        self.pages["tasks"].back_requested.connect(self._stop)
        self.pages["settings"].profiles_requested.connect(lambda: self.show_page("profiles"))
        self.pages["profiles"].back_requested.connect(lambda: self.show_page("settings"))
        self.show_page("downloader")

    def show_page(self, key):
        self.stack.setCurrentWidget(self.pages[key])
        self.sidebar.select(key)

    def _start(self):
        self.sidebar.tasks.show()
        self.show_page("tasks")

    def _stop(self):
        self.sidebar.tasks.hide()
        self.show_page("downloader")

    def showEvent(self, e):
        super().showEvent(e)
        dark_title_bar(self)


def dark_title_bar(window):
    """Windows 11: a dark title bar to match the ground colour."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = int(window.winId())
        on = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), ctypes.sizeof(on))
        color = ctypes.c_int(0x00111111)                 # COLORREF of the ground (#111111)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(color), ctypes.sizeof(color))
    except Exception:
        pass


def main(argv=None):
    app = QApplication(argv if argv is not None else sys.argv)
    app.setStyle("Fusion")
    theme.load_fonts()
    pal = app.palette()
    for role, key in ((QPalette.ColorRole.Window, "ground"), (QPalette.ColorRole.Base, "s2"),
                      (QPalette.ColorRole.Text, "text"), (QPalette.ColorRole.WindowText, "text"),
                      (QPalette.ColorRole.Button, "s3"), (QPalette.ColorRole.ButtonText, "text"),
                      (QPalette.ColorRole.Highlight, "accent"), (QPalette.ColorRole.HighlightedText, "on_accent"),
                      (QPalette.ColorRole.PlaceholderText, "text3"), (QPalette.ColorRole.ToolTipBase, "s3"),
                      (QPalette.ColorRole.ToolTipText, "text")):
        pal.setColor(role, QColor(C[key]))
    app.setPalette(pal)
    app.setFont(theme.body_font())
    app.setStyleSheet(theme.stylesheet())
    w = Window()
    w.show()
    return app.exec()
