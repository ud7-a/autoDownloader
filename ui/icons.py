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


ACCENT = "accent"       # a Glyph's colour that follows Settings > Appearance when painted


def _default_color():
    from ui import theme as t
    return t.TEXT if isDarkTheme() else "#1b1b1b"


def _resolve(color):
    """A Glyph colour as a name: ACCENT is the accent as it is now."""
    if color == ACCENT:
        from ui import theme as t
        return t.ACCENT
    return QColor(color).name()


class Glyph(FluentIconBase):
    """A Phosphor icon by name ("heart", "stack"...), Bold unless `weight` says
    "regular" (next to text) or "fill" (selected, followed). `color` fixes its
    colour (ACCENT follows the accent); otherwise it is the text's. With
    `fill_selected`, it is drawn filled in the accent while the sidebar item it
    sits in is selected (NavigationPushButton.isSelected). `optical` is how much
    bigger than its box it is drawn: OPTICAL where it stands in for a 16 px
    Fluent icon in a button, 1 where its box is a drawn area of its own (an
    empty page's 40 px icon, a placeholder) that it mustn't spill out of."""

    def __init__(self, name, weight="bold", color=None, fill_selected=False, optical=OPTICAL):
        self.name, self.weight, self.color = name, weight, color
        self.fill_selected, self.optical = fill_selected, optical

    def __repr__(self):
        return f"Glyph({self.name!r}, {self.weight!r})"

    def _key(self):
        return self.name, self.weight, self.color, self.optical

    def __eq__(self, other):
        return isinstance(other, Glyph) and self._key() == other._key()

    def __hash__(self):
        return hash(self._key())

    def _with(self, **changes):
        kw = dict(name=self.name, weight=self.weight, color=self.color,
                  fill_selected=self.fill_selected, optical=self.optical)
        kw.update(changes)
        return Glyph(**kw)

    def path(self, theme=Theme.AUTO, weight=None):
        folder = _folder()
        weight = weight or self.weight
        path = os.path.join(folder, f"{self.name}-{weight}.svg")
        if weight != "bold" and not os.path.exists(path):
            path = os.path.join(folder, f"{self.name}-bold.svg")      # none in that weight: the Bold
        return path

    def filled(self, color=None):
        return self._with(weight="fill", color=color if color is not None else self.color, fill_selected=False)

    def colored_as(self, color):
        return self._with(color=color)

    def at(self, optical):
        """This glyph drawn `optical` times its box (1: exactly its box)."""
        return self._with(optical=optical)

    def render(self, painter, rect, theme=Theme.AUTO, indexes=None, **attributes):
        device = painter.device()
        if self.fill_selected and getattr(device, "isSelected", False):
            from ui import theme as t
            paint_glyph(painter, rect, self.path(weight="fill"), t.ACCENT, self.optical)
            return
        color = attributes.get("fill") or (_resolve(self.color) if self.color else _default_color())
        paint_glyph(painter, rect, self.path(), color, self.optical)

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
        color = self.color if self.color is not None else self.glyph.color
        paint_glyph(painter, rect, self.glyph.path(),
                    _resolve(color) if color is not None else _default_color(), self.glyph.optical)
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


# The app's icons by what they're for, Bold: icon-only buttons and the sidebar
# (whose items fill in the accent when selected, nav()).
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
FOLDER = Glyph("folder")
LIST = Glyph("list-bullets")
DELETE = Glyph("trash")
VOLUME = Glyph("speaker-high")
MUTE = Glyph("speaker-slash")
BACK = Glyph("arrow-left")
FORWARD = Glyph("arrow-right")
PLAY = Glyph("play")
PAUSE = Glyph("pause")
CHANGE = Glyph("change")             # the app's own, in Phosphor's Bold: two arrows trading places
CLOSE = Glyph("x")
CHECK = Glyph("check")


class Regular:
    """Regular weight: the icons next to text (buttons, menus) and the large
    ones of empty pages and What's new."""
    ADD = Glyph("plus", "regular")
    BELL = Glyph("bell", "regular")
    BRUSH = Glyph("paint-brush", "regular")
    CHECK = Glyph("check", "regular")
    CHECK_CIRCLE = Glyph("check-circle", "regular")
    CLEAN = Glyph("broom", "regular")
    CLOCK = Glyph("clock", "regular")
    CLOSE = Glyph("x", "regular")
    COPY = Glyph("copy", "regular")
    DELETE = Glyph("trash", "regular")
    DOWNLOAD = Glyph("download-simple", "regular")
    EDIT = Glyph("pencil-simple", "regular")
    EXPAND = Glyph("caret-down", "regular")
    COLLAPSE = Glyph("caret-up", "regular")
    EXPANDABLE = Glyph("caret-right", "regular")
    FASTER = Glyph("gauge", "regular")
    FIX = Glyph("wrench", "regular")
    FOLDER = Glyph("folder", "regular")
    FORWARD = Glyph("arrow-right", "regular")
    BACK = Glyph("arrow-left", "regular")
    UP = Glyph("arrow-up", "regular")
    DOWN = Glyph("arrow-down", "regular")
    HEART = Glyph("heart", "regular")
    HISTORY = Glyph("clock-counter-clockwise", "regular")
    INFO = Glyph("info", "regular")
    LIBRARY = Glyph("stack", "regular")
    LINK = Glyph("link", "regular")
    LIST = Glyph("list-bullets", "regular")
    LOOK = Glyph("palette", "regular")
    MORE = Glyph("dots-three", "regular")
    NEWS = Glyph("megaphone-simple", "regular")
    NONE = Glyph("minus", "regular")
    ORDER = Glyph("list-numbers", "regular")
    PAUSE = Glyph("pause", "regular")
    PIN = Glyph("push-pin", "regular")
    PLAY = Glyph("play", "regular")
    PLAY_CIRCLE = Glyph("play-circle", "regular")
    PLAYER = Glyph("monitor-play", "regular")
    REFRESH = Glyph("arrows-clockwise", "regular")
    REMOVE = Glyph("minus-circle", "regular")
    RESET = Glyph("arrow-counter-clockwise", "regular")
    SEARCH = Glyph("magnifying-glass", "regular")
    SETTINGS = Glyph("gear-six", "regular")
    SHARE = Glyph("share-network", "regular")
    SKIP = Glyph("skip-forward", "regular")
    SKIP_OPENING = Glyph("fast-forward", "regular")
    STOP = Glyph("x-circle", "regular")
    SUBTITLES = Glyph("text-aa", "regular")
    TAG = Glyph("tag", "regular")
    TIMING = Glyph("arrows-horizontal", "regular")
    TORRENT = Glyph("cloud-arrow-down", "regular")
    UNPIN = Glyph("push-pin-slash", "regular")
    UPDATE = Glyph("arrow-clockwise", "regular")
    WEBSITE = Glyph("globe", "regular")


def nav(glyph):
    """`glyph` for a sidebar item: filled in the accent while it's selected."""
    return glyph._with(fill_selected=True)