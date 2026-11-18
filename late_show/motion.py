"""Late Show motion: one easing, four durations, and the Windows setting.

Motion here explains something: where you went (page change, the sliding
selection), what changed (a bar reaching its value, a switch flipping), or
that the app heard you (hover). Routine changes stay at 120-260 ms so nobody
waits on them; the one authored moment is an episode finishing in Active
Tasks. With Windows' "Animation effects" off, every duration is 0: states and
colours still change, instantly.
"""

import sys

from PyQt6.QtCore import QAbstractAnimation, QEasingCurve, QPointF, QPropertyAnimation, QVariantAnimation

DURATION = {"feedback": 120, "icon": 150, "state": 200, "move": 240, "view": 260, "exit": 90, "focal": 600}


def _windows_animations_on():
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        on = ctypes.c_bool(True)
        # SPI_GETCLIENTAREAANIMATION: Settings > Accessibility > Visual effects > Animation effects
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)
        return bool(on.value)
    except Exception:
        return True


REDUCED = not _windows_animations_on()


def ms(kind):
    return 0 if REDUCED else DURATION[kind]


def settle():
    """Fast start, long soft stop: cubic-bezier(0.16, 1, 0.3, 1). No bounce."""
    curve = QEasingCurve(QEasingCurve.Type.BezierSpline)
    curve.addCubicBezierSegment(QPointF(0.16, 1.0), QPointF(0.3, 1.0), QPointF(1.0, 1.0))
    return curve


def _keep(owner, anim, slot):
    """Hold the animation on its owner (one per slot: a new one replaces the
    running one, so repeated hovers or clicks never fight)."""
    running = getattr(owner, "_motion", None)
    if running is None:
        running = owner._motion = {}
    old = running.get(slot)
    if old is not None and old.state() == QAbstractAnimation.State.Running:
        old.stop()
    running[slot] = anim


def prop(target, name, end, kind="state", start=None, finished=None, curve=None):
    """Animate a Qt property (b"pos", b"geometry", b"value", b"windowOpacity"...)."""
    anim = QPropertyAnimation(target, name, target)
    anim.setDuration(ms(kind))
    if start is not None:
        anim.setStartValue(start)
    anim.setEndValue(end)
    anim.setEasingCurve(curve or settle())
    if finished:
        anim.finished.connect(finished)
    _keep(target, anim, name)
    anim.start()
    return anim


def tween(owner, slot, start, end, apply, kind="state", finished=None, curve=None):
    """Animate any value (QColor, float, QRect...) and hand each step to `apply`."""
    anim = QVariantAnimation(owner)
    anim.setDuration(ms(kind))
    anim.setStartValue(start)
    anim.setEndValue(end)
    anim.setEasingCurve(curve or settle())
    anim.valueChanged.connect(apply)
    if finished:
        anim.finished.connect(finished)
    _keep(owner, anim, slot)
    if ms(kind) == 0:
        apply(end)
        if finished:
            finished()
        return anim
    anim.start()
    return anim
