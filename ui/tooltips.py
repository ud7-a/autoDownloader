"""Every hint in the app uses the Fluent tooltip, not Qt's white system box.

qfluentwidgets only draws its own tooltip on widgets that have a ToolTipFilter
installed, and the app has dozens of setToolTip() calls. Instead of wiring each
one, install_fluent_tooltips() puts one filter on the application: the first time
the mouse enters a widget that has a tooltip, that widget gets a ToolTipFilter.
Widgets that already have one (the navigation bar, the ones set up by hand) are
left alone.

Hints that belong to a part of a widget -- an episode of the season bar, a
cover of the carousel, a tab of a tab bar, a row of a list -- would otherwise
come up in Qt's own box (QToolTip.showText, or Qt's item views and tab bars
doing it for themselves). show_tip() draws those in the same Fluent tooltip,
above the part the mouse is on; the application filter does it for tab bars and
item views.
"""
from PyQt6.QtCore import QEvent, QObject, QPoint, QRect, Qt
from PyQt6.QtWidgets import QAbstractItemView, QTabBar, QWidget
from qfluentwidgets import ToolTip, ToolTipFilter, ToolTipPosition

SHOW_DELAY_MS = 300
_MARK = "_aed_fluent_tooltip"
GAP = 2                       # px between the part and the tooltip's shadow margin


class _AnyStateToolTipFilter(ToolTipFilter):
    """ToolTipFilter that also explains disabled controls. The stock filter skips
    them, but a hint on a greyed-out button is often the only place that says why
    it is greyed out -- and the native one it replaces would have been blocked."""

    def _canShowToolTip(self):
        parent = self.parent()
        return parent.isWidgetType() and bool(parent.toolTip())

    def _createToolTip(self):
        return click_through(super()._createToolTip())

    def showToolTip(self):
        # The widget may have gone while the show delay ran -- a dialog closed with
        # the mouse over it. A tooltip shown then would never be hidden: no Leave
        # comes from a hidden widget, and the tooltip is its own window.
        if not self.parent().isVisible():
            self.isEnter = False
            return
        super().showToolTip()


def click_through(tip):
    """The tooltip lets the pointer through. Its window is larger than the box
    (a 12 px shadow margin all round) and comes up right above the widget: its
    bottom margin lay over the widget's top edge, so the pointer there was "on
    the tooltip" -- the widget got a Leave, and a Library row hid its ⋯ and
    play buttons under the pointer."""
    tip.setWindowFlag(Qt.WindowType.WindowTransparentForInput, True)
    tip.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    return tip


def has_fluent_tooltip(widget):
    return any(isinstance(c, ToolTipFilter) for c in widget.children())


# ---- hints for a part of a widget ------------------------------------------------

_tip = None                   # the shared Fluent tooltip
_owner = None                 # the widget it is showing for


def _alive(widget):
    from PyQt6 import sip
    return widget is not None and not sip.isdeleted(widget)


def show_tip(widget, text, rect=None):
    """Show `text` in the Fluent tooltip above `rect` (in `widget`'s coordinates;
    the whole widget when None), or below it when there is no room above. It
    stays until hide_tip(), or until the mouse leaves `widget`, clicks or
    scrolls. An empty `text` hides it."""
    global _tip, _owner
    if not text or not widget.isVisible():
        hide_tip()
        return
    window = widget.window()
    if not _alive(_tip) or _tip.parent() is not window:
        if _alive(_tip):
            _tip.deleteLater()
        _tip = click_through(ToolTip(text, window))
        _tip.setDuration(-1)
    if _tip.text() != text:
        _tip.setText(text)
    part = QRect(rect.toRect() if hasattr(rect, "toRect") else rect) if rect is not None else widget.rect()
    top_left = widget.mapToGlobal(part.topLeft())
    x = top_left.x() + part.width() // 2 - _tip.width() // 2
    y = top_left.y() - _tip.height() + GAP
    screen = widget.screen().availableGeometry()
    if y < screen.top():                       # no room above: under the part
        y = top_left.y() + part.height() - GAP
    x = max(screen.left(), min(x, screen.right() - _tip.width()))
    _tip.move(QPoint(x, y))
    _owner = widget
    if not _tip.isVisible():
        _tip.show()


def hide_tip():
    global _owner
    _owner = None
    if _alive(_tip) and _tip.isVisible():
        _tip.hide()


def tip_text():
    """The text the shared tooltip shows now, or "" (for tests)."""
    return _tip.text() if _alive(_tip) and _tip.isVisible() else ""


def _part_tip(obj, pos):
    """(text, rect) for the part of a tab bar or an item view's viewport at
    `pos`, or None when `obj` is neither."""
    if isinstance(obj, QTabBar):
        i = obj.tabAt(pos)
        return (obj.tabToolTip(i), obj.tabRect(i)) if i >= 0 else ("", None)
    view = obj.parent()
    if isinstance(view, QAbstractItemView) and obj is view.viewport():
        index = view.indexAt(pos)
        if not index.isValid():
            return "", None
        text = index.data(Qt.ItemDataRole.ToolTipRole)
        return (str(text) if text else ""), view.visualRect(index)
    return None


class _FluentToolTips(QObject):
    def eventFilter(self, obj, event):
        kind = event.type()
        if obj is _owner and kind in (QEvent.Type.Leave, QEvent.Type.Hide, QEvent.Type.MouseButtonPress,
                                      QEvent.Type.Wheel):
            hide_tip()
        if kind == QEvent.Type.Enter and isinstance(obj, QWidget) and not obj.property(_MARK):
            if obj.toolTip():
                obj.setProperty(_MARK, True)
                if not has_fluent_tooltip(obj):
                    # Application filters run before the widget's own, so the new
                    # filter still receives this Enter and starts its timer.
                    obj.installEventFilter(
                        _AnyStateToolTipFilter(obj, SHOW_DELAY_MS, ToolTipPosition.TOP))
        elif kind == QEvent.Type.ToolTip and isinstance(obj, QWidget):
            part = _part_tip(obj, event.pos())
            if part is not None:                   # a tab, a row: Qt would use its own box
                show_tip(obj, *part)
                return True
            if obj.toolTip():
                if not has_fluent_tooltip(obj):
                    # A hint given while the mouse was already over the widget:
                    # no filter yet (that comes with the next Enter), so show it now.
                    show_tip(obj, obj.toolTip())
                # Never the native box.
                return True
        return False


_instance = None


def install_fluent_tooltips(app):
    """Call once, after the QApplication exists."""
    global _instance
    if _instance is None:
        _instance = _FluentToolTips(app)
        app.installEventFilter(_instance)
    return _instance
