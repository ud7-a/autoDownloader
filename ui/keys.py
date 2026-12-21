"""Keyboard shortcuts inside the window.

    Ctrl+F        Search, with its box ready to type in
    Ctrl+1 .. 7   the pages, in the sidebar's order
    F5            the page's own check: Search again, the Watchlist's and Anime
                  news's "Check now", the Library's folder scan
    Esc           in the Search box: clears it (back to the seasons)

Not to be confused with utils/shortcut.py: those are Windows-wide hotkeys (open
the Library, play next) that work with the app closed.

While a download runs the sidebar is locked to Active Tasks, so the page keys
do nothing then. Nor does anything while a dialog is open over the window.
"""

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import QApplication

# (key, the page's route key on AppWindow), in the sidebar's order.
PAGES = (
    ("Ctrl+1", "downloader_interface"),
    ("Ctrl+2", "search_interface"),
    ("Ctrl+3", "watchlist_interface"),
    ("Ctrl+4", "watch_later_interface"),
    ("Ctrl+5", "news_interface"),
    ("Ctrl+6", "player_interface"),
    ("Ctrl+7", "settings_interface"),
)
SEARCH_KEY = "Ctrl+F"
REFRESH_KEY = "F5"


def key_for(route_key):
    """The page's shortcut ("Ctrl+2"), or ""."""
    return next((k for k, page in PAGES if page == route_key), "")


def with_key(text, route_key):
    """A sidebar tooltip that names the page's shortcut: "Search Anime (Ctrl+2)"."""
    key = key_for(route_key)
    return f"{text} ({key})" if key else text


def dialog_open(window):
    """A dialog, menu or popup is up: the keys belong to it."""
    if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None:
        return True
    from qfluentwidgets.components.dialog_box.mask_dialog_base import MaskDialogBase
    return any(d.isVisible() for d in window.findChildren(MaskDialogBase))


def go_to(window, route_key):
    """Open page `route_key`. False when it can't be opened now."""
    if dialog_open(window) or not window.navigationInterface.isEnabled():
        return False
    if route_key == "downloader_interface":
        window.switchTo(window.downloader_interface)
    else:
        window.open_tab(route_key)
    return True


def focus_search(window):
    """Search, with its box focused and its text selected for typing over."""
    if not go_to(window, "search_interface"):
        return False
    box = window.search_interface.txt_query
    box.setFocus(Qt.FocusReason.ShortcutFocusReason)
    box.selectAll()
    return True


def refresh(window):
    """What the open page's own check button does. Returns what ran: "search",
    "browse", "watchlist", "news", "library", or "" (nothing to refresh here)."""
    if dialog_open(window):
        return ""
    page = window.stackedWidget.currentWidget()
    if page is None:
        return ""
    if page is window.search_interface:
        if page.txt_query.text().strip():
            page.perform_search()
            return "search"
        page.show_browse()
        return "browse"
    if page is window.watchlist_interface:
        if page.btn_check_all.isEnabled():
            page.check_all()
            return "watchlist"
        return ""
    if page is window.news_interface:
        if page.btn_check.isEnabled():
            page.check(force=True, manual=True)
            return "news"
        return ""
    if page is window.watch_later_interface:
        page.scan_folder(announce=True)
        return "library"
    return ""


class _ClearOnEscape(QObject):
    """Esc in the Search box empties it, which brings the seasons back."""

    def eventFilter(self, obj, event):
        if (event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape
                and not event.modifiers() and obj.text()):
            obj.clear()
            return True
        return False


def clear_on_escape(box):
    box._clear_on_escape = _ClearOnEscape(box)          # kept with the box
    box.installEventFilter(box._clear_on_escape)


def install(window):
    """The shortcuts, on `window` (AppWindow), and their keys in the sidebar's tooltips."""
    window._keys = []

    def add(key, slot):
        shortcut = QShortcut(QKeySequence(key), window)
        shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        shortcut.activated.connect(slot)
        window._keys.append(shortcut)

    for key, route_key in PAGES:
        add(key, lambda k=route_key: go_to(window, k))
    add(SEARCH_KEY, lambda: focus_search(window))
    add(REFRESH_KEY, lambda: refresh(window))
    for _key, route_key in PAGES:
        item = window.navigationInterface.widget(route_key)
        if item is not None:
            item.setToolTip(with_key(item.text(), route_key))
