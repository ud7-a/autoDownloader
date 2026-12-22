import os
from PyQt6.QtCore import Qt, QRectF
from PyQt6.QtGui import QPixmap, QPainter, QPen, QColor, QPainterPath
from utils.config import APP_DIR
from ui import icons


_ROUNDED_CACHE = {}
_ROUNDED_CACHE_MAX = 240


def render_scale():
    """Pixels per logical pixel to render posters at: the densest attached screen.

    Posters used to be drawn at exactly their logical size, so on a 125% display
    Windows stretched a 56x84 Watchlist poster to 70x105 and every one looked soft
    next to the crisp text beside it. Rendering at the densest screen's ratio keeps
    them sharp there, and Qt scales down cleanly on any less dense monitor.
    """
    try:
        from PyQt6.QtGui import QGuiApplication
        screens = QGuiApplication.screens() if QGuiApplication.instance() else []
        ratio = max((s.devicePixelRatio() for s in screens), default=1.0)
    except Exception:
        ratio = 1.0
    return min(max(ratio, 1.0), 3.0)


def placeholder_poster(w, h, radius=6):
    """A poster not loaded (yet): a dark rounded tile with a muted video icon,
    drawn at render_scale() like the real ones. It was a film emoji, drawn
    differently by every Windows version and the one emoji left in the app."""
    key = ("placeholder", w, h, radius, render_scale())
    cached = _ROUNDED_CACHE.get(key)
    if cached is not None:
        return cached
    scale = render_scale()
    pix = QPixmap(round(w * scale), round(h * scale))
    pix.setDevicePixelRatio(scale)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
    p.fillPath(path, QColor("#1e1e1e"))
    side = max(12, round(min(w, h) * 0.36))
    # Drawn at this picture's scale: QIcon.pixmap() made it at the app's, shrunk here.
    from ui.theme import paint_icon
    paint_icon(p, icons.Regular.PLAYER.at(1).icon(color=QColor("#5c5c5c")), (w - side) / 2, (h - side) / 2, side)
    p.end()
    if len(_ROUNDED_CACHE) >= _ROUNDED_CACHE_MAX:
        _ROUNDED_CACHE.pop(next(iter(_ROUNDED_CACHE)))
    _ROUNDED_CACHE[key] = pix
    return pix


def whole_pixmap(path, w, h, radius=6):
    """The whole picture in w x h with rounded corners, nothing cut off: AniList
    gives a wide picture for some coming seasons, and cropped to a poster only
    its middle was left. What it doesn't cover is the picture itself, blurred
    and dimmed. None when it can't be loaded."""
    from PyQt6.QtGui import QImage, QImageReader
    from ui.watchlist_tab import _saved_covers
    scale = render_scale()
    image = _saved_covers.get(path) if path else None
    key = None
    if image is None and path and os.path.isfile(path):
        key = ("whole", path, os.path.getmtime(path), w, h, radius, scale)
        if key in _ROUNDED_CACHE:
            return _ROUNDED_CACHE[key]
    if image is None:
        if not path or not os.path.isfile(path):
            return None
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        image = reader.read()
    if image.isNull():
        return None
    pw, ph = round(w * scale), round(h * scale)
    smooth = Qt.TransformationMode.SmoothTransformation
    fitted = image.scaled(pw, ph, Qt.AspectRatioMode.KeepAspectRatio, smooth)
    if fitted.width() >= pw * .97 and fitted.height() >= ph * .97:
        # A poster, all but: stretched by the odd pixels, not edged with a line of blur.
        fitted = image.scaled(pw, ph, Qt.AspectRatioMode.IgnoreAspectRatio, smooth)
    canvas = QImage(pw, ph, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(QColor("#1e1e1e"))
    p = QPainter(canvas)
    if fitted.width() < pw or fitted.height() < ph:
        # Shrunk to a few pixels and drawn large: a blur, for next to nothing.
        tiny = image.scaled(8, 12, Qt.AspectRatioMode.IgnoreAspectRatio, smooth)
        p.drawImage(0, 0, tiny.scaled(pw // 4 or 1, ph // 4 or 1, Qt.AspectRatioMode.IgnoreAspectRatio, smooth)
                    .scaled(pw, ph, Qt.AspectRatioMode.IgnoreAspectRatio, smooth))
        p.fillRect(canvas.rect(), QColor(20, 20, 20, 130))
    p.drawImage((pw - fitted.width()) // 2, (ph - fitted.height()) // 2, fitted)
    p.end()
    out = rounded_from_image(canvas, w, h, radius)
    if key is not None:
        if len(_ROUNDED_CACHE) >= _ROUNDED_CACHE_MAX:
            _ROUNDED_CACHE.pop(next(iter(_ROUNDED_CACHE)))
        _ROUNDED_CACHE[key] = out
    return out


def rounded_pixmap(path, w, h, radius=6):
    """Load an image, center-crop to w×h, and clip to rounded corners.
    Returns a QPixmap, or None if the image can't be loaded.

    Posters are stored at full resolution, so decoding one at its native size just
    to shrink it to a thumbnail is most of the cost of drawing a results grid.
    QImageReader is asked for the scaled size up front, which lets the decoder do
    the downscaling itself, and rendered results are cached so re-showing a grid
    (a repeat search, a tab switch) costs nothing.
    """
    import math
    from PyQt6.QtCore import QSize
    from PyQt6.QtGui import QImageReader

    scale = render_scale()
    try:
        key = (path, os.path.getmtime(path), w, h, radius, scale)
    except OSError:
        return None
    cached = _ROUNDED_CACHE.get(key)
    if cached is not None:
        return cached

    reader = QImageReader(path)
    reader.setAutoTransform(True)
    size = reader.size()
    pw, ph = math.ceil(w * scale), math.ceil(h * scale)
    if size.isValid() and size.width() > 0 and size.height() > 0:
        # Cover-fit at the size actually drawn (device pixels). Only ever let the
        # decoder shrink: asking it to enlarge is a blunt resize, and
        # rounded_from_image does any enlarging smoothly anyway.
        factor = max(pw / size.width(), ph / size.height())
        if factor < 1:
            reader.setScaledSize(QSize(max(pw, int(math.ceil(size.width() * factor))),
                                       max(ph, int(math.ceil(size.height() * factor)))))
    image = reader.read()
    if image.isNull():
        return None
    out = rounded_from_image(image, w, h, radius)
    if out is None:
        return None

    if len(_ROUNDED_CACHE) >= _ROUNDED_CACHE_MAX:
        _ROUNDED_CACHE.pop(next(iter(_ROUNDED_CACHE)))
    _ROUNDED_CACHE[key] = out
    return out


def add_movie_badge(poster, font_px=12, padding="3px 8px", offset=8):
    """Pin a "Movie" tag to a poster label's top-left corner and return it.

    Design A (ui/theme.py): the accent the user picked, the text on it in
    ON_ACCENT, the app's font, sentence case; restyled when the accent changes.
    A child of the poster, so replacing the poster's pixmap later leaves it in
    place. Search cards and Watchlist cards both use this, sized to their poster.
    The font lives in the stylesheet on purpose: a placeholder poster carries its
    own font-size (34px for the glyph), which cascades to children and blew the
    badge up when it was set through setFont().
    """
    from PyQt6.QtWidgets import QLabel
    from ui import theme as t
    badge = QLabel("Movie", poster)
    radius = 6 if font_px >= 11 else 4
    t.styled(badge, lambda: f"background-color: {t.ACCENT}; color: {t.ON_ACCENT}; "
                            f"border-radius: {radius}px; padding: {padding}; "
                            f"font-family: {t.css_family()}; font-size: {font_px}px; font-weight: 700;")
    badge.setToolTip("Movie")
    badge.adjustSize()
    badge.move(offset, offset)
    badge.raise_()
    return badge


def rounded_from_image(image, w, h, radius=6):
    """Centre-crop an ALREADY LOADED image to w×h and clip it to rounded corners.

    The point of taking an image rather than a path: rounded_pixmap() opens the file
    and decodes it, and doing that on the GUI thread is what froze the window. The
    captured stack was always the same -- set_cover -> rounded_pixmap ->
    QImageReader.size() -- blocking for up to 16 s while a worker thread was busy
    writing those very files (Windows makes a first read of a freshly written file
    expensive, virus scanning included). Whoever already holds the decoded image can
    hand it straight here and the GUI thread only paints.
    """
    if image is None or image.isNull():
        return None
    # Cover-fit before cropping. This used to crop straight away, which is only
    # right when the caller had already scaled the image to fit -- rounded_pixmap
    # does, but a QImage handed over directly often has not: a 164x200 search cover
    # shown as a 56x84 Watchlist poster came out as a zoomed-in slice of its middle,
    # and so did a 375x500 animerco cover on a 164x200 search card.
    #
    # Everything below works in device pixels (w, h times render_scale()), and the
    # result is tagged with that ratio so it still lays out at w x h. See
    # render_scale() for why drawing at the logical size looked soft.
    import math
    scale = render_scale()
    pw, ph = math.ceil(w * scale), math.ceil(h * scale)
    iw, ih = image.width(), image.height()
    factor = max(pw / iw, ph / ih)
    sw, sh = max(pw, math.ceil(iw * factor)), max(ph, math.ceil(ih * factor))
    if (sw, sh) != (iw, ih):
        image = image.scaled(sw, sh, Qt.AspectRatioMode.IgnoreAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    x = max(0, (image.width() - pw) // 2)
    y = max(0, (image.height() - ph) // 2)
    image = image.copy(x, y, pw, ph)

    out = QPixmap(pw, ph)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, pw, ph), radius * scale, radius * scale)
    p.setClipPath(clip)
    p.drawImage(0, 0, image)
    p.end()
    out.setDevicePixelRatio(scale)
    return out


def apply_danger_style(btn):
    """Force the red destructive theme on a qfluentwidgets button.

    qfluentwidgets buttons carry their own stylesheet that overrides the app-wide
    #Danger QSS by objectName, so a plain setObjectName('Danger') stays grey.
    setCustomStyleSheet applies a high-priority per-widget override that wins.
    """
    from qfluentwidgets import setCustomStyleSheet
    cls = type(btn).__name__  # e.g. "PushButton" / "ToolButton"
    qss = f"""
    {cls} {{
        background-color: #ff4d4d; color: #ffffff;
        border: 1px solid #ff4d4d; border-radius: 6px; font-weight: bold;
    }}
    {cls}:hover {{ background-color: #ff6666; border: 1px solid #ff6666; color: #ffffff; }}
    {cls}:pressed {{ background-color: #d93838; border: 1px solid #d93838; }}
    {cls}:disabled {{
        background-color: rgba(255, 77, 77, 0.2); color: rgba(255, 255, 255, 0.3);
        border: 1px solid rgba(255, 77, 77, 0.2);
    }}
    """
    setCustomStyleSheet(btn, qss, qss)


def show_undo(parent, text, on_undo, seconds=8):
    """A notice with an Undo button, for deletions that are easy to regret.

    Undo runs at most once, and the notice closes the moment it is used. After
    `seconds` it goes away and the deletion simply stands.
    """
    from qfluentwidgets import InfoBar, InfoBarPosition, PushButton
    bar = InfoBar.info(title="", content=text, isClosable=True,
                       position=InfoBarPosition.BOTTOM, duration=seconds * 1000,
                       parent=parent)
    btn = PushButton("Undo")
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    used = {"done": False}

    def undo():
        if used["done"]:
            return
        used["done"] = True
        try:
            on_undo()
        finally:
            bar.close()

    btn.clicked.connect(undo)
    bar.addWidget(btn)
    return bar


def generate_ui_icons():
    os.makedirs(APP_DIR, exist_ok=True)
    check_path = os.path.join(APP_DIR, "ui_check.png")
    arrow_path = os.path.join(APP_DIR, "ui_arrow.png")

    if not os.path.exists(check_path):
        pix = QPixmap(16, 16)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("black"))
        pen.setWidth(2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawLine(3, 8, 7, 12)
        painter.drawLine(7, 12, 13, 4)
        painter.end()
        pix.save(check_path, "PNG")

    if not os.path.exists(arrow_path):
        pix = QPixmap(16, 16)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#aaaaaa"))
        pen.setWidth(2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawLine(4, 6, 8, 10)
        painter.drawLine(8, 10, 12, 6)
        painter.end()
        pix.save(arrow_path, "PNG")

    return check_path.replace("\\", "/"), arrow_path.replace("\\", "/")

WIN11_QSS = """
/* 1. Safely style text without poisoning the ComboBox containers */
QLabel { background: transparent; color: #ffffff; font-family: "Segoe UI Variable", "Segoe UI", sans-serif; font-size: 14px; }
/* Headings. The rule above sets every label's size, which overrode the 20 pt
   font each tab gave its title (and qfluentwidgets' own heading labels): page
   titles came out 14 px, smaller than their own section headings. */
QLabel#PageTitle { font-size: 26px; font-weight: 600; }
SubtitleLabel { font-size: 20px; font-weight: 600; }
TitleLabel { font-size: 28px; font-weight: 600; }


/* 3. Your custom volume controls */
QPushButton#MuteButton { background-color: transparent; border: none; font-size: 20px; padding: 0px; color: #ffffff; }
QPushButton#MuteButton:hover { color: ACCENT_COLOR; }
QLineEdit#VolumeText { background-color: transparent; border: none; border-radius: 4px; padding: 0px 4px; color: #aaaaaa; font-weight: bold; font-size: 14px; }
QLineEdit#VolumeText:hover { background-color: #2b2b2b; color: #ffffff; }
QLineEdit#VolumeText:focus { background-color: #1e1e1e; border: 1px solid ACCENT_COLOR; color: ACCENT_COLOR; }

/* 4. Your Checkboxes */
QCheckBox { spacing: 10px; color: #ffffff; font-weight: 400; font-family: "Segoe UI Variable", "Segoe UI", sans-serif; font-size: 14px; }
QCheckBox::indicator { width: 18px; height: 18px; border-radius: 4px; border: 1px solid #888888; background-color: rgba(255, 255, 255, 0.05); }
QCheckBox::indicator:hover { border: 1px solid #aaaaaa; background-color: rgba(255, 255, 255, 0.1); }
QCheckBox::indicator:checked { background-color: ACCENT_COLOR; border: 1px solid ACCENT_COLOR; image: url("ICON_CHECK"); }

/* 5. Your History Tab Tables */
QTableWidget { background-color: #202020; color: #ffffff; border: 1px solid #333333; gridline-color: #333333; border-radius: 6px; font-family: "Segoe UI Variable", "Segoe UI", sans-serif; font-size: 14px; }
QHeaderView::section { background-color: #2b2b2b; color: #aaaaaa; padding: 8px; border: none; border-bottom: 1px solid #444444; border-right: 1px solid #333333; font-weight: bold; }
QTableWidget::item { padding: 5px; border-bottom: 1px solid #2b2b2b; }

/* 6. Profile Manager Path Tabs */
QTabWidget#PathTabs::pane { border: none; background-color: transparent; margin-top: 5px; }
QTabBar#PathTabBar::tab { background: rgba(255, 255, 255, 0.05); color: #aaaaaa; padding: 6px 12px; margin-right: 6px; border-radius: 6px; font-size: 13px; font-weight: bold; border: 1px solid rgba(255, 255, 255, 0.05); }
QTabBar#PathTabBar::tab:selected { background: rgba(255, 255, 255, 0.15); color: #ffffff; border: 1px solid rgba(255, 255, 255, 0.2); }
QTabBar#PathTabBar::tab:hover:!selected { background: rgba(255, 255, 255, 0.1); color: #ffffff; }

QPushButton#TabDots { background-color: transparent; color: #aaaaaa; border: none; font-size: 16px; font-weight: bold; padding: 0px; margin: 0px; margin-left: 5px; }
QPushButton#TabDots:hover { color: #ffffff; background-color: rgba(255, 255, 255, 0.1); border-radius: 4px; }
QPushButton#TabDotsSelected { background-color: transparent; color: #ffffff; border: none; font-weight: bold; padding: 0px; margin: 0px; font-size: 16px; margin-left: 5px; }

QFrame#Card { background-color: rgba(255, 255, 255, 0.04); border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 8px; }


/* WinUI 3 Premium Critical Destructive Buttons */
#Danger {
    background-color: #ff4d4d; /* Premium Vibrant WinUI 3 Destructive Red */
    color: #ffffff;
    border: 1px solid #ff4d4d;
    border-radius: 6px;
    font-weight: bold;
}
#Danger:hover {
    background-color: #ff6666; /* Vibrant hover red */
    border: 1px solid #ff6666;
    color: #ffffff;
}
#Danger:pressed {
    background-color: #d93838; /* Pressed deep red */
    border: 1px solid #d93838;
    color: rgba(255, 255, 255, 0.9);
}
#Danger:disabled {
    background-color: rgba(255, 77, 77, 0.2);
    color: rgba(255, 255, 255, 0.3);
    border: 1px solid rgba(255, 77, 77, 0.2);
}

#DeleteStep { background-color: transparent; color: #ff5c5c; border: none; font-size: 18px; font-weight: bold; border-radius: 6px; padding: 0px; }
#DeleteStep:hover { background-color: rgba(255, 92, 92, 0.15); }

/* 8. Text Input Fields */
QLineEdit { background-color: #2b2b2b; border: 1px solid #444444; border-bottom: 2px solid #888888; border-radius: 5px; padding: 8px; color: white; font-family: "Segoe UI Variable", "Segoe UI", sans-serif; font-size: 14px; }
QLineEdit:focus { background-color: #1e1e1e; border: 1px solid ACCENT_COLOR; border-bottom: 2px solid ACCENT_COLOR; }

/* 9. Progress Bars */
QProgressBar { border: 1px solid #444444; border-radius: 4px; background-color: #2b2b2b; text-align: center; color: transparent; height: 6px; }
QProgressBar::chunk { background-color: ACCENT_COLOR; border-radius: 3px; }

/* 10. Scrollbars - Set to transparent so they don't break Fluent's Dark Mode background */
QScrollArea#StepScroll, QWidget#StepScrollContent { border: none; background-color: transparent; }
QScrollBar:vertical { border: none; background: transparent; width: 10px; margin: 0px; }
QScrollBar::handle:vertical { background: #555555; min-height: 20px; border-radius: 5px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { border: none; background: none; }
QScrollBar:horizontal { border: none; background: transparent; height: 10px; margin: 0px; }
QScrollBar::handle:horizontal { background: #555555; min-width: 20px; border-radius: 5px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { border: none; background: none; }

/* 11. Custom Standard ComboBox */
QComboBox { background-color: #2b2b2b; border: 1px solid #444444; border-bottom: 2px solid #888888; border-radius: 5px; padding: 8px 12px; min-height: 20px; color: #ffffff; font-family: "Segoe UI Variable", "Segoe UI", sans-serif; font-size: 14px; }
QComboBox:hover { background-color: #333333; }
QComboBox:on { border-bottom: 2px solid ACCENT_COLOR; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: top right; width: 30px; border-left: 1px solid #3a3a3a; }
QComboBox::down-arrow { image: url("ICON_ARROW"); width: 14px; height: 14px; }
QComboBox QAbstractItemView { background-color: #2c2c2c; border: 1px solid #444444; border-radius: 8px; outline: none; padding: 4px; }
QComboBox QAbstractItemView::item { background-color: transparent; padding: 8px 12px; border-radius: 4px; min-height: 24px; color: #ffffff; }
QComboBox QAbstractItemView::item:hover { background-color: #3a3a3a; }
QComboBox QAbstractItemView::item:selected { background-color: rgba(ACCENT_RGB, 0.16); color: #ffffff; }

/* 12. Pill Badges */
QLabel.BadgeSuccess { background: rgba(81, 207, 102, 0.15); color: #51cf66; border: 1px solid rgba(81, 207, 102, 0.3); border-radius: 10px; padding: 2px 8px; font-size: 11px; font-weight: bold; }
QLabel.BadgeWarning { background: rgba(243, 156, 18, 0.15); color: #f39c12; border: 1px solid rgba(243, 156, 18, 0.3); border-radius: 10px; padding: 2px 8px; font-size: 11px; font-weight: bold; }
QLabel.BadgeInfo { background: rgba(ACCENT_RGB, 0.15); color: ACCENT_COLOR; border: 1px solid rgba(ACCENT_RGB, 0.3); border-radius: 10px; padding: 2px 8px; font-size: 11px; font-weight: bold; }
QLabel.BadgeNeutral { background: rgba(255, 255, 255, 0.08); color: #aaaaaa; border: 1px solid rgba(255, 255, 255, 0.12); border-radius: 10px; padding: 2px 8px; font-size: 11px; font-weight: bold; }
"""


def app_qss(accent, check_icon, arrow_icon, font_family):
    """WIN11_QSS for the app, in the chosen accent (it was Windows' blue,
    #4cc2ff, whatever the accent) and the design's font."""
    c = QColor(accent)
    return (WIN11_QSS.replace("ICON_CHECK", check_icon).replace("ICON_ARROW", arrow_icon)
            .replace("ACCENT_COLOR", c.name()).replace("ACCENT_RGB", f"{c.red()}, {c.green()}, {c.blue()}")
            .replace('"Segoe UI Variable", "Segoe UI", sans-serif', font_family))