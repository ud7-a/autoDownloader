"""Late Show: the design tokens and the one stylesheet built from them.

Neutral black, ice-blue accent, date-led rows ("showtimes"). Every colour,
size and radius the prototype uses comes from here; widgets never hold a raw
hex value of their own.
"""

import os
import tempfile

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPainterPath, QPen, QPixmap

# ------------------------------------------------------------------ colour

C = {
    # Surfaces, darkest to lightest: window, sidebar, then four elevations.
    "ground": "#111111",
    "sidebar": "#181818",
    "s1": "#1c1c1c",          # rows, cards
    "s2": "#232323",          # inputs, row hover
    "s3": "#2c2c2c",          # secondary buttons, selected nav
    "s4": "#363636",          # pressed, scrollbar handle
    # Text.
    "text": "#f0f0f0",
    "text2": "#b0b0b0",
    "text3": "#8c8c8c",
    # The one accent.
    "accent": "#9cc9f5",
    "accent_hover": "#bcdcfa",
    "on_accent": "#0b1622",
    # Status (what a show or a download is doing).
    "airing": "#6fcf9f",
    "coming": "#b6a2f2",
    "waiting": "#d9b46a",
    "finished": "#8c8c8c",
    "success": "#6fcf9f",
    "error": "#f08a8a",
}

RADIUS = {"row": 12, "control": 8, "small": 6, "tag": 4}
SPACE = {"xs": 4, "s": 8, "m": 12, "l": 16, "xl": 20, "xxl": 28, "page_x": 44, "page_top": 34}
SIZE = {"h1": 30, "h2": 16, "body": 14, "small": 13, "caption": 12, "date": 26,
        "control_h": 40, "button_h": 36, "nav_h": 40, "sidebar_w": 216, "page_max": 1180}

FONT_BODY = "Segoe UI Variable Text"
FONT_HEAD = "Segoe UI Variable Display"    # replaced by Archivo when its font file is there
FALLBACK = ["Segoe UI Variable", "Segoe UI"]    # when a named optical size isn't listed
HEAD_STRETCH = 112                          # Archivo's width axis, as on the canvas
_archivo = False


def load_fonts():
    """Archivo from late_show/fonts/ when present (the canvas's heading face);
    otherwise headings use Segoe UI Variable Display, which every Windows 11 has."""
    global FONT_HEAD, _archivo
    folder = os.path.join(os.path.dirname(__file__), "fonts")
    if os.path.isdir(folder):
        for name in os.listdir(folder):
            if name.lower().endswith((".ttf", ".otf")):
                fid = QFontDatabase.addApplicationFont(os.path.join(folder, name))
                families = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
                if any(f.lower().startswith("archivo") for f in families):
                    FONT_HEAD, _archivo = "Archivo", True


def head_font(px, weight=700):
    f = QFont()
    f.setFamilies([FONT_HEAD, *FALLBACK])
    f.setPixelSize(px)
    f.setWeight(QFont.Weight(weight))
    if _archivo and hasattr(f, "setVariableAxis"):
        try:
            from PyQt6.QtGui import QFont as _F
            f.setVariableAxis(_F.Tag("wdth"), HEAD_STRETCH)
        except Exception:
            pass
    return f


def body_font(px=SIZE["body"], weight=400):
    f = QFont()
    f.setFamilies([FONT_BODY, *FALLBACK])
    f.setPixelSize(px)
    f.setWeight(QFont.Weight(weight))
    return f


# ------------------------------------------------------------------ stylesheet

def _chevron(path, color):
    """A small down chevron for combo boxes (QSS needs an image file)."""
    dpr = 2
    pm = QPixmap(12 * dpr, 12 * dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(color), 1.6 * dpr, cap=Qt.PenCapStyle.RoundCap, join=Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    line = QPainterPath(QPointF(3 * dpr, 4.5 * dpr))
    line.lineTo(6 * dpr, 7.5 * dpr)
    line.lineTo(9 * dpr, 4.5 * dpr)
    p.drawPath(line)
    p.end()
    pm.setDevicePixelRatio(dpr)
    pm.save(path)


def stylesheet():
    folder = os.path.join(tempfile.gettempdir(), "aed-late-show")
    os.makedirs(folder, exist_ok=True)
    chevron = os.path.join(folder, "chevron.png").replace("\\", "/")
    _chevron(chevron, C["text2"])
    r, s = RADIUS, SIZE
    return f"""
    QWidget {{ color: {C['text']}; }}
    QMainWindow, #ground {{ background: {C['ground']}; }}
    #sidebar {{ background: {C['sidebar']}; }}
    QScrollArea, QScrollArea > QWidget > QWidget, #page {{ background: transparent; border: 0; }}
    QLabel {{ background: transparent; }}
    QToolTip {{ background: {C['s3']}; color: {C['text']}; border: 0; padding: 6px 8px; }}

    QLineEdit, QSpinBox, QComboBox {{
        background: {C['s2']}; border: 2px solid transparent; border-radius: {r['control']}px;
        min-height: {s['control_h'] - 4}px; padding: 0 12px;
        selection-background-color: {C['accent']}; selection-color: {C['on_accent']};
    }}
    QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border-color: {C['accent']}; }}
    QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{ color: {C['text3']}; }}
    QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: 0; }}
    QComboBox::drop-down {{ border: 0; width: 32px; }}
    QComboBox::down-arrow {{ image: url("{chevron}"); width: 12px; height: 12px; }}
    QComboBox QAbstractItemView {{
        background: {C['s3']}; border: 0; border-radius: {r['control']}px; padding: 4px; outline: 0;
        selection-background-color: {C['s4']}; selection-color: {C['text']};
    }}

    QPushButton {{
        border: 0; border-radius: {r['control']}px; min-height: {s['button_h']}px; padding: 0 16px;
        background: {C['s3']}; color: {C['text']}; font-weight: 500;
    }}
    QPushButton:hover {{ background: {C['s4']}; }}
    QPushButton:focus {{ outline: 0; }}
    QPushButton:disabled {{ background: {C['s1']}; color: {C['text3']}; }}
    QPushButton[kind="primary"] {{ background: {C['accent']}; color: {C['on_accent']}; font-weight: 600; }}
    QPushButton[kind="primary"]:hover {{ background: {C['accent_hover']}; }}
    QPushButton[kind="primary"]:disabled {{ background: {C['s2']}; color: {C['text3']}; }}
    QPushButton[kind="ghost"] {{ background: transparent; color: {C['text2']}; }}
    QPushButton[kind="ghost"]:hover {{ background: {C['s2']}; color: {C['text']}; }}
    QPushButton[kind="tab"] {{ background: transparent; color: {C['text2']}; min-height: 34px; padding: 0 14px; }}
    QPushButton[kind="tab"]:hover {{ background: {C['s2']}; }}
    QPushButton[kind="tab"]:checked {{ background: {C['s3']}; color: {C['text']}; }}
    QPushButton[kind="nav"] {{
        background: transparent; color: {C['text2']}; text-align: left; padding: 0 12px;
        min-height: {s['nav_h']}px; font-weight: 500;
    }}
    QPushButton[kind="nav"]:hover {{ background: {C['s2']}; color: {C['text']}; }}
    QPushButton[kind="nav"]:checked {{ background: {C['s3']}; color: {C['text']}; }}
    QPushButton[kind="danger"] {{ background: transparent; color: {C['error']}; }}
    QPushButton[kind="danger"]:hover {{ background: {C['s2']}; }}

    #row {{ background: {C['s1']}; border-radius: {r['row']}px; }}
    #row:hover {{ background: {C['s2']}; }}
    #panel {{ background: {C['s1']}; border-radius: {r['row']}px; }}

    QSlider::groove:horizontal {{ height: 4px; background: {C['s4']}; border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ background: {C['accent']}; border-radius: 2px; }}
    QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; background: {C['text']}; }}

    QProgressBar {{ background: {C['s3']}; border: 0; border-radius: 3px; max-height: 6px; min-height: 6px; }}
    QProgressBar::chunk {{ background: {C['accent']}; border-radius: 3px; }}

    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 4px 2px; }}
    QScrollBar::handle:vertical {{ background: {C['s4']}; border-radius: 3px; min-height: 40px; }}
    QScrollBar::handle:vertical:hover {{ background: {C['text3']}; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; background: none; }}
    """


def placeholder(w, h, radius=RADIUS["small"]):
    """A cover-shaped placeholder: a flat tile with a small frame mark."""
    dpr = 2
    pm = QPixmap(int(w * dpr), int(h * dpr))
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(dpr, dpr)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
    p.fillPath(path, QColor(C["s3"]))
    pen = QPen(QColor(C["text3"]), 1.4)
    p.setPen(pen)
    side = min(w, h) * 0.34
    box = QRectF((w - side) / 2, (h - side) / 2, side, side * 0.82)
    p.drawRoundedRect(box, 2, 2)
    p.drawLine(QPointF(box.left(), box.top() + side * 0.24), QPointF(box.right(), box.top() + side * 0.24))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def rounded(path, w, h, radius=RADIUS["small"]):
    """The cover image at `path`, cropped to w x h with rounded corners, sharp
    on high-DPI screens; the placeholder when it can't be read."""
    from PyQt6.QtGui import QGuiApplication, QImage
    image = QImage(path) if path and os.path.exists(path) else QImage()
    if image.isNull():
        return placeholder(w, h, radius)
    screen = QGuiApplication.primaryScreen()
    dpr = max(2.0, screen.devicePixelRatio() if screen else 1.0)
    W, H = int(w * dpr), int(h * dpr)
    scaled = image.scaled(W, H, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                          Qt.TransformationMode.SmoothTransformation)
    x, y = (scaled.width() - W) // 2, (scaled.height() - H) // 2
    pm = QPixmap(W, H)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, W, H), radius * dpr, radius * dpr)
    p.setClipPath(clip)
    p.drawImage(0, 0, scaled, x, y, W, H)
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm
