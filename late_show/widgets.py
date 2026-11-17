"""The Late Show building blocks every screen is made of."""

from PyQt6.QtCore import QByteArray, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPixmap
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (QAbstractButton, QButtonGroup, QFrame, QHBoxLayout, QLabel,
                             QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from .theme import C, RADIUS, SIZE, SPACE, body_font, head_font, rounded

# 24-unit stroke icons (the canvas's set, plus the few the other screens need).
ICONS = {
    "search": "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zm9 16-3.5-3.5",
    "download": "M12 4v11m0 0-4-4m4 4 4-4M5 19h14",
    "library": "M5 4v16M10 4v16M14.5 5l4 14.5",
    "heart": "M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.5A4 4 0 0 1 19 10c0 5.6-7 10-7 10z",
    "bell": "M6 16v-5a6 6 0 1 1 12 0v5l1.5 2h-15zM10 21h4",
    "play": "M7 5l12 7-12 7z",
    "sliders": "M4 7h10M18 7h2M4 17h4M12 17h8M16 5v4M10 15v4",
    "refresh": "M19 12a7 7 0 1 1-2-5m2-3v4h-4",
    "settings": "M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM12 3v2.5M12 18.5V21M3 12h2.5M18.5 12H21M5.6 5.6l1.8 1.8M16.6 16.6l1.8 1.8M5.6 18.4l1.8-1.8M16.6 7.4l1.8-1.8",
    "pause": "M8 5v14M16 5v14",
    "close": "M6 6l12 12M18 6 6 18",
    "folder": "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z",
    "plus": "M12 5v14M5 12h14",
    "check": "M5 12.5l4.5 4.5L19 7.5",
    "tasks": "M4 6h16M4 12h10M4 18h7",
    "edit": "M4 20h4L19 9l-4-4L4 16zM13.5 6.5l4 4",
    "globe": "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c3 3.5 3 14.5 0 18M12 3c-3 3.5-3 14.5 0 18",
    "more": "M6 12h.01M12 12h.01M18 12h.01",
    "trash": "M5 7h14M10 7V5h4v2M7 7l1 13h8l1-13",
    "film": "M4 5h16v14H4zM4 9h16M9 5v14",
}


def icon(name, color=C["text2"], size=18, fill=False):
    path = ICONS[name]
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24" '
           f'fill="{color if fill else "none"}" stroke="{color}" stroke-width="1.8" '
           f'stroke-linecap="round" stroke-linejoin="round"><path d="{path}"/></svg>')
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    renderer.render(p)
    p.end()
    pm.setDevicePixelRatio(2)
    return QIcon(pm)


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
    b = QPushButton(text)
    b.setProperty("kind", kind)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if width:
        b.setFixedWidth(width)
    if icon_color in C:
        icon_color = C[icon_color]
    if icon_name:
        color = icon_color or (C["on_accent"] if kind == "primary" else C["text"])
        b.setIcon(icon(icon_name, color, 16))
        b.setIconSize(QSize(16, 16))
    return b


def icon_button(name, tip, color=C["text2"]):
    b = QPushButton()
    b.setProperty("kind", "ghost")
    b.setFixedSize(36, 36)
    b.setIcon(icon(name, color, 18))
    b.setIconSize(QSize(18, 18))
    b.setToolTip(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setStyleSheet("padding: 0;")
    return b


class Switch(QAbstractButton):
    """An on/off switch: ice blue with a dark knob when on."""

    def __init__(self, checked=False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(42, 24)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self.isChecked()
        track = QPainterPath()
        track.addRoundedRect(QRectF(0, 0, 42, 24), 12, 12)
        p.fillPath(track, QColor(C["accent"] if on else C["s4"]))
        knob = QPainterPath()
        knob.addEllipse(QRectF(22 if on else 4, 4, 16, 16))
        p.fillPath(knob, QColor(C["on_accent"] if on else C["text2"]))
        if self.hasFocus():
            p.setPen(QColor(C["accent"]))
            p.drawRoundedRect(QRectF(0.5, 0.5, 41, 23), 12, 12)

    def sizeHint(self):
        return QSize(42, 24)


class Tabs(QWidget):
    """A row of filter tabs with counts; the selected one's count is ice blue."""
    changed = pyqtSignal(int)

    def __init__(self, items, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.group = QButtonGroup(self)
        self.buttons, self.counts, self.names = [], [], []
        for i, (text, count) in enumerate(items):
            b = button("", "tab")
            b.setCheckable(True)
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
        self.changed.emit(i)


class Segmented(QFrame):
    """Two or three choices in one rounded track (website switch)."""

    def __init__(self, items, parent=None):
        super().__init__(parent)
        self.setStyleSheet(f"Segmented, QFrame {{ background: {C['s2']}; border-radius: {RADIUS['control']}px; }}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(0)
        self.group = QButtonGroup(self)
        for i, text in enumerate(items):
            b = button(text, "tab")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setStyleSheet(f"QPushButton:checked {{ background: {C['s4']}; }}")
            self.group.addButton(b, i)
            lay.addWidget(b)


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
    """A flat row: s1 surface, 12 px corners, lighter on hover. No border."""

    def __init__(self, margins=(0, 10, 14, 10), spacing=SPACE["l"], parent=None):
        super().__init__(parent)
        self.setObjectName("row")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(*margins)
        self.lay.setSpacing(spacing)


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
