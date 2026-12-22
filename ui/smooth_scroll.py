"""Smooth scrolling at the monitor's refresh rate, everywhere in the app.

qfluentwidgets animates a scroll with a QPropertyAnimation, and Qt runs every
QPropertyAnimation on one fixed ~60 Hz clock (measured: 58 updates a second,
16 ms apart, Qt 6.11). On a 165 Hz screen each position then stays up for
about 3 refreshes, on a 300 Hz one for 5, before the page jumps 40-50 px: the
scrolling judders. Lists were worse: qfluentwidgets scrolls them from its own
60 fps timer, in fixed steps.

install() swaps that animation, for every SmoothScrollArea and list, for one
shared clock: a precise timer ticking at the fastest screen's refresh rate
(332 ticks a second measured at 3 ms) that sets each position from the time
elapsed -- same ease (OutCubic) and durations as before, so it feels the same,
only drawn as often as the screen shows a new frame. A frame that comes late
is caught up by time, never slowed down.
"""

import re

from PyQt6.QtCore import QElapsedTimer, QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QApplication, QWidget

MIN_RATE = 60          # Hz: a screen that reports less (or nothing) still gets 60
BAR_STRIP = 13         # px: qfluentwidgets' scroll bar, 12 wide, 1 from the edge


def pixel_step(dpr):
    """The smallest scroll step, in px, that is a whole number of screen pixels
    at `dpr` (1 at 100 %, 2 at 150 %, 4 at 125 % and 175 %). Qt copies the
    pixels already on screen only for such a step; any other step repaints the
    whole page. 1 when no step up to 8 px works (110 %, say)."""
    for n in range(1, 9):
        if abs(n * dpr - round(n * dpr)) < 1e-3:
            return n
    return 1


def refresh_rate():
    """The fastest connected screen's refresh rate, in Hz."""
    app = QApplication.instance()
    rates = [s.refreshRate() for s in (app.screens() if app else [])]
    return max([MIN_RATE] + [r for r in rates if r and r > 0])


class ScrollClock(QObject):
    """Runs every scroll animation from one timer at the screen's rate."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.clock = QElapsedTimer()
        self.clock.start()
        self.jobs = {}         # scroll bar -> (start, end, started ms, duration ms, curve, step px)

    def interval(self):
        return max(1, int(1000 / refresh_rate()))

    def start(self, bar, start, end, duration, curve):
        step = 1
        if getattr(bar, "_aed_fast", False) is True:    # a fast_page(): whole-pixel steps
            try:
                step = pixel_step(bar.devicePixelRatioF())
            except RuntimeError:
                pass
        self.jobs[bar] = (start, end, self.clock.elapsed(), max(1, int(duration)), curve, step)
        if not self.timer.isActive():
            self.timer.start(self.interval())
        self.tick()                                    # the first step now, not a tick later

    def stop(self, bar):
        self.jobs.pop(bar, None)

    def running(self, bar):
        return bar in self.jobs

    def tick(self):
        now = self.clock.elapsed()
        for bar, (start, end, began, duration, curve, step) in list(self.jobs.items()):
            progress = min(1.0, (now - began) / duration)
            if progress >= 1.0:
                value = end
            else:
                # Whole-pixel steps from where it started, so each move is a copy
                # of the pixels on screen (pixel_step), not a repaint of the page.
                # Never past `end` (the last step lands there).
                moved = (end - start) * curve.valueForProgress(progress)
                steps = round(moved / step)
                if abs(steps * step) > abs(end - start):
                    steps = int(moved / step)
                value = start + steps * step
            try:
                bar.val = value
            except RuntimeError:                       # the widget was deleted mid-scroll
                self.jobs.pop(bar, None)
                continue
            if progress >= 1.0:
                self.jobs.pop(bar, None)
        if not self.jobs:
            self.timer.stop()


_clock = None


def clock():
    global _clock
    if _clock is None:
        _clock = ScrollClock(QApplication.instance())
    return _clock


def install():
    """Route qfluentwidgets' smooth scrolling through the refresh-rate clock.
    Call once, after the QApplication exists and before any page is built."""
    from qfluentwidgets.components.widgets import scroll_bar as sb

    if getattr(sb.SmoothScrollBar, "_aed_clock", False):
        return
    bar_cls = sb.SmoothScrollBar

    def set_value(self, value, useAni=True):
        if value == self.value():
            return
        clock().stop(self)
        self.ani.stop()
        if not useAni:
            self.val = value
            return
        # qfluentwidgets' own durations: short moves take less time.
        distance = abs(value - self.value())
        duration = self.duration * distance / 70 if distance < 50 else self.duration
        clock().start(self, self.value(), value, duration, self.ani.easingCurve())

    def stopping(original):
        def handler(self, e):
            clock().stop(self)
            return original(self, e)
        return handler

    bar_cls.setValue = set_value
    bar_cls.mousePressEvent = stopping(bar_cls.mousePressEvent)
    bar_cls.mouseMoveEvent = stopping(bar_cls.mouseMoveEvent)
    bar_cls._aed_clock = True

    # Lists scrolled from qfluentwidgets' 60 fps step timer: the same animated
    # scroll bar as the scroll areas instead.
    delegate_init = sb.SmoothScrollDelegate.__init__

    def init(self, parent, useAni=False):
        delegate_init(self, parent, True)

    sb.SmoothScrollDelegate.__init__ = init


# --- pages that scroll by copying pixels -----------------------------------------
#
# Qt moves a scrolled page by copying what is already on screen and painting
# only the strip that comes into view -- but only when the moving widget is
# opaque and nothing overlaps it. Our pages were transparent (the window's
# colour showed through) and qfluentwidgets' scroll bar floats over their right
# edge, so every step repainted the whole page: ~9 ms on the Video Player tab,
# about 100 updates a second on a 300 Hz screen. fast_page() fixes both.

_CLEAR_STYLE = re.compile(r"(background(-color)?\s*:\s*transparent\s*;?)?", re.IGNORECASE)


def _shows_through(content, at):
    """True when nothing at `at` in `content` paints: no child there, or only
    bare layout containers (plain QWidgets, no fill, no style sheet but
    "background: transparent")."""
    child = content.childAt(at)
    while child is not None and child is not content:
        if (type(child) is not QWidget or child.autoFillBackground()
                or not _CLEAR_STYLE.fullmatch(child.styleSheet().strip())):
            return False
        child = child.parentWidget()
    return True


def color_behind(content):
    """The colour that shows through a scroll area's (transparent) content, as
    the window paints it: read where the content has no child of its own, a
    little inside the viewport (clear of the tab's rounded border). None when
    the samples disagree (a picture or gradient behind) or aren't solid."""
    viewport, window = content.parentWidget(), content.window()
    if viewport is None or window is None:
        return None
    w, h = viewport.width(), viewport.height()
    found = []
    for x in (16, w - 16):
        for y in (16, h // 2, h - 16):
            at = QPoint(x, y)
            if not viewport.rect().contains(at) or not _shows_through(content, content.mapFrom(viewport, at)):
                continue
            spot = viewport.mapTo(window, at)
            image = window.grab(QRect(spot - QPoint(1, 1), QSize(3, 3))).toImage()
            color = image.pixelColor(image.width() // 2, image.height() // 2)
            if color.alpha() != 255:
                return None
            found.append(color.name())
    return found[0] if found and len(set(found)) == 1 else None


class _Backdrop(QObject):
    """Paints a solid colour under a scroll area's content before the content
    paints itself, so the content counts as opaque (WA_OpaquePaintEvent)."""

    def __init__(self, content, color):
        super().__init__(content)
        self.color = QColor(color)
        content.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        content.installEventFilter(self)

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Type.Paint:
            painter = QPainter(obj)
            painter.fillRect(e.rect(), self.color)
            painter.end()
        return False


def fast_page(area):
    """Let a page's SmoothScrollArea scroll by copying pixels: its content gets
    the colour that showed through it, painted solid, and the scroll bar a
    strip of its own beside the content instead of floating over it. Call when
    the page is on screen (the colour is read from what is painted behind it),
    and again after the background colour changes. True when it applies."""
    content = area.widget() if hasattr(area, "widget") else None
    if content is None or not area.isVisible():
        return False
    backdrop = getattr(area, "_aed_backdrop", None)
    if backdrop is not None:                 # read what's behind, not our own fill
        content.removeEventFilter(backdrop)
        content.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
    color = color_behind(content)
    if backdrop is not None:
        content.installEventFilter(backdrop)
        content.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
    if color is None:
        return False
    if backdrop is None:
        area._aed_backdrop = _Backdrop(content, color)
        area.setViewportMargins(0, 0, BAR_STRIP, 0)
        delegate = getattr(area, "delegate", None)
        for bar in (getattr(delegate, "vScrollBar", None), getattr(delegate, "hScrollBar", None)):
            if bar is not None:
                bar._aed_fast = True
    else:
        backdrop.color = QColor(color)
    content.update()
    return True


class FastPages(QObject):
    """fast_page() for each tab's `scroll` area (a SmoothScrollArea) as the tab
    comes on screen, and again for those when the background colour changes
    (ui/theme.py). `done`: the tabs it applies to."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.done = []
        window.stackedWidget.currentChanged.connect(self.current_changed)
        from ui import theme
        # Right away, in the same change: the window's colour is set without a
        # fade (app_window.paint_ground), so it can be read now. Later, the page
        # showed the old colour inside the new one for a moment.
        theme.on_change(self.recolour)

    def apply(self, page):
        area = getattr(page, "scroll", None)
        if area is None or not hasattr(area, "delegate"):
            return
        if fast_page(area) and page not in self.done:
            self.done.append(page)

    def current_changed(self, _index=None):
        """The tab on screen now: once it is laid out and painted."""
        page = self.window.stackedWidget.currentWidget()
        if page is not None:
            QTimer.singleShot(0, lambda: self._apply_shown(page))

    def _apply_shown(self, page):
        try:
            self.apply(page)
        except RuntimeError:                               # the window closed first
            pass

    def recolour(self):
        for page in list(self.done):
            try:
                self.apply(page)
            except RuntimeError:                           # the tab is gone
                self.done.remove(page)
