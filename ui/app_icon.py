"""The app's icon (window, taskbar, tray) in the user's own colours.

The artwork is assets/app_icon.svg and, for 32 px and under, its simpler
assets/app_icon_small.svg (thicker tray, bigger tile). Both are drawn in the
default colours; the play mark follows the accent and the tile follows the
page background the user picks in Settings > Appearance, and the icon is
redrawn whenever either changes.

The files Windows reads by itself (the .exe's icon, Start menu shortcuts)
can't change at run time: assets/app_icon.ico has the default colours.
"""
import os
import sys

from PyQt6.QtCore import QByteArray, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap

from ui import theme as t

SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
SMALL_MAX = 32               # up to here the small artwork

# The colours the SVGs are drawn in, and what each becomes.
_TILE_TOP, _TILE_BOTTOM = "#212127", "#131317"           # the default page #141414, lifted / kept
_ACC_TOP, _ACC, _ACC_BOTTOM = "#f9b8d2", "#f7a1c4", "#dc8faf"   # the default accent's ramp
_TRAY = "#eef0f4"
_RIM = 'stroke="#ffffff"'


def _assets():
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "assets")


_svg_cache = {}


def _artwork(small):
    name = "app_icon_small.svg" if small else "app_icon.svg"
    if name not in _svg_cache:
        with open(os.path.join(_assets(), name), encoding="utf-8") as f:
            _svg_cache[name] = f.read()
    return _svg_cache[name]


def _shift(color, dr, dg, db):
    c = QColor(color)
    return "#{:02x}{:02x}{:02x}".format(*(max(0, min(255, v + d)) for v, d in
                                          ((c.red(), dr), (c.green(), dg), (c.blue(), db))))


def colours(accent, ground):
    """{svg colour: colour to draw} for an accent and a page background. The
    defaults give the artwork's own colours back."""
    accent = QColor(accent).name() if QColor(accent).isValid() else t.DEFAULT_ACCENT
    ground = QColor(ground).name() if QColor(ground).isValid() else t.DEFAULT_GROUND
    light = t.is_light(ground)
    return {
        # The tile: the page colour, a little lighter at the top (as #141414 ->
        # #212127 / #131317, the artwork's).
        _TILE_TOP: _shift(ground, 13, 13, 19),
        _TILE_BOTTOM: _shift(ground, -1, -1, 3),
        # The play mark: the accent, lit a little at the top and shaded at the
        # bottom; the glow behind it is the accent too.
        _ACC_TOP: t.lift(accent, .24),
        _ACC: accent,
        _ACC_BOTTOM: t.blend(accent, "#1a0c14", .88),
        # The tray and the tile's edge: light on a dark page, dark on a light one.
        _TRAY: "#1b1d22" if light else _TRAY,
        _RIM: 'stroke="#000000"' if light else _RIM,
    }


def svg(accent, ground, small=False):
    """The icon's SVG in these colours."""
    text = _artwork(small)
    # Through placeholders: an accent may equal another colour in the artwork.
    swaps = colours(accent, ground)
    for i, old in enumerate(swaps):
        text = text.replace(old, f"@@{i}@@")
    for i, new in enumerate(swaps.values()):
        text = text.replace(f"@@{i}@@", new)
    return text


def image(px, accent, ground):
    """The icon as a px x px picture."""
    from PyQt6.QtSvg import QSvgRenderer
    img = QImage(px, px, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    QSvgRenderer(QByteArray(svg(accent, ground, px <= SMALL_MAX).encode())).render(p, QRectF(0, 0, px, px))
    p.end()
    return img


def icon(accent=None, ground=None):
    """The icon at every size Windows asks for, in the current colours."""
    accent, ground = accent or t.ACCENT, ground or t.GROUND
    out = QIcon()
    for px in SIZES:
        out.addPixmap(QPixmap.fromImage(image(px, accent, ground)))
    return out


APP_ID = "AutoEpisodesDownloader.App"
SANDBOX_APP_ID = "AutoEpisodesDownloader.Sandbox"


def app_id():
    """The Windows app ID: the sandbox gets its own, so its windows never group
    with the installed app's."""
    from utils import config
    return SANDBOX_APP_ID if getattr(config, "IS_ISOLATED", False) else APP_ID


def set_app_id():
    """Give this process its own Windows app ID. Without one Windows groups the
    window under the .exe (or python.exe) and the taskbar button shows that
    file's fixed icon; with one it shows the window's icon, which follows the
    user's colours. A taskbar pin made before this has to be pinned again."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id()) == 0
    except (AttributeError, OSError):
        return False


_installed = []


def _has_title_icon(w):
    return getattr(getattr(w, "titleBar", None), "iconLabel", None) is not None


def apply(app):
    """Give the app (every window, the tray) the icon in the current colours."""
    current = icon()
    app.setWindowIcon(current)
    # qfluentwidgets' title bars draw the icon only when it is set on their
    # window itself (windowIconChanged), not on the app.
    for w in app.topLevelWidgets():
        if _has_title_icon(w):
            w.setWindowIcon(current)


def dress(window):
    """Show the icon in a qfluentwidgets window's own title bar."""
    from PyQt6.QtWidgets import QApplication
    if _has_title_icon(window):
        window.setWindowIcon(QApplication.windowIcon())


def install(app):
    """apply() now and after every accent or background change."""
    apply(app)
    if not _installed:
        _installed.append(app)
        t.on_change(lambda: apply(app))
