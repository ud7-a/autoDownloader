"""The Late Show building blocks every screen is made of."""

import os

from PyQt6.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QIconEngine, QPainter, QPainterPath, QPixmap
from PyQt6.QtWidgets import (QAbstractButton, QButtonGroup, QComboBox, QFrame, QHBoxLayout, QLabel,
                             QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from . import motion
from .theme import C, RADIUS, SIZE, SPACE, body_font, head_font, rounded

# Icons: Microsoft's Fluent UI System Icons (MIT, late_show/icons/fluent/), the
# Windows 11 set as SVG. Each icon is drawn separately by Microsoft at 16, 20 and
# 24 px; the drawing whose size matches the real pixel size is used (a 16 px icon
# on a 125 % screen is 20 px: the 20 px drawing), so its lines sit on whole
# pixels. Selected sidebar items and followed hearts use the filled drawing.
ICON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons", "fluent")
ICON_SIZES = (16, 20, 24)
ICON_ALIASES = {"tasks": "sync"}      # Active Tasks: the sync arrows, as in the real app
_renderers = {}


def _icon_file(name, px, filled):
    name = ICON_ALIASES.get(name, name)
    size = next((s for s in ICON_SIZES if s >= px - 1), ICON_SIZES[-1])   # 15.x px -> 16
    for style in (("filled", "regular") if filled else ("regular",)):
        path = os.path.join(ICON_DIR, f"{name}_{size}_{style}.svg")
        if os.path.exists(path):
            return path
    return None


def _renderer(path):
    """One renderer per icon file: the shape only. Colour is applied when drawn,
    so a colour fade doesn't create a renderer per in-between colour."""
    if path not in _renderers:
        from PyQt6.QtCore import QByteArray
        from PyQt6.QtSvg import QSvgRenderer
        with open(path, encoding="utf-8") as f:
            _renderers[path] = QSvgRenderer(QByteArray(f.read().encode()))
    return _renderers[path]


def draw_glyph(painter, rect, name, color, fill=False):
    """Draw an icon into `rect` (logical pixels), from the drawing made for the
    real pixel size the painter will produce (its device's scale applied),
    tinted `color` at that real size."""
    from PyQt6.QtGui import QImage
    rect = QRectF(rect)
    device = painter.device()
    scale = device.devicePixelRatioF() if device is not None else 1.0
    path = _icon_file(name, round(min(rect.width(), rect.height()) * scale), fill)
    if path is None:
        return
    w, h = max(1, round(rect.width() * scale)), max(1, round(rect.height() * scale))
    shape = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    shape.fill(Qt.GlobalColor.transparent)
    p = QPainter(shape)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    _renderer(path).render(p, QRectF(0, 0, w, h))
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    p.fillRect(shape.rect(), QColor(color))
    p.end()
    shape.setDevicePixelRatio(scale)
    painter.drawImage(rect.topLeft(), shape)


class GlyphIconEngine(QIconEngine):
    """A QIcon that draws its icon at whatever size and screen scale Qt asks
    for. Disabled buttons get the dim text colour."""

    def __init__(self, name, color, fill=False):
        super().__init__()
        self.name, self.color, self.fill = name, color, fill

    def paint(self, painter, rect, mode, state):
        color = C["text3"] if mode == QIcon.Mode.Disabled else self.color
        draw_glyph(painter, rect, self.name, color, self.fill)

    def scaledPixmap(self, size, mode, state, scale):
        w, h = max(1, round(size.width() * scale)), max(1, round(size.height() * scale))
        pm = QPixmap(w, h)
        pm.fill(Qt.GlobalColor.transparent)
        pm.setDevicePixelRatio(scale)
        p = QPainter(pm)
        self.paint(p, QRectF(0, 0, size.width(), size.height()), mode, state)
        p.end()
        return pm

    def pixmap(self, size, mode, state):
        return self.scaledPixmap(size, mode, state, 1.0)

    def clone(self):
        return GlyphIconEngine(self.name, self.color, self.fill)


def icon(name, color=C["icon"], size=16, fill=False):
    """size is kept for callers; the engine draws at the size it's shown at."""
    return QIcon(GlyphIconEngine(name, color, fill))


# ------------------------------------------------------------------ text

class Elided(QLabel):
    """One line that ends in "…" when there isn't room; the full text is its tooltip."""

    def __init__(self, text=""):
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.set_full(text)

    def set_full(self, text):
        self._full = text or ""
        self.setToolTip(self._full)
        self._fit()
        self.updateGeometry()

    def _fit(self):
        fm = self.fontMetrics()
        super().setText(fm.elidedText(self._full, Qt.TextElideMode.ElideRight, max(0, self.width())))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def changeEvent(self, e):
        super().changeEvent(e)
        self._fit()

    def sizeHint(self):
        fm = self.fontMetrics()
        return QSize(fm.horizontalAdvance(self._full) + 2, fm.height())

    def minimumSizeHint(self):
        return QSize(min(60, self.sizeHint().width()), self.fontMetrics().height())


def elided(text="", size=SIZE["body"], color="text", weight=400):
    lab = Elided()
    lab.setFont(body_font(size, weight))
    lab.setStyleSheet(f"color: {C[color]};")
    lab.set_full(text)
    return lab


def label(text="", size=SIZE["body"], color="text", weight=400, wrap=False):
    lab = QLabel(text)
    lab.setFont(body_font(size, weight))
    lab.setStyleSheet(f"color: {C[color]};")
    lab.setWordWrap(wrap)
    lab.setTextFormat(Qt.TextFormat.PlainText)
    return lab


def heading(text, size=SIZE["h2"], weight=600, color="text"):
    lab = QLabel(text)
    lab.setFont(head_font(size, weight))
    lab.setStyleSheet(f"color: {C[color]};")
    lab.setTextFormat(Qt.TextFormat.PlainText)
    return lab


def page_header(title, subtitle="", actions=()):
    """The H1 with its one-line summary and the page's actions on the right."""
    row = QHBoxLayout()
    row.setSpacing(SPACE["xl"])
    left = QVBoxLayout()
    left.setSpacing(6)
    left.addWidget(heading(title, SIZE["h1"], 700))
    if subtitle:
        left.addWidget(label(subtitle, color="text2"))
    row.addLayout(left, 1)
    for a in actions:
        row.addWidget(a, 0, Qt.AlignmentFlag.AlignBottom)
    return row


# ------------------------------------------------------------------ controls

def button(text, kind="secondary", icon_name=None, icon_color=None, width=None):
    """A button. icon_color: a token name ("text2") or None for the kind's own."""
    # Qt puts no gap between a button's icon and its text; two thin spaces make one.
    b = QPushButton(("  " + text) if icon_name and text else text)
    b.setProperty("kind", kind)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if width:
        b.setFixedWidth(width)
    if icon_color in C:
        icon_color = C[icon_color]
    if icon_name:
        color = icon_color or (C["on_accent"] if kind == "primary" else C["text"])
        b.setIcon(icon(icon_name, color, 16))
        b.setIconSize(QSize(SIZE["icon_button"], SIZE["icon_button"]))
    return b


def icon_button(name, tip, color=C["icon"]):
    b = QPushButton()
    b.setProperty("kind", "ghost")
    b.setFixedSize(38, 38)
    b.setIcon(icon(name, color, 18))
    b.setIconSize(QSize(SIZE["icon_action"], SIZE["icon_action"]))
    b.setToolTip(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setStyleSheet("padding: 0;")
    return b


def _mix(a, b, t):
    a, b = QColor(a), QColor(b)
    return QColor(round(a.red() + (b.red() - a.red()) * t), round(a.green() + (b.green() - a.green()) * t),
                  round(a.blue() + (b.blue() - a.blue()) * t))


class Switch(QAbstractButton):
    """An on/off switch: ice blue with a dark knob when on. The knob slides and
    the colours blend as it flips."""

    def __init__(self, checked=False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(42, 24)
        self._t = 1.0 if checked else 0.0
        self.toggled.connect(self._flip)

    def _flip(self, on):
        motion.tween(self, "knob", self._t, 1.0 if on else 0.0, self._set_t, "feedback")

    def _set_t(self, t):
        self._t = float(t)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = self._t
        track = QPainterPath()
        track.addRoundedRect(QRectF(0, 0, 42, 24), 12, 12)
        p.fillPath(track, _mix(C["s4"], C["accent"], t))
        knob = QPainterPath()
        knob.addEllipse(QRectF(4 + 18 * t, 4, 16, 16))
        p.fillPath(knob, _mix(C["text2"], C["on_accent"], t))
        if self.hasFocus():
            p.setPen(QColor(C["accent"]))
            p.drawRoundedRect(QRectF(0.5, 0.5, 41, 23), 12, 12)

    def sizeHint(self):
        return QSize(42, 24)


class SlidingHighlight(QFrame):
    """The selected item's background, as one shape that slides from item to
    item (sidebar, tabs, the website switch) instead of jumping."""

    def __init__(self, parent, color, radius=RADIUS["control"]):
        super().__init__(parent)
        self.setStyleSheet(f"background: {color}; border-radius: {radius}px;")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.lower()
        self.target = None
        self.hide()

    def follow(self, widget, animate=True):
        self.target = widget
        if widget is None or not widget.isVisible():
            self.hide()
            return
        from PyQt6.QtCore import QRect
        top_left = widget.mapTo(self.parentWidget(), widget.rect().topLeft())
        goal = QRect(top_left, widget.size())
        if not self.isVisible() or not animate or self.geometry().isEmpty():
            self.setGeometry(goal)
            self.show()
            self.lower()
            return
        motion.prop(self, b"geometry", goal, "move")

    def refit(self):
        """After a resize: snap to the selected item, no animation."""
        if self.target is not None:
            self.follow(self.target, animate=False)


class Tabs(QWidget):
    """A row of filter tabs with counts; the selected one's count is ice blue."""
    changed = pyqtSignal(int)

    def __init__(self, items, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.group = QButtonGroup(self)
        self.highlight = SlidingHighlight(self, C["s3"])
        self.buttons, self.counts, self.names = [], [], []
        for i, (text, count) in enumerate(items):
            b = button("", "tab")
            b.setCheckable(True)
            b.setStyleSheet("QPushButton:checked, QPushButton:checked:hover { background: transparent; }")
            inner = QHBoxLayout(b)
            inner.setContentsMargins(14, 0, 14, 0)
            inner.setSpacing(6)
            name = label(text, SIZE["body"], "text2", 500)
            name.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            inner.addWidget(name)
            num = label("" if count is None else str(count), SIZE["body"], "text3", 500)
            num.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            inner.addWidget(num)
            b.setMinimumWidth(inner.sizeHint().width())
            self.group.addButton(b, i)
            lay.addWidget(b)
            self.buttons.append(b)
            self.names.append(name)
            self.counts.append(num)
        lay.addStretch(1)
        self.group.idClicked.connect(self._pick)
        self._pick(0)

    def _pick(self, i):
        for j, b in enumerate(self.buttons):
            on = j == i
            b.setChecked(on)
            self.names[j].setStyleSheet(f"color: {C['text'] if on else C['text2']};")
            self.counts[j].setStyleSheet(f"color: {C['accent'] if on else C['text3']};")
        self.highlight.follow(self.buttons[i])
        self.changed.emit(i)

    def showEvent(self, e):
        super().showEvent(e)
        self.highlight.follow(self.buttons[self.group.checkedId()], animate=False)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.highlight.refit()


class Segmented(QFrame):
    """Two or three choices in one rounded track (website switch); the chosen
    one's background slides across."""

    def __init__(self, items, parent=None):
        super().__init__(parent)
        self.setObjectName("segmented")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"#segmented {{ background: {C['s2']}; border-radius: {RADIUS['control']}px; }}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(0)
        self.group = QButtonGroup(self)
        self.highlight = SlidingHighlight(self, C["s4"], RADIUS["control"] - 2)
        self.buttons = []
        for i, text in enumerate(items):
            b = button(text, "tab")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setStyleSheet("QPushButton:checked, QPushButton:checked:hover { background: transparent; }")
            self.group.addButton(b, i)
            lay.addWidget(b)
            self.buttons.append(b)
        self.group.idClicked.connect(lambda i: self.highlight.follow(self.buttons[i]))

    def showEvent(self, e):
        super().showEvent(e)
        self.highlight.follow(self.buttons[max(0, self.group.checkedId())], animate=False)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.highlight.refit()


# ------------------------------------------------------------------ dropdown
#
# A QComboBox underneath (same API: currentText, currentIndexChanged, addItems),
# drawn by hand and with its own popup: a raised s3 panel with a soft shadow,
# items with an optional second line, the chosen one marked with a check, and
# a short fade-and-drop as it opens. Up/Down, Enter, Esc and typing work.

DESCRIPTION_ROLE = Qt.ItemDataRole.UserRole + 1


class _DropdownItem(QWidget):
    clicked = pyqtSignal(int)

    def __init__(self, index, text, description, selected, parent=None):
        super().__init__(parent)
        self.index, self.text, self.description, self.selected = index, text, description, selected
        self.hot = False
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(54 if description else 38)

    def set_hot(self, on):
        if self.hot != on:
            self.hot = on
            self.update()

    def enterEvent(self, e):
        self.parent().set_hot(self.index)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.index)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        if self.hot:
            path = QPainterPath()
            path.addRoundedRect(r, RADIUS["small"], RADIUS["small"])
            p.fillPath(path, QColor(C["s4"]))
        right = 34                                   # room for the check
        text_rect = r.adjusted(12, 0, -right, 0)
        p.setFont(body_font(SIZE["body"], 600 if self.selected else 400))
        p.setPen(QColor(C["text"]))
        fm = p.fontMetrics()
        if self.description:
            top = text_rect.adjusted(0, 8, 0, -26)
            p.drawText(top, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       fm.elidedText(self.text, Qt.TextElideMode.ElideRight, int(top.width())))
            p.setFont(body_font(SIZE["caption"]))
            p.setPen(QColor(C["text2"]))
            low = text_rect.adjusted(0, 28, 0, -8)
            p.drawText(low, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(self.description, Qt.TextElideMode.ElideRight, int(low.width())))
        else:
            p.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       fm.elidedText(self.text, Qt.TextElideMode.ElideRight, int(text_rect.width())))
        if self.selected:
            draw_glyph(p, QRectF(r.right() - right + 6, r.center().y() - 9, SIZE["icon_small"], SIZE["icon_small"]), "check", C["accent"])


class _DropdownPopup(QWidget):
    SHADOW = 18                                      # transparent margin the shadow draws into
    MAX_H = 340

    def __init__(self, combo):
        super().__init__(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        from PyQt6.QtWidgets import QGraphicsDropShadowEffect
        self.combo = combo
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        outer = QVBoxLayout(self)
        s = self.SHADOW
        outer.setContentsMargins(s, s - 8, s, s + 4)
        self.panel = QFrame()
        self.panel.setObjectName("dropdownPanel")
        self.panel.setStyleSheet(f"#dropdownPanel {{ background: {C['s3']}; border-radius: 10px; }}")
        shadow = QGraphicsDropShadowEffect(self.panel)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 150))
        self.panel.setGraphicsEffect(shadow)
        outer.addWidget(self.panel)
        panel_lay = QVBoxLayout(self.panel)
        panel_lay.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("background: transparent;")
        self.list = QWidget()
        self.list.set_hot = self.set_hot
        lay = QVBoxLayout(self.list)
        lay.setContentsMargins(5, 5, 5, 5)
        lay.setSpacing(2)
        self.items = []
        for i in range(combo.count()):
            item = _DropdownItem(i, combo.itemText(i), combo.itemData(i, DESCRIPTION_ROLE),
                                 i == combo.currentIndex(), self.list)
            item.clicked.connect(self.choose)
            lay.addWidget(item)
            self.items.append(item)
        self.scroll.setWidget(self.list)
        panel_lay.addWidget(self.scroll)
        self.hot = -1
        self.set_hot(max(0, combo.currentIndex()))
        content_h = sum(i.height() for i in self.items) + 10 + 2 * (len(self.items) - 1)
        self.panel.setFixedHeight(min(content_h, self.MAX_H))

    def set_hot(self, index):
        self.hot = index
        for i, item in enumerate(self.items):
            item.set_hot(i == index)
        if 0 <= index < len(self.items):
            self.scroll.ensureWidgetVisible(self.items[index], 0, 6)

    def choose(self, index):
        self.combo.setCurrentIndex(index)
        self.close()

    def keyPressEvent(self, e):
        k = e.key()
        if k in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            step = 1 if k == Qt.Key.Key_Down else -1
            self.set_hot(max(0, min(len(self.items) - 1, self.hot + step)))
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.choose(self.hot)
        elif k == Qt.Key.Key_Escape:
            self.close()
        elif e.text().strip():
            ch = e.text().lower()
            order = list(range(self.hot + 1, len(self.items))) + list(range(0, self.hot + 1))
            for i in order:
                if self.items[i].text.lower().startswith(ch):
                    self.set_hot(i)
                    break
        else:
            super().keyPressEvent(e)

    def open_below(self):
        from PyQt6.QtCore import QPoint
        from PyQt6.QtGui import QGuiApplication
        c = self.combo
        s = self.SHADOW
        w = c.width() + 2 * s
        h = self.panel.height() + (s - 8) + (s + 4)
        below = c.mapToGlobal(QPoint(-s, c.height() + 6 - (s - 8)))
        screen = QGuiApplication.screenAt(below) or QGuiApplication.primaryScreen()
        if screen and below.y() + h > screen.availableGeometry().bottom():
            below = c.mapToGlobal(QPoint(-s, -h - 6 + (s + 4)))   # no room: open upwards
        self.resize(w, h)
        start = below - QPoint(0, 6)
        self.move(start)
        self.setWindowOpacity(0.0 if motion.ms("state") else 1.0)
        self.show()
        self.setFocus()
        self._closing = False
        motion.prop(self, b"windowOpacity", 1.0, "state", start=0.0)
        motion.prop(self, b"pos", below, "state", start=start)

    def close(self):
        """Fade out (quicker than it came in), then really close."""
        if getattr(self, "_closing", False):
            return False
        self._closing = True
        self.combo._popup_closing()
        if motion.ms("exit") == 0:
            return super().close()
        motion.prop(self, b"windowOpacity", 0.0, "exit", finished=lambda: QWidget.close(self))
        return True

    def closeEvent(self, e):
        self.combo._popup_closed()
        super().closeEvent(e)


class Dropdown(QComboBox):
    """A combo box in the Late Show style. add(text, description) gives an item
    a second line in the list."""

    def __init__(self, items=(), parent=None):
        super().__init__(parent)
        self._open = False
        self._hover = False
        self._popup = None
        self._angle = 0.0                    # chevron: 0 closed, 180 open
        self._bg = QColor(C["s2"])
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(SIZE["control_h"])
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        for it in items:
            if isinstance(it, (tuple, list)):
                self.add(*it)
            else:
                self.addItem(it)

    def add(self, text, description=None):
        self.addItem(text)
        if description:
            self.setItemData(self.count() - 1, description, DESCRIPTION_ROLE)

    def sizeHint(self):
        fm = self.fontMetrics()
        widest = max([fm.horizontalAdvance(self.itemText(i)) for i in range(self.count())] or [80])
        return QSize(widest + 14 + 44, SIZE["control_h"])

    def minimumSizeHint(self):
        return QSize(120, SIZE["control_h"])

    def showPopup(self):
        if self.count() == 0 or self._popup is not None:
            return
        self._open = True
        self._settle()
        self._popup = _DropdownPopup(self)
        self._popup.open_below()

    def hidePopup(self):
        if self._popup is not None:
            self._popup.close()

    def _popup_closing(self):
        self._open = False
        self._settle()

    def _popup_closed(self):
        self._popup = None
        self._open = False
        self._settle()

    def _settle(self):
        """Ease the chevron's turn and the background to the current state."""
        motion.tween(self, "angle", self._angle, 180.0 if self._open else 0.0, self._set_angle, "state")
        lit = (self._hover or self._open) and self.isEnabled()
        motion.tween(self, "bg", QColor(self._bg), QColor(C["s3"] if lit else C["s2"]), self._set_bg, "feedback")

    def _set_angle(self, a):
        self._angle = float(a)
        self.update()

    def _set_bg(self, c):
        self._bg = QColor(c)
        self.update()

    def enterEvent(self, e):
        self._hover = True
        self._settle()

    def leaveEvent(self, e):
        self._hover = False
        self._settle()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(r, RADIUS["control"], RADIUS["control"])
        enabled = self.isEnabled()
        p.fillPath(path, self._bg if enabled else QColor(C["s2"]))
        if self.hasFocus() or self._open:
            from PyQt6.QtGui import QPen
            p.setPen(QPen(QColor(C["accent"]), 2))
            p.drawPath(path)
        p.setFont(self.font())
        p.setPen(QColor(C["text"] if enabled else C["text3"]))
        text_rect = r.adjusted(14, 0, -40, 0)
        p.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   p.fontMetrics().elidedText(self.currentText(), Qt.TextElideMode.ElideRight,
                                              int(text_rect.width())))
        s = SIZE["icon_small"]
        p.save()
        p.translate(r.right() - 30 + s / 2, r.center().y())
        p.rotate(self._angle)                 # the chevron turns over as the list opens
        draw_glyph(p, QRectF(-s / 2, -s / 2, s, s), "chevron_down", C["text2"] if enabled else C["text3"])
        p.restore()


# ------------------------------------------------------------------ pictures

def poster(path, w, h, radius=RADIUS["small"]):
    lab = QLabel()
    lab.setFixedSize(w, h)
    lab.setPixmap(rounded(path, w, h, radius))
    return lab


def date_block(day, sub, color="text", width=96):
    """The showtime: a big date and a small line under it."""
    box = QWidget()
    box.setFixedWidth(width)
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(5)
    big = heading(day, SIZE["date"], 700, color)
    big.setAlignment(Qt.AlignmentFlag.AlignHCenter)
    small = label(sub, SIZE["caption"], "text2", 500)
    small.setAlignment(Qt.AlignmentFlag.AlignHCenter)
    lay.addWidget(big)
    lay.addWidget(small)
    return box


def tag(text="New"):
    lab = QLabel(text)
    lab.setFont(body_font(SIZE["caption"], 600))
    lab.setStyleSheet(f"color: {C['on_accent']}; background: {C['accent']}; border-radius: {RADIUS['tag']}px; padding: 1px 6px;")
    lab.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    return lab


def status(text, color_key, width=150):
    """A status in its colour with a small square mark (not a pill)."""
    box = QWidget()
    box.setFixedWidth(width)
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(8)
    dot = QLabel()
    dot.setFixedSize(8, 8)
    dot.setStyleSheet(f"background: {C[color_key]}; border-radius: 2px;")
    lay.addWidget(dot)
    lay.addWidget(label(text, SIZE["small"], color_key, 500))
    lay.addStretch(1)
    return box


# ------------------------------------------------------------------ containers

class Row(QFrame):
    """A flat row: s1 surface, 12 px corners, easing lighter on hover. No border."""

    def __init__(self, margins=(0, 10, 14, 10), spacing=SPACE["l"], parent=None):
        super().__init__(parent)
        self._bg = QColor(C["s1"])
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(*margins)
        self.lay.setSpacing(spacing)

    def _set_bg(self, c):
        self._bg = QColor(c)
        self.update()

    def enterEvent(self, e):
        motion.tween(self, "bg", QColor(self._bg), QColor(C["s2"]), self._set_bg, "feedback")
        super().enterEvent(e)

    def leaveEvent(self, e):
        motion.tween(self, "bg", QColor(self._bg), QColor(C["s1"]), self._set_bg, "feedback")
        super().leaveEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), RADIUS["row"], RADIUS["row"])
        p.fillPath(path, self._bg)


class Panel(QFrame):
    """A grouped block on the s1 surface (settings groups, the overview)."""

    def __init__(self, vertical=True, margins=(18, 16, 18, 16), spacing=SPACE["m"], parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.lay = QVBoxLayout(self) if vertical else QHBoxLayout(self)
        self.lay.setContentsMargins(*margins)
        self.lay.setSpacing(spacing)


def text_column(title, detail, extra=None):
    """Title (one line, elided) over a muted detail line."""
    col = QVBoxLayout()
    col.setSpacing(3)
    top = QHBoxLayout()
    top.setSpacing(10)
    top.addWidget(elided(title, 15, "text", 600))
    if extra is not None:
        top.addWidget(extra)
    top.addStretch(1)
    col.addLayout(top)
    col.addWidget(elided(detail, SIZE["small"], "text2"))
    return col


class Page(QScrollArea):
    """A scrolling page: content left-aligned in a column up to 1180 px wide."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("page")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        outer = QHBoxLayout(inner)
        outer.setContentsMargins(SPACE["page_x"], SPACE["page_top"], SPACE["page_x"], 36)
        self.column = QWidget()
        self.column.setMaximumWidth(SIZE["page_max"])
        self.lay = QVBoxLayout(self.column)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(SPACE["xl"])
        outer.addWidget(self.column, 1)
        self.setWidget(inner)

    def finish(self):
        self.lay.addStretch(1)


def section(title, count=None):
    """A section heading, optionally with a muted count."""
    row = QHBoxLayout()
    row.setSpacing(8)
    row.addWidget(heading(title))
    if count is not None:
        row.addWidget(heading(str(count), SIZE["h2"], 500, "text3"))
    row.addStretch(1)
    return row
