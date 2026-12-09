"""No empty "python" windows, ever.

A widget left without a parent (taken out of a list, never added to one) and
then shown becomes a window of its own: a title bar with the app's icon and the
process name, "python", and nothing in it. Qt shows a row added to a list a
moment later, so a list rebuilt twice in a row cut its first rows loose and
then showed them (ui/release_picker.py, ui/downloader_tab.py fixed that).

install() keeps any such window off the screen, wherever it comes from: when
one is about to show it gets WA_DontShowOnScreen (checked by Qt between the
show event and putting the window on screen), and what it was is written to
APP_DIR/stray_windows.log so its source can be fixed too. If a layout takes the widget in afterwards,
it is drawn there as usual. (A label shown before it is in its layout was the
other source: ui.theme.set_shown() marks it to show with its parent instead.)

A stray is a window with a title bar, no title of its own and no dialog or
main-window class: every real window in the app has a title, and the app's
popups (menus, tooltips, notifications, the overlay dialogs) are frameless.
"""

import os
import time
import traceback

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtWidgets import QDialog, QLabel, QMainWindow, QWidget

LOG_NAME = "stray_windows.log"
MAX_LOG_BYTES = 256 * 1024
KEPT_OFF = "_stray_kept_off"                 # set on a widget this guard kept off screen

_instance = None


def is_stray(widget):
    if not isinstance(widget, QWidget) or not widget.isWindow():
        return False
    flags = widget.windowFlags()
    if flags & Qt.WindowType.FramelessWindowHint:
        return False
    if flags & Qt.WindowType.WindowType_Mask not in (Qt.WindowType.Window, Qt.WindowType.Widget):
        return False                        # dialogs, tools, popups, tooltips, splash
    if isinstance(widget, (QDialog, QMainWindow)) or widget.windowTitle():
        return False
    # qfluentwidgets' own windows (qframelesswindow) draw their title bar themselves.
    return not any(cls.__name__.endswith("FramelessWindow") for cls in type(widget).__mro__)


def describe(widget):
    texts = [lbl.text() for lbl in [widget, *widget.findChildren(QLabel)]
             if isinstance(lbl, QLabel) and lbl.text()][:4]
    return (f"{type(widget).__module__}.{type(widget).__name__} '{widget.objectName()}' "
            f"{widget.width()}x{widget.height()} children="
            f"{[type(c).__name__ for c in widget.children() if c.isWidgetType()][:8]} text={texts}")


def log_path():
    from utils.config import APP_DIR
    return os.path.join(APP_DIR, LOG_NAME)


def _log(text):
    try:
        path = log_path()
        if os.path.exists(path) and os.path.getsize(path) > MAX_LOG_BYTES:
            os.replace(path, path + ".1")
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}\n")
    except OSError:
        pass


class _Guard(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.caught = []                     # descriptions, newest last (tests read it)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Type.ParentChange and obj.property(KEPT_OFF):
            try:                             # taken into a layout after all: draw it there
                if not obj.isWindow():
                    obj.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, False)
                    obj.setProperty(KEPT_OFF, False)
            except Exception:
                pass
        elif kind == QEvent.Type.Show:
            try:
                if is_stray(obj) and not obj.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen):
                    obj.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
                    obj.setProperty(KEPT_OFF, True)
                    what = describe(obj)
                    self.caught.append(what)
                    stack = "".join(traceback.format_stack(limit=12)[:-1])
                    _log(f"kept off screen: {what}\n{stack}")
            except Exception:                # a guard must never take the app down
                pass
        return False


def install(app):
    """Once, after the QApplication exists. Returns the guard."""
    global _instance
    if _instance is None:
        _instance = _Guard(app)
        app.installEventFilter(_instance)
    return _instance
