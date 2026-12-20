"""The Downloader's anime picker: a carousel of covers (design D of
.taste-skill/selector). The chosen anime's cover is big in the middle, two on
each side get smaller and fainter. Click any cover to go straight to it, scroll
one notch per anime, or use Left/Right, Home and End. A move takes 170 ms, and a
new one starts from wherever the last one is, so moving quickly never waits.
The cover that comes into view at an end slides in from outside, and the one
that leaves slides out.

The move is drawn at the screen's refresh rate (ui/smooth_scroll's rate, 165 or
300 Hz here), from the time elapsed: Qt's own animations tick at a fixed ~60 Hz,
which judders on those screens. settled() says a move has ended, so the
Downloader loads the anime then, not in the middle of the move.

It only shows and picks: picked(index) says which one the user chose, and the
Downloader's own list (combo_site) stays the source of truth.
"""

import math
import os
import time

from PyQt6.QtCore import QEasingCurve, QElapsedTimer, QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QSizePolicy, QWidget

from ui import theme as t

COVER_W, COVER_H = 112, 158            # the chosen anime's cover
RADIUS = 14
ARROW = 34                             # the previous / next buttons
MOVE_MS = 170                          # a new move starts at once, so this never slows you
WHEEL_STEP = 120                       # angle delta per anime: one mouse notch
WHEEL_RESET = 0.4                      # s of no scrolling that drops a half-notch left over
# Per step away from the middle: how far out, how big, how bright. Past the last
# step a cover fades out; with five anime or fewer it fades where the ring wraps.
OFFSETS = (0, 98, 172, 250)
SCALES = (1.0, 0.72, 0.54, 0.42)
OPACITY = (1.0, 0.62, 0.34, 0.0)


def _lerp(table, a):
    a = min(max(a, 0.0), len(table) - 1.0)
    i = int(a)
    if i >= len(table) - 1:
        return table[-1]
    f = a - i
    return table[i] + (table[i + 1] - table[i]) * f


def wrapped(d, n):
    """`d` steps from the middle, the short way round a ring of `n`."""
    if n <= 0:
        return d
    d = math.fmod(d, n)
    if d > n / 2:
        d -= n
    elif d <= -n / 2:
        d += n
    return d


class CoverCarousel(QWidget):
    picked = pyqtSignal(int)            # the user chose this index
    settled = pyqtSignal()              # a move ended: the carousel is still

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFixedSize(self.sizeHint())
        self.titles, self._paths = [], []
        self.current = 0
        self._pos = 0.0                 # where the ring is drawn; animates towards current
        self._hover = None              # index of the cover under the mouse, or "prev"/"next"
        self._wheel_sum, self._last_step = 0, 0.0
        self._keyboard_focus = False
        self._curve = QEasingCurve(QEasingCurve.Type.OutCubic)
        self._move = None               # (from, to, started ms) while moving
        self._clock = QElapsedTimer()
        self._clock.start()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._pix = {}                  # (index, scale, dpr) -> cover: no file check per frame

    def reach(self):
        """How many covers show on each side at rest: two with five anime or
        more, one with three or four (the ring's far side fades out where it
        wraps), none with two."""
        n = len(getattr(self, "titles", ())) or len(OFFSETS) + 1
        return 2 if n >= len(OFFSETS) + 1 else 1 if n >= 3 else 0

    def sizeHint(self):
        # As wide as the covers that show, so the arrows sit beside them: sized
        # for five, three anime left an empty cover's width inside each arrow.
        k = self.reach()
        side = OFFSETS[k] + COVER_W * SCALES[k] / 2
        return QSize(int(2 * side + 2 * (ARROW + 10)), COVER_H + 8)

    # ---- data

    def set_items(self, titles, covers):
        """`titles` in the Downloader's order; `covers`: an image path each ("" or
        missing: the placeholder). Covers are made when first drawn, at each
        size they rest at (ui/sharp_cover.py)."""
        paths = [c if c and os.path.exists(c) else "" for c in covers]
        if list(titles) == self.titles and paths == self._paths:
            return
        self.titles, self._paths = list(titles), paths
        self.setFixedSize(self.sizeHint())
        self._pix.clear()
        self.current = min(self.current, max(0, len(self.titles) - 1))
        self._stop()
        self._pos = float(self.current)
        self.update()

    def set_current(self, index, animate=True):
        """Show `index` in the middle (no picked signal)."""
        n = len(self.titles)
        if not n:
            return
        index %= n
        if index == self.current and not self.moving():
            self._pos = float(index)
            self.update()
            return
        target = self._pos + wrapped(index - self._pos, n)
        self.current = index
        if not animate or not self.isVisible():
            self._stop()
            self._pos = float(index)
            self.update()
            return
        self._move = (self._pos, target, self._clock.elapsed())
        if not self._timer.isActive():
            from ui.smooth_scroll import refresh_rate
            self._timer.start(max(1, int(1000 / refresh_rate())))
        self._tick()                                   # the first step now

    def step(self, by):
        if self.titles:
            self._pick((self.current + by) % len(self.titles))

    def _pick(self, index):
        if not self.titles:
            return
        changed = index != self.current
        self.set_current(index)
        if changed:
            self.picked.emit(index)

    def moving(self):
        return self._move is not None

    def _stop(self):
        """End a move where it is going. A move cut short (new items, a jump
        without animation) still says settled, so nothing waits on it forever."""
        was = self._move is not None
        self._move = None
        self._timer.stop()
        if was:
            self.settled.emit()

    def _tick(self):
        if self._move is None:
            self._timer.stop()
            return
        start, end, began = self._move
        progress = min(1.0, (self._clock.elapsed() - began) / MOVE_MS)
        self._pos = end if progress >= 1.0 else start + (end - start) * self._curve.valueForProgress(progress)
        self.update()
        if progress >= 1.0:
            self._stop()                               # says settled

    # ---- geometry

    def _layout(self):
        """[(index, a, rect, opacity)] drawn far to near."""
        n = len(self.titles)
        cx, cy = self.width() / 2, self.height() / 2
        out = []
        for i in range(n):
            base = wrapped(i - self._pos, n)
            # Five or more: a cover going round the ring is drawn on both sides
            # while it moves, sliding out past one end and in from beyond the
            # other (the last step, OFFSETS[3], is just outside, at no opacity).
            for d in ((base, base - n, base + n) if n >= len(OFFSETS) + 1 else (base,)):
                a = abs(d)
                opacity = _lerp(OPACITY, a)
                if n < len(OFFSETS) + 1 and n > 1 and a > n / 2 - 0.5:
                    opacity *= max(0.0, (n / 2 - a) / 0.5)   # four or fewer: fade where it wraps
                if opacity <= 0.01:
                    continue
                x = math.copysign(_lerp(OFFSETS, a), d)
                s = _lerp(SCALES, a)
                w, h = COVER_W * s, COVER_H * s
                out.append((i, a, QRectF(cx + x - w / 2, cy - h / 2, w, h), opacity))
        out.sort(key=lambda item: -item[1])
        return out

    def _arrow_rects(self):
        y = (self.height() - ARROW) / 2
        return (QRectF(0, y, ARROW, ARROW), QRectF(self.width() - ARROW, y, ARROW, ARROW))

    def _hit(self, pos):
        prev, nxt = self._arrow_rects()
        if prev.contains(pos):
            return "prev"
        if nxt.contains(pos):
            return "next"
        for i, _a, rect, _o in reversed(self._layout()):     # nearest first
            if rect.contains(pos):
                return i
        return None

    # ---- painting

    def _cover(self, i, scale):
        dpr = self.devicePixelRatioF()
        key = (i, scale, dpr)
        pix = self._pix.get(key)
        if pix is None:
            from ui.sharp_cover import cover_or_placeholder
            pix = cover_or_placeholder(self._paths[i], COVER_W * scale, COVER_H * scale, RADIUS * scale, dpr)
            self._pix[key] = pix
        return pix

    def _draw_cover(self, p, i, a, rect):
        """At rest a cover is drawn 1:1, made for its size and this screen; while
        moving, from the next size up, shrunk smoothly."""
        scale = rect.width() / COVER_W
        for rest in SCALES[:3]:
            if abs(scale - rest) < 1e-3:
                from ui.sharp_cover import draw_crisp
                draw_crisp(p, rect.x(), rect.y(), self._cover(i, rest))
                return
        bigger = min((s for s in SCALES[:3] if s >= scale), default=SCALES[0])
        pix = self._cover(i, bigger)
        p.drawPixmap(rect, pix, QRectF(pix.rect()))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        for i, a, rect, opacity in self._layout():
            p.setOpacity(opacity)
            self._draw_cover(p, i, a, rect)
            if i == self._hover and a > 0.5:
                p.setOpacity(min(1.0, opacity + 0.25))
                self._draw_cover(p, i, a, rect)
            if a < 0.5 and self.hasFocus() and self._keyboard_focus:
                p.setOpacity(1.0)
                p.setPen(QPen(QColor(t.ACCENT), 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                ring = rect.adjusted(-4, -4, 4, 4)
                p.drawRoundedRect(ring, RADIUS + 3, RADIUS + 3)
        p.setOpacity(1.0)
        if len(self.titles) > 1:
            for which, rect in zip(("prev", "next"), self._arrow_rects()):
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(t.RAISED2 if self._hover == which else t.RAISED))
                p.drawRoundedRect(rect, 10, 10)
                c = rect.center()
                sign = -1 if which == "prev" else 1
                path = QPainterPath(QPointF(c.x() - 2.5 * sign, c.y() - 5))
                path.lineTo(QPointF(c.x() + 2.5 * sign, c.y()))
                path.lineTo(QPointF(c.x() - 2.5 * sign, c.y() + 5))
                pen = QPen(QColor(t.TEXT), 1.8)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(path)
        p.end()

    # ---- input

    def mouseMoveEvent(self, event):
        hit = self._hit(event.position())
        if hit != self._hover:
            self._hover = hit
            self.setCursor(Qt.CursorShape.PointingHandCursor if hit is not None
                           else Qt.CursorShape.ArrowCursor)
            from ui import tooltips
            tooltips.hide_tip()                   # the next part's hint comes when the mouse rests
            self.update()
        super().mouseMoveEvent(event)

    def _tip(self, hit):
        """(hint, rect) for what the mouse is on: the arrows, or a cover other
        than the chosen one (the page's title already names that)."""
        prev, nxt = self._arrow_rects()
        if hit == "prev":
            return "Previous anime", prev
        if hit == "next":
            return "Next anime", nxt
        if isinstance(hit, int) and hit != self.current:
            rect = next((r for i, _a, r, _o in reversed(self._layout()) if i == hit), None)
            return self.titles[hit], rect
        return "", None

    def event(self, event):
        if event.type() == event.Type.ToolTip:
            # The app's Fluent tooltip above the cover or arrow under the mouse.
            from ui import tooltips
            text, rect = self._tip(self._hit(event.position() if hasattr(event, "position")
                                             else QPointF(event.pos())))
            tooltips.show_tip(self, text, rect)
            return True
        return super().event(event)

    def leaveEvent(self, event):
        self._hover = None
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        self._keyboard_focus = False
        from ui import tooltips
        tooltips.hide_tip()
        hit = self._hit(event.position())
        if hit == "prev":
            self.step(-1)
        elif hit == "next":
            self.step(1)
        elif isinstance(hit, int):
            self._pick(hit)                       # any cover in view: straight to it
        event.accept()

    def wheelEvent(self, event):
        delta = event.angleDelta()
        amount = delta.y() if abs(delta.y()) >= abs(delta.x()) else -delta.x()
        if not amount or len(self.titles) < 2:
            return super().wheelEvent(event)
        now = time.monotonic()
        if now - self._last_step > WHEEL_RESET:
            self._wheel_sum = 0                   # a new scroll: no leftover from the last
        self._wheel_sum += amount
        steps = int(self._wheel_sum / WHEEL_STEP)  # every notch counts, however fast
        if steps:
            self._wheel_sum -= steps * WHEEL_STEP
            self._last_step = now
            self.step(-steps)                     # down / away: the next anime
        event.accept()                            # the page doesn't scroll under the covers

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key.Key_Right, Qt.Key.Key_Left):
            self._keyboard_focus = True
            self.step(1 if key == Qt.Key.Key_Right else -1)
        elif key in (Qt.Key.Key_Home, Qt.Key.Key_End) and self.titles:
            self._keyboard_focus = True
            self._pick(0 if key == Qt.Key.Key_Home else len(self.titles) - 1)
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event):
        self._keyboard_focus = event.reason() in (Qt.FocusReason.TabFocusReason,
                                                  Qt.FocusReason.BacktabFocusReason)
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._keyboard_focus = False
        self.update()
        super().focusOutEvent(event)
