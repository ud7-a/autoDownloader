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

from PyQt6.QtCore import QElapsedTimer, QObject, Qt, QTimer
from PyQt6.QtWidgets import QApplication

MIN_RATE = 60          # Hz: a screen that reports less (or nothing) still gets 60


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
        self.jobs = {}         # scroll bar -> (start, end, started ms, duration ms, easing curve)

    def interval(self):
        return max(1, int(1000 / refresh_rate()))

    def start(self, bar, start, end, duration, curve):
        self.jobs[bar] = (start, end, self.clock.elapsed(), max(1, int(duration)), curve)
        if not self.timer.isActive():
            self.timer.start(self.interval())
        self.tick()                                    # the first step now, not a tick later

    def stop(self, bar):
        self.jobs.pop(bar, None)

    def running(self, bar):
        return bar in self.jobs

    def tick(self):
        now = self.clock.elapsed()
        for bar, (start, end, began, duration, curve) in list(self.jobs.items()):
            progress = min(1.0, (now - began) / duration)
            value = round(start + (end - start) * curve.valueForProgress(progress))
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
