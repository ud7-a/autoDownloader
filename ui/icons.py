"""The app's own icons: Phosphor (assets/icons/phosphor, MIT), option E of
.taste-skill/icons_compare (2026-12-21).

qfluentwidgets' Fluent icons are drawn with 1 px lines at 16 px. At 125 %
those lines fall between screen pixels and turn grey and soft. Phosphor's Bold
lines are about twice as thick, and its Fill shapes mark what is selected or
followed. The library's own parts (combo arrows, message bars, the title bar)
keep their Fluent icons. Only the app's own icon buttons and the sidebar use
these.

A Glyph works wherever a FluentIcon does (ToolButton, the sidebar, drawIcon).
It is drawn 1.25x the size it is given: Phosphor's 256-unit canvas has more
room around the shape than Fluent's 16 px design, so a 20 px Phosphor icon
covers what a 16 px Fluent one did (measured: 16x16 against 14x14 at 16 px).
Its corner is put on a whole screen pixel at any scale.
"""
import os
import sys

from PyQt6.QtCore import QByteArray, QPointF, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QIcon, QIconEngine, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer
from qfluentwidgets import Theme, isDarkTheme
from qfluentwidgets.common.icon import FluentIconBase

OPTICAL = 1.25          # drawn this much bigger than the box it's given (see above)


def _folder():
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "assets", "icons", "phosphor")


_svg_text = {}          # file -> its SVG, "currentColor" still in it
_renderers = {}         # (file, colour) -> QSvgRenderer


def _renderer(path, color):
    key = (path, color)
    r = _renderers.get(key)
    if r is None:
        if path not in _svg_text:
            try:
                with open(path, encoding="utf-8") as f:
                    _svg_text[path] = f.read()
            except OSError:
                _svg_text[path] = ""
        r = _renderers[key] = QSvgRenderer(QByteArray(_svg_text[path].replace("currentColor", color).encode()))
    return r


def snapped(painter, x, y):
    """(x, y) moved onto the nearest whole pixel of the device `painter` draws
    on, at its scale and through its transform."""
    t = painter.deviceTransform()
    inv, ok = t.inverted()
    if not ok:
        return QPointF(x, y)
    d = t.map(QPointF(x, y))
    return inv.map(QPointF(round(d.x()), round(d.y())))


def paint_glyph(painter, rect, path, color, optical=OPTICAL):
    """The SVG at `path` in `color`, centred in `rect`, `optical` times its size,
    its corner on a whole screen pixel."""
    rect = QRectF(rect)
    side = min(rect.width(), rect.height()) * optical
    c = rect.center()
    at = snapped(painter, c.x() - side / 2, c.y() - side / 2)
    _renderer(path, QColor(color).name()).render(painter, QRectF(at.x(), at.y(), side, side))


def _default_color():
    from ui import theme as t
    return t.TEXT if isDarkTheme() else "#1b1b1b"


class Glyph(FluentIconBase):
    """A Phosphor icon by name ("heart", "stack"...), Bold unless `weight` says
    "fill". `color` fixes its colour; otherwise it is the text's. With
    `fill_selected`, it is drawn filled in the accent while the sidebar item
    it sits in is selected (NavigationPushButton.isSelected)."""

    def __init__(self, name, weight="bold", color=None, fill_selected=False):
        self.name, self.weight, self.color = name, weight, color
        self.fill_selected = fill_selected

    def __repr__(self):
        return f"Glyph({self.name!r}, {self.weight!r})"

    def __eq__(self, other):
        return isinstance(other, Glyph) and (self.name, self.weight, self.color) == (
            other.name, other.weight, other.color)

    def __hash__(self):
        return hash((self.name, self.weight, self.color))

    def path(self, theme=Theme.AUTO, weight=None):
        folder = _folder()
        weight = weight or self.weight
        path = os.path.join(folder, f"{self.name}-{weight}.svg")
        if weight != "bold" and not os.path.exists(path):
            path = os.path.join(folder, f"{self.name}-bold.svg")      # no filled one: the Bold
        return path

    def filled(self, color=None):
        return Glyph(self.name, "fill", color if color is not None else self.color)

    def colored_as(self, color):
        return Glyph(self.name, self.weight, color, self.fill_selected)

    def render(self, painter, rect, theme=Theme.AUTO, indexes=None, **attributes):
        device = painter.device()
        if self.fill_selected and getattr(device, "isSelected", False):
            from ui import theme as t
            paint_glyph(painter, rect, self.path(weight="fill"), t.ACCENT)
            return
        paint_glyph(painter, rect, self.path(), attributes.get("fill") or self.color or _default_color())

    def icon(self, theme=Theme.AUTO, color=None):
        # As a FluentIcon's: Theme.LIGHT is the dark icon (on a light or accent
        # fill, as qfluentwidgets' primary buttons ask), Theme.DARK the light one.
        if color is None and self.color is None and theme != Theme.AUTO:
            color = "#1b1b1b" if theme == Theme.LIGHT else _default_color()
        return QIcon(GlyphEngine(self, color))


class GlyphEngine(QIconEngine):
    """A Glyph as a QIcon: drawn at the screen's own scale when painted."""

    def __init__(self, glyph, color=None):
        super().__init__()
        self.glyph, self.color = glyph, color

    def paint(self, painter, rect, mode, state):
        painter.save()
        if mode == QIcon.Mode.Disabled:
            painter.setOpacity(0.5)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint_glyph(painter, rect, self.glyph.path(),
                    QColor(self.color).name() if self.color else (self.glyph.color or _default_color()))
        painter.restore()

    def scaledPixmap(self, size, mode, state, scale):
        pix = QPixmap(QSize(max(1, round(size.width() * scale)), max(1, round(size.height() * scale))))
        pix.setDevicePixelRatio(scale)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        self.paint(p, QRectF(0, 0, size.width(), size.height()).toRect(), mode, state)
        p.end()
        return pix

    def pixmap(self, size, mode, state):
        return self.scaledPixmap(size, mode, state, 1.0)

    def clone(self):
        return GlyphEngine(self.glyph, self.color)


# The app's icons by what they're for. The sidebar's items fill in the accent
# when selected.
MENU = Glyph("list")
DOWNLOAD = Glyph("download-simple")
SEARCH = Glyph("magnifying-glass")
HEART = Glyph("heart")
LIBRARY = Glyph("stack")
NEWS = Glyph("megaphone-simple")
PLAYER = Glyph("monitor-play")
SETTINGS = Glyph("gear-six")
REFRESH = Glyph("arrows-clockwise")
MORE = Glyph("dots-three")
DELETE = Glyph("trash")
VOLUME = Glyph("speaker-high")
MUTE = Glyph("speaker-slash")
BACK = Glyph("arrow-left")
FORWARD = Glyph("arrow-right")
PLAY = Glyph("play")
PAUSE = Glyph("pause")
CLOSE = Glyph("x")


def nav(glyph):
    """`glyph` for a sidebar item: filled in the accent while it's selected."""
    return Glyph(glyph.name, glyph.weight, glyph.color, fill_selected=True)
