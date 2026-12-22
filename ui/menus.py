"""Smooth opening animation for every dropdown and menu in the app.

qfluentwidgets opens a menu by sliding its top-level window down (or up) over
250 ms. Each frame it moves the translucent window, sets a new window mask, and
the menu's 30 px blur shadow is rendered again -- three expensive operations on
Windows, so ComboBox dropdowns visibly stutter, worst on a high-refresh monitor.

Here every menu animation type keeps its original placement logic but opens in
place and only fades in. Changing a window's opacity is composited by Windows
itself (no move, no mask, no shadow redraw), so it stays smooth.
"""
from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, QSize, Qt
from qfluentwidgets import Action, RoundMenu
from qfluentwidgets.components.widgets.menu import (
    MenuAnimationManager, MenuAnimationType, DropDownMenuAnimationManager,
    PullUpMenuAnimationManager, FadeInDropDownMenuAnimationManager,
    FadeInPullUpMenuAnimationManager, ShortcutMenuItemDelegate)

from ui import theme as t

FADE_MS = 120
HINT_GAP = 28           # at least this much between a label and its count
HINT_RIGHT = 20         # from the count to the menu's edge


class _QuietDelegate(ShortcutMenuItemDelegate):
    """Groups apart by space instead of a line, and an item's hint in grey at the
    right edge."""

    def paint(self, painter, option, index):
        if self._isSeparator(index):
            return
        super().paint(painter, option, index)
        action = index.data(Qt.ItemDataRole.UserRole)
        hint = action.property("hint") if action is not None else ""
        if not hint:
            return
        painter.save()
        painter.setFont(t.font(13))
        painter.setPen(t.QColor(t.MUTED if action.isEnabled() else t.FAINT))
        painter.drawText(option.rect.adjusted(0, 0, -HINT_RIGHT, 0),
                         Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, hint)
        painter.restore()


class QuietMenu(RoundMenu):
    """A menu of plain items in groups: add() each one, addSeparator() between groups."""

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.view.setItemDelegate(_QuietDelegate(self.view))

    def add(self, icon, text, slot, hint="", enabled=True):
        action = Action(icon, text)
        action.setProperty("hint", hint)
        action.setEnabled(enabled)
        action.triggered.connect(lambda _checked=False: slot())
        self.addAction(action)
        return action

    def _adjustItemText(self, item, action):
        w = super()._adjustItemText(item, action)
        hint = action.property("hint")
        if hint:
            from PyQt6.QtGui import QFontMetrics
            w += HINT_GAP + QFontMetrics(t.font(13)).horizontalAdvance(hint)
            item.setSizeHint(QSize(w, self.itemHeight))
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{action.text()}, {hint}")
        return w


class _FadeInPlace:
    """Mixin: open at the final position and fade in. Placement (_endPosition)
    and view sizing (availableViewSize) come from the original manager."""

    def exec(self, pos):
        self.menu.move(self._endPosition(pos))
        self.menu.setWindowOpacity(0.0)
        fade = QPropertyAnimation(self.menu, b"windowOpacity", self)
        fade.setStartValue(0.0)
        fade.setEndValue(1.0)
        fade.setDuration(FADE_MS)
        fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade = fade
        fade.start()

    def _onValueChanged(self):
        pass        # the slide's per-frame mask is what made it stutter


_REPLACED = (
    (MenuAnimationType.DROP_DOWN, DropDownMenuAnimationManager),
    (MenuAnimationType.PULL_UP, PullUpMenuAnimationManager),
    (MenuAnimationType.FADE_IN_DROP_DOWN, FadeInDropDownMenuAnimationManager),
    (MenuAnimationType.FADE_IN_PULL_UP, FadeInPullUpMenuAnimationManager),
)


def install_smooth_menus():
    """Swap the sliding menu animations for the fade. Safe to call more than once."""
    for kind, original in _REPLACED:
        current = MenuAnimationManager.managers.get(kind)
        if current is not None and issubclass(current, _FadeInPlace):
            continue
        MenuAnimationManager.managers[kind] = type(
            "Smooth" + original.__name__, (_FadeInPlace, original), {})
