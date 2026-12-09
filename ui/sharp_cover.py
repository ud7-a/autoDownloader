"""Covers at their best for the Downloader tab (the week board, the carousel,
the anime's poster).

A cover is resampled once, with Lanczos (Pillow), straight from the file to the
exact pixels it fills on the screen it is on: its size times that screen's
scale (1.25 on a 125% display, 1.0 on the other). Then it is drawn 1:1 on whole
pixels, so nothing resamples it again. Covers the sites only have small get a
light sharpening after enlarging. ui/styles.rounded_pixmap renders at the
densest screen's scale and lets the painter shrink it, which is cheap but soft;
the other tabs keep it.
"""

import os

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QImage, QPainter, QPainterPath, QPixmap

_CACHE = {}
_CACHE_MAX = 160
SHARPEN_FROM = 1.15                    # enlarged by more than this: sharpen a little


def _cache_put(key, pix):
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = pix


def device_size(w, h, dpr):
    return max(1, round(w * dpr)), max(1, round(h * dpr))


def _resampled(path, pw, ph):
    """The image cropped to pw:ph and resampled to pw x ph, as a QImage."""
    try:
        from PIL import Image, ImageFilter, ImageOps
        with Image.open(path) as src:
            img = ImageOps.exif_transpose(src).convert("RGBA")
        grow = max(pw / img.width, ph / img.height)
        img = ImageOps.fit(img, (pw, ph), Image.Resampling.LANCZOS, centering=(0.5, 0.5))
        if grow > SHARPEN_FROM:
            img = img.filter(ImageFilter.UnsharpMask(radius=1.0, percent=45, threshold=2))
        data = img.tobytes("raw", "RGBA")
        return QImage(data, pw, ph, 4 * pw, QImage.Format.Format_RGBA8888).copy()
    except Exception:
        pass                           # no Pillow, or a file it can't read: Qt's own
    image = QImage(path)
    if image.isNull():
        return None
    image = image.scaled(pw, ph, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                         Qt.TransformationMode.SmoothTransformation)
    return image.copy((image.width() - pw) // 2, (image.height() - ph) // 2, pw, ph)


def sharp_cover(path, w, h, radius, dpr):
    """`path` as a w x h (logical) rounded cover for a screen of scale `dpr`, or
    None if it can't be read. Cached."""
    try:
        key = (path, os.path.getmtime(path), round(w, 3), round(h, 3), round(radius, 3), round(dpr, 3))
    except OSError:
        return None
    cached = _CACHE.get(key)
    if cached is not None:
        return cached
    pw, ph = device_size(w, h, dpr)
    image = _resampled(path, pw, ph)
    if image is None or image.isNull():
        return None
    out = QImage(pw, ph, QImage.Format.Format_ARGB32_Premultiplied)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, pw, ph), radius * dpr, radius * dpr)
    p.setClipPath(clip)
    p.drawImage(0, 0, image)
    p.end()
    pix = QPixmap.fromImage(out)
    pix.setDevicePixelRatio(dpr)
    _cache_put(key, pix)
    return pix


def placeholder(w, h, radius, dpr):
    """The no-cover tile (ui/styles.placeholder_poster) at this screen's pixels."""
    key = ("placeholder", round(w, 3), round(h, 3), round(radius, 3), round(dpr, 3))
    cached = _CACHE.get(key)
    if cached is not None:
        return cached
    from PyQt6.QtGui import QColor
    from qfluentwidgets import FluentIcon as FIF
    pw, ph = device_size(w, h, dpr)
    pix = QPixmap(pw, ph)
    pix.setDevicePixelRatio(dpr)
    pix.fill(Qt.GlobalColor.transparent)
    lw, lh = pw / dpr, ph / dpr
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, lw, lh), radius, radius)
    p.fillPath(path, QColor("#1e1e1e"))
    side = max(12, round(min(lw, lh) * 0.36))
    # Drawn at this picture's scale. QIcon.pixmap(n) already multiplies n by the
    # app's scale, so asking for side * dpr made it 1.25x too big, off centre.
    from ui.theme import paint_icon
    paint_icon(p, FIF.VIDEO.icon(color=QColor("#5c5c5c")), (lw - side) / 2, (lh - side) / 2, side)
    p.end()
    _cache_put(key, pix)
    return pix


def cover_or_placeholder(path, w, h, radius, dpr):
    pix = sharp_cover(path, w, h, radius, dpr) if path and os.path.exists(path) else None
    return pix or placeholder(w, h, radius, dpr)


def crisp_point(painter, x, y):
    """(x, y) moved to the nearest whole pixel of the screen. On a 125% display
    a widget's own position can fall between pixels, so this goes through the
    painter's whole transform, not just the scale."""
    to_device = painter.deviceTransform()
    at = to_device.map(QPointF(x, y))
    back, ok = to_device.inverted()
    return back.map(QPointF(round(at.x()), round(at.y()))) if ok else QPointF(x, y)


def draw_crisp(painter, x, y, pix):
    """Draw `pix` 1:1 (it is made at the screen's scale) on whole pixels, with
    no filtering: nothing resamples it."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
    painter.drawPixmap(crisp_point(painter, x, y), pix)
    painter.restore()
